# Installing Retinue on a rented server

From ordering a server to the first sign-in on your dashboard. You type one
line on your own computer; everything after that happens in your browser.

Rent a virtual server (VPS). The bootstrapper installs everything you need.
Retinue then costs you your Claude subscription plus about €5–10 a month for
the server.

You need:

- a Claude account (Pro or Max), for the sign-in at the end;
- a computer with Windows 10 or 11, macOS or Linux;
- about an hour, most of it waiting.

## 1. Rent a server

Order a virtual server (VPS) with at least:

- **4 virtual CPUs and 8 GB of memory.** Speech-to-text runs on the server's
  processor, so it should support AVX2; current AMD EPYC and Intel Xeon
  servers do. A 20-second dictation then takes about 10 seconds.
- **50 GB of disk** or more.
- **A public IPv4 address.** Some cheap plans come with IPv6 only; avoid them.
- **Debian 13 or 12, or Ubuntu 24.04 LTS**, plain, without a control panel
  or pre-installed apps (Docker included: the bootstrapper installs it).

When the order form asks how you will log in, choose a **root password**
(or let the provider generate one) and keep it in your password manager. If
the form also offers an SSH key, you may leave that out: section 6 adds one
later. If the provider *requires* a key, follow "If the provider wants an SSH
key" in section 6 first.

How the providers handle the first login, from their documentation in
December 2026 (the order forms change; check yours):

| Provider | The root password | Notes |
|---|---|---|
| Contabo | You choose it in the order form. Contabo neither stores nor e-mails it: save it before you order. | The e-mail "Your login data!" brings the address once the server is ready, usually within minutes. |
| Netcup | Arrives by e-mail when the server is ready. | |
| Hetzner Cloud | E-mailed if you choose no SSH key; you must change it at the first login (step 3). Or add an SSH key instead, if you have made one (see "If the provider wants an SSH key"). | Keep the IPv4 address ticked when creating the server: it can be left out, and costs a little extra. |
| DigitalOcean | Choose *Password* when creating the droplet and set it there, or *SSH keys* if you have made one (see "If the provider wants an SSH key"). | The address appears in the control panel once the droplet is ready. |
| UpCloud | None: Linux servers take an SSH key only. | Follow "If the provider wants an SSH key" before ordering. |

Once the provider says the server is running, note its **IPv4 address**
(four numbers such as `203.0.113.7`) and the **user name**, which is `root`
unless your provider says otherwise.

## 2. Open a terminal on your computer

- **Windows:** open the Start menu, type `PowerShell` and open *Windows
  PowerShell* (or *Terminal*). Not *Command Prompt*: the line below does not
  work there.
- **macOS:** press Cmd-Space, type `Terminal` and press Enter.
- **Linux:** open your terminal.

## 3. Paste the line

Copy this line into a text editor first and replace `203.0.113.7` with your
server's address (and `root` with your user name, if it differs):

```sh
ssh -t -o ExitOnForwardFailure=yes -L 8787:/run/retinue-bootstrapper.sock root@203.0.113.7 'B=/usr/local/bin/retinue-bootstrapper; S=; [ $(id -u) = 0 ] || S=sudo; [ -x $B ] || $S curl -fsSLo $B https://github.com/Retinue-OS/retinue/releases/download/bootstrapper/retinue-bootstrapper-$(uname -m) && $S chmod 755 $B && exec $S $B --socket /run/retinue-bootstrapper.sock --port 8787'
```

Then paste it into the terminal (Windows: right-click; macOS: Cmd-V; Linux:
Ctrl-Shift-V) and press Enter. What follows:

1. **The first time only**, ssh asks whether to trust the server:

   ```
   The authenticity of host '203.0.113.7 (203.0.113.7)' can't be established.
   ED25519 key fingerprint is SHA256:….
   Are you sure you want to continue connecting (yes/no/[fingerprint])?
   ```

   Type `yes` and press Enter. Your computer remembers the server from now on.
2. **The password.** At `root@203.0.113.7's password:`, type or paste the
   root password and press Enter. **Nothing appears while you type**, not even
   dots; that is normal.
3. **A forced password change**, with some providers on the first login:
   ssh asks for the current password once more, then a new one twice.
   **The connection then closes without installing anything**: ssh changes
   the password and logs you out, by design. Press the Up arrow and Enter to
   run the line again, and log in with the new password.
4. **If your user is not `root`**, `sudo` asks for that user's password once
   more.
5. The bootstrapper is downloaded (a few megabytes) and prints:

   ```
   Open this link in your browser:

       http://localhost:8787/#t=…
   ```

   Hold Ctrl (macOS: Cmd) and click the link, or copy it into your browser.
   The link only works on this computer, and only while this terminal stays
   open.

## 4. In the browser

1. **Overview → Install.** Installs Docker and downloads Retinue. A few
   minutes; the log runs at the bottom of the page.
2. **Essentials.**
   - *Domain:* click the suggested name ending in `.nip.io`. It is built from
     your server's address and needs no sign-up. Alternatively, use a name
     from deSEC or a domain of your own (see "Another domain" below).
   - *What runs:* keep Traefik and Forgejo ticked. Traefik gets the
     certificates and checks every sign-in; Forgejo keeps your chambers'
     history.
   - *Forgejo's owner:* your user name in Forgejo, for example your first
     name; empty means `owner`. You never sign in with it: the dashboard
     sign-in opens Forgejo as this user. Choose it now: changing it later
     creates a second user, and your chambers stay with the first.
   - *Dashboard sign-in:* a name and a password for your dashboard. Use a
     **different password** from the server's.
   - Save. The bootstrapper generates every token and key the stack needs;
     you never edit `.env` by hand. It then takes you back to the overview.
3. **Overview → Start / apply changes.** The first start builds everything
   and can take a quarter of an hour or more. The step shows *Retinue is
   running* once it is up; *Containers* below it lists every part, and the
   one-off setup jobs there show as *done*.
4. **The dashboard.** Open `https://` followed by your domain (for example
   `https://203-0-113-7.nip.io`) and sign in with the dashboard name and
   password. The first visit may take a minute while the certificate is
   issued.
5. **Claude.** Overview → *Claude sign-in* links to the dashboard's
   `/claude-auth` page: sign in with your Claude account there. Back in the
   bootstrapper, reload the page: the step then shows *Signed in until …*.
6. **Gateways and chambers**, whenever you like:
   - E-mail, calendar, Signal, WhatsApp, Telegram and SMS on the Gateways
     page. Each card's *Set up* asks only what it needs (a phone number, an
     app password) and says what to do where; tokens and the other settings
     are filled in for you. Signal, WhatsApp and Telegram are then linked by
     scanning a code on the dashboard's `/gateways` page, which the form links
     to. SMS needs an Android phone with the SMS Gateway app; the form walks
     through it. Every variable stays reachable under *All settings*.
   - Chambers on the Chambers page: *New, empty* for a new one, *Upload a
     .zip* for a folder of files you already have (zip the folder on your
     computer; a `.git` folder inside keeps its history), *Clone from a Git
     URL* for a repository. A private repository needs its credentials first
     (`GITHUB_TOKEN` for GitHub). You need no GitHub account: every
     chamber lives in Forgejo on your server, at `git.` followed by your
     domain, where you sign in with the dashboard name and password.

You can close the terminal once you are done: Retinue keeps running. Steps
that are still running (installing, building) carry on too.

### Another domain

Instead of the nip.io name you can use, from the start or later:

- **deSEC** (`dedyn.io`): free, run by a non-profit in Berlin. Sign up with
  an e-mail address and create a name that points at your server's address.
- **A domain of your own**: at your DNS provider, add two records pointing at
  your server's address, `retinue.example.com` and `*.retinue.example.com`.
  If the provider allows no wildcard, add `git.`, `sms.`, `inbox.`, `ara.` and
  `litellm.` in front of your name one by one. You do not need certificates
  from your provider; Let's Encrypt's are free and renew automatically.

Enter the name under Essentials → *Domain*, save, and click Start / apply
changes. Changing the domain later works the same way; the dashboard's
address changes with it.

## 5. Coming back later

Run the same line again: on Windows and macOS the Up arrow in the terminal
brings it back. It reuses the bootstrapper already on the server and opens
the same page, for changing settings, adding or removing gateways and
chambers, and updates.

## 6. Afterwards: keep it safe

### An SSH key instead of the password

A password that can log in as root is what attackers on the internet try to
guess all day. Once Retinue runs, give your computer a key and switch
password logins off.

1. **Make a key** on your computer (all three systems), and press Enter at
   every question:

   ```sh
   ssh-keygen -t ed25519
   ```

2. **Put it on the server.** macOS and Linux:

   ```sh
   ssh-copy-id root@203.0.113.7
   ```

   Windows (PowerShell):

   ```powershell
   type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh root@203.0.113.7 "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"
   ```

3. **Check it:** `ssh root@203.0.113.7` must now log in without asking for
   the server's password. Stay logged in there.
4. **Switch password logins off**, in that session:

   ```sh
   echo 'PasswordAuthentication no' > /etc/ssh/sshd_config.d/00-retinue.conf && systemctl reload ssh
   ```

5. **Check again**, in a second terminal, before you close the first:
   `ssh root@203.0.113.7` still works with the key. If it does not, undo step
   4 in the first terminal with `rm /etc/ssh/sshd_config.d/00-retinue.conf &&
   systemctl reload ssh`.

Keep the key safe: from now on it is the only way in, apart from the
provider's web console.

### A certificate instead of the dashboard password

The dashboard password, like the server's, can be guessed or phished. A
client certificate cannot: the device proves itself, and the browser asks for
nothing.

1. In the bootstrapper, **Essentials → Devices**: name the device (`phone`,
   `laptop`) and click *Issue certificate*. Your browser makes the device's
   key; the server only signs it and never sees it. The page shows the
   passphrase of the file `retinue-phone.p12` **once**: note it, then
   download the file.
2. Install the file on that device; *Installing the certificate* on the page
   says how for Android, iPhone, Firefox, Windows, macOS and the Ara app.
3. Open the dashboard: the browser offers the certificate; choose it.

One certificate per device. A lost or sold device: *revoke* next to its name,
and the dashboard refuses that certificate from the next request on. The
password keeps working beside the certificates.

### Automatic security updates

Let the server install security updates for its own packages by itself. Log
in with `ssh root@203.0.113.7` and run once:

```sh
apt-get install -y unattended-upgrades && dpkg-reconfigure -plow unattended-upgrades
```

Answer *Yes*.

### A backup of your chambers

Forgejo is on the same disk as everything else, so it is not a backup. For
each chamber, open its repository in Forgejo → *Settings* → *Mirror
settings*, and add a push mirror to Codeberg, GitHub or another Git host.

### If the provider wants an SSH key

Make the key (step 1 above) before ordering, then paste the **public** key
into the order form. It is the one line in this file:

- Windows: `type $env:USERPROFILE\.ssh\id_ed25519.pub`
- macOS and Linux: `cat ~/.ssh/id_ed25519.pub`

ssh then logs in with the key and asks no password.

## 7. When something goes wrong

| Message | What to do |
|---|---|
| `Connection timed out` or `Connection refused` | The server may still be setting up: wait a few minutes. Check the address. If you set up a firewall at the provider, it must allow port 22. |
| `Permission denied, please try again.` | The password was wrong. Paste it rather than typing it. A Contabo password that is lost can be replaced in the customer panel (*Reset credentials*, which restarts the server). |
| `Permission denied (publickey)` | The server accepts SSH keys only: see "If the provider wants an SSH key". |
| `bind [127.0.0.1]:8787: Address already in use` or `Could not request local forwarding` | Port 8787 is taken on your computer. Replace both `8787` in the line with `8788`. |
| `WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!` | Expected after reinstalling the server, otherwise a warning sign. If you reinstalled it: `ssh-keygen -R 203.0.113.7`, then run the line again. |
| `ssh : The term 'ssh' is not recognized` (Windows) | Settings → Apps → Optional features → add *OpenSSH Client*. |
| `curl: command not found` | Log in with `ssh root@203.0.113.7`, run `apt-get update && apt-get install -y curl`, type `exit`, then run the line again. |
| `You must change your password now and log in again!`, then the connection closes | The forced password change of step 3: run the line again. |
| The link shows "This page needs the link…" | Open the whole link, including the part after `#`. |
| The dashboard says the connection is not private | The certificate is not there yet. Wait a few minutes and reload. If the warning stays, check the domain under Essentials. If it is right, change `nip.io` to `sslip.io` in it (`203-0-113-7.sslip.io`), save, and click Start / apply changes. If that fails too, both shared names have run out of certificates for the week: switch to deSEC (see "Another domain"). |

### After the server was down

- **E-mail, Signal, Telegram:** nothing to do. Messages arrive when Retinue
  is back.
- **WhatsApp:** after several weeks offline, check the dashboard's
  `/gateways` page and link it again if it shows as logged out.
- **SMS:** the phone app retries for about two days. After a longer outage,
  check the phone for messages that never reached Retinue.

## Questions

**My server already runs a web server or reverse proxy on ports 80 and 443.**
Set it up to pass Retinue's host names through to Retinue's own Traefik,
as described in [`deploy/traefik/README.md`](../deploy/traefik/README.md),
"Hosts that already run a proxy".

**Can I run Retinue on my laptop or desktop?** Not as your main instance: the
phone dashboard and the messengers only work while that machine is on and
reachable.

**Can I run it on Kubernetes?** No. The stack is about 22 single-instance
services that share data volumes, and a cluster costs more than a VPS.

**Can I use a certificate for the server's IP address instead of a name?**
No. It covers one host name, and Retinue needs several.

**What about DuckDNS?** It works like deSEC, but you sign in with a Google or
GitHub account. Use deSEC.

**Can I put Retinue behind Cloudflare Tunnel or Tailscale Funnel?** Better
not: they decrypt all dashboard traffic on their servers.
