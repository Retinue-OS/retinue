"use strict";

// The one-time token arrives after `#` in the printed link (never sent to the
// server in the URL); keep it for this tab and take it out of the address bar.
const TOKEN_KEY = "retinue-bootstrapper-token";
(() => {
  const m = location.hash.match(/[#&]t=([0-9a-f]+)/);
  if (m) {
    sessionStorage.setItem(TOKEN_KEY, m[1]);
    history.replaceState(null, "", location.pathname);
  }
})();

const $ = (sel) => document.querySelector(sel);

function el(tag, attrs, ...children) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (k === "text") n.textContent = v;
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    n.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return n;
}

async function api(path, body) {
  const opts = { headers: { "X-Bootstrapper-Token": sessionStorage.getItem(TOKEN_KEY) || "" } };
  if (body !== undefined) {
    opts.method = "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const r = await fetch("/api/" + path, opts);
  let data = {};
  try { data = await r.json(); } catch (_) { /* not JSON */ }
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}

// Send a file as the raw request body (an upload is no JSON); `query` holds
// the other values. Reports progress, since a large .zip takes a while.
function upload(path, query, file, progress) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open("POST", "/api/" + path + "?" + new URLSearchParams(query));
    x.setRequestHeader("X-Bootstrapper-Token", sessionStorage.getItem(TOKEN_KEY) || "");
    x.setRequestHeader("Content-Type", "application/zip");
    x.upload.onprogress = (e) => { if (e.lengthComputable && progress) progress(e.loaded / e.total); };
    x.onload = () => {
      let data = {};
      try { data = JSON.parse(x.responseText); } catch (_) { /* not JSON */ }
      if (x.status >= 200 && x.status < 300) resolve(data); else reject(new Error(data.error || `HTTP ${x.status}`));
    };
    x.onerror = () => reject(new Error("the upload broke off"));
    x.send(file);
  });
}

let toastTimer;
function toast(msg, isError) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = isError ? "error" : "";
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, isError ? 8000 : 4000);
}

// Run an API call from a button: disable it meanwhile, show errors, follow a
// job if one was started.
async function act(button, path, body, done) {
  if (button) button.disabled = true;
  try {
    const res = await api(path, body);
    if (res.job) followJob(res.job.id);
    for (const n of res.notes || []) toast(n);
    if (res.note) toast(res.note);
    if (done) await done(res);
    return res;
  } catch (e) {
    toast(e.message, true);
  } finally {
    if (button) button.disabled = false;
  }
}

// ---- Jobs: the long steps, with their log in the bottom panel ------------

let jobPoll = null;
async function followJob(id) {
  clearTimeout(jobPoll);
  const panel = $("#job"), log = $("#job-log");
  panel.hidden = false;
  log.textContent = "";
  let offset = 0;
  const tick = async () => {
    try {
      const r = await api(`jobs/log?id=${encodeURIComponent(id)}&offset=${offset}`);
      $("#job-title").textContent = r.job.title;
      const st = $("#job-state");
      st.textContent = r.job.state + (r.job.exit !== null && r.job.exit !== 0 ? ` (exit ${r.job.exit})` : "");
      st.className = "chip " + ({ done: "ok", failed: "bad", interrupted: "warn" }[r.job.state] || "");
      if (r.text) {
        const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 8;
        log.textContent += r.text;
        if (atEnd) log.scrollTop = log.scrollHeight;
      }
      offset = r.next;
      if (r.job.state === "running" || !r.eof) {
        jobPoll = setTimeout(tick, r.eof ? 1000 : 50);
      } else {
        render();
      }
    } catch (e) {
      $("#job-state").textContent = e.message;
    }
  };
  tick();
}
$("#job-close").addEventListener("click", () => { clearTimeout(jobPoll); $("#job").hidden = true; });

// ---- Setting fields, shared by All settings and Gateways -----------------

function field(k) {
  const input = el("input", {
    type: k.secret ? "password" : "text",
    autocomplete: "off",
    spellcheck: "false",
    placeholder: k.secret ? (k.set ? "set — type to replace" : "not set") : (k.example || (k.optional ? "not set" : "")),
  });
  if (!k.secret && k.value !== null && k.value !== undefined) input.value = k.value;
  const box = el("div", { class: "field", "data-key": k.name });
  box._original = input.value;
  box._input = input;
  input.addEventListener("input", () => {
    box.classList.remove("cleared");
    box.classList.toggle("changed", input.value !== box._original);
  });
  const clear = k.set
    ? el("button", { class: "link", type: "button", text: "unset", onclick: () => {
        box.classList.add("cleared");
        box.classList.remove("changed");
        input.value = "";
      } })
    : null;
  const gen = k.secret
    ? el("button", { class: "link", type: "button", text: "generate", onclick: () => {
        const b = new Uint8Array(32);
        crypto.getRandomValues(b);
        input.value = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
        input.type = "text";
        box.classList.add("changed");
      } })
    : null;
  // Element.append writes null out as the text "null": leave it out.
  box.append(...[
    el("div", { class: "row" }, el("span", { class: "name", text: k.name }),
      k.set ? el("span", { class: "chip ok", text: "set" }) : null, clear, gen),
    input,
    k.hint ? el("div", { class: "hint", text: k.hint }) : null,
  ].filter(Boolean));
  return box;
}

function groupBlock(g) {
  return el("div", { class: "group" },
    g.help ? el("div", { class: "help", text: g.help }) : null,
    g.keys.map(field));
}

// The changes in the fields under `root`, as {set, unset}.
function collect(root) {
  const set = {}, unset = [];
  for (const box of root.querySelectorAll(".field")) {
    const key = box.dataset.key, input = box._input;
    if (box.classList.contains("cleared")) unset.push(key);
    else if (input.value !== box._original) set[key] = input.value;
  }
  return { set, unset };
}

// ---- Views ---------------------------------------------------------------

let current = "overview";
let lastStatus = null;
// A chambers change Retinue has not picked up yet: survives re-rendering.
let chambersPending = false;

function setView(name) {
  current = name;
  for (const b of document.querySelectorAll("#tabs button")) b.classList.toggle("active", b.dataset.view === name);
  render();
}
for (const b of document.querySelectorAll("#tabs button")) b.addEventListener("click", () => setView(b.dataset.view));

async function render() {
  const view = $("#view");
  if (!sessionStorage.getItem(TOKEN_KEY)) {
    view.replaceChildren(el("div", { class: "card warning" },
      el("p", { text: "This page needs the link the bootstrapper printed in your terminal (it ends in #t=…)." })));
    return;
  }
  try {
    const node = await VIEWS[current]();
    view.replaceChildren(node);
  } catch (e) {
    view.replaceChildren(el("div", { class: "card" }, el("p", { class: "error", text: e.message })));
  }
}

function dashboardLink(domain, path, text) {
  return domain ? el("a", { href: `https://${domain}${path}`, target: "_blank", rel: "noopener", text: text || `https://${domain}${path}` }) : null;
}

// A container's state chip. A one-off job that finished with exit code 0 is
// "done", not a stopped service.
function containerChip(c) {
  if (c.job && c.state === "exited") {
    return c.exit_code === 0
      ? el("span", { class: "chip ok", text: "done" })
      : el("span", { class: "chip bad", text: `failed (exit ${c.exit_code})` });
  }
  const cls = c.state === "running" ? (c.health === "unhealthy" ? "bad" : "ok") : "warn";
  return el("span", { class: "chip " + cls, text: c.health ? `${c.state}, ${c.health}` : c.state });
}

// Where the running instance is: the first thing to want once it runs.
function openCard(s) {
  if (!s.domain || !s.stack || s.stack.state === "stopped") return null;
  const forge = s.profiles.includes("forge");
  return el("div", { class: "card" }, el("p", {},
    el("strong", { text: "Open: " }),
    dashboardLink(s.domain, "/", "Dashboard"),
    forge ? [" · ", el("a", { href: `https://git.${s.domain}/`, target: "_blank", rel: "noopener", text: "Forgejo (your chambers)" })] : null,
    el("span", { class: "muted", text: ` — ${s.domain}` })));
}

// The Start step's line, from status.stack (see stack_summary in server.rs):
// the verdict on Retinue's core, then any other service that needs a look.
// While a job of the Start step runs, the step says so instead of the state
// it is about to change (the titles are server.rs's `stack` jobs).
const STACK_JOBS = { "Start Retinue": "Starting… (the log is below)", "Restart Retinue": "Restarting… (the log is below)", "Stop Retinue": "Stopping… (the log is below)" };

function stackText(st, job) {
  if (job && STACK_JOBS[job.title]) return STACK_JOBS[job.title];
  const names = (l) => l.join(", ");
  let line;
  switch (st && st.state) {
    case "running": line = "Retinue is running."; break;
    case "starting": line = `Starting… waiting for ${names(st.waiting.filter((n) => st.core.includes(n)))}.`; break;
    case "problem": line = `Retinue is not running properly: ${names(st.attention.filter((n) => st.core.includes(n)))}.`; break;
    default: return "Builds the images and starts the stack (the first time takes a while).";
  }
  const side = st.attention.filter((n) => !st.core.includes(n));
  if (side.length) line += ` Needs a look: ${names(side)}.`;
  return line;
}

// The Claude step, from what the running `retinue` container reports
// (status.claude: null while it does not run).
function claudeDone(c) {
  return !!c && (c.mode === "gateway" || c.state === "ok" || c.state === "expiring");
}

function claudeText(s) {
  const c = s.claude;
  const page = s.domain ? dashboardLink(s.domain, "/claude-auth") : "the dashboard's /claude-auth page";
  const until = c && c.refresh_expires_at ? new Date(c.refresh_expires_at).toLocaleDateString() : null;
  if (!c) return s.domain ? ["Once Retinue runs, on the dashboard: ", page] : "Once the domain is set and Retinue runs, on the dashboard's /claude-auth page.";
  if (c.mode === "gateway") return "Claude runs through a gateway (ANTHROPIC_BASE_URL): no sign-in needed.";
  if (c.state === "ok") return [`Signed in${until ? " until " + until : ""}. `, page];
  if (c.state === "expiring") return [`Signed in, but the sign-in ends ${until ? "on " + until : "soon"}: sign in again on `, page];
  if (c.state === "stale") return [`Signed in, but the credentials need attention${c.reason ? " (" + c.reason + ")" : ""}: `, page];
  if (c.state === "needs_login") return ["Not signed in yet: sign in on ", page];
  return [`Could not ask Retinue${c.reason ? " (" + c.reason + ")" : ""}. Check `, page];
}

// ---- The mail gateway's Mailbox form -------------------------------------

// Known providers: their servers, and where their app password is made.
// IMAP over TLS on 993 and SMTP with STARTTLS on 587 is what the gateway
// speaks (scripts/email_client.py).
const MAIL_PROVIDERS = [
  { name: "Gmail", domains: ["gmail.com", "googlemail.com"], imap: "imap.gmail.com", smtp: "smtp.gmail.com",
    how: "Google account → Security → 2-Step Verification (must be on) → App passwords.", url: "https://myaccount.google.com/apppasswords" },
  { name: "Outlook.com", domains: ["outlook.com", "hotmail.com", "live.com", "msn.com"], imap: "outlook.office365.com", smtp: "smtp-mail.outlook.com",
    warn: "Microsoft no longer accepts app passwords for Outlook.com mail over IMAP, as far as known: it wants an OAuth sign-in, which the mail gateway does not do yet. Expect the check to fail." },
  { name: "iCloud Mail", domains: ["icloud.com", "me.com", "mac.com"], imap: "imap.mail.me.com", smtp: "smtp.mail.me.com",
    how: "Apple Account → Sign-In and Security → App-Specific Passwords.", url: "https://account.apple.com" },
  { name: "Zoho Mail (zoho.com)", domains: ["zoho.com", "zohomail.com"], imap: "imap.zoho.com", smtp: "smtp.zoho.com",
    how: "Zoho Accounts → Security → App Passwords. IMAP must be switched on in Zoho Mail's settings." },
  { name: "Zoho Mail (zoho.eu)", domains: ["zoho.eu", "zohomail.eu"], imap: "imap.zoho.eu", smtp: "smtp.zoho.eu",
    how: "Zoho Accounts → Security → App Passwords. IMAP must be switched on in Zoho Mail's settings." },
  { name: "GMX", domains: ["gmx.net", "gmx.de", "gmx.at", "gmx.ch"], imap: "imap.gmx.net", smtp: "mail.gmx.net",
    how: "Switch on IMAP in GMX's mail settings (POP3 & IMAP); with two-factor sign-in, create an app password there." },
  { name: "GMX (gmx.com)", domains: ["gmx.com"], imap: "imap.gmx.com", smtp: "mail.gmx.com",
    how: "Switch on IMAP in GMX's mail settings; with two-factor sign-in, create an app password there." },
  { name: "WEB.DE", domains: ["web.de"], imap: "imap.web.de", smtp: "smtp.web.de",
    how: "Switch on IMAP in WEB.DE's mail settings (POP3 & IMAP); with two-factor sign-in, create an app password there." },
  { name: "mailbox.org", domains: ["mailbox.org"], imap: "imap.mailbox.org", smtp: "smtp.mailbox.org",
    how: "Settings → Security → Application passwords (or your normal password without two-factor sign-in)." },
  { name: "Posteo", domains: ["posteo.de", "posteo.net"], imap: "posteo.de", smtp: "posteo.de",
    how: "Your Posteo password works; with two-factor sign-in, create an app password under Settings → Security." },
  { name: "Fastmail", domains: ["fastmail.com", "fastmail.fm"], imap: "imap.fastmail.com", smtp: "smtp.fastmail.com",
    how: "Settings → Privacy & Security → Manage app passwords and access.", url: "https://app.fastmail.com/settings/security/devicekeys" },
  { name: "Yahoo Mail", domains: ["yahoo.com", "yahoo.de", "ymail.com"], imap: "imap.mail.yahoo.com", smtp: "smtp.mail.yahoo.com",
    how: "Account security → Generate app password." },
  { name: "Proton Mail", domains: ["proton.me", "protonmail.com", "protonmail.ch", "pm.me"],
    warn: "Proton Mail speaks IMAP only through Proton Mail Bridge on your own computer; a server cannot reach it. Not supported." },
];

function mailProvider(address) {
  const domain = (address.split("@")[1] || "").trim().toLowerCase();
  if (!domain) return null;
  const known = MAIL_PROVIDERS.find((p) => p.domains.includes(domain));
  if (known) return { ...known, known: true };
  // A domain of its own: these names are the most common guess, no more.
  return { name: domain, imap: `imap.${domain}`, smtp: `smtp.${domain}`, known: false };
}

function mailboxForm(m) {
  const email = el("input", { type: "email", value: m.email, placeholder: "you@example.org", autocomplete: "off" });
  const password = el("input", { type: "password", autocomplete: "new-password",
    placeholder: m.has_password ? "stored; type a new one to replace it" : "the app password from your provider" });
  const imapHost = el("input", { type: "text", value: m.imap_host, placeholder: "imap.example.org" });
  const smtpHost = el("input", { type: "text", value: m.smtp_host, placeholder: "smtp.example.org" });
  const imapPort = el("input", { type: "text", value: m.imap_port, placeholder: "993" });
  const smtpPort = el("input", { type: "text", value: m.smtp_port, placeholder: "587" });
  const mirror = el("input", { type: "checkbox", checked: m.mirror || !m.email });
  const sends = [
    ["verify", "Ask me each time", "every mail Retinue sends from this address waits for your approval on /sends"],
    ["trust", "Send what I approve in the chat", "a mail you send yourself in the chat goes out at once; mail Retinue writes waits for your approval unless you told it to send"],
    ["allow", "Send freely", "Retinue sends from this address without asking: only for an address of its own"],
  ];
  const sendName = "send-" + Math.random().toString(36).slice(2);
  const sendBoxes = sends.map(([v, label, what]) => el("label", { class: "check" },
    el("input", { type: "radio", name: sendName, value: v, checked: (m.send || "verify") === v }),
    el("span", {}, el("strong", { text: label }), " — " + what)));
  const more = {
    from_name: el("input", { type: "text", value: m.from_name, placeholder: "the name recipients see, e.g. your full name" }),
    own_addresses: el("input", { type: "text", value: m.own_addresses, placeholder: "alias@example.org, other@example.org" }),
    backfill_days: el("input", { type: "text", value: m.backfill_days, placeholder: "90" }),
    sent_folder: el("input", { type: "text", value: m.sent_folder, placeholder: "found by Check connection" }),
    drafts_folder: el("input", { type: "text", value: m.drafts_folder, placeholder: "found by Check connection" }),
  };
  const providerBox = el("div", {});
  const result = el("div", {});

  // Fill the servers from the address, unless they were set by hand.
  let filledFor = null;
  const detect = () => {
    const p = mailProvider(email.value);
    providerBox.replaceChildren();
    if (!p) return;
    const auto = (input, value) => { if (!input.value || input.dataset.auto === "1") { input.value = value || ""; input.dataset.auto = "1"; } };
    if (filledFor !== email.value) {
      auto(imapHost, p.imap); auto(smtpHost, p.smtp);
      filledFor = email.value;
    }
    providerBox.append(el("p", { class: p.warn ? "warning" : "muted" },
      p.known ? [el("strong", { text: p.name }), ": "] : `Not a provider this page knows: the servers below are the usual guess for ${p.name}. Your provider's help pages name the right ones.`,
      p.warn || p.how || "",
      p.url ? [" ", el("a", { href: p.url, target: "_blank", rel: "noopener", text: "Open" })] : null));
  };
  email.addEventListener("input", detect);
  for (const i of [imapHost, smtpHost]) i.addEventListener("input", () => { i.dataset.auto = "0"; });
  detect();

  const body = () => {
    const b = { email: email.value.trim(), password: password.value, imap_host: imapHost.value.trim(), smtp_host: smtpHost.value.trim(),
      imap_port: imapPort.value.trim(), smtp_port: smtpPort.value.trim(), mirror: mirror.checked,
      send: (sendBoxes.map((l) => l.querySelector("input")).find((r) => r.checked) || {}).value };
    for (const [k, i] of Object.entries(more)) b[k] = i.value.trim();
    return b;
  };
  const check = async (btn) => {
    result.replaceChildren(el("p", { class: "muted", text: "Checking… (a few seconds)" }));
    const r = await act(btn, "mailbox/check", {});
    if (!r) return result.replaceChildren();
    const line = (what, v) => el("p", {}, el("span", { class: "chip " + (v === "ok" ? "ok" : "bad"), text: v === "ok" ? "works" : "fails" }), ` ${what}`, v === "ok" ? "" : `: ${v}`);
    result.replaceChildren(...[
      line("Receiving (IMAP)", r.imap), line("Sending (SMTP)", r.smtp),
      r.adopted && r.adopted.length ? el("p", { class: "muted", text: `Folders taken from the mailbox: ${r.adopted.join(", ")}.` }) : null,
      r.imap === "ok" && r.smtp === "ok" ? el("p", { class: "muted", text: "Start / apply changes on the Overview restarts the mail gateway with these settings." }) : null,
    ].filter(Boolean));
  };
  const save = async (btn, thenCheck) => {
    if (!email.value.trim()) return toast("Enter the e-mail address.", true);
    if (!m.has_password && !password.value) return toast("Enter the app password.", true);
    const r = await act(btn, "mailbox", body());
    if (!r) return;
    m.has_password = r.mailbox.has_password;
    password.value = "";
    password.placeholder = "stored; type a new one to replace it";
    if (thenCheck) await check(btn);
  };

  return el("div", { hidden: true },
    el("label", { text: "E-mail address" }), email,
    providerBox,
    el("label", { text: "App password" }), password,
    el("p", { class: "muted", text: "Not your normal password: an extra password your provider creates for one program, which you can withdraw on its own. Where to make it is named above once the address is known." }),
    el("label", { text: "Incoming mail server (IMAP, port 993)" }), imapHost,
    el("label", { text: "Outgoing mail server (SMTP, port 587)" }), smtpHost,
    el("label", { class: "check" }, mirror, el("span", {}, el("strong", { text: "Show mail as chats" }), " — the mailbox's threads appear on the dashboard's Chats page, and replies leave from there.")),
    el("h4", { text: "When Retinue sends from this address" }), sendBoxes,
    el("details", {}, el("summary", { text: "More" }),
      el("label", { text: "Ports (only if your provider says so)" }), el("div", { class: "row" }, imapPort, smtpPort),
      el("label", { text: "Your name as sender" }), more.from_name,
      el("label", { text: "Your other addresses (aliases, other mailboxes)" }), more.own_addresses,
      el("p", { class: "muted", text: "So that a thread reaching you at two addresses does not list you as your own correspondent." }),
      el("label", { text: "Mail fetched on the first start (days back)" }), more.backfill_days,
      el("label", { text: "Sent folder" }), more.sent_folder,
      el("label", { text: "Drafts folder" }), more.drafts_folder),
    el("div", { class: "row" },
      el("button", { class: "primary", type: "button", onclick: (e) => save(e.target, true) }, "Save and check connection"),
      el("button", { type: "button", onclick: (e) => save(e.target, false) }, "Save only"),
      m.email ? el("button", { type: "button", onclick: (e) => check(e.target) }, "Check connection") : null),
    result);
}

// ---- Devices: client certificates for the dashboard's sign-in -------------

const INSTALL_HINTS = [
  ["Android", "Open the file, or search Settings for \"Install a certificate\" and choose the user certificate kind (\"VPN and app user certificate\"). Chrome then offers it when the dashboard asks."],
  ["iPhone and iPad", "Send the file to the device (AirDrop, Files) and open it, then Settings → Profile Downloaded → Install. Safari then offers it."],
  ["Firefox (any system)", "Settings → Privacy & Security → Certificates → View Certificates → Your Certificates → Import."],
  ["Windows (Chrome, Edge)", "Double-click the file and follow the import wizard."],
  ["macOS (Safari, Chrome)", "Double-click the file: Keychain Access imports it into the login keychain."],
  ["Ara app", "In the app's settings, edit the server's entry and choose the file as its client certificate."],
];

function downloadP12(name, der) {
  const bytes = Uint8Array.from(der, (c) => c.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], { type: "application/x-pkcs12" }));
  const a = el("a", { href: url, download: `retinue-${name}.p12` });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

// The device's key is made here, in the browser, and never leaves it: the
// bootstrapper gets a certificate request (the public key, signed with the
// private one) and returns the certificate. The .p12 is put together here
// too, so the private key reaches only the file the user downloads.
async function newDeviceKey(name) {
  const pair = await crypto.subtle.generateKey(
    { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" },
    true, ["sign", "verify"]);
  const pkcs8 = new Uint8Array(await crypto.subtle.exportKey("pkcs8", pair.privateKey));
  const key = forge.pki.privateKeyFromAsn1(forge.asn1.fromDer(forge.util.binary.raw.encode(pkcs8)));
  const csr = forge.pki.createCertificationRequest();
  csr.publicKey = forge.pki.setRsaPublicKey(key.n, key.e);
  csr.setSubject([{ name: "commonName", value: name }]);
  csr.sign(key, forge.md.sha256.create());
  return { key, csr: forge.pki.certificationRequestToPem(csr) };
}

// A passphrase of 20 letters and digits, without look-alikes.
function newPassphrase() {
  const abc = "abcdefghijkmnpqrstuvwxyzACDEFGHJKLMNPQRSTUVWXYZ23456789";
  const out = [];
  while (out.length < 20) {
    const b = crypto.getRandomValues(new Uint8Array(32));
    for (const x of b) if (x < 256 - (256 % abc.length) && out.length < 20) out.push(abc[x % abc.length]);
  }
  return out.join("").replace(/(.{5})(?!$)/g, "$1-");
}

// The .p12 (DER, as a binary string). 3DES and SHA-1, so that every
// importer opens it: Android, iOS and Windows still refuse AES-protected ones.
function buildP12(key, certPem, caPem, passphrase, friendlyName) {
  const asn1 = forge.pkcs12.toPkcs12Asn1(key,
    [forge.pki.certificateFromPem(certPem), forge.pki.certificateFromPem(caPem)],
    passphrase, { algorithm: "3des", friendlyName });
  return forge.asn1.toDer(asn1).getBytes();
}

function devicesCard(d) {
  const box = el("div", {});
  const name = el("input", { type: "text", placeholder: "for example phone or laptop" });
  const fmt = (t) => new Date(t * 1000).toLocaleDateString();
  const issue = async (btn) => {
    const n = name.value.trim();
    if (!n) return toast("Name the device.", true);
    if (!window.crypto || !crypto.subtle || typeof forge === "undefined") {
      return toast("This browser cannot make keys here: open the bootstrapper in a current browser, through the SSH tunnel (http://localhost).", true);
    }
    let made;
    try { made = await newDeviceKey(n); } catch (e) { return toast(`Making the key failed: ${e.message || e}`, true); }
    const r = await act(btn, "devices", { op: "sign", name: n, csr: made.csr });
    if (!r) return;
    const passphrase = newPassphrase();
    let p12;
    try { p12 = buildP12(made.key, r.certificate, r.ca, passphrase, r.friendly_name); } catch (e) { return toast(`Building the file failed: ${e.message || e}`, true); }
    made = null;
    const pass = el("code", { class: "secret", text: passphrase });
    box.replaceChildren(el("div", { class: "card warning" },
      el("p", {}, el("strong", { text: `Certificate for ${n} issued.` }), " Its key was made in this browser and is only in the file below. Note the import passphrase now: it is shown only here, and nowhere stored."),
      el("p", {}, "Passphrase: ", pass, " ",
        el("button", { class: "link", type: "button", onclick: async (ev) => {
          try { await navigator.clipboard.writeText(passphrase); ev.target.textContent = "copied"; } catch (_) { toast("Copying is not allowed here: select it by hand.", true); }
        } }, "copy")),
      el("div", { class: "row" },
        el("button", { class: "primary", type: "button", onclick: () => downloadP12(n, p12) }, `Download retinue-${n}.p12`),
        el("button", { type: "button", onclick: () => render() }, "Done"))));
    box.scrollIntoView({ block: "center" });
  };
  const rows = d.devices.map((v) => el("tr", {},
    el("td", { text: v.name }),
    el("td", { class: "muted", text: fmt(v.issued) }),
    el("td", { class: "muted", text: v.expires }),
    el("td", {}, v.revoked
      ? el("span", { class: "chip bad", text: `revoked ${fmt(v.revoked)}` })
      : el("button", { class: "link", type: "button", onclick: (ev) => {
          if (confirm(`Revoke the certificate of ${v.name}? That device then needs the password again.`)) {
            act(ev.target, "devices", { op: "revoke", name: v.name }, () => render());
          }
        } }, "revoke"))));
  return el("div", { class: "card" },
    el("h3", { text: "Devices" }),
    el("p", { class: "muted", text: "A client certificate signs a device in without the password: nothing to guess, nothing to phish. Issue one per device. Its key is made in this browser and goes only into the file you download; the server signs, and never sees it. The password keeps working beside it." }),
    d.openssl ? null : el("p", { class: "warning", text: "Issuing needs openssl on the server: apt-get install openssl." }),
    d.ca_shared_name ? el("div", { class: "card warning" },
      el("p", { text: "This CA has the name every Retinue's CA had until now, so browsers offer other instances' certificates here too, of which only this one's work. A new CA with a name of its own fixes that. Its certificates stop working: issue your devices' certificates again afterwards." }),
      el("button", { type: "button", onclick: (ev) => {
        if (confirm("Replace the CA? Every certificate issued so far stops working.")) act(ev.target, "devices", { op: "new_ca" }, () => render());
      } }, "Replace the CA")) : null,
    rows.length ? el("table", {}, el("tr", {}, el("th", { text: "Device" }), el("th", { text: "Issued" }), el("th", { text: "Expires" }), el("th", {})), rows) : null,
    el("label", { text: "New device" }), name,
    el("div", { class: "row" }, el("button", { class: "primary", type: "button", disabled: !d.openssl, onclick: (ev) => issue(ev.target) }, "Issue certificate")),
    box,
    el("details", {}, el("summary", { text: "Installing the certificate" }),
      el("dl", {}, INSTALL_HINTS.map(([k, v]) => [el("dt", { text: k }), el("dd", { text: v })]))));
}

// ---- Gateway setup: a few questions per gateway, not its variables ------
//
// src/messengers.rs answers what the form shows and applies it: shared
// tokens, the send rule in the JSON policy, the SMS profile and passwords.
// The plain settings stay under "All settings" on each card.

const GATEWAY_TITLES = {
  "signal-gateway": "Signal",
  "whatsapp-gateway": "WhatsApp",
  "telegram-gateway": "Telegram",
  "sms-gateway": "SMS (with your Android phone)",
  "caldav-gateway": "Calendar (CalDAV)",
  "mail-gateway": "E-mail",
};

// `noun`: what is sent ("message", "event").
const SEND_RULES = (noun) => [
  ["verify", "Ask me each time", `every ${noun} Retinue writes waits for your approval on the dashboard's Sends page`],
  ["trust", "Send what I approve in the chat", `${/^[aeiou]/.test(noun) ? "an" : "a"} ${noun} you ask Retinue for goes out at once; anything else waits for your approval`],
  ["allow", "Send freely", `Retinue sends without asking: only for a number, account or calendar of its own`],
];

function sendRuleBox(current, what, noun) {
  const name = "send-" + Math.random().toString(36).slice(2);
  const boxes = SEND_RULES(noun || "message").map(([v, label, text]) => el("label", { class: "check" },
    el("input", { type: "radio", name, value: v, checked: (current || "verify") === v }),
    el("span", {}, el("strong", { text: label }), " — " + text)));
  const node = el("div", {}, el("h4", { text: `When Retinue sends ${what}` }), boxes);
  node.value = () => (boxes.map((l) => l.querySelector("input")).find((r) => r.checked) || {}).value;
  return node;
}

// A value to type into another device, with a copy button.
function copyable(text) {
  return el("span", {}, el("code", { class: "secret", text }), " ",
    el("button", { class: "link", type: "button", onclick: async (ev) => {
      try { await navigator.clipboard.writeText(text); ev.target.textContent = "copied"; } catch (_) { toast("Copying is not allowed here: select it by hand.", true); }
    } }, "copy"));
}

function stepList(...items) {
  return el("ol", { class: "wizard" }, items.filter(Boolean).map((i) => el("li", {}, i)));
}

// What comes after saving: the containers pick up .env on Start.
function applyRow(extra) {
  return el("div", { class: "row" },
    el("button", { class: "primary", type: "button", onclick: (e) => act(e.target, "stack", { action: "start" }) }, "Apply changes now"),
    extra);
}

function dashboardLink(s, text) {
  return s.dashboard ? el("a", { href: s.dashboard, target: "_blank", rel: "noopener", text: text || "the dashboard's Gateways page" }) : "the dashboard's Gateways page (once the domain is set)";
}

const LINK_STEPS = {
  signal: "Signal → Settings → Linked devices → Link new device (the + or the camera), and point the phone at the code.",
  whatsapp: "WhatsApp → Settings → Linked devices → Link a device, and point the phone at the code.",
  telegram: "Telegram → Settings → Devices → Link Desktop Device, and point the phone at the code.",
};

// Signal, WhatsApp, Telegram: Retinue joins the account as a linked device,
// as a desktop app does: a number, a send rule, then the code to scan.
function messengerForm(gw, s, done) {
  const fam = s.family;
  const app = GATEWAY_TITLES[gw.service];
  const number = el("input", { type: "tel", value: s.number, placeholder: "+41 79 123 45 67", autocomplete: "off" });
  const rule = sendRuleBox(s.send, `from this ${app} account`);
  const apiId = fam === "telegram" ? el("input", { type: "text", inputmode: "numeric", value: s.api_id, placeholder: "e.g. 1234567" }) : null;
  const apiHash = fam === "telegram" ? el("input", { type: "password", autocomplete: "new-password",
    placeholder: s.has_api_hash ? "stored; type a new one to replace it" : "32 letters and digits" }) : null;
  const telegramKeys = fam === "telegram" ? el("div", {},
    el("h4", { text: "1. Telegram's keys for your own programs" }),
    el("p", { class: "muted", text: "Telegram lets you connect your own programs to your account. It gives each a pair of keys, once:" }),
    stepList(
      [el("a", { href: "https://my.telegram.org", target: "_blank", rel: "noopener", text: "Open my.telegram.org" }), " and log in with your phone number; Telegram sends the code to your Telegram app."],
      "Choose API development tools.",
      "Fill in the form: any App title and Short name (e.g. Retinue), platform Desktop. Create application.",
      "Copy App api_id and App api_hash into the fields below."),
    el("label", { text: "api_id" }), apiId,
    el("label", { text: "api_hash" }), apiHash) : null;
  const n = fam === "telegram" ? 2 : 1;
  const save = async (btn) => {
    const body = { service: gw.service, number: number.value, send: rule.value() };
    if (fam === "telegram") Object.assign(body, { api_id: apiId.value, api_hash: apiHash.value });
    await act(btn, "gateways/setup", body, done);
  };
  return el("div", {},
    el("p", { text: `Retinue joins your ${app} account as a linked device, the way ${app} on a computer does. It reads your messages and writes from your number only as you allow below. Your phone stays the main device.` }),
    telegramKeys,
    el("h4", { text: `${n}. Your ${app} phone number` }), number,
    el("p", { class: "muted", text: "With the country code. It names the account: the send rule below applies to it." }),
    el("div", {}, rule),
    el("div", { class: "row" }, el("button", { class: "primary", type: "button", onclick: (e) => save(e.target) }, s.number ? "Save changes" : "Save")),
    s.number ? el("div", { class: "card" },
      el("h4", { text: `${n + 1}. Link your phone` }),
      stepList(
        "Apply the changes (below): the gateway starts with your number.",
        ["Open ", dashboardLink(s), `: a code to scan appears under ${app} after a few seconds.`],
        `On your phone: ${LINK_STEPS[fam]}`,
        `The card turns to "connected". Messages arrive in the dashboard's Chats from then on.`),
      applyRow(null)) : null);
}

const CALDAV_PROVIDERS = [
  { id: "google", name: "Google Calendar (read only)", google: true },
  { id: "icloud", name: "iCloud (Apple)", url: "https://caldav.icloud.com/", user: "your Apple Account e-mail address",
    password: ["At ", ["account.apple.com", "https://account.apple.com"], " → Sign-In and Security → App-Specific Passwords, make one named Retinue."] },
  { id: "fastmail", name: "Fastmail", url: "https://caldav.fastmail.com/", user: "your Fastmail address",
    password: ["In Fastmail: Settings → Privacy & Security → Manage app passwords → New app password, with access to calendars (CalDAV)."] },
  { id: "nextcloud", name: "Nextcloud", url: "https://YOUR-CLOUD/remote.php/dav/", user: "your Nextcloud user name",
    password: ["In Nextcloud: Settings → Security → Devices & sessions → Create new app password. In the address, put your cloud's own address in place of YOUR-CLOUD."] },
  { id: "mailbox", name: "mailbox.org", url: "https://dav.mailbox.org/", user: "your mailbox.org address",
    password: ["Your mailbox.org password, or an application password if you use two-factor sign-in (Settings → Security)."] },
  { id: "posteo", name: "Posteo", url: "https://posteo.de:8443/", user: "your Posteo address", password: ["Your Posteo password."] },
  { id: "other", name: "Another provider", url: "", user: "usually your e-mail address",
    password: ["Your provider's help names the CalDAV address. Use an app password where the provider offers one."] },
];

function linkify(parts) {
  return parts.map((p) => Array.isArray(p) ? el("a", { href: p[1], target: "_blank", rel: "noopener", text: p[0] }) : p);
}

function caldavForm(gw, s, done) {
  const guess = s.read_only ? CALDAV_PROVIDERS[0]
    : CALDAV_PROVIDERS.find((p) => p.url && s.url && s.url.startsWith(p.url.replace("YOUR-CLOUD/", ""))) ||
      (s.url ? CALDAV_PROVIDERS.find((p) => p.id === "other") : null);
  const provider = el("select", {}, el("option", { value: "", text: "Choose…" }),
    CALDAV_PROVIDERS.map((p) => el("option", { value: p.id, text: p.name, selected: guess && guess.id === p.id })));
  const url = el("input", { type: "url", value: s.url, placeholder: "https://…" });
  const user = el("input", { type: "text", value: s.username, autocomplete: "off" });
  const password = el("input", { type: "password", autocomplete: "new-password",
    placeholder: s.has_password ? "stored; type a new one to replace it" : "the app password" });
  const how = el("p", { class: "muted" });
  const rule = sendRuleBox(s.send, "events to your calendar", "event");
  const result = el("div", {});
  const icsUrl = el("input", { type: "password", autocomplete: "off",
    placeholder: s.read_only ? "stored; paste a new one to replace it" : "https://calendar.google.com/calendar/ical/…/private-…/basic.ics" });
  let caldavPart, googlePart;
  const pick = () => {
    const p = CALDAV_PROVIDERS.find((x) => x.id === provider.value);
    if (caldavPart) {
      caldavPart.hidden = !!(p && p.google);
      googlePart.hidden = !(p && p.google);
    }
    if (p && p.google) return;
    how.replaceChildren(...(p ? linkify(p.password) : []));
    if (!p) return;
    if (!url.value || CALDAV_PROVIDERS.some((x) => x.url && x.url === url.value)) url.value = p.url;
    user.placeholder = p.user;
  };
  provider.addEventListener("change", pick);
  const check = async (btn) => {
    result.replaceChildren(el("p", { class: "muted", text: "Checking… (a few seconds)" }));
    const r = await act(btn, "gateways/caldav-check", {});
    if (!r) return result.replaceChildren();
    if (r.caldav !== "ok") {
      return result.replaceChildren(el("p", { class: "error", text: `Not yet: ${r.caldav}.` }));
    }
    if (r.read_only) {
      return result.replaceChildren(el("div", { class: "card" },
        el("p", {}, el("strong", { text: "Connected, read only." }),
          ` Calendar "${r.calendars[0].name}", ${r.events} event(s) and series in it.`),
        applyRow(null)));
    }
    const name = "cal-" + Math.random().toString(36).slice(2);
    const choices = [{ name: "The account's default calendar", id: "" }, ...r.calendars].map((c) => el("label", { class: "check" },
      el("input", { type: "radio", name, value: c.id, checked: (s.calendar || "") === c.id }), el("span", { text: c.name })));
    result.replaceChildren(el("div", { class: "card" },
      el("p", {}, el("strong", { text: "Connected." }), ` ${r.calendars.length} calendar(s) found. Retinue reads all of them.`),
      el("h4", { text: "Where Retinue adds new events" }), choices,
      el("div", { class: "row" }, el("button", { type: "button", onclick: (e) => {
        const id = (choices.map((l) => l.querySelector("input")).find((x) => x.checked) || {}).value || "";
        act(e.target, "gateways/setup", { service: gw.service, url: url.value, username: user.value, send: rule.value(), calendar: id }, () => toast("Saved."));
      } }, "Save this choice")),
      applyRow(null)));
  };
  const save = async (btn, thenCheck) => {
    const google = provider.value === "google";
    const r = await act(btn, "gateways/setup", google
      ? { service: gw.service, mode: "ics", ics_url: icsUrl.value }
      : { service: gw.service, url: url.value, username: user.value, password: password.value, send: rule.value() });
    if (!r) return;
    password.value = "";
    password.placeholder = "stored; type a new one to replace it";
    icsUrl.value = "";
    if (google) icsUrl.placeholder = "stored; paste a new one to replace it";
    // The form stays open for the check: mark the card set up in place.
    const chip = btn.closest(".card").querySelector("h3 + .chip");
    if (chip) chip.replaceWith(el("span", { class: "chip ok", text: "set up" }));
    if (thenCheck) await check(btn);
  };
  const buttons = (stored) => el("div", { class: "row" },
    el("button", { class: "primary", type: "button", onclick: (e) => save(e.target, true) }, "Save and check"),
    stored ? el("button", { type: "button", onclick: (e) => check(e.target) }, "Check") : null);
  caldavPart = el("div", {},
    el("label", { text: "Calendar address (CalDAV)" }), url,
    el("h4", { text: "2. Your sign-in" }),
    el("label", { text: "User name" }), user,
    el("label", { text: "App password" }), password, how,
    el("div", {}, rule),
    buttons(s.has_password && !s.read_only));
  // Google answers CalDAV only after "Sign in with Google" (issue #489).
  // Until then: its secret iCal address, read only.
  googlePart = el("div", {},
    el("p", { text: "Google Calendar connects with a Google sign-in, which Retinue cannot do yet. Until then it can read your Google calendar through its secret address. New events come to you as a small file to import." }),
    el("h4", { text: "2. The calendar's secret address" }),
    stepList(
      ["On a computer, open ", el("a", { href: "https://calendar.google.com/calendar/r/settings", target: "_blank", rel: "noopener", text: "Google Calendar's settings" }), "."],
      "On the left, under Settings for my calendars, click your calendar.",
      "Scroll to Integrate calendar. Copy the Secret address in iCal format (not the public address).",
      "Paste it here."),
    icsUrl,
    el("p", { class: "muted", text: "Whoever has this address can read the calendar: it is stored like a password. If it ever leaks, reset it in the same place and paste the new one." }),
    el("h4", { text: "3. How new events get in" }),
    el("p", { text: "When Retinue adds an event, it sends you an .ics file in the chat. Open it:" }),
    el("ul", {},
      el("li", { text: "on an iPhone or iPad: tap it, then Add;" }),
      el("li", { text: "on a computer: open it with your calendar program, or in Google Calendar: Settings → Import & export → Import;" }),
      el("li", { text: "on Android: Google's calendar app does not open these files, so forward it to a computer or use a calendar app that imports .ics files." })),
    buttons(s.read_only));
  pick();
  return el("div", {},
    el("p", { text: "Retinue reads your calendar before it proposes a time, and adds events as you allow. CalDAV is the standard most calendar services speak." }),
    el("h4", { text: "1. Your calendar service" }), provider,
    caldavPart, googlePart,
    el("p", { class: "muted", text: "The check needs the calendar gateway built: Start Retinue once before it." }),
    result);
}

// SMS: the user's Android phone sends and receives, through an app that
// registers with a server of Retinue's own.
function smsForm(gw, s, done) {
  const number = el("input", { type: "tel", value: s.number, placeholder: "+41 79 123 45 67", autocomplete: "off" });
  const rule = sendRuleBox(s.send, "text messages", "text message");
  const intro = el("p", { text: "Your Android phone stays your SMS phone: an app on it hands Retinue the messages it receives, and sends the ones you allow. Nothing passes through anyone else's server. iPhones cannot do this." });
  const enable = (btn) => act(btn, "gateways/setup", { service: gw.service, number: number.value, send: rule.value() }, done);
  if (!s.enabled) {
    return el("div", {}, intro,
      el("h4", { text: "1. The phone's number" }), number, rule,
      el("div", { class: "row" }, el("button", { class: "primary", type: "button", onclick: (e) => enable(e.target) }, "Turn on SMS")));
  }
  const userIn = el("input", { type: "text", value: s.username, autocomplete: "off" });
  const passIn = el("input", { type: "password", autocomplete: "new-password", placeholder: s.has_password ? "stored; type a new one to replace it" : "" });
  const keyIn = el("input", { type: "password", autocomplete: "new-password", placeholder: s.has_signing_key ? "stored; type a new one to replace it" : "" });
  return el("div", {}, intro,
    stepList(
      [el("strong", { text: "Start the SMS server. " }), "Apply the changes: Retinue starts its own SMS server.", applyRow(null)],
      [el("strong", { text: "Install the app. " }), "On the phone, install ",
        el("a", { href: "https://github.com/capcom6/android-sms-gateway/releases/latest", target: "_blank", rel: "noopener", text: "SMS Gateway for Android" }),
        " (the .apk file) and give it the permissions it asks for."],
      [el("strong", { text: "Keep it private. " }), "In the app: Settings → Cloud Server → Notification channel: choose ", el("em", { text: "SSE only" }), ". Then no wake-up goes through the app maker's servers."],
      [el("strong", { text: "Connect it to Retinue. " }), "In the same place, enter:",
        el("dl", {},
          el("dt", { text: "API URL" }), el("dd", {}, s.api_url ? copyable(s.api_url) : "set the domain first (Essentials)"),
          el("dt", { text: "Private Token" }), el("dd", {}, copyable(s.private_token))),
        "Then switch the app to ", el("em", { text: "Cloud server" }), " on its home screen and turn it on."],
      [el("strong", { text: "Tell Retinue what the app shows. " }), "The app now shows a user name and a password (Settings → Cloud Server), and a signing key (Settings → Webhooks):",
        el("label", { text: "User name" }), userIn,
        el("label", { text: "Password" }), passIn,
        el("label", { text: "Signing key" }), keyIn,
        el("div", { class: "row" }, el("button", { class: "primary", type: "button", onclick: (e) =>
          act(e.target, "gateways/setup", { service: gw.service, step: "phone", username: userIn.value, password: passIn.value, signing_key: keyIn.value }, done) }, "Save"))],
      [el("strong", { text: "Apply once more. " }), "Then ", dashboardLink(s), " shows SMS as connected once the phone checks in.", applyRow(null)]),
    el("details", {}, el("summary", { text: "The phone's number and the send rule" }),
      number, rule,
      el("div", { class: "row" }, el("button", { type: "button", onclick: (e) => enable(e.target) }, "Save"))));
}

function setupForm(gw, done) {
  const s = gw.setup;
  if (s.family === "caldav") return caldavForm(gw, s, done);
  if (s.family === "sms") return smsForm(gw, s, done);
  return messengerForm(gw, s, done);
}

const VIEWS = {
  async overview() {
    const s = await api("status");
    lastStatus = s;
    $("#instance").textContent = `${s.dir} · bootstrapper ${s.version}${s.commit ? " (" + s.commit + ")" : ""}`;
    const installed = s.docker && s.compose && s.git && s.checkout;
    const running = s.containers.filter((c) => c.state === "running").length;
    const busy = !!(s.job && STACK_JOBS[s.job.title]);
    const domainReady = s.domain || !s.profiles.includes("edge");
    const mark = (ok) => el("span", { class: "mark", text: ok ? "✓" : "○" });

    const steps = el("ol", { class: "steps" },
      el("li", {}, mark(installed), el("div", { class: "what" },
        el("strong", { text: "Install" }),
        el("p", { class: "muted", text: `Docker${s.compose ? " " + s.compose : ""}: ${s.docker ? "yes" : "no"} · git: ${s.git ? "yes" : "no"} · Retinue checkout: ${s.checkout ? "yes" : "no"}` })),
        installed ? null : el("button", { class: "primary", onclick: (e) => act(e.target, "install", {}) }, "Install")),
      el("li", {}, mark(s.env && domainReady), el("div", { class: "what" },
        el("strong", { text: "Essentials" }),
        el("p", { class: "muted", text: s.domain ? `Domain ${s.domain}; profiles ${s.profiles.join(", ") || "none"}` : "Domain, what to run, the dashboard's sign-in." })),
        el("button", { onclick: () => setView("essentials") }, "Open")),
      el("li", {}, mark(!busy && s.stack && s.stack.state === "running"), el("div", { class: "what" },
        el("strong", { text: "Start" }),
        el("p", { class: "muted", text: stackText(s.stack, s.job) }),
        s.containers.length ? el("details", {}, el("summary", { text: `Containers (${s.containers.length})` }),
          el("table", {}, el("tr", {}, el("th", { text: "Service" }), el("th", { text: "State" }), el("th", { text: "Status" })),
            s.containers.map((c) => el("tr", {},
              el("td", { text: c.service }),
              el("td", {}, containerChip(c)),
              el("td", { class: "muted", text: c.status }))))) : null),
        el("div", { class: "row" },
          el("button", { class: "primary", disabled: !installed || busy, onclick: (e) => act(e.target, "stack", { action: "start" }, () => render()) }, "Start / apply changes"),
          running ? el("button", { disabled: busy, onclick: (e) => act(e.target, "stack", { action: "restart" }, () => render()) }, "Restart") : null,
          running ? el("button", { disabled: busy, onclick: (e) => act(e.target, "stack", { action: "stop" }, () => render()) }, "Stop") : null)),
      el("li", {}, mark(claudeDone(s.claude)), el("div", { class: "what" },
        el("strong", { text: "Claude sign-in" }),
        el("p", { class: "muted" }, claudeText(s)))),
      el("li", {}, mark(false), el("div", { class: "what" },
        el("strong", { text: "Gateways and chambers" }),
        el("p", { class: "muted", text: "Messengers, e-mail and calendar; the chambers that hold your data." })),
        el("div", { class: "row" },
          el("button", { onclick: () => setView("gateways") }, "Gateways"),
          el("button", { onclick: () => setView("chambers") }, "Chambers"))),
    );

    const warnings = [];
    if (!s.root) warnings.push("The bootstrapper does not run as root: installing and Docker need it. Start it with sudo.");
    if (s.override.present && s.override.mounts_chambers === false) {
      warnings.push("docker-compose.override.yml does not mount ./chambers.json, so Retinue still reads the example manifest. Add `- ./chambers.json:/workspace/chambers.json:ro` under services › retinue › volumes.");
    }
    if (s.repo && s.repo.changes) warnings.push(`The checkout has ${s.repo.changes} locally changed file(s); an update keeps them only if they do not conflict.`);

    const updates = el("div", { class: "card" },
      el("h3", { text: "Updates" }),
      el("p", { class: "muted", text: s.repo ? `Retinue ${s.repo.branch} at ${s.repo.commit} (${s.repo.date}): ${s.repo.subject}` : "Not installed yet." }),
      el("div", { id: "update-result" }),
      el("div", { class: "row" },
        el("button", { disabled: !s.checkout, onclick: (e) => act(e.target, "update/check", {}, showUpdate) }, "Check for Retinue updates"),
        el("button", { disabled: !running, onclick: (e) => act(e.target, "update/chambers", {}) }, "Update all chambers"),
        el("button", { onclick: (e) => {
          if (confirm("Download the newest bootstrapper and restart it? This page reconnects by itself.")) {
            act(e.target, "update/self", {}, () => { toast("Restarting the bootstrapper…"); setTimeout(render, 3000); });
          }
        } }, "Update the bootstrapper")));

    if (s.job) followJob(s.job.id);
    return el("div", {},
      warnings.map((w) => el("div", { class: "card warning" }, el("p", { text: w }))),
      openCard(s),
      el("div", { class: "card" }, steps),
      updates);
  },

  async essentials() {
    const e = await api("essentials");
    const domain = el("input", { type: "text", value: e.domain, placeholder: e.suggestions[0] || "retinue.example.org" });
    const email = el("input", { type: "email", value: e.acme_email, placeholder: "optional" });
    const owner = el("input", { type: "text", value: e.forgejo_owner, placeholder: "owner" });
    const known = [
      ["edge", "Traefik", "the public entrance: TLS certificates from Let's Encrypt, the dashboard at the domain. Leave it off only if this host already runs a reverse proxy."],
      ["forge", "Forgejo", "a Git host for the chambers, at git.<domain>. Off: every chamber needs a remote elsewhere (GitHub, Codeberg …)."],
      ["sms", "SMS", "the SMS gateway (an Android phone with the SMS Gateway app)."],
    ];
    const extra = e.profiles.filter((p) => !known.some(([k]) => k === p));
    const fresh = !e.env_exists;
    const boxes = known.map(([key, name, what]) => {
      const cb = el("input", { type: "checkbox", value: key, checked: fresh ? key !== "sms" : e.profiles.includes(key) });
      return el("label", { class: "check" }, cb, el("span", {}, el("strong", { text: name }), " — " + what));
    });
    const user = el("input", { type: "text", placeholder: "for example your first name", autocomplete: "username" });
    const pw1 = el("input", { type: "password", autocomplete: "new-password" });
    const pw2 = el("input", { type: "password", autocomplete: "new-password" });

    const save = async (btn) => {
      if (pw1.value !== pw2.value) return toast("The two passwords differ.", true);
      if (pw1.value && !user.value.trim()) return toast("Give the sign-in a name.", true);
      const profiles = boxes.map((b) => b.querySelector("input")).filter((c) => c.checked).map((c) => c.value).concat(extra);
      const body = { domain: domain.value, acme_email: email.value, profiles, forgejo_owner: owner.value };
      if (pw1.value) Object.assign(body, { user: user.value.trim(), password: pw1.value });
      // Saved: back to the overview, where Start / apply changes is next.
      await act(btn, "essentials", body, () => setView("overview"));
    };

    return el("div", {},
      el("div", { class: "card" },
        el("h3", { text: "Domain" }),
        el("p", { class: "muted", text: "The dashboard is served at this name, the other services at its subdomains (git., inbox., …). Without a domain of your own, use the server's address as a nip.io name; with your own, point the name and *.name at this server." }),
        domain,
        e.suggestions.length ? el("div", { class: "row" }, el("span", { class: "muted", text: "Use:" }),
          e.suggestions.map((s) => el("button", { class: "link", type: "button", onclick: () => { domain.value = s; } }, s))) : null,
        el("label", { text: "E-mail for Let's Encrypt (optional)" }), email),
      el("div", { class: "card" },
        el("h3", { text: "What runs" }), boxes,
        extra.length ? el("p", { class: "muted", text: `Also on: ${extra.join(", ")}` }) : null,
        el("label", { text: "Forgejo's owner (your user name there)" }), owner,
        el("p", { class: "muted", text: "Optional; empty means \"owner\". You never sign in to Forgejo with it: the dashboard sign-in opens Forgejo as this user. It appears in your chambers' addresses (git.<domain>/<owner>/…). Choose it before the first start: changing it later adds a second user." })),
      el("div", { class: "card" },
        el("h3", { text: "Dashboard sign-in" }),
        e.users.length
          ? el("p", {}, "Users: ", e.users.map((u) => el("span", { class: "row" }, el("code", { text: u }),
              el("button", { class: "link", type: "button", onclick: (ev) => {
                if (confirm(`Remove the sign-in ${u}?`)) act(ev.target, "essentials", { remove_user: u }, () => render());
              } }, "remove"))))
          : el("p", { class: "muted", text: "No password sign-in yet. Add one here; client certificates for your devices follow under Devices below." }),
        el("label", { text: "Name" }), user,
        el("label", { text: "Password (at least 10 characters)" }), pw1,
        el("label", { text: "Password again" }), pw2,
        el("p", { class: "muted", text: "Adding a name that exists changes its password." })),
      el("div", { class: "row" }, el("button", { class: "primary", onclick: (ev) => save(ev.target) }, "Save")),
      devicesCard(await api("devices")));
  },

  async gateways() {
    const g = await api("gateways");
    const mailbox = g.gateways.some((gw) => gw.service === "mail-gateway") ? await api("mailbox") : null;
    // The common ones first; further accounts after their family.
    const ORDER = ["mail-gateway", "caldav-gateway", "signal-gateway", "whatsapp-gateway", "telegram-gateway", "sms-gateway"];
    const rank = (svc) => { const i = ORDER.findIndex((o) => svc === o || svc.startsWith(o + "-")); return i < 0 ? ORDER.length : i; };
    g.gateways.sort((a, b) => rank(a.service) - rank(b.service) || a.service.localeCompare(b.service));
    const cards = g.gateways.map((gw) => {
      // The variables themselves: for a gateway with a form, tucked away
      // under "All settings"; for one without (a further account), the form.
      const raw = el("div", {},
        gw.groups.length ? gw.groups.map(groupBlock) : el("p", { class: "muted", text: "No settings described for it in .env.example." }),
        el("div", { class: "row" }, el("button", { class: "primary", onclick: (e) => {
          act(e.target, "settings", collect(raw), () => render());
        } }, "Save")));
      const form = gw.service === "mail-gateway" ? mailboxForm(mailbox)
        : gw.setup ? el("div", { hidden: true }, setupForm(gw, () => render()),
            el("details", {}, el("summary", { text: "All settings (for experts)" }), raw))
        : el("div", { hidden: true }, raw);
      // Only what is there: a volume never created holds nothing to empty.
      const vols = gw.volumes.filter((v) => v.exists).map((v) => el("label", { class: "check" },
        el("input", { type: "checkbox", value: v.name, checked: !v.shared, disabled: v.shared }),
        el("span", {}, el("code", { text: v.name }), el("span", { class: "muted", text: v.shared ? ` (${v.target}; shared with another gateway, kept)` : ` (${v.target})` }))));
      const confirmName = el("input", { type: "text", placeholder: gw.service });
      const removal = el("div", { hidden: true, class: "warning" },
        el("p", {}, "Removing ", el("strong", { text: gw.service }),
          vols.length
            ? " stops it, clears its settings in .env and empties the volumes ticked below. For a messenger that includes its session keys: linking it again means scanning a new QR code or entering a new login code. This cannot be undone."
            : " stops it and clears its settings in .env."),
        vols,
        el("label", { text: `Type ${gw.service} to confirm` }), confirmName,
        el("div", { class: "row" }, el("button", { class: "danger", onclick: (e) => {
          const volumes = vols.map((l) => l.querySelector("input")).filter((c) => c.checked).map((c) => c.value);
          act(e.target, "gateways/remove", { service: gw.service, confirm: confirmName.value, volumes }, (r) => {
            const said = [];
            if (r.cleared && r.cleared.length) said.push("Cleared: " + r.cleared.join(", ") + ".");
            if (r.note) said.push(r.note);
            if (said.length) toast(said.join(" "));
          });
        } }, "Remove")));
      const status = gw.configured ? el("span", { class: "chip ok", text: "set up" }) : el("span", { class: "chip", text: "not set up" });
      const profileNote = gw.profiles.length && !gw.setup ? el("span", { class: "muted", text: `needs the ${gw.profiles.join(", ")} profile` }) : null;
      const title = GATEWAY_TITLES[gw.service] || gw.service;
      const opener = gw.configured
        ? el("button", { onclick: () => { form.hidden = !form.hidden; } }, "Change")
        : el("button", { class: "primary", onclick: () => { form.hidden = !form.hidden; } }, "Set up");
      return el("div", { class: "card" },
        el("div", { class: "row spread" },
          el("div", { class: "row" }, el("h3", { text: title }), status, profileNote),
          el("div", { class: "row" },
            opener,
            gw.configured || vols.length ? el("button", { class: "danger", onclick: () => { removal.hidden = !removal.hidden; } }, "Remove…") : null)),
        form, removal);
    });
    return el("div", {},
      el("div", { class: "card" },
        el("p", { text: "Connect the accounts Retinue should read and write for you. Each takes a few minutes: the steps say what to do where. Set up only what you use; the rest stays off." })),
      cards);
  },

  async chambers() {
    const c = await api("chambers");
    const name = el("input", { type: "text", placeholder: "lowercase, e.g. life" });
    const kind = el("select", {},
      c.forge ? el("option", { value: "new", text: "New, empty (kept in Forgejo)" }) : el("option", { value: "new", text: "New, empty" }),
      el("option", { value: "zip", text: "Upload a .zip of its files" }),
      el("option", { value: "url", text: "Clone from a Git URL" }),
      el("option", { value: "url_env", text: "Git URL from a setting (url_env)" }),
      el("option", { value: "path", text: "A folder in the Retinue checkout (path)" }));
    const source = el("input", { type: "text", placeholder: "https://… or a setting name or a folder" });
    const contacts = el("input", { type: "text", placeholder: "optional: its address book folder (default contacts/)" });
    const sourceLabel = el("label", { text: "Source" });
    const zipFile = el("input", { type: "file", accept: ".zip,application/zip" });
    const zipLabel = el("label", { text: "The .zip" });
    const zipNote = el("p", { class: "muted", text: "Zip the chamber's folder on your computer and pick the file here (at most 256 MiB). Its files become the chamber; a folder around everything is unwrapped. A .zip that holds a .git folder keeps its history; any other is committed as it is." });
    zipFile.addEventListener("change", () => {
      const f = zipFile.files[0];
      if (f && !name.value.trim()) {
        name.value = f.name.replace(/\.zip$/i, "").toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^[^a-z0-9]+|[-.]+$/g, "").slice(0, 64);
      }
    });
    const syncKind = () => {
      const n = kind.value === "new" || kind.value === "zip", z = kind.value === "zip";
      source.hidden = n; sourceLabel.hidden = n;
      zipFile.hidden = !z; zipLabel.hidden = !z; zipNote.hidden = !z;
    };
    kind.addEventListener("change", syncKind);
    syncKind();

    const restartNote = el("div", { hidden: !chambersPending, class: "card warning" },
      el("p", { text: "Retinue mounts chambers when it starts." }),
      el("button", { class: "primary", onclick: (e) => act(e.target, "stack", { action: "recreate", service: "retinue" }, () => { chambersPending = false; render(); }) }, "Restart Retinue now"));
    const afterSave = (r) => {
      if (r.restart) chambersPending = true;
      render();
    };

    const rows = c.chambers.map((ch) => {
      const src = ch.url ? ch.url : ch.url_env ? `$${ch.url_env}` : ch.path ? `path ${ch.path}` : "in the chambers volume";
      const confirmName = el("input", { type: "text", placeholder: ch.name });
      const removal = el("div", { hidden: true, class: "warning" },
        el("p", { text: ch.path
          ? "Removes the chamber from chambers.json and its link in the chambers tree, then restarts Retinue if it runs. The folder in the Retinue checkout stays."
          : "Removes the chamber from chambers.json and deletes its files in the chambers volume, then restarts Retinue if it runs. Commits not pushed to a remote are lost." }),
        el("label", { text: `Type ${ch.name} to confirm` }), confirmName,
        el("button", { class: "danger", onclick: (e) => act(e.target, "chambers",
          { op: "remove", name: ch.name, confirm: confirmName.value }, afterSave) }, "Remove"));
      return [
        el("tr", {},
          el("td", {}, el("strong", { text: ch.name })),
          el("td", { class: "muted", text: src + (ch.contacts ? ` · contacts ${ch.contacts}` : "") }),
          el("td", {}, el("div", { class: "row" },
            ch.path ? null : el("button", { onclick: (e) => act(e.target, "update/chambers", { name: ch.name }) }, "Update"),
            el("button", { class: "link", onclick: () => { removal.hidden = !removal.hidden; } }, "Remove…")))),
        el("tr", {}, el("td", { colspan: 3 }, removal)),
      ];
    });

    const add = async (btn) => {
      if (kind.value === "zip") {
        const f = zipFile.files[0];
        if (!f) { toast("Pick the .zip first.", true); return; }
        // Checked here: the server leaves a larger request unanswered.
        if (f.size > 256 * 1024 * 1024) { toast("The .zip is larger than 256 MiB.", true); return; }
        const label = btn.textContent;
        btn.disabled = true;
        try {
          const res = await upload("chambers/upload", { name: name.value.trim(), contacts: contacts.value.trim(), file: f.name }, f,
            (p) => { btn.textContent = `Uploading… ${Math.round(p * 100)} %`; });
          if (res.job) followJob(res.job.id);
          afterSave(res);
        } catch (e) {
          toast(e.message, true);
        } finally {
          btn.disabled = false;
          btn.textContent = label;
        }
        return;
      }
      const entry = { name: name.value.trim() };
      if (kind.value !== "new") entry[kind.value] = source.value.trim();
      if (contacts.value.trim()) entry.contacts = contacts.value.trim();
      await act(btn, "chambers", { op: "save", entry, create: kind.value === "new" }, afterSave);
    };

    return el("div", {},
      c.mounted === false ? el("div", { class: "card warning" }, el("p", { text: "docker-compose.override.yml does not mount ./chambers.json: Retinue does not see these entries." })) : null,
      restartNote,
      el("div", { class: "card" },
        el("h3", { text: "Chambers" }),
        c.chambers.length
          ? el("table", {}, el("tr", {}, el("th", { text: "Name" }), el("th", { text: "Source" }), el("th", {})), rows)
          : el("p", { class: "muted", text: "No chambers yet." })),
      el("div", { class: "card" },
        el("h3", { text: "Add a chamber" }),
        el("label", { text: "Name" }), name,
        el("label", { text: "Kind" }), kind,
        sourceLabel, source,
        zipLabel, zipFile, zipNote,
        el("label", { text: "Address book" }), contacts,
        el("p", { class: "muted", text: "A new empty chamber is created in the chambers volume. A cloned one is fetched when Retinue restarts; a private repository needs its credentials (GITHUB_TOKEN for GitHub)." }),
        el("div", { class: "row" }, el("button", { class: "primary", onclick: (e) => add(e.target) }, "Add"))));
  },

  async settings() {
    const s = await api("settings");
    const search = el("input", { type: "text", placeholder: "Filter settings by name or text" });
    const sections = [];
    for (const g of s.groups) {
      let sec = sections.find((x) => x.title === g.section);
      if (!sec) sections.push(sec = { title: g.section, groups: [] });
      sec.groups.push(g);
    }
    const blocks = sections.map((sec) => {
      const d = el("details", {}, el("summary", { text: `${sec.title} (${sec.groups.reduce((n, g) => n + g.keys.length, 0)})` }),
        sec.groups.map((g) => { const b = groupBlock(g); b._text = (g.help + " " + g.keys.map((k) => k.name).join(" ")).toLowerCase(); return b; }));
      return d;
    });
    const root = el("div", {}, blocks);
    search.addEventListener("input", () => {
      const q = search.value.trim().toLowerCase();
      for (const d of blocks) {
        let any = false;
        for (const b of d.querySelectorAll(".group")) {
          const hit = !q || b._text.includes(q);
          b.hidden = !hit;
          any = any || hit;
        }
        d.hidden = !any;
        d.open = !!q && any;
      }
    });
    return el("div", {},
      el("div", { class: "sticky-save row" }, search,
        el("button", { class: "primary", onclick: (e) => act(e.target, "settings", collect(root), () => render()) }, "Save changes")),
      el("p", { class: "muted", text: "Every setting in .env.example, with its description. Changed fields are outlined; only those are written. Secret values are never shown." }),
      root);
  },

  async jobs() {
    const j = await api("jobs");
    return el("div", { class: "card" },
      el("h3", { text: "Steps" }),
      j.jobs.length
        ? el("table", {}, el("tr", {}, el("th", { text: "Started" }), el("th", { text: "Step" }), el("th", { text: "State" }), el("th", {})),
            j.jobs.map((x) => el("tr", {},
              el("td", { class: "muted", text: new Date(x.started * 1000).toLocaleString() }),
              el("td", { text: x.title }),
              el("td", {}, el("span", { class: "chip " + ({ done: "ok", failed: "bad", interrupted: "warn" }[x.state] || ""), text: x.state })),
              el("td", {}, el("button", { class: "link", onclick: () => followJob(x.id) }, "Log")))))
        : el("p", { class: "muted", text: "Nothing has run yet." }));
  },
};

function showUpdate(r) {
  const box = $("#update-result");
  if (!box) return;
  if (r.detached) {
    box.replaceChildren(el("p", { class: "muted", text: r.note }));
    return;
  }
  const items = r.commits.length
    ? el("ul", {}, r.commits.map((c) => el("li", {}, el("code", { text: c }))))
    : el("p", { class: "muted", text: `Up to date with ${r.upstream}.` });
  box.replaceChildren(
    items,
    r.local_commits ? el("p", { class: "warning", text: `This checkout has ${r.local_commits} commit(s) of its own; the update only fast-forwards.` }) : null,
    r.commits.length ? el("button", { class: "primary", onclick: (e) => act(e.target, "update/framework", {}) }, `Update to ${r.upstream} and rebuild`) : null);
}

setView("overview");
