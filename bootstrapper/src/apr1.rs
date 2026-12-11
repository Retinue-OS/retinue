//! Apache `$apr1$` (MD5-crypt) password hashes, the format the dashboard's
//! sign-in (scripts/gateway_auth.py) verifies in TRAEFIK_BASIC_AUTH_USERS.

use md5::{Digest, Md5};

const ITOA64: &[u8] = b"./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz";

fn to64(mut v: u32, n: usize, out: &mut String) {
    for _ in 0..n {
        out.push(ITOA64[(v & 0x3f) as usize] as char);
        v >>= 6;
    }
}

/// The `$apr1$salt$hash` string for `password` with `salt` (up to 8
/// characters from the crypt alphabet).
pub fn apr1(password: &str, salt: &str) -> String {
    let pw = password.as_bytes();
    let salt = &salt[..salt.len().min(8)];
    let sp = salt.as_bytes();
    let magic = b"$apr1$";

    let mut ctx = Md5::new();
    ctx.update(pw);
    ctx.update(magic);
    ctx.update(sp);

    let mut alt = Md5::new();
    alt.update(pw);
    alt.update(sp);
    alt.update(pw);
    let alt = alt.finalize();

    let mut i = pw.len() as isize;
    while i > 0 {
        let n = if i < 16 { i as usize } else { 16 };
        ctx.update(&alt[..n]);
        i -= 16;
    }
    let mut i = pw.len();
    while i > 0 {
        if i & 1 == 1 {
            ctx.update([0u8]);
        } else {
            ctx.update(&pw[..pw.len().min(1)]);
        }
        i >>= 1;
    }
    let mut fin = [0u8; 16];
    fin.copy_from_slice(&ctx.finalize());

    for r in 0..1000 {
        let mut c = Md5::new();
        if r & 1 == 1 {
            c.update(pw);
        } else {
            c.update(fin);
        }
        if r % 3 != 0 {
            c.update(sp);
        }
        if r % 7 != 0 {
            c.update(pw);
        }
        if r & 1 == 1 {
            c.update(fin);
        } else {
            c.update(pw);
        }
        fin.copy_from_slice(&c.finalize());
    }

    let f = |a: usize, b: usize, c: usize| -> u32 {
        ((fin[a] as u32) << 16) | ((fin[b] as u32) << 8) | fin[c] as u32
    };
    let mut out = String::with_capacity(22);
    to64(f(0, 6, 12), 4, &mut out);
    to64(f(1, 7, 13), 4, &mut out);
    to64(f(2, 8, 14), 4, &mut out);
    to64(f(3, 9, 15), 4, &mut out);
    to64(f(4, 10, 5), 4, &mut out);
    to64(fin[11] as u32, 2, &mut out);
    format!("$apr1${salt}${out}")
}

/// A random 8-character salt.
pub fn salt() -> String {
    crate::util::random_bytes(8)
        .iter()
        .map(|b| ITOA64[(*b & 0x3f) as usize] as char)
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matches_openssl_and_the_gateway() {
        // `openssl passwd -apr1 -salt r31..... myPassword`
        assert_eq!(apr1("myPassword", "r31....."), "$apr1$r31.....$HqJZimcKQFAMYayBlzkrA/");
        // scripts/gateway_auth.py apr1_crypt, with a space in the password.
        assert_eq!(apr1("s3cret pass", "Ab3.xY/z"), "$apr1$Ab3.xY/z$XWsWK4O.nqfZcD6zPHc97.");
    }

    #[test]
    fn salt_is_eight_crypt_characters() {
        let s = salt();
        assert_eq!(s.len(), 8);
        assert!(s.bytes().all(|b| ITOA64.contains(&b)));
    }
}
