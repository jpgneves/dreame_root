"""Album export (option `album_export`, RULES R22): the robot's own album (camera patrol photos, "take photo" photos,
pet GIFs) copied into `<photo_export_dir>/album/<YYYY-MM-DD>/<name>` with a JSON sidecar. Needs `photo_export`.

Built from static firmware analysis only (07/12, fw 4.3.9); never run on the robot yet:
- The album is /data/fileManage/: an index conf.json (a plain JSON list of {name, module, path, size, timestamp},
  never encrypted) and the files. fmgr.sh encrypts each file at rest in the background (AES-256-CBC, key = the
  ASCII of md5hex(file key), IV = a firmware constant, the option `album_iv`) and skips that while the robot has
  no file key, so a file may still be plain under the pwd layer.
- The vendor app reads it through a vendor HTTPS server; that route is not used. The local route is the robot's
  upload action 4/6 (as photos.py) with a non-empty pwd: fds_hook.sh:265-279 then uploads an encrypted /tmp copy
  (AES-128-ECB, key MD5(pwd), `-pass pass:PWD -nosalt -md md5`) and deletes only that copy (363, 405). The type is
  FDS_AI_PIC for every 4/6 (msgcvt AvaMsgCvtAiPicProcess passes the suffix "jpg"), so the pwd layer is ECB and is
  checked on its own, before any file key. An EMPTY pwd would delete the album file: never sent (here and in the
  guard).
- The file key: action 14/1 with piid 5 = our RSA public key as base64 DER (convertToPEM wraps it); the robot
  answers one piid 5 item, the key RSA-OAEP encrypted (rsa_encrypt: RSA_public_encrypt padding 4), base64 with
  + and / made URL-safe (CalPrivateKey). It reads the key the robot already has (ActPrivateKey returns -1 when it
  is empty) [inferred]. Asked only when a file is not plain after the pwd layer; the sealed reply is kept in /data
  (0600) before it is decrypted, and the guard allows one 14/1 a day, 3 in all.
- get_file_memory answers {"used", "total"} in bytes (vendor app AlbumPage2: JSON.parse(res.result)).

Safety (RULES R22), since a wrong guess could delete the robot's only copy:
- Nothing album-related is sent before /data/pwd_proven exists (photos.py: an obstacle photo fetched with a pwd came
  back ECB-encrypted), except the photo canary: the file a Take photo just made (takephoto.py, guard
  issue_photo_canary), asked for once ever, CANARY_AFTER s after the take (fmgr.sh moves and encrypts it in the
  background). Its arrival proves the pwd branch (fds_hook.sh:265-279 encrypts a /tmp copy, so the original is kept)
  when its ECB layer opens with MD5(pwd) and either gives the JPEG (not encrypted at rest yet) or strips exactly one
  full padding block from a whole number of blocks (the at-rest CBC file; a file sent without the pwd layer passes
  that by chance about 1 in 2**128). Then /data/pwd_proven is written and the file is decrypted and saved like any
  album file. A plain arrival, or one that does not prove it, writes /data/pwd_canary_failed and /data/album_halted
  and is kept in quarantine (that photo may be gone from the robot: it was a test photo).
- An arrival without the pwd layer (JPEG/GIF magic, any JSON, or ECB that does not open) halts the export: the marker
  /data/album_halted is written first (fsynced; if that fails, the guard refuses album requests until restart), the
  plain data is saved, the upload is moved to /data/album_quarantine/. Only the owner removes the marker, by hand.
- No upload is ever deleted unless it was decrypted and saved; leftovers of earlier requests are quarantined.

A check runs every CHECK_EVERY while the robot is finished and on the dock (photo_export.finished_on_dock), and on
the debug route; after failed checks it backs off (to BACKOFF_MAX). used == 0: nothing at all. used unchanged since
the last complete pass: nothing more. Otherwise conf.json is fetched, then each file not exported yet, one at a time,
PAUSE apart, CAP per pass, stopping at the first failure. A file failing on PARK_AFTER consecutive passes is parked
until `used` changes. Crypto runs the openssl CLI (cipher.py); without it the feature only reports that. Never calls
delete_file_data.
"""
import asyncio
import base64
import json
import logging
import os
import re
import secrets
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path

from . import photo_export
from .broker import RobotOffline
from .cipher import CipherError as AlbumError
from .cipher import OpensslUnavailable
from .cipher import cbc_decrypt, ecb_decrypt, new_rsa_key, openssl_path, public_b64, rsa_decrypt
from .guard import (ALBUM_DIR, ALBUM_INDEX, ALBUM_NAME, ALBUM_OBJECT, ALBUM_PWD, INTERNAL, KEY_EXCHANGE, KEY_PIID,
                    Denied, Throttled)
from .robot import RobotError
from .store import ALBUM_STATE as STATE
from .store import QUARANTINE

log = logging.getLogger(__name__)

RSA_KEY = "secrets/album_rsa.pem"  # our own key pair (0600), made once; never replaced while a reply is stored
KEY_REPLY = "secrets/album_key_reply"  # the sealed 14/1 reply (0600), stored before it is decrypted
FILE_KEY = "secrets/album_file_key"  # the robot's album file key (0600), once obtained; never logged
STATE_MAX = 5000
CHECK_EVERY = 15 * 60.0
BACKOFF_MAX = 6 * 3600.0  # after consecutive failed checks: 15 min, 30 min, ... 6 h
PARK_AFTER = 3  # a file failing on 3 consecutive passes waits until `used` changes
CAP = 20  # files fetched per pass at most
PAUSE = 1.0  # s between two file requests
CALL_TIMEOUT = 10.0
WAIT = 60.0  # inferred: s for one upload to arrive
POLL = 0.25
# The album IV is a constant of the robot's firmware. This repository does not hold it (RULES R6): the user supplies
# it as the option `album_iv` (32 hex characters, the hex of its 16 bytes). Empty = the album export does nothing.
IV_HEX = re.compile(r"[0-9a-fA-F]{32}")
MAGIC = {"jpg": b"\xff\xd8\xff", "gif": b"GIF8"}
CRUISE_NAME = re.compile(r"([0-9]{4})([0-9]{2})([0-9]{2})[0-9]{9}")  # <YYYYMMDDhhmmssmmm>, robot local time
KEY_TEXT = re.compile(rb"[\x21-\x7e]{16}")  # docs/VIDEO.md §6: a 16-character key [inferred, not seen live]
CANARY_AFTER = 15.0  # inferred: s after a Take photo before its album file is asked for (fmgr.sh encrypts it async)


class Unencrypted(AlbumError):
    """The upload came back without the pwd layer: the robot may have taken its empty-pwd branch, which deletes the
    original (fds_hook.sh:280-287, 363). data: the plain file (perhaps the only copy left), or None."""
    def __init__(self, what, data=None):
        super().__init__(f"{what} arrived without the pwd encryption (the robot may have deleted its copy)")
        self.data = data


def is_plain(raw):
    """True when an arrival is readable as it is: JPEG/GIF magic, or any JSON. An ECB upload is neither."""
    if raw.startswith(tuple(MAGIC.values())):
        return True
    try:
        json.loads(raw)
    except (ValueError, RecursionError):
        return False
    return True


def memory(result):
    """(used, total) bytes from a get_file_memory reply (a JSON object or its text), or (None, None)."""
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (ValueError, RecursionError):
            return None, None
    if isinstance(result, dict) and type(result.get("used")) is int and result["used"] >= 0:
        total = result.get("total")
        return result["used"], total if type(total) is int else None
    return None, None


def entries(data):
    """The album files conf.json lists: [{name, module, size, timestamp}], names checked (R5); None if not a list."""
    try:
        items = json.loads(data)
    except (ValueError, RecursionError):
        return None
    if not isinstance(items, list):
        return None
    out = []
    for it in items:
        if isinstance(it, dict) and isinstance(it.get("name"), str) and ALBUM_NAME.fullmatch(it["name"]):
            out.append({"name": it["name"], "module": it["module"] if isinstance(it.get("module"), str) else None,
                        "size": it["size"] if type(it.get("size")) is int else None,
                        "timestamp": it["timestamp"] if type(it.get("timestamp")) in (int, str) else None})
    return out


def _day(e):
    """YYYY-MM-DD from a cruise photo name, else from the robot timestamp (s or ms), else None."""
    m = CRUISE_NAME.fullmatch(e["name"].rsplit(".", 1)[0])
    if m:
        return f"{m[1]}-{m[2]}-{m[3]}"
    t = e["timestamp"]
    t = int(t) if isinstance(t, str) and t.isdigit() else t
    if type(t) is int and t > 0:
        try:
            return datetime.fromtimestamp(t / 1000 if t > 10 ** 11 else t).strftime("%Y-%m-%d")
        except (OverflowError, OSError, ValueError):
            return None
    return None


def _write_new(folder, name, data, sidecar=None):
    """Write name (or <stem>_<n>.<ext> when taken) and its .json sidecar (unless None) under folder, each atomically.
    Returns the file."""
    folder.mkdir(parents=True, exist_ok=True)
    stem, ext = name.rsplit(".", 1)
    target, n = folder / name, 0
    while target.exists() or target.with_suffix(".json").exists():
        n += 1  # never overwrite; one writer (this add-on), so a check then rename is enough
        target = folder / f"{stem}_{n}.{ext}"
    files = [(target, data)]
    if sidecar is not None:
        files.append((target.with_suffix(".json"), json.dumps({**sidecar, "file": target.name}, indent=1).encode()))
    for path, blob in files:
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=f".{path.name}.")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(blob)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    return target


class AlbumExport:
    """Also a provider (provider.py) for its one debug route: POST /debug/album runs a check now (ingress only)."""
    name = "album_export"
    poll = ()
    commands = {}
    send_commands = {}

    def __init__(self, robot, guard, store, export_dir, iv="", online=lambda: True, connected_at=lambda: None,
                 clock=time.time, monotonic=time.monotonic):
        self.robot, self.guard, self.store, self.dir = robot, guard, store, Path(export_dir)
        self._iv = iv if isinstance(iv, str) and IV_HEX.fullmatch(iv) else None  # album_iv; never logged (R6)
        self.online, self.connected_at, self._clock, self._mono = online, connected_at, clock, monotonic
        self.sink = None  # the PhotoExport: its `last` (image entity) and `events` (event entity)
        self._lock = asyncio.Lock()
        self._next = 0.0
        self._streak = 0  # consecutive failed checks that reached the robot (backoff)
        self._asked = False
        self._due = None  # s until the photo canary is due, when a check came too early
        self._key = None
        self.used = self.total = self.last_check = self.last_pass = self.error = None
        self.last_count = self.skipped = self.parked = 0
        state = store.read_json(STATE)
        state = state if isinstance(state, dict) else {}  # one that does not parse: store.album_halted()
        names = state.get("exported")
        self.exported = [n for n in names if isinstance(n, str)] if isinstance(names, list) else []
        self._done = set(self.exported)
        self.done_used = state.get("used") if type(state.get("used")) is int else None  # last complete pass
        fails = state.get("fails")
        self.fails = {k: v for k, v in fails.items() if type(v) is int} if isinstance(fails, dict) else {}
        self.fails_used = state.get("fails_used") if type(state.get("fails_used")) is int else None
        self.routes = {("POST", "/debug/album"): (self._route, "ingress")}
        if self._iv is None:
            self.error = "album_iv not set: album export does nothing"

    def configs(self, ctx):
        return ()

    def states(self, ctx):
        return {}

    def _now(self):
        return datetime.fromtimestamp(self._clock()).astimezone().isoformat(timespec="seconds")

    def status(self):
        return {"used": self.used, "total": self.total, "last_check": self.last_check, "last_pass": self.last_pass,
                "exported": len(self.exported), "last_pass_exported": self.last_count, "skipped": self.skipped,
                "parked": self.parked, "error": self.error, "halted": self.store.album_halt_reason(),
                "pwd_proven": self.store.pwd_proven(), "album_iv_set": self._iv is not None,
                "openssl": openssl_path() is not None,
                "file_key": self._key is not None or (self.store.root / FILE_KEY).is_file(),
                "photo_canary": self.store.photo_canary()}

    def _ready(self, ctx):
        return self.online() and photo_export.finished_on_dock(ctx.cache, self.connected_at())

    async def run(self, ctx):
        while True:
            await asyncio.sleep(photo_export.TICK)
            try:
                if self._mono() >= self._next and self._ready(ctx):
                    self._next, self._asked = self._mono() + CHECK_EVERY, False
                    await self.check(ctx)
                    self._schedule(self._asked and self.error is not None and not self.store.album_halted())
                    if self._due is not None:
                        self.check_soon(self._due)
                        self._due = None
            except Exception as e:  # robot data or a mount problem must never end the loop
                self.error = f"pass failed: {type(e).__name__}"
                self._schedule(True)
                log.warning("album export: %s", self.error)

    def check_soon(self, delay):
        """A check in `delay` s instead of the 15-min wait or a backoff (take photo). The guard limits, the pwd
        canary, the halt and the dock condition still hold: only the timer moves."""
        self._next = min(self._next, self._mono() + delay)

    def photo_taken(self, path):
        """takephoto.py, after code 0: before the pwd proof, the photo's album file becomes the photo canary (the
        guard checks the name) and a check runs CANARY_AFTER s later; otherwise a check in a minute."""
        delay = 60.0
        if not self.store.pwd_proven():
            try:
                name = self.guard.issue_photo_canary(path)
            except (ValueError, OSError) as e:
                log.info("album export: no photo canary from this photo (%s)", e if isinstance(e, ValueError)
                         else type(e).__name__)
            else:
                if name is None:
                    log.info("album export: a photo canary is still outstanding; this photo is not one")
                else:
                    log.info("album export: photo canary %s, asked for in %.0f s", name, CANARY_AFTER)
                    delay = CANARY_AFTER
        self.check_soon(delay)

    def _schedule(self, failed):
        """The next check: CHECK_EVERY, or after consecutive failed checks 15 min, 30 min, ... BACKOFF_MAX."""
        self._streak = self._streak + 1 if failed else 0
        self._next = self._mono() + (min(CHECK_EVERY * 2 ** (self._streak - 1), BACKOFF_MAX) if failed
                                     else CHECK_EVERY)

    async def _route(self, ctx, req, body):
        if body:
            return 400, {"ok": False, "error": "send an empty JSON object"}, {}
        if self.sink is None:
            return 503, {"ok": False, "error": "album export is not running (photo_export off or setup mode)"}, {}
        if not self._ready(ctx):
            return 409, {"ok": False, "error": "the robot is not finished on the dock"}, {}
        n = await self.check(ctx, force=True)
        return 200, {"ok": self.error is None, "exported": n, "status": self.status()}, {}

    async def check(self, ctx, force=False):
        """One storage check, then a pass when the album changed (or force: only the `used` shortcut is skipped).
        Returns the number of files exported."""
        async with self._lock:
            await asyncio.to_thread(self._sweep)
            reason = self.store.album_halt_reason()
            if reason is not None:  # no album request at all until the owner removes the marker
                self.error = f"halted: {reason}. Check the robot's album, then remove /data/album_halted by hand"
                return 0
            if self._iv is None:  # nothing at all is asked of the robot without it
                self.error = "album_iv not set: album export does nothing"
                return 0
            if openssl_path() is None:
                self.error = "openssl not installed: album export does nothing"
                return 0
            if not self.store.pwd_proven():  # the canary: nothing else album-related is sent before it
                return await self._photo_canary()
            self.last_check, self._asked = self._now(), True
            used, total = memory(await self.robot.call("get_file_memory", {}, CALL_TIMEOUT, INTERNAL))
            if used is None:
                self.error = "get_file_memory reply not understood"
                return 0
            self.used, self.total = used, total
            if used == 0:  # empty album: no key exchange, no conf.json
                self.error = None
                return 0
            if used == self.done_used and not force:
                self.error = None
                return 0
            return await self._pass(ctx, used)

    async def _pass(self, ctx, used):
        self.last_pass, self.last_count, self.skipped, self.parked, self.error = self._now(), 0, 0, 0, None
        if used != self.fails_used:  # the album changed: parked files get their turn again
            self.fails, self.fails_used = {}, used
        try:
            # "album" itself: with photo_export_dir /media it is the first folder there, never created (check_dir)
            await asyncio.to_thread(photo_export.check_dir, self.dir / "album")
            listed = await self._index()
        except Unencrypted:
            return 0  # halted, saved and quarantined by _index
        except Throttled:
            self.error = "conf.json was asked for less than 10 min ago"
            return 0
        except (OSError, AlbumError, Denied, RobotOffline, RobotError) as e:
            self.error = f"conf.json: {e if isinstance(e, AlbumError) else type(e).__name__}"
            log.warning("album export: %s", self.error)
            return 0
        self.guard.issue_album([e["name"] for e in listed])
        todo = [e for e in listed if e["name"] not in self._done]
        self.parked = sum(self.fails.get(e["name"], 0) >= PARK_AFTER for e in todo)
        todo = [e for e in todo if self.fails.get(e["name"], 0) < PARK_AFTER]
        complete = len(todo) <= CAP
        for i, e in enumerate(todo[:CAP]):
            if not self._ready(ctx):
                complete = False
                break
            if i:
                await asyncio.sleep(PAUSE)
            try:
                data = await self._file(e)
            except Throttled:
                self.skipped += 1  # asked 3 times today already: nothing was sent; the pass is not complete
                complete = False
                continue
            except Unencrypted:
                complete = False  # halted, saved and quarantined by _file
                break
            except (OSError, AlbumError, Denied, RobotOffline, RobotError) as err:
                self.fails[e["name"]] = self.fails.get(e["name"], 0) + 1
                self.error = f"{e['name']}: {err if isinstance(err, AlbumError) else type(err).__name__}"
                log.warning("album export: %s; the pass stops here", self.error)
                complete = False
                break
            try:
                await self._save(e, data)
            except OSError as err:
                self.error = f"write: {type(err).__name__}"
                complete = False
                break
            self.fails.pop(e["name"], None)
        if complete:  # parked files do not hold the pass open: they wait for `used` to change
            self.done_used = used
        self._write_state()
        return self.last_count

    async def _photo_canary(self):
        """The photo canary (module docstring), when one is due. Returns the number of files exported."""
        st, rec = self.store, self.store.photo_canary()
        waiting = ("waiting for the pwd canary: press Take photo with the robot on the dock (or photo_export "
                   "fetches an obstacle photo)")
        if rec is None or rec.get("sent") is not None or st.canary_failed():
            self.error = waiting if rec is None or not st.canary_failed() else "the pwd canary failed"
            return 0
        if st.canary_pending():
            self.error = "waiting for the pwd canary: another one is in flight"
            return 0
        t = rec.get("t") if type(rec.get("t")) in (int, float) else 0
        if self._clock() - t < CANARY_AFTER:
            self._due = CANARY_AFTER - (self._clock() - t)
            self.error = "photo canary: waiting for the robot to store the photo"
            return 0
        e = {"name": rec["name"][len(ALBUM_DIR):], "module": "take_photo", "size": None, "timestamp": None}
        self.last_check, self._asked, self.last_count, self.error = self._now(), True, 0, None
        try:
            await asyncio.to_thread(photo_export.check_dir, self.dir / "album")
        except OSError as err:
            self.error = f"photo canary: export folder {type(err).__name__}"
            return 0
        st.photo_canary_update(sent=self._clock())  # a crash from here on never sends it again (guard: once ever)
        try:
            data = await self._file(e, canary=True)
            await self._save(e, data)
        except (OSError, AlbumError, Denied, RobotOffline, RobotError) as err:
            proven = st.pwd_proven()
            if isinstance(err, Denied) and not proven:  # the 4/6 was refused before the publish: a later check
                st.photo_canary_update(sent=None, result=f"not sent: {err}")
                self.error = f"photo canary not sent: {err}"
                return 0
            what = err if isinstance(err, AlbumError) else type(err).__name__
            self.error = f"photo canary {e['name']}: {what}"
            st.photo_canary_update(result=("proven; file not saved: " if proven else "not proven: ") + str(what)[:200])
            log.warning("album export: %s%s", self.error, " (pwd proven)" if proven else "")
            return 0
        st.photo_canary_update(result="proven; saved")
        return self.last_count

    async def _halt(self, reason, arrival=None, keep=None, e=None, obj=None, canary=False):
        """R22: the marker first (canary: /data/pwd_canary_failed too); then the plain data saved (keep: bytes, e:
        its conf.json entry or None for the index) and the arrival moved to quarantine, its pwd forgotten (never
        retried). Nothing is ever deleted."""
        if canary:
            self.store.fail_canary(reason)  # writes the halt marker as well
        else:
            self.store.halt_album(reason)
        self.error = f"halted: {reason}"
        if keep is not None:
            try:
                if e is None:
                    day = datetime.fromtimestamp(self._clock()).strftime("%Y-%m-%d")
                    await asyncio.to_thread(photo_export.check_dir, self.dir / "album")
                    await asyncio.to_thread(_write_new, self.dir / "album" / day, "conf.json", keep)
                else:
                    await self._save(e, keep)
            except OSError as err:
                log.warning("album export: plain copy not saved (%s); it stays in quarantine", type(err).__name__)
        if arrival is not None:
            await asyncio.to_thread(self._keep, arrival, obj, False)

    def _keep(self, arrival, obj, retry):
        """Quarantine an arrival. retry: keep its pwd, so the next pass tries this copy again (once) before asking
        the robot (a failure that may pass: openssl, the file key, a write)."""
        if arrival.parent != self.store.root / QUARANTINE:
            self.store.quarantine(arrival)
        if not retry and obj is not None:
            self.store.upload_pwd_drop(obj)

    def _sweep(self):
        """Uploads of earlier requests (late arrivals, crashes): never deleted. Each goes to quarantine; one that is
        plain, or that its recorded pwd does not open, also halts the export (fail closed). Without a working
        openssl they wait where they are."""
        folder = self.store.uploads / "camera"
        try:
            leftovers = [p for p in folder.iterdir() if ALBUM_OBJECT.fullmatch(p.name) and p.is_file()]
        except OSError:
            return
        for p in sorted(leftovers):
            try:
                raw = p.read_bytes()
            except OSError:
                continue
            pwd = self.store.upload_pwd(p.name)
            opened = False
            if pwd is not None and not is_plain(raw):
                try:
                    ecb_decrypt(raw, pwd)
                    opened = True
                except OpensslUnavailable:
                    return
                except AlbumError:
                    pass
            if not opened:
                self.store.halt_album(f"leftover upload {p.name} is " + ("plain" if is_plain(raw) else
                                                                         "not openable with its pwd"))
            self.store.quarantine(p)  # an opened file keeps its pwd: a later pass of it uses this copy once
            if not opened or p.name.endswith(".json"):  # a late index is stale: never reused
                self.store.upload_pwd_drop(p.name)

    async def _fetch(self, path, ext):
        """One keep-original copy of path: a quarantined one whose pwd is kept (used once), else a new upload.
        Returns (the bytes as they arrived, the file, the pwd, the object); the file stays on disk: the caller
        unlinks it on success and quarantines it otherwise."""
        kept = await asyncio.to_thread(self.store.quarantined_upload, path)
        if kept is not None:
            file, obj, pwd = kept
            log.info("album export: %s from its quarantined copy", path)
            await asyncio.to_thread(self.store.upload_pwd_drop, obj)  # one retry only
            return await asyncio.to_thread(file.read_bytes), file, pwd, None
        pwd = secrets.token_hex(16)
        if not ALBUM_PWD.fullmatch(pwd):  # R22: an empty pwd on an album path deletes the robot's file
            raise AlbumError("refusing an album request without a pwd")
        obj = f"album_{uuid.uuid4().hex}.{ext}"
        value = json.dumps({"name": path, "object": obj, "pwd": pwd}, separators=(",", ":"))
        arrival = self.store.resolve_upload(f"camera/{obj}")  # /upload/camera/<object>, as photos.py
        self.store.upload_pwd_set(obj, pwd, path)  # on disk before the send (_sweep opens late arrivals with it)
        log.info("album export: requesting %s", path)
        try:
            result = await self.robot.call("action", {"siid": 4, "aiid": 6, "in": [{"piid": 10, "value": value}]},
                                           CALL_TIMEOUT, INTERNAL)
        except TimeoutError:
            result = None  # sent: the robot may still upload
        except Denied:
            self.store.upload_pwd_drop(obj)  # never published
            raise
        # RobotOffline / RobotError: the publish may have reached the robot; the pwd stays for a late arrival
        if isinstance(result, dict) and result.get("code", 0) != 0:
            self.store.upload_pwd_drop(obj)
            raise AlbumError(f"robot refused the upload, code {result.get('code')!r:.16}")
        start = self._mono()
        while not arrival.is_file():
            if self._mono() - start > WAIT:
                raise AlbumError("no upload arrived")  # its pwd stays recorded: a late arrival is swept
            await asyncio.sleep(POLL)
        return await asyncio.to_thread(arrival.read_bytes), arrival, pwd, obj

    def _done_with(self, arrival, obj):
        arrival.unlink(missing_ok=True)
        if obj is not None:
            self.store.upload_pwd_drop(obj)

    async def _index(self):
        """conf.json's entries. Plain JSON (any) halts: the export folder and quarantine keep it."""
        raw, arrival, pwd, obj = await self._fetch(ALBUM_INDEX, "json")
        if is_plain(raw):
            await self._halt("conf.json arrived without the pwd encryption", arrival, raw, obj=obj)
            raise Unencrypted("conf.json")
        try:
            layer = await asyncio.to_thread(ecb_decrypt, raw, pwd)
        except OpensslUnavailable:
            await asyncio.to_thread(self._keep, arrival, obj, False)  # an index is never reused: asked again
            raise
        except AlbumError:
            await self._halt("conf.json did not open with its pwd (no pwd layer?)", arrival, obj=obj)
            raise Unencrypted("conf.json") from None
        listed = entries(layer)
        if listed is None:
            await asyncio.to_thread(self._keep, arrival, obj, False)
            raise AlbumError("conf.json is not a JSON list")
        await asyncio.to_thread(self._done_with, arrival, obj)
        return listed

    async def _file(self, e, canary=False):
        """The plain bytes of one album file. The pwd layer is checked on its own first (before any file key).
        canary: the photo canary; a failed check also ends the canary, and a passed one writes the proof."""
        name = e["name"]
        ext = name.rsplit(".", 1)[1]
        raw, arrival, pwd, obj = await self._fetch(ALBUM_DIR + name, ext)
        if is_plain(raw):
            await self._halt(f"{name} arrived without the pwd encryption", arrival,
                             raw if raw.startswith(MAGIC[ext]) else None, e, obj, canary)
            raise Unencrypted(name)
        try:
            layer = await asyncio.to_thread(ecb_decrypt, raw, pwd)
        except OpensslUnavailable:
            await asyncio.to_thread(self._keep, arrival, obj, True)
            raise
        except AlbumError:
            await self._halt(f"{name} did not open with its pwd (no pwd layer?)", arrival, obj=obj, canary=canary)
            raise Unencrypted(name) from None
        plain = layer.startswith(MAGIC[ext])
        if canary:
            # an ECB copy of a CBC file is the file plus one full block of padding; anything else may be chance
            if not plain and not (len(raw) - len(layer) == 16 and len(layer) % 16 == 0 and layer):
                await self._halt(f"{name} opened with its pwd but not as a whole padded copy (chance?)", arrival,
                                 obj=obj, canary=True)
                raise Unencrypted(name)
            await asyncio.to_thread(self.store.prove_pwd)
            if not self.store.pwd_proven():  # unknown firmware: prove_pwd recorded nothing
                await asyncio.to_thread(self._keep, arrival, obj, True)
                raise AlbumError("the pwd proof was not recorded (firmware unknown)")
        if plain:  # not encrypted at rest (the robot had no file key then)
            await asyncio.to_thread(self._done_with, arrival, obj)
            return layer
        try:
            key = await self._file_key()
            for d in (layer, raw):
                try:
                    plain = await asyncio.to_thread(cbc_decrypt, d, key, self._iv)
                except OpensslUnavailable:
                    raise
                except AlbumError:
                    continue
                if plain.startswith(MAGIC[ext]):
                    if d is raw:  # the ECB step passed by chance (about 1 in 256): no pwd layer after all
                        await self._halt(f"{name} arrived without the pwd encryption", arrival, plain, e, obj)
                        raise Unencrypted(name)
                    await asyncio.to_thread(self._done_with, arrival, obj)
                    return plain
            raise AlbumError("not a JPEG or GIF after decryption")
        except Unencrypted:
            raise
        except Exception:
            await asyncio.to_thread(self._keep, arrival, obj, True)  # the next pass retries this copy once
            raise

    async def _file_key(self):
        """The album file key: from /data, else from the stored sealed reply, else once from the robot via 14/1
        (the guard allows one a day, 3 in all). The reply is stored (0600) before it is decrypted, and a local
        decrypt failure never leads to a new 14/1."""
        if self._key is None:
            try:
                raw = (self.store.root / FILE_KEY).read_bytes()
            except OSError:
                raw = b""
            self._key = raw.decode() if KEY_TEXT.fullmatch(raw) else None
        if self._key is not None:
            return self._key
        key_file, reply = self.store.root / RSA_KEY, self.store.root / KEY_REPLY
        if not reply.is_file():
            if not key_file.is_file():
                self.store.write_atomic(RSA_KEY, await asyncio.to_thread(new_rsa_key))  # mkstemp: 0600
            pub = await asyncio.to_thread(public_b64, key_file)
            log.info("album export: asking the robot for the album file key (14/1)")
            result = await self.robot.call("action", {"siid": KEY_EXCHANGE[0], "aiid": KEY_EXCHANGE[1],
                                                      "in": [{"piid": KEY_PIID, "value": pub}]}, CALL_TIMEOUT, INTERNAL)
            out = result.get("out") if isinstance(result, dict) and result.get("code", 0) == 0 else None
            value = out[0].get("value") if isinstance(out, list) and out and isinstance(out[0], dict) else None
            if not isinstance(value, str) or not value:
                raise AlbumError("the robot sent no file key (14/1)")
            try:
                sealed = base64.b64decode(value.replace("-", "+").replace("_", "/") + "=" * (-len(value) % 4),
                                          validate=True)
            except ValueError:
                raise AlbumError("the file key reply is not base64") from None
            self.store.write_atomic(KEY_REPLY, sealed)  # 0600, before any decrypt
        elif not key_file.is_file():
            raise AlbumError(f"/data/{KEY_REPLY} is stored but /data/{RSA_KEY} is missing")
        try:
            plain = await asyncio.to_thread(rsa_decrypt, key_file, reply.read_bytes())
        except AlbumError:
            raise AlbumError(f"the stored file key reply does not decrypt (kept in /data/{KEY_REPLY})") from None
        if not KEY_TEXT.fullmatch(plain):
            raise AlbumError(f"the decrypted file key is not 16 printable characters (kept in /data/{KEY_REPLY})")
        self.store.write_atomic(FILE_KEY, plain)  # 0600; never logged
        self._key = plain.decode()
        return self._key

    async def _save(self, e, data):
        now = datetime.fromtimestamp(self._clock()).astimezone()
        sidecar = {"event_type": "album", "module": e["module"], "size": e["size"], "robot_timestamp": e["timestamp"],
                   "robot_path": ALBUM_DIR + e["name"], "exported_at": now.isoformat(timespec="seconds")}
        # before each write: a share unmounted mid-pass stops here instead of filling the local disk
        await asyncio.to_thread(photo_export.check_dir, self.dir / "album")
        folder = self.dir / "album" / (_day(e) or now.strftime("%Y-%m-%d"))
        target = await asyncio.to_thread(_write_new, folder, e["name"], data, sidecar)
        sidecar["file"] = str(target.relative_to(self.dir))
        self.exported = (self.exported + [e["name"]])[-STATE_MAX:]
        self._done.add(e["name"])
        self.last_count += 1
        log.info("album export: %s saved", sidecar["file"])
        if self.sink is not None:
            if e["name"].endswith(".jpg"):
                self.sink.last = (data, sidecar)  # the "Last photo" image is a JPEG
            self.sink.events.append(sidecar)
        self._write_state()

    def _write_state(self):
        old = self.store.read_json(STATE) if (self.store.root / STATE).exists() else {}
        if not isinstance(old, dict):
            return  # never rewrite a state that does not parse: that would clear its halt (store.album_halted)
        state = {"exported": self.exported, "used": self.done_used, "fails": self.fails, "fails_used": self.fails_used}
        if "halted" in old:  # store.halt_album's second path: only the owner removes it
            state["halted"] = old["halted"]
        try:
            self.store.write_atomic(STATE, json.dumps(state).encode())
        except OSError as e:
            self.error = f"state: {type(e).__name__}"
