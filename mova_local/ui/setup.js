"use strict";
// mova-local setup page (PHASE2 section D, slice O4). Relative URLs only: ingress prefixes the path.
// Loading the page only reads (status and pre-flight); every change is a button press.

// ---------------------------------------------------------------- pure functions (no DOM; run by the tests in node)

const IPV4 = /^((25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)$/;
const HOST = /^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])?$/i;

// D3 recipes: copy-paste blocks for the exact names given and this machine's address. Nothing else goes in.
function recipes(names, ip) {
  const ok = (Array.isArray(names) ? names : []).filter(n => typeof n === "string" && HOST.test(n));
  if (!ok.length || typeof ip !== "string" || !IPV4.test(ip)) return [];
  const each = f => ok.map(f).join("\n");
  const host = n => n.slice(0, n.indexOf("."));
  const domain = n => n.slice(n.indexOf(".") + 1);
  return [
    {title: "AdGuard Home", where: "Filters, DNS rewrites: add one rewrite per line (domain, then answer).",
     text: each(n => `${n}  ${ip}`)},
    {title: "Pi-hole", where: "Settings, Local DNS Records: add one record per line (address, then domain).",
     text: each(n => `${ip} ${n}`)},
    {title: "dnsmasq", where: "Add these lines to the dnsmasq configuration, then restart dnsmasq.",
     text: each(n => `host-record=${n},${ip}`)},
    {title: "OpenWrt", where: "Run on the router over SSH (one host entry per name).",
     text: each(n => `uci add dhcp domain\nuci set dhcp.@domain[-1].name='${n}'\nuci set dhcp.@domain[-1].ip='${ip}'`)
       + "\nuci commit dhcp\nservice dnsmasq restart"},
    {title: "UniFi", where: "Network application, Settings, DNS records: one record of type A per line.",
     text: each(n => `A  ${n}  ${ip}`)},
    {title: "OPNsense or pfSense (Unbound)", where: "Unbound DNS (pfSense: DNS Resolver), Host Overrides: one override per line.",
     text: each(n => `${n}:  Host: ${host(n)}  Domain: ${domain(n)}  Type: A  IP: ${ip}`)},
    {title: "MikroTik", where: "Paste in the RouterOS terminal.",
     text: each(n => `/ip dns static add name=${n} type=A address=${ip} ttl=5m`)},
    {title: "Technitium DNS", where: "Zones, Add Zone (Primary) named exactly the name, then an A record at @. " +
       "Use a short TTL such as 300 s, so a change of address reaches the robot soon.",
     text: each(n => `Zone: ${n}  Record: @  Type: A  IPv4: ${ip}  TTL: 300`)},
  ];
}

function checksOf(data) {
  if (Array.isArray(data)) return data;
  return data && Array.isArray(data.checks) ? data.checks : null;
}

function dnsChecks(checks) {
  return (checks || []).filter(c => c && typeof c.id === "string" && c.id.startsWith("dns:"));
}

function dnsNames(data, checks) {
  if (data && Array.isArray(data.dns_names)) return data.dns_names;
  return dnsChecks(checks).map(c => c.detail && c.detail.name).filter(n => typeof n === "string");
}

// D4 steps 4-5: "" when the switch may go, else why not.
function switchBlock(st, checks, restartPending) {
  const lic = st && st.licence;
  if (!lic) return "The setup state could not be read.";
  if (!lic.backup) return "Back up the original licence first (5a).";
  if (!lic.generated) return "Generate a licence first (5b).";
  if (restartPending) return "Restart the add-on first (5c), then run the checks.";
  if (!checks) return "Pre-flight checks are not available, so the switch stays closed.";
  const psk = checks.find(c => c && c.id === "python_psk");
  if (!psk || !psk.ok) return "The PSK self-test has not passed (see step 1).";
  const pk = String(lic.tx_product_key || "").toLowerCase();
  const dns = dnsChecks(checks);
  const own = dns.some(c => c.detail && typeof c.detail.name === "string" && pk && c.detail.name.toLowerCase().includes(pk));
  if (!own) return "No DNS check for the new licence's name yet: add it (step 4), restart, run the checks.";
  if (dns.some(c => !c.ok)) return "A DNS check failed (see step 1).";
  return "";
}

// PLAN3 section 2: the camera PIN line of the status. Never shows a PIN (the status holds none).
function pinText(cam) {
  if (!cam || !cam.wired) return "The camera is not available in this version of the add-on.";
  const st = cam.pin_state;
  const pending = cam.pin_pending ? " A PIN change is not settled yet: open the video once to settle it." : "";
  if (!st) return "PIN checks are running." + pending;
  const left = Number.isInteger(st.fail) ? ` Tries left before the lock: ${Math.max(0, 5 - st.fail)}.` : "";
  const what = st.code === 3 ? "The robot says the camera is locked." : st.code === 1 ? "The robot rejected the PIN."
    : "Neither PIN was accepted.";
  return `${what} PIN checks are stopped and video is off.${left}` + pending;
}

// "" when the change form may be sent, else why not.
function pinBlock(cam, a, b, stored) {
  if (!cam || !cam.wired || !cam.pin_change) return "The add-on option camera_pin_change is off.";
  if (cam.pin_change_blocked) return cam.pin_change_blocked;
  if (cam.pin_state) return "Clear the stop first.";
  if (!/^[0-9]{4}$/.test(a)) return "Type a new PIN of 4 digits.";
  if (a !== b) return "The two PINs differ.";
  if (!stored) return "Save the new PIN in your password manager first, then tick the box.";
  return "";
}

// ---------------------------------------------------------------- talking to the add-on

async function request(method, path, body) {
  const headers = method === "POST" ? {"Accept": "application/json", "Content-Type": "application/json"}
    : {"Accept": "application/json"};
  return fetch(path, {method, headers, cache: "no-store", credentials: "same-origin",
                      body: method === "POST" ? JSON.stringify(body) : undefined});
}

async function readJson(r) {
  try { return await r.json(); } catch (e) { return null; }
}

async function get(path) {
  try {
    const r = await request("GET", path);
    return {status: r.status, data: await readJson(r)};
  } catch (e) {
    return {status: 0, data: null};
  }
}

async function post(path, body, asFile) {
  try {
    const r = await request("POST", path, body);
    if (asFile && r.ok) return {status: r.status, file: await r.blob()};
    return {status: r.status, data: await readJson(r)};
  } catch (e) {
    return {status: 0, data: null};
  }
}

// ---------------------------------------------------------------- page state and rendering

const S = {status: null, statusCode: 0, statusError: "", checks: null, checksCode: 0, names: [], token: null,
           restartPending: false, fill: true};

function $(id) { return document.getElementById(id); }

function say(id, text) { $(id).textContent = text || ""; }

function why(res) {
  if (res.status === 0) return "The add-on did not answer.";
  return (res.data && res.data.error) || `HTTP ${res.status}`;
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

async function loadStatus() {
  const res = await get("api/setup/status");
  S.statusCode = res.status;
  S.statusError = res.data && res.data.error ? String(res.data.error) : "";
  S.status = res.status === 200 && res.data && res.data.ok ? res.data : null;
}

async function loadChecks() {
  const res = await get("api/setup/preflight");
  S.checksCode = res.status;
  S.checks = res.status === 200 ? checksOf(res.data) : null;
  S.names = S.checks ? dnsNames(res.data, S.checks) : [];
}

async function refresh() {
  await Promise.all([loadStatus(), loadChecks()]);
  render();
}

function render() {
  say("status", S.status ? "" : S.statusError ? `Cannot read the setup state: ${S.statusError}.`
    : `Cannot read the setup state: HTTP ${S.statusCode || "no answer"}. Open this page from the add-on's page in Home Assistant.`);
  $("restart-banner").hidden = !S.restartPending;
  renderChecks();
  renderSettings();
  renderCertificate();
  renderRecipes();
  renderLicence();
  renderCamera();
  gate();
}

function renderChecks() {
  const list = $("pf-list");
  list.replaceChildren();
  if (!S.checks) {
    say("pf-summary", S.checksCode === 404 ? "Pre-flight checks are not available in this version of the add-on."
      : `Pre-flight checks could not be loaded: HTTP ${S.checksCode || "no answer"}.`);
    return;
  }
  const sorted = [...S.checks].sort((a, b) => Number(a.ok) - Number(b.ok));
  const passed = S.checks.filter(c => c.ok).length;
  say("pf-summary", `${passed} of ${S.checks.length} checks pass.`);
  for (const c of sorted) {
    const li = el("li");
    li.append(el("span", "badge " + (c.ok ? "pass" : "fail"), c.ok ? "PASS" : "FAIL"));
    const text = el("div");
    text.append(el("div", "", String(c.message || c.outcome || "")), el("div", "check-id", String(c.id || "")));
    li.append(text);
    list.append(li);
  }
}

const SETTINGS = [["advertise_host", "in-advertise"], ["device_ip", "in-device-ip"], ["camera_pin", "in-pin"],
                  ["dns", "in-dns"]];

function renderSettings() {
  const st = S.status && S.status.settings;
  for (const [key, id] of SETTINGS) {
    const input = $(id);
    const src = st && st.source ? st.source[key] : "";
    input.disabled = !st || src === "option";
    if (S.fill && st) input.value = key === "camera_pin" ? "" : st[key] || (key === "dns" ? "off" : "");
    const hint = src === "option" ? "Set in the add-on options (locked here)."
      : key === "camera_pin" ? (st && st.camera_pin_set ? "A PIN is stored." : "No PIN stored yet.")
      : src === "setup" ? "Set on this page." : "Not set.";
    say("src-" + key, st ? hint : "");
  }
  if (st) S.fill = false;
  const adv = (S.checks || []).find(c => c && c.id === "advertise_host");
  const suggested = adv && adv.detail && adv.detail.suggested;
  $("in-advertise").placeholder = typeof suggested === "string" && IPV4.test(suggested) ? `suggested: ${suggested}` : "";
}

function renderCertificate() {
  const c = S.status && S.status.certificate;
  say("cert-state", !c ? "" : !c.set ? "No certificate set yet."
    : c.source === "option" ? "A certificate is set in the add-on options (it wins over this page)."
    : "A certificate is set on this page.");
}

function renderRecipes() {
  const box = $("recipes");
  box.replaceChildren();
  const ip = S.status && S.status.settings ? S.status.settings.advertise_host : "";
  const list = recipes(S.names, ip);
  say("recipes-note", list.length ? `Names the robot needs: ${S.names.length}. Answer: ${ip}.`
    : !ip ? "Set this machine's address (step 2) to see the recipes."
    : "The names are not known yet: they come from the pre-flight DNS checks (step 1).");
  for (const r of list) {
    const d = el("details");
    d.append(el("summary", "", r.title), el("p", "", r.where), el("pre", "", r.text));
    box.append(d);
  }
}

function renderLicence() {
  const lic = S.status && S.status.licence;
  if (!lic) { say("lic-state", ""); return; }
  const parts = [lic.backup ? `Backup stored (vendor: ${lic.backup_vendor}).` : "No backup yet.",
    lic.generated ? `Generated licence ready (product key ${lic.tx_product_key}).`
      : lic.from_options ? "The add-on options hold a licence." : "No licence generated yet.",
    lic.active ? `Last push: ${lic.active === "generated" ? "the generated licence" : "the backup"}.` : ""];
  say("lic-state", parts.filter(Boolean).join(" "));
  $("btn-backup").disabled = !!lic.backup;
  if (lic.download_pending && !S.token) {
    say("backup-msg", "A download was offered but this page no longer holds it; it expires by itself.");
  }
}

function renderCamera() {
  const cam = S.status && S.status.camera;
  say("pin-state", S.status ? pinText(cam) : "");
  $("btn-pin-clear").disabled = !(cam && cam.wired && cam.pin_state);
  $("pin-change").hidden = !(cam && cam.wired && cam.pin_change);
}

function gate() {
  const cam = S.status && S.status.camera;
  const pinWhy = pinBlock(cam, $("in-new-pin").value, $("in-new-pin-again").value, $("in-pin-stored").checked);
  say("pin-change-gate", pinWhy);
  $("btn-pin-change").disabled = !!pinWhy;
  const block = switchBlock(S.status, S.checks, S.restartPending);
  say("switch-gate", block || "Ready: the robot must be docked with no task open.");
  $("btn-switch").disabled = !!block || $("in-switch").value !== "SWITCH";
  const backup = !!(S.status && S.status.licence && S.status.licence.backup);
  $("btn-rollback").disabled = !backup || $("in-rollback").value !== "ROLLBACK";
}

// ---------------------------------------------------------------- button handlers (each one is a user action)

function busy(id, on) { $(id).disabled = on; }

async function runChecks() {
  busy("btn-preflight", true);
  say("pf-summary", "Running the checks...");
  await refresh();
  busy("btn-preflight", false);
}

async function watchRobot() {
  busy("btn-watch", true);
  const end = Date.now() + 180000;
  let robot = null;
  while (Date.now() < end) {
    await loadChecks();
    renderChecks();
    robot = (S.checks || []).find(c => c && c.id === "robot");
    if (!S.checks || (robot && robot.ok)) break;
    say("pf-summary", "Waiting for the robot to connect...");
    await new Promise(done => setTimeout(done, 10000));
  }
  await refresh();
  say("status", robot ? robot.message : "No robot check available.");
  busy("btn-watch", false);
}

function after(res) {
  if (res.data && res.data.restart) S.restartPending = true;
}

async function saveSettings() {
  const st = S.status && S.status.settings;
  if (!st) return;
  const body = {};
  for (const [key, id] of SETTINGS) {
    const input = $(id);
    const value = input.value.trim();
    if (input.disabled) continue;
    if (key === "camera_pin" ? value !== "" : value !== (st[key] || (key === "dns" ? "off" : ""))) body[key] = value;
  }
  if (!Object.keys(body).length) { say("settings-msg", "Nothing changed."); return; }
  busy("btn-settings", true);
  const res = await post("api/setup/settings", body);
  $("in-pin").value = "";
  S.fill = res.status === 200;
  say("settings-msg", res.status === 200 ? `Saved: ${res.data.stored.join(", ")}. Restart to apply.` : why(res));
  after(res);
  await loadStatus();
  render();
  busy("btn-settings", false);
}

function certResult(res) {
  if (res.status !== 200) return why(res);
  const c = res.data.certificate || {};
  const until = c.detail && c.detail.not_after ? ` Valid until ${c.detail.not_after}.` : "";
  const over = res.data.overridden_by_option ? " Note: the add-on options set another certificate, which wins." : "";
  return `Stored: ${c.message || "certificate accepted"}.${until}${over} Restart to apply.`;
}

async function uploadCert() {
  const cert = $("in-cert-file").files[0];
  const key = $("in-key-file").files[0];
  if (!cert || !key) { say("cert-msg", "Choose both files first."); return; }
  if (cert.size > 65536 || key.size > 65536) { say("cert-msg", "Each file must be at most 64 KiB."); return; }
  busy("btn-cert-upload", true);
  const res = await post("api/setup/certificate", {cert_pem: await cert.text(), key_pem: await key.text()});
  $("in-cert-file").value = "";
  $("in-key-file").value = "";
  say("cert-msg", certResult(res));
  after(res);
  await loadStatus();
  render();
  busy("btn-cert-upload", false);
}

async function certPaths() {
  const certPath = $("in-cert-path").value.trim();
  const keyPath = $("in-key-path").value.trim();
  if (!certPath || !keyPath) { say("cert-msg", "Give both paths first."); return; }
  busy("btn-cert-paths", true);
  const res = await post("api/setup/certificate", {cert_path: certPath, key_path: keyPath});
  say("cert-msg", certResult(res));
  after(res);
  await loadStatus();
  render();
  busy("btn-cert-paths", false);
}

async function takeBackup() {
  busy("btn-backup", true);
  say("backup-msg", "Reading the licence from the robot...");
  $("backup-shape").hidden = true;
  const res = await post("api/setup/licence/backup", {});
  if (res.status === 200) {
    S.token = res.data.download_token;
    $("btn-download").hidden = false;
    say("backup-msg", `Backup stored: ${res.data.fields.length} fields, vendor ${res.data.vendor}. ` +
      `Download it now (offered once, for ${Math.round(res.data.download_ttl_s / 60)} minutes).`);
  } else {
    say("backup-msg", why(res));
    if (res.data && res.data.shape) {  // names and types of the reply only, never a value (onboard._shape)
      $("backup-shape").textContent = JSON.stringify(res.data.shape, null, 2);
      $("backup-shape").hidden = false;
    }
  }
  await loadStatus();
  render();
}

async function downloadBackup() {
  if (!S.token) return;
  busy("btn-download", true);
  const res = await post("api/setup/licence/download", {token: S.token}, true);
  if (res.file || res.status === 403) { S.token = null; $("btn-download").hidden = true; }
  busy("btn-download", false);
  if (!res.file) { say("backup-msg", why(res)); return; }
  const link = document.createElement("a");
  link.href = URL.createObjectURL(res.file);
  link.download = "licence_backup.json";
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  say("backup-msg", "Downloaded. Keep the file in your password manager; it is not offered again.");
}

async function generate() {
  busy("btn-generate", true);
  const res = await post("api/setup/licence/generate", $("in-replace").checked ? {replace: true} : {});
  say("generate-msg", res.status === 200 ? `New licence generated (product key ${res.data.tx_product_key}). ` +
    "Next: restart the add-on (5c)." : why(res));
  after(res);
  $("in-replace").checked = false;
  await loadStatus();
  render();
  busy("btn-generate", false);
}

async function restartAddon() {
  busy("btn-restart", true);
  busy("btn-restart-top", true);
  const res = await post("api/setup/restart", {});
  if (res.status === 404) {
    say("restart-msg", "This version cannot restart itself. Restart the add-on from its page in Home Assistant " +
      "(Settings, Add-ons), then reload this page.");
  } else if (res.status !== 200 && res.status !== 0) {
    say("restart-msg", why(res));
  } else {
    say("restart-msg", "Restarting...");
    let down = res.status === 0;
    const end = Date.now() + 120000;
    while (Date.now() < end) {
      await new Promise(done => setTimeout(done, 3000));
      const probe = await get("api/setup/status");
      if (probe.status !== 200) down = true;
      else if (down) break;
    }
    S.restartPending = !down;
    say("restart-msg", down ? "The add-on restarted. Run the checks (step 1)." :
      "Could not see the add-on restart; check its log, or restart it from its page in Home Assistant.");
    await refresh();
  }
  busy("btn-restart", false);
  busy("btn-restart-top", false);
}

async function doSwitch() {
  const typed = $("in-switch").value;
  if (typed !== "SWITCH" || switchBlock(S.status, S.checks, S.restartPending)) return;
  busy("btn-switch", true);
  const res = await post("api/setup/licence/switch", {confirm: typed});
  $("in-switch").value = "";
  say("switch-msg", res.status === 200 ? "Licence sent. Within about 3 minutes the robot's video service should " +
    "connect: watch the video check in step 1." : why(res));
  await refresh();
}

async function clearPinStop() {
  busy("btn-pin-clear", true);
  const res = await post("api/setup/camera/pin_latch/clear", {});
  say("pin-clear-msg", res.status === 200 ? "Cleared. The next video start checks the PIN again." : why(res));
  await loadStatus();
  render();
}

async function changePin() {
  const a = $("in-new-pin").value, b = $("in-new-pin-again").value, stored = $("in-pin-stored").checked;
  if (pinBlock(S.status && S.status.camera, a, b, stored)) return;
  busy("btn-pin-change", true);
  say("pin-change-msg", "Changing the PIN on the robot...");
  const res = await post("api/setup/camera/pin", {new_pin: a, new_pin_again: b, stored_in_password_manager: stored});
  $("in-new-pin").value = "";
  $("in-new-pin-again").value = "";
  $("in-pin-stored").checked = false;
  say("pin-change-msg", res.status === 200 ? "The robot uses the new PIN; it is saved here too." : why(res));
  await loadStatus();
  render();
}

async function doRollback() {
  const typed = $("in-rollback").value;
  if (typed !== "ROLLBACK") return;
  busy("btn-rollback", true);
  const res = await post("api/setup/licence/rollback", {confirm: typed});
  $("in-rollback").value = "";
  say("rollback-msg", res.status === 200 ? "Original licence sent back to the robot." : why(res));
  await refresh();
}

// ---------------------------------------------------------------- wiring

const CLICKS = {
  "btn-preflight": runChecks, "btn-watch": watchRobot, "btn-settings": saveSettings,
  "btn-cert-upload": uploadCert, "btn-cert-paths": certPaths, "btn-backup": takeBackup,
  "btn-download": downloadBackup, "btn-generate": generate, "btn-restart": restartAddon,
  "btn-restart-top": restartAddon, "btn-switch": doSwitch, "btn-rollback": doRollback,
  "btn-pin-clear": clearPinStop, "btn-pin-change": changePin,
};

const INPUTS = {
  "in-switch": gate, "in-rollback": gate, "in-new-pin": gate, "in-new-pin-again": gate, "in-pin-stored": gate,
};

function wire() {
  for (const [id, fn] of Object.entries(CLICKS)) $(id).addEventListener("click", fn);
  for (const [id, fn] of Object.entries(INPUTS)) $(id).addEventListener("input", fn);
}

async function load() {
  wire();
  await refresh();
}

if (typeof document !== "undefined") document.addEventListener("DOMContentLoaded", load);
