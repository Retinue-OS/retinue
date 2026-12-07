//! Client certificates for the dashboard's sign-in (the Devices card).
//!
//! The client CA's key lives root-only on the host, under
//! /var/lib/retinue-bootstrapper, outside the checkout: the `retinue`
//! container mounts the checkout read-write, and an agent that could read the
//! key could mint itself a certificate. Only the public parts go into the
//! checkout, where the stack reads them:
//!
//!   deploy/traefik/dynamic/retinue-client-ca.crt    Traefik trusts it (the
//!       edge entrypoint switches client certificates on when it is there)
//!   deploy/traefik/dynamic/revoked-client-certs.txt the gateway's /auth
//!       refuses these fingerprints (Traefik checks no revocation lists)
//!
//! Each device gets its own key and certificate, signed by the CA and handed
//! over once as a passphrase-protected .p12 through the page, that is through
//! the SSH tunnel; the device key is not kept. The work is done by the
//! `openssl` command, as scripts/gen-client-cert.sh does it.

use crate::util::{self, run, write_atomic};
use serde_json::{json, Value};
use std::fs;
use std::path::{Path, PathBuf};

const STATE_ROOT: &str = "/var/lib/retinue-bootstrapper";
/// Validity of a device certificate: the most browsers accept.
const DEVICE_DAYS: &str = "825";
const CA_DAYS: &str = "3650";

pub struct Certs {
    /// Private: the CA key and certificate, the serial, devices.json.
    pub dir: PathBuf,
    /// Public, in the checkout: what Traefik and the gateway read.
    pub public: PathBuf,
}

impl Certs {
    /// The certificate store of the instance at `instance_dir`. One host may
    /// carry several instances (--dir), so the store is named after it.
    pub fn new(instance_dir: &Path) -> Self {
        let id: String = instance_dir
            .to_string_lossy()
            .trim_matches('/')
            .chars()
            .map(|c| if c.is_ascii_alphanumeric() { c } else { '_' })
            .collect();
        Certs {
            dir: Path::new(STATE_ROOT).join(id).join("client-ca"),
            public: instance_dir.join("deploy/traefik/dynamic"),
        }
    }

    fn ca_key(&self) -> PathBuf {
        self.dir.join("ca.key")
    }
    fn ca_crt(&self) -> PathBuf {
        self.dir.join("ca.crt")
    }
    fn devices_path(&self) -> PathBuf {
        self.dir.join("devices.json")
    }
    pub fn public_ca(&self) -> PathBuf {
        self.public.join("retinue-client-ca.crt")
    }
    pub fn revoked_path(&self) -> PathBuf {
        self.public.join("revoked-client-certs.txt")
    }

    pub fn devices(&self) -> Vec<Value> {
        fs::read_to_string(self.devices_path())
            .ok()
            .and_then(|t| serde_json::from_str::<Value>(&t).ok())
            .and_then(|v| v.get("devices").and_then(Value::as_array).cloned())
            .unwrap_or_default()
    }

    fn save_devices(&self, devices: &[Value]) -> Result<(), String> {
        let text = serde_json::to_string_pretty(&json!({ "devices": devices })).map_err(|e| e.to_string())?;
        write_atomic(&self.devices_path(), &(text + "\n"), 0o600).map_err(|e| format!("devices.json: {e}"))
    }

    /// What the Devices card shows.
    pub fn summary(&self) -> Value {
        json!({
            "openssl": util::has_command("openssl"),
            "ca": self.ca_crt().exists(),
            "ca_subject": self.ca_subject(),
            // A CA named like every other Retinue's (the name this card and
            // scripts/gen-client-cert.sh used to give): browsers then offer
            // other instances' certificates here too.
            "ca_shared_name": self.ca_subject().is_some_and(|s| shared_name(&s)),
            // Traefik reads the CA at its start: a CA it has not loaded yet
            // needs a restart of traefik.
            "ca_published": self.public_ca().exists(),
            "devices": self.devices(),
        })
    }

    /// The CA's subject, as openssl prints it.
    fn ca_subject(&self) -> Option<String> {
        if !self.ca_crt().exists() {
            return None;
        }
        run("openssl", &["x509", "-in", &path_str(&self.ca_crt()), "-noout", "-subject"], None)
            .ok()
            .map(|s| s.trim().trim_start_matches("subject=").trim().to_string())
    }

    fn private_dir(&self) -> Result<(), String> {
        fs::create_dir_all(&self.dir).map_err(|e| format!("{}: {e}", self.dir.display()))?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            for d in [self.dir.as_path(), self.dir.parent().unwrap_or(&self.dir)] {
                fs::set_permissions(d, fs::Permissions::from_mode(0o700)).map_err(|e| format!("{}: {e}", d.display()))?;
            }
        }
        Ok(())
    }

    /// Create the CA on first use and publish its certificate. Returns
    /// whether the published certificate changed (Traefik must restart).
    fn ensure_ca(&self, domain: &str) -> Result<bool, String> {
        self.private_dir()?;
        let (key, crt) = (path_str(&self.ca_key()), path_str(&self.ca_crt()));
        if !self.ca_key().exists() || !self.ca_crt().exists() {
            run("openssl", &["genrsa", "-out", &key, "4096"], None)?;
            chmod600(&self.ca_key())?;
            run(
                "openssl",
                &["req", "-x509", "-new", "-nodes", "-key", &key, "-sha256", "-days", CA_DAYS,
                  "-subj", &ca_subject_for(domain), "-out", &crt],
                None,
            )?;
        }
        let ca = fs::read_to_string(self.ca_crt()).map_err(|e| format!("ca.crt: {e}"))?;
        if fs::read_to_string(self.public_ca()).ok().as_deref() == Some(ca.as_str()) {
            return Ok(false);
        }
        fs::create_dir_all(&self.public).map_err(|e| format!("{}: {e}", self.public.display()))?;
        write_atomic(&self.public_ca(), &ca, 0o644).map_err(|e| format!("{}: {e}", self.public_ca().display()))?;
        Ok(true)
    }

    /// Sign the browser's certificate request (PEM) for the device `name`.
    /// The key pair was made in the browser and stays there: what comes here
    /// is the public key, with the proof that its holder has the private one
    /// (the request's self-signature, checked). The subject is set here, not
    /// taken from the request. Returns the device record, the certificate
    /// and the CA certificate (PEM) for the browser's .p12, its friendly
    /// name, and whether the CA was published just now.
    pub fn sign(&self, name: &str, csr_pem: &str, domain: &str) -> Result<Value, String> {
        if !util::has_command("openssl") {
            return Err("issuing certificates needs openssl: apt-get install openssl".into());
        }
        if !csr_pem.trim_start().starts_with("-----BEGIN CERTIFICATE REQUEST-----") || csr_pem.len() > 16 * 1024 {
            return Err("not a certificate request".into());
        }
        if self.devices().iter().any(|d| d["name"] == name && d["revoked"].is_null()) {
            return Err(format!("a device named {name} already has a certificate: revoke it first, or choose another name"));
        }
        let ca_changed = self.ensure_ca(domain)?;
        let tmp = self.dir.join(format!("sign-{}", util::random_hex(6)));
        fs::create_dir(&tmp).map_err(|e| format!("{}: {e}", tmp.display()))?;
        let result = self.sign_in(&tmp, name, csr_pem);
        let _ = fs::remove_dir_all(&tmp);
        let (device, cert) = result?;
        let mut devices = self.devices();
        devices.push(device.clone());
        self.save_devices(&devices)?;
        let ca = fs::read_to_string(self.ca_crt()).map_err(|e| format!("ca.crt: {e}"))?;
        // What the browser's certificate list shows: with the domain, so that
        // several instances' certificates can be told apart. ASCII only: the
        // .p12's friendly name does not travel well otherwise.
        let friendly = if util::valid_domain(domain) { format!("Retinue {domain} - {name}") } else { format!("Retinue - {name}") };
        Ok(json!({ "device": device, "certificate": cert, "ca": ca, "friendly_name": friendly, "ca_published": ca_changed }))
    }

    fn sign_in(&self, tmp: &Path, name: &str, csr_pem: &str) -> Result<(Value, String), String> {
        let p = |f: &str| path_str(&tmp.join(f));
        let (csr, ext, crt) = (p("device.csr"), p("device.ext"), p("device.crt"));
        fs::write(&csr, csr_pem).map_err(|e| e.to_string())?;
        // The self-signature proves the requester holds the private key.
        run("openssl", &["req", "-in", &csr, "-noout", "-verify"], None).map_err(|e| format!("the request does not verify: {e}"))?;
        let text = run("openssl", &["req", "-in", &csr, "-noout", "-text"], None)?;
        if !strong_key(&text) {
            return Err("the request's key is too weak: RSA of 2048 bits or more, or EC P-256/P-384".into());
        }
        fs::write(&ext, "extendedKeyUsage = clientAuth\nkeyUsage = critical, digitalSignature\n").map_err(|e| e.to_string())?;
        let subject = format!("/CN={name}/O=Retinue");
        run(
            "openssl",
            &["x509", "-req", "-in", &csr, "-subj", &subject, "-CA", &path_str(&self.ca_crt()), "-CAkey", &path_str(&self.ca_key()),
              "-CAserial", &path_str(&self.dir.join("ca.srl")), "-CAcreateserial",
              "-days", DEVICE_DAYS, "-sha256", "-extfile", &ext, "-out", &crt],
            None,
        )?;
        // An openssl that ignored -subj would have copied the request's.
        let got = run("openssl", &["x509", "-in", &crt, "-noout", "-subject", "-nameopt", "RFC2253"], None)?;
        if got.trim().trim_start_matches("subject=") != format!("O=Retinue,CN={name}") {
            return Err(format!("openssl set the wrong subject ({})", got.trim()));
        }
        let fingerprint = fingerprint_of(&run("openssl", &["x509", "-in", &crt, "-noout", "-fingerprint", "-sha256"], None)?)
            .ok_or("openssl printed no fingerprint")?;
        let expires = run("openssl", &["x509", "-in", &crt, "-noout", "-enddate"], None)?
            .trim()
            .trim_start_matches("notAfter=")
            .to_string();
        let cert = fs::read_to_string(&crt).map_err(|e| e.to_string())?;
        let device = json!({
            "name": name,
            "fingerprint": fingerprint,
            "issued": util::now(),
            "expires": expires,
            "revoked": null,
        });
        Ok((device, cert))
    }

    /// Replace the CA: the old one is kept aside, every certificate it
    /// signed is marked revoked (Traefik no longer trusts them anyway), and a
    /// new CA with a name of its own is published. Traefik must restart.
    pub fn replace_ca(&self, domain: &str) -> Result<(), String> {
        if !self.ca_crt().exists() {
            return Err("there is no CA yet: issuing the first certificate creates one".into());
        }
        let aside = self.dir.join(format!("replaced-{}", util::now()));
        fs::create_dir(&aside).map_err(|e| format!("{}: {e}", aside.display()))?;
        for f in ["ca.key", "ca.crt", "ca.srl"] {
            let from = self.dir.join(f);
            if from.exists() {
                fs::rename(&from, aside.join(f)).map_err(|e| format!("{f}: {e}"))?;
            }
        }
        let mut devices = self.devices();
        for d in devices.iter_mut().filter(|d| d["revoked"].is_null()) {
            d["revoked"] = json!(util::now());
        }
        self.save_devices(&devices)?;
        self.write_revoked(&devices)?;
        self.ensure_ca(domain).map(|_| ())
    }

    /// Revoke the active certificate of `name` and rewrite the list the
    /// gateway reads (it takes effect on the next request).
    pub fn revoke(&self, name: &str) -> Result<(), String> {
        let mut devices = self.devices();
        let Some(d) = devices.iter_mut().find(|d| d["name"] == name && d["revoked"].is_null()) else {
            return Err(format!("no active certificate for {name}"));
        };
        d["revoked"] = json!(util::now());
        self.save_devices(&devices)?;
        self.write_revoked(&devices)
    }

    fn write_revoked(&self, devices: &[Value]) -> Result<(), String> {
        let mut text = String::from(
            "# Revoked client certificates, written by retinue-bootstrapper (the Devices card).\n\
             # SHA-256 fingerprint, then the device's name. The gateway's /auth refuses these.\n",
        );
        for d in devices.iter().filter(|d| !d["revoked"].is_null()) {
            text.push_str(&format!("{} {}\n", d["fingerprint"].as_str().unwrap_or(""), d["name"].as_str().unwrap_or("")));
        }
        fs::create_dir_all(&self.public).map_err(|e| format!("{}: {e}", self.public.display()))?;
        write_atomic(&self.revoked_path(), &text, 0o644).map_err(|e| format!("{}: {e}", self.revoked_path().display()))
    }
}

/// A CA subject of its own: browsers offer a certificate where the server
/// names its issuer, so a name shared by several instances makes each offer
/// all their certificates. The domain says which instance; the random part
/// keeps two CAs of one domain (a replaced one) apart. A CN holds 64
/// characters at most.
fn ca_subject_for(domain: &str) -> String {
    let id = util::random_hex(3);
    let cn = format!("Retinue Client CA {domain} {id}");
    let cn = if util::valid_domain(domain) && cn.len() <= 64 { cn } else { format!("Retinue Client CA {id}") };
    format!("/CN={cn}/O=Retinue")
}

/// Whether an openssl subject is the shared, instance-less name.
fn shared_name(subject: &str) -> bool {
    let cn = subject.split(',').map(str::trim).find_map(|p| p.strip_prefix("CN").map(|v| v.trim_start_matches([' ', '=']).trim().to_string()));
    cn.as_deref() == Some("Retinue Client CA")
}

/// Whether `openssl req -text` shows an RSA key of 2048 bits or more, or a
/// P-256/P-384 EC key.
fn strong_key(text: &str) -> bool {
    let bits = text.split("Public-Key: (").nth(1).and_then(|r| r.split(' ').next()).and_then(|n| n.parse::<u32>().ok()).unwrap_or(0);
    if text.contains("rsaEncryption") {
        return bits >= 2048;
    }
    text.contains("id-ecPublicKey") && (text.contains("prime256v1") || text.contains("secp384r1"))
}

/// `sha256 Fingerprint=AB:CD:…` (the wording varies by version) → `abcd…`.
fn fingerprint_of(openssl_out: &str) -> Option<String> {
    let hex = openssl_out.trim().split_once('=')?.1.replace(':', "").to_ascii_lowercase();
    (hex.len() == 64 && hex.bytes().all(|b| b.is_ascii_hexdigit())).then_some(hex)
}

fn path_str(p: &Path) -> String {
    p.to_string_lossy().into_owned()
}

fn chmod600(p: &Path) -> Result<(), String> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(p, fs::Permissions::from_mode(0o600)).map_err(|e| format!("{}: {e}", p.display()))?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fingerprints() {
        let ok = "sha256 Fingerprint=AB:CD:EF:01:23:45:67:89:AB:CD:EF:01:23:45:67:89:AB:CD:EF:01:23:45:67:89:AB:CD:EF:01:23:45:67:89\n";
        assert_eq!(fingerprint_of(ok).as_deref(), Some("abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789"));
        assert_eq!(fingerprint_of("SHA256 Fingerprint=AB:CD"), None);
        assert_eq!(fingerprint_of("nothing"), None);
    }

    #[test]
    fn ca_names() {
        assert!(shared_name("CN = Retinue Client CA, O = Retinue"));
        assert!(shared_name("CN=Retinue Client CA,O=Retinue"));
        assert!(!shared_name("CN = Retinue Client CA example.org 1a2b3c, O = Retinue"));
        let s = ca_subject_for("203-0-113-7.nip.io");
        assert!(s.starts_with("/CN=Retinue Client CA 203-0-113-7.nip.io ") && s.ends_with("/O=Retinue"), "{s}");
        assert!(ca_subject_for(&"a".repeat(60)).len() < 50, "too long a domain is left out");
    }

    #[test]
    fn store_is_named_after_the_instance() {
        let c = Certs::new(Path::new("/opt/retinue"));
        assert_eq!(c.dir, Path::new("/var/lib/retinue-bootstrapper/opt_retinue/client-ca"));
        assert_eq!(c.public_ca(), Path::new("/opt/retinue/deploy/traefik/dynamic/retinue-client-ca.crt"));
    }

    /// A certificate request as a browser would send it (made with openssl).
    fn request(dir: &Path, cn: &str, key: &str) -> String {
        let (k, r) = (path_str(&dir.join(format!("{cn}.key"))), path_str(&dir.join(format!("{cn}.csr"))));
        run("openssl", &["req", "-new", "-newkey", key, "-nodes", "-keyout", &k, "-subj", &format!("/CN={cn}"), "-out", &r], None).unwrap();
        fs::read_to_string(r).unwrap()
    }

    /// The whole round trip with the real openssl, in a temporary store.
    #[test]
    fn sign_and_revoke() {
        if !util::has_command("openssl") {
            return;
        }
        let base = std::env::temp_dir().join(format!("certs-test-{}", util::random_hex(4)));
        fs::create_dir_all(&base).unwrap();
        let c = Certs { dir: base.join("private"), public: base.join("public") };
        let d = "203-0-113-7.nip.io";
        // The request's own subject is ignored: the device's name is set here.
        let r = c.sign("phone", &request(&base, "evil", "rsa:2048"), d).expect("sign");
        let subject = c.ca_subject().unwrap();
        assert!(subject.contains("Retinue Client CA 203-0-113-7.nip.io "), "{subject}");
        assert!(!shared_name(&subject));
        assert_eq!(r["ca_published"], true);
        assert_eq!(r["friendly_name"], "Retinue 203-0-113-7.nip.io - phone");
        let crt = base.join("phone.crt");
        fs::write(&crt, r["certificate"].as_str().unwrap()).unwrap();
        let subj = run("openssl", &["x509", "-in", &path_str(&crt), "-noout", "-subject", "-nameopt", "RFC2253"], None).unwrap();
        assert_eq!(subj.trim(), "subject=O=Retinue,CN=phone");
        assert!(run("openssl", &["verify", "-CAfile", &path_str(&c.ca_crt()), &path_str(&crt)], None).is_ok());
        assert!(c.sign("phone", &request(&base, "p2", "rsa:2048"), d).is_err(), "a second active certificate for one name");
        assert!(c.sign("weak", &request(&base, "weak", "rsa:1024"), d).is_err(), "a weak key");
        assert!(c.sign("x", "-----BEGIN CERTIFICATE REQUEST-----\nAAAA\n-----END CERTIFICATE REQUEST-----\n", d).is_err());
        let ec_key = path_str(&base.join("ec.key"));
        let ec_csr = path_str(&base.join("ec.csr"));
        run("openssl", &["req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-keyout", &ec_key, "-subj", "/CN=x", "-out", &ec_csr], None).unwrap();
        let second = c.sign("laptop", &fs::read_to_string(&ec_csr).unwrap(), d).expect("EC P-256");
        assert_eq!(second["ca_published"], false, "the CA is created once");
        c.revoke("phone").expect("revoke");
        let revoked = fs::read_to_string(c.revoked_path()).unwrap();
        let fp = r["device"]["fingerprint"].as_str().unwrap();
        assert!(revoked.contains(&format!("{fp} phone")));
        assert!(!revoked.contains(second["device"]["fingerprint"].as_str().unwrap()));
        assert!(c.sign("phone", &request(&base, "p3", "rsa:2048"), d).is_ok(), "a revoked name can be issued again");
        // Replacing the CA revokes everything it signed and names a new one.
        c.replace_ca(d).expect("replace");
        assert!(c.devices().iter().all(|d| !d["revoked"].is_null()));
        assert_ne!(c.ca_subject().unwrap(), subject);
        let _ = fs::remove_dir_all(&base);
    }
}
