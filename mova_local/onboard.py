"""Setup state and flows (PHASE2 §D1, §D2, §D4; VIDEO §5.2, §5.4): setup.json, the certificate, and the real-time
video licence (backup, generate, switch, rollback). Standard library only.

Files (all written by Store.write_atomic, whose mkstemp makes them 0600; their folders are 0700):
    /data/setup.json                    values the setup page manages. Keys are Config field names: advertise_host,
                                        device_ip, camera_pin, dns, tls_cert_file, tls_key_file, tx_product_key,
                                        tx_device_name, tx_device_secret (base64 text, as guard R4a reads them),
                                        plus licence_active ("generated" or "backup", the last push).
    /data/tls/cert.pem, key.pem         an uploaded certificate pair (D2), never shown again
    /data/secrets/licence_backup.json   the robot's licence as read, exactly the object a rollback pushes (R4a b)
An unreadable setup.json is never written over (answers 409): it may hold the PIN and the secret.

The option rule (D1): a non-empty add-on option wins over setup.json. The tx triple and the TLS pair are taken
as a whole from one side, never mixed. `apply(cfg, store)` returns the Config to run with.

Routes (provider seam, all peer class "ingress": setup secrets and class X-like flows). Bodies are JSON objects;
unknown keys answer 400. Every answer is {"ok": bool, ...}; refusals carry "error" (and "outcome" for the
certificate). No answer carries a secret, a PEM or a licence value.
    GET  /api/setup/status              settings (no PIN, only camera_pin_set), certificate set/source, licence state
    POST /api/setup/settings            {advertise_host?, device_ip?: IPv4 or "", camera_pin?: 4-12 digits or "",
                                         dns?: "off"|"on"}
    POST /api/setup/certificate         {cert_pem, key_pem} (stored under /data/tls) or {cert_path, key_path} (under
                                         /ssl). Checked with preflight.check_certificate; refused unless "ok".
    POST /api/setup/licence/backup      {} reads the licence (action 10001/5, piid 1151) and stores it once. Answers
                                         its field names, its vendor, and a one-time download_token.
    POST /api/setup/licence/download    {token} the backup file once (attachment), within DOWNLOAD_TTL
    POST /api/setup/licence/generate    {replace?: true} new PK, DN and 16-byte secret into setup.json; answers PK
    POST /api/setup/licence/switch      {confirm: "SWITCH"} pushes the generated licence (backup needed, docked, idle)
    POST /api/setup/licence/rollback    {confirm: "ROLLBACK"} pushes the stored backup object unchanged
    POST /api/setup/camera/pin          {new_pin, new_pin_again: 4 digits, stored_in_password_manager: true} changes
                                         the camera PIN (PLAN3 §2, camera.Camera.change_pin). Only with the option
                                         camera_pin_change on and the option camera_pin empty (an option wins over
                                         setup.json at restart, so a stale one would burn tries), and only when
                                         setup.json holds the PIN the camera runs with.
    POST /api/setup/camera/pin_latch/clear  {} clears the PIN latch (camera.Camera.reset_pin_latch)
GET /api/setup/status also answers camera: {wired, pin_state: None | {code, fail}, pin_pending, pin_change,
pin_change_blocked: None | why}. Never a PIN or a hash.

Not here: the PSK self-test and the DNS wait before a switch (D4 steps 4-5) are the page's order of calls (O1, H1);
the Supervisor restart after a change (D1) is W's.

Wiring (slice W, __main__.py). Onboard takes the RAW add-on options, never the applied Config: it must tell an
option apart from a setup.json value.
    options = config.load()
    cfg = onboard.apply(options, store)                  # what everything else runs with
    providers = [..., onboard.Onboard(store, options, camera=camera)]   # camera: the Camera instance (PIN routes)
"""
import asyncio
import base64
import dataclasses
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import string
import time
from pathlib import Path

from . import camera, guard, preflight
from .config import Config
from .entities import task_open
from .extras import DOCKED

log = logging.getLogger(__name__)

SETUP_FILE = guard.SETUP_FILE
BACKUP_FILE = guard.LICENCE_BACKUP_FILE
TLS_DIR = "tls"
CERT, KEY = "tls/cert.pem", "tls/key.pem"
PEM_MAX = 64 * 1024  # inferred: a server chain is a few KiB
DATED = ("expired", "not_yet_valid")  # D2 step 2: expiry is shown, not refused; the robot is the real test
TX = ("tx_product_key", "tx_device_name", "tx_device_secret")
# D1: groups taken as a whole from the option or from setup.json
GROUPS = (("advertise_host",), ("device_ip",), ("camera_pin",), ("dns",), ("tls_cert_file", "tls_key_file"), TX)
PIN = re.compile(r"[0-9]{4,12}")  # inferred: the vendor app's camera PIN is numeric
PK_CHARS = string.ascii_uppercase + string.digits
PK_LEN, DN_BYTES, SECRET_BYTES = 10, 6, 16  # D4 step 3; secret 16 bytes = the stock tx licence (Q4 live 05/12); DN = 12 lower-case hex [inferred], within guard.TX_ID
# VIDEO §5.2 step 1 [unverified, Q4]: action 10001/5 reads the licence; the reply's out item piid 1151 holds it.
# The input mirrors the other 10001 actions (a JSON string with a session, VIDEO §2) [inferred].
LICENCE_SIID, LICENCE_AIID, LICENCE_PIID = 10001, 5, 1151
STATE, TASK_STATUS = (2, 1), (4, 7)
IDLE_READ = (STATE, TASK_STATUS, (4, 17), (4, 1))  # what entities.task_open reads
PUSH_WAIT = 4.0  # vendor_lic never answers (PROTOCOL §4.3): after this the push counts as sent
PUSH_PERIOD = 30.0  # one licence push per 30 s
READ_PERIOD = 10.0
DOWNLOAD_TTL = 600.0
VENDORS = ("ali", "tx")  # shown by name; any other vendor shows as "other"


class Unreadable(Exception):
    """setup.json exists but does not parse as an object."""


def _ok(**kw):
    return 200, {"ok": True, **kw}, {}


def _no(status, error, **kw):
    return status, {"ok": False, "error": error, **kw}, {}


def _compact(obj):
    return json.dumps(obj, separators=(",", ":"))


def _defaults():
    return {f.name: f.default for f in dataclasses.fields(Config)}


def _valid(name, value):
    return value in ("off", "on") if name == "dns" else isinstance(value, str)


def effective(cfg, setup):
    """{name: value} that setup.json fills in: per group, only when every option of it is unset and every value in
    setup.json has the right type (D1)."""
    defaults, out = _defaults(), {}
    for group in GROUPS:
        if any(getattr(cfg, k) != defaults[k] for k in group):
            continue  # the option wins, as a whole
        values = {k: setup.get(k) for k in group}
        if all(_valid(k, v) for k, v in values.items()):
            out.update(values)
    return out


def apply(cfg, store):
    """The Config to run with: cfg, with setup.json filling what the options leave unset."""
    setup = store.read_json(SETUP_FILE)
    return dataclasses.replace(cfg, **effective(cfg, setup if isinstance(setup, dict) else {}))


def licence_from_reply(result):
    """The licence object of a 10001/5 reply, or None: one out item piid 1151 whose value is a JSON object (as a
    string or as an object) with a non-empty string vendor. A tx licence must also pass R4, or a rollback could not
    push it back [inferred]."""
    out = result.get("out") if isinstance(result, dict) and result.get("code", 0) == 0 else None
    items = [i for i in out if isinstance(i, dict) and i.get("piid") == LICENCE_PIID] if isinstance(out, list) else []
    if len(items) != 1:
        return None
    value = items[0].get("value")
    obj = guard._object(value) if isinstance(value, str) else value  # no duplicate keys, no NaN
    if not (isinstance(obj, dict) and isinstance(obj.get("vendor"), str) and obj["vendor"]
            and guard._strict_utf8(obj)):
        return None
    if obj["vendor"] == "tx":
        try:
            guard.Guard._tx(obj)
        except guard.Denied:
            return None
    return obj


def _shape(result):
    """Names and types of a reply, never a value (for Q4: compare field names)."""
    if not isinstance(result, dict):
        return {"reply_type": type(result).__name__}
    shape = {"reply_keys": sorted(str(k) for k in result)}
    if type(result.get("code")) is int:
        shape["code"] = result["code"]
    out = result.get("out")
    if isinstance(out, list):
        items = []
        for i in out[:8]:
            if isinstance(i, dict):
                v = i.get("value")
                obj = guard._object(v) if isinstance(v, str) else v
                items.append({"piid": i.get("piid") if type(i.get("piid")) is int else None,
                              "value_type": type(v).__name__,
                              "value_keys": sorted(str(k) for k in obj) if isinstance(obj, dict) else None})
        shape["out"] = items
    return shape


def _vendor(licence):
    return licence.get("vendor") if licence.get("vendor") in VENDORS else "other"


def _ipv4(value):
    try:
        return value == "" or (isinstance(value, str) and str(ipaddress.IPv4Address(value)) == value)
    except ValueError:
        return False


SETTINGS = {"advertise_host": _ipv4, "device_ip": _ipv4,
            "camera_pin": lambda v: v == "" or (isinstance(v, str) and PIN.fullmatch(v) is not None),
            "dns": lambda v: v in ("off", "on")}


class Onboard:
    name = "onboard"
    poll = ()
    commands = {}
    send_commands = {}

    def __init__(self, store, options, ssl_root="/ssl", clock=time.monotonic, camera=None):
        """options: the raw add-on Config (config.load()), not apply()'s result. camera: camera.Camera, for the
        PIN routes (they answer 404 without it)."""
        self.store, self.cfg, self._ssl_root, self._clock = store, options, ssl_root, clock
        self.camera = camera
        self._download = None  # (token, deadline) of the one download offered
        self._lock = asyncio.Lock()  # one robot-facing licence flow at a time
        r = "/api/setup/"
        self.routes = {(m, r + p): (h, "ingress") for m, p, h in (
            ("GET", "status", self._status), ("POST", "settings", self._settings),
            ("POST", "certificate", self._certificate), ("POST", "licence/backup", self._backup),
            ("POST", "licence/download", self._download_once), ("POST", "licence/generate", self._generate),
            ("POST", "licence/switch", self._switch), ("POST", "licence/rollback", self._rollback),
            ("POST", "camera/pin", self._pin_change), ("POST", "camera/pin_latch/clear", self._pin_clear))}

    def configs(self, ctx):
        return ()

    def states(self, ctx):
        return {}

    # ---- files

    def _setup(self):
        data = self.store.read_json(SETUP_FILE)
        if data is None and not (self.store.root / SETUP_FILE).exists():
            return {}
        if not isinstance(data, dict):
            raise Unreadable
        return data

    def _write_setup(self, updates):
        self.store.write_atomic(SETUP_FILE, json.dumps({**self._setup(), **updates}).encode())

    def _secret_dir(self, name):
        d = self.store.root / name
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(d, 0o700)

    def _backup_obj(self):
        obj = self.store.read_json(BACKUP_FILE)
        return obj if isinstance(obj, dict) and obj else None

    def _options_licence(self):
        return tuple(getattr(self.cfg, k) for k in TX)

    # ---- status, settings

    async def _status(self, ctx, req, body):
        try:
            setup = self._setup()
        except Unreadable:
            return _no(409, "setup.json cannot be read; fix or remove it")
        eff = dataclasses.replace(self.cfg, **effective(self.cfg, setup))
        defaults = _defaults()

        def source(group):
            return "option" if any(getattr(self.cfg, k) != defaults[k] for k in group) else \
                "setup" if all(setup.get(k) for k in group) else "unset"
        backup = self._backup_obj()
        download = self._download is not None and self._download[1] > self._clock()
        return _ok(
            settings={"advertise_host": eff.advertise_host, "device_ip": eff.device_ip, "dns": eff.dns,
                      "camera_pin_set": bool(eff.camera_pin),
                      "source": {g[0]: source(g) for g in GROUPS[:4]}},
            certificate={"set": bool(eff.tls_cert_file and eff.tls_key_file), "source": source(GROUPS[4])},
            licence={"backup": backup is not None, "backup_fields": list(backup) if backup else [],
                     "backup_vendor": backup and _vendor(backup),
                     "generated": all(setup.get(k) for k in TX), "tx_product_key": eff.tx_product_key,
                     "from_options": any(self._options_licence()), "active": setup.get("licence_active"),
                     "download_pending": download},
            camera=self._camera_status(setup))

    async def _settings(self, ctx, req, body):
        if not body or set(body) - set(SETTINGS):
            return _no(400, f"give one or more of {', '.join(SETTINGS)}, nothing else")
        bad = sorted(k for k, v in body.items() if not SETTINGS[k](v))
        if bad:
            return _no(400, f"invalid value for {', '.join(bad)}")  # never echo the value
        try:
            self._write_setup(body)
        except Unreadable:
            return _no(409, "setup.json cannot be read; fix or remove it")
        log.info("setup settings stored: %s", ", ".join(sorted(body)))
        return _ok(stored=sorted(body), restart=True)

    # ---- camera PIN (PLAN3 §2)

    def _pin_blocked(self, setup):
        """Why a PIN change cannot start (None when it can), from the options and setup.json only."""
        if not self.cfg.camera_pin_change:
            return "the add-on option camera_pin_change is off"
        if self.cfg.camera_pin:
            return "the PIN is set in the add-on options: save it on this page (setup.json), clear the option, restart"
        pin = setup.get("camera_pin")
        if not (isinstance(pin, str) and pin and self.camera is not None and pin == self.camera.pin):
            return "setup.json must hold the PIN the camera runs with: save it on this page and restart first"
        return None

    def _camera_status(self, setup):
        cam = self.camera
        if cam is None:
            return {"wired": False}
        return {"wired": True, "pin_state": cam.pin_state, "pin_pending": cam.pin_pending is not None,
                "pin_change": self.cfg.camera_pin_change, "pin_change_blocked": self._pin_blocked(setup)}

    async def _pin_change(self, ctx, req, body):
        if self.camera is None:
            return _no(404, "the camera is not available")
        try:
            setup = self._setup()
        except Unreadable:
            return _no(409, "setup.json cannot be read; fix or remove it")
        blocked = self._pin_blocked(setup)
        if blocked:
            return _no(403 if not self.cfg.camera_pin_change else 409, blocked)
        new = body.get("new_pin")
        if set(body) != {"new_pin", "new_pin_again", "stored_in_password_manager"} \
                or body["stored_in_password_manager"] is not True:
            return _no(400, "give new_pin, new_pin_again and stored_in_password_manager: true (store the new PIN "
                            "in your password manager first), nothing else")
        if not (isinstance(new, str) and camera.NEW_PIN.fullmatch(new)) or body["new_pin_again"] != new:
            return _no(400, "the new PIN must be 4 digits, typed the same twice")  # never echo it
        if new == self.camera.pin:
            return _no(400, "the new PIN is the current one")
        try:
            outcome = await self.camera.change_pin(new)
        except (camera.Busy, camera.PinLocked) as e:
            return _no(409, str(e))
        except camera.ClipFailed as e:
            return _no(502, str(e))
        if outcome == "changed":
            return _ok(outcome=outcome)
        return _no(502, "the robot kept the old PIN; nothing changed" if outcome == "unchanged" else
                   "neither PIN was accepted: video is off until the latch is cleared", outcome=outcome)

    async def _pin_clear(self, ctx, req, body):
        if self.camera is None:
            return _no(404, "the camera is not available")
        if body:
            return _no(400, "takes no parameters")
        self.camera.reset_pin_latch()
        return _ok()

    # ---- certificate (D2)

    async def _certificate(self, ctx, req, body):
        keys = set(body)
        if keys == {"cert_pem", "key_pem"}:
            return await self._cert_upload(body["cert_pem"], body["key_pem"])
        if keys == {"cert_path", "key_path"}:
            return await self._cert_paths(body["cert_path"], body["key_path"])
        return _no(400, "give cert_pem and key_pem, or cert_path and key_path under /ssl")

    async def _cert_upload(self, cert, key):
        if not all(isinstance(v, str) and 0 < len(v) <= PEM_MAX for v in (cert, key)):
            return _no(400, "each PEM must be text of at most 64 KiB", outcome="invalid")
        try:
            setup = self._setup()
        except Unreadable:
            return _no(409, "setup.json cannot be read; fix or remove it")
        self._secret_dir(TLS_DIR)
        tmp = {CERT: CERT + ".new", KEY: KEY + ".new"}
        try:
            self.store.write_atomic(tmp[CERT], cert.encode())
            self.store.write_atomic(tmp[KEY], key.encode())
            result = await preflight.check_certificate(str(self.store.root / tmp[CERT]),
                                                       str(self.store.root / tmp[KEY]))
            if not result.ok and result.outcome not in DATED:
                log.info("certificate upload refused: %s", result.outcome)
                return _no(400, result.message, outcome=result.outcome)
            for final, new in tmp.items():
                os.replace(self.store.root / new, self.store.root / final)
        finally:
            for new in tmp.values():
                (self.store.root / new).unlink(missing_ok=True)
        self.store.write_atomic(SETUP_FILE, json.dumps({**setup, "tls_cert_file": str(self.store.root / CERT),
                                                        "tls_key_file": str(self.store.root / KEY)}).encode())
        log.info("certificate pair stored")
        return _ok(certificate=result.as_dict(), restart=True,
                   overridden_by_option=bool(self.cfg.tls_cert_file or self.cfg.tls_key_file))

    async def _cert_paths(self, cert, key):
        root = Path(os.path.realpath(self._ssl_root))
        paths = []
        for p in (cert, key):
            real = Path(os.path.realpath(p)) if isinstance(p, str) and p else None
            if real is None or real == root or not real.is_relative_to(root):
                return _no(400, "the files must be under /ssl", outcome="invalid")
            paths.append(str(real))
        try:
            setup = self._setup()
        except Unreadable:
            return _no(409, "setup.json cannot be read; fix or remove it")
        result = await preflight.check_certificate(*paths)
        if not result.ok and result.outcome not in DATED:
            log.info("certificate paths refused: %s", result.outcome)
            return _no(400, result.message, outcome=result.outcome)
        self.store.write_atomic(SETUP_FILE, json.dumps({**setup, "tls_cert_file": paths[0],
                                                        "tls_key_file": paths[1]}).encode())
        log.info("certificate paths stored")
        return _ok(certificate=result.as_dict(), restart=True,
                   overridden_by_option=bool(self.cfg.tls_cert_file or self.cfg.tls_key_file))

    # ---- licence (D4)

    async def _backup(self, ctx, req, body):
        if body:
            return _no(400, "takes no parameters")
        async with self._lock:
            if (self.store.root / BACKUP_FILE).exists():
                return _no(409, "a licence backup already exists; it is never overwritten")
            session = secrets.token_hex(16)
            result = await ctx.call("action", {"siid": LICENCE_SIID, "aiid": LICENCE_AIID, "in": [
                {"piid": LICENCE_PIID, "value": _compact({"session": session})}]}, key="licence_read",
                period=READ_PERIOD)
            licence = licence_from_reply(result)
            if licence is None:
                log.info("licence read: unexpected reply, nothing stored")
                return _no(502, "the robot's reply is not a licence object; nothing stored", shape=_shape(result))
            self._secret_dir("secrets")
            self.store.write_atomic(BACKUP_FILE, _compact(licence).encode())
            token = secrets.token_urlsafe(32)
            self._download = (token, self._clock() + DOWNLOAD_TTL)
        log.info("licence backup stored (%d fields)", len(licence))
        return _ok(fields=list(licence), vendor=_vendor(licence), download_token=token,
                   download_ttl_s=int(DOWNLOAD_TTL))

    async def _download_once(self, ctx, req, body):
        token = body.get("token")
        if set(body) != {"token"} or not isinstance(token, str):
            return _no(400, "give the download token, nothing else")
        offered = self._download
        if offered is None or offered[1] <= self._clock() \
                or not hmac.compare_digest(token.encode(), offered[0].encode()):
            return _no(403, "no download available")
        self._download = None
        raw = (self.store.root / BACKUP_FILE).read_bytes()
        log.info("licence backup downloaded (one time)")
        return 200, raw, {"Content-Type": "application/json", "Cache-Control": "no-store",
                          "Content-Disposition": 'attachment; filename="licence_backup.json"'}

    async def _generate(self, ctx, req, body):
        replace = body.get("replace", False)
        if set(body) - {"replace"} or type(replace) is not bool:
            return _no(400, "takes only replace: true")
        if any(self._options_licence()):
            return _no(409, "the add-on options hold a licence; clear tx_product_key, tx_device_name and "
                            "tx_device_secret there first")
        try:
            setup = self._setup()
        except Unreadable:
            return _no(409, "setup.json cannot be read; fix or remove it")
        if any(setup.get(k) for k in TX) and not replace:
            return _no(409, "a licence is already set up; send replace: true to make a new one")
        if setup.get("licence_active") == "generated":  # the robot holds these values: never drop them (audit 05/12)
            return _no(409, "the robot uses the generated licence; roll back before making a new one")
        values = {"tx_product_key": "".join(secrets.choice(PK_CHARS) for _ in range(PK_LEN)),
                  "tx_device_name": secrets.token_hex(DN_BYTES),
                  "tx_device_secret": base64.b64encode(secrets.token_bytes(SECRET_BYTES)).decode()}
        self._write_setup(values)
        log.info("licence values generated")
        return _ok(tx_product_key=values["tx_product_key"], restart=True)

    async def _switch(self, ctx, req, body):
        if body != {"confirm": "SWITCH"}:
            return _no(400, 'type SWITCH to confirm (confirm: "SWITCH"), nothing else')
        try:
            setup = self._setup()
        except Unreadable:
            return _no(409, "setup.json cannot be read; fix or remove it")
        if self._backup_obj() is None:
            return _no(409, "no licence backup: take one first")
        values = tuple(setup.get(k) for k in TX)
        if not all(isinstance(v, str) and v for v in values):
            return _no(409, "no generated licence: generate one first")
        options = self._options_licence()
        if any(options) and options != values:
            return _no(409, "the add-on options hold another licence; the hub would not match the robot")
        licence = dict(zip(guard.TX_KEYS, ("tx", *values)))
        return await self._push(ctx, licence, "generated")

    async def _rollback(self, ctx, req, body):
        if body != {"confirm": "ROLLBACK"}:
            return _no(400, 'type ROLLBACK to confirm (confirm: "ROLLBACK"), nothing else')
        try:
            self._setup()
        except Unreadable:
            return _no(409, "setup.json cannot be read; fix or remove it")
        backup = self._backup_obj()
        if backup is None:
            return _no(409, "no licence backup stored")
        return await self._push(ctx, backup, "backup")

    async def _docked_idle(self, ctx):
        """From one fresh read (the reply, not the cache): 2.1 a docked state, 4.7 answered, and no task open by
        the rule the vacuum entity uses (entities.task_open)."""
        items = await ctx.call("get_properties", [{"siid": s, "piid": p} for s, p in IDLE_READ])
        got = {(i.get("siid"), i.get("piid")): (i.get("value"),) for i in items or ()
               if isinstance(i, dict) and i.get("code") == 0}
        state, task = got.get(STATE, (None,))[0], got.get(TASK_STATUS, (None,))[0]
        return type(state) is int and state in DOCKED and type(task) is int and not task_open(got)

    async def _push(self, ctx, licence, kind):
        """vendor_lic with exactly these params; guard R4a checks them against the files byte for byte."""
        async with self._lock:
            if not await self._docked_idle(ctx):
                log.info("licence %s refused: robot not docked and idle", kind)
                return _no(409, "the robot must be on the dock with no task open")
            try:  # keyed by kind: a rollback right after a switch is not rate-limited by it
                result = await asyncio.wait_for(ctx.call("vendor_lic", licence, key=("vendor_lic", kind),
                                                         period=PUSH_PERIOD), PUSH_WAIT)
                replied = True
            except TimeoutError:
                result, replied = None, False  # normal: the robot does not answer vendor_lic
            code = result.get("code") if isinstance(result, dict) else None
            if type(code) is int and code != 0:
                log.info("licence push (%s) answered code %d", kind, code)
                return _no(502, "the robot refused the licence", code=code)
            self._write_setup({"licence_active": kind})
        log.info("licence pushed (%s), reply: %s", kind, replied)
        return _ok(sent=True, reply=replied)
