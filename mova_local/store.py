"""All /data file access: one root, atomic writes, contained upload paths."""
import fcntl
import json
import logging
import os
import re
import tempfile
import threading
import time
from pathlib import Path

LEDGER = "ai_image_requests.txt"
ALBUM_LOG = "album_requests.jsonl"  # R22: every album 4/6 request (time, name, object)
KEY_LOG = "album_key_requests.jsonl"  # R22: every 14/1 sent (time); removed by hand to allow more than KEY_TOTAL
ALBUM_STATE = "album_export.json"  # album.py's state; one that exists but does not parse counts as halted
ALBUM_HALTED = "album_halted"  # R22: exists = album export halted; only the owner removes it, by hand
PWD_PROVEN = "pwd_proven"  # R22: a photo fetched with a pwd came back ECB-encrypted (holds the firmware version)
CANARY_FAILED = "pwd_canary_failed"  # R22: the canary photo came back neither plain nor decryptable; no more pwds
CANARY_PENDING = 86400.0  # s a canary photo request counts as in flight (one at a time)
# R22 photo canary: the album file a Take photo made ({name, fw, t, sent, result}); written by guard.issue_photo_canary
PHOTO_CANARY = "photo_canary.json"
TRACKED_PARTS = "tracked_parts"  # station parts this robot counts (issue #3); one name per line
_PART = re.compile(r"[a-z][a-z_]{0,40}")
LAST_FIRMWARE = "last_firmware"  # the robot's last reported firmware, used after a restart until it reports again
PHOTO_CANARY_NAME = re.compile(r"/data/fileManage/[0-9]{17}\.jpg")
UPLOAD_PWDS = "secrets/upload_pwds.json"  # object -> pwd of the 4/6 sent with one, until it arrives (0600)
UPLOAD_PWDS_MAX = 1000
QUARANTINE = "album_quarantine"  # uploads kept after a failure or unexpected content (0700), never deleted on use
QUARANTINE_FILES, QUARANTINE_BYTES = 50, 200 * 1024 * 1024  # oldest dropped beyond either
EVENTS = "events.jsonl"
KV = "kv.json"
DID_FILE = "device_id"
EVENTS_CAP = 2000

# Object names are data from the robot: strict charset first, then resolve() (R5).
_OBJECT_CHARS = re.compile(r"[A-Za-z0-9._/-]+")
_DID = re.compile(r"-?[0-9]+")  # a DID can be negative (issue #1)

log = logging.getLogger(__name__)


def _fsync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _append_line(file, line: bytes, accept=None):
    """Append one line under an exclusive flock, fsync it, and fsync the directory when the file is new.

    accept(existing_bytes) runs under the same lock; returning False skips the append. A torn last
    line (crash mid-write) is closed with a newline first.
    """
    file.parent.mkdir(parents=True, exist_ok=True)
    created = not file.exists()
    with open(file, "a+b") as f:
        fcntl.flock(f, fcntl.LOCK_EX)  # released when the file closes; guards other processes too
        f.seek(0)
        existing = f.read()
        if accept is not None and not accept(existing):
            return False
        lead = b"\n" if existing and not existing.endswith(b"\n") else b""
        f.write(lead + line + b"\n")
        f.flush()
        os.fsync(f.fileno())
    if created:
        _fsync_dir(file.parent)
    return True


# A ledger line is a robot path, with or without the leading slash (a copied reference ledger may lack it).
_LEDGER_LINE = re.compile(r"/?data/[^\x00]+")


def _ledger_key(path):
    # Same key on write and on read-back.
    return path.strip().lstrip("/")


def _ledger_keys(raw: bytes):
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("ledger file is not valid UTF-8; fix or move it before starting") from None
    keys = set()
    for n, line in enumerate(text.split("\n"), 1):
        if line.strip():
            if not _LEDGER_LINE.fullmatch(line.strip()):
                raise ValueError(f"ledger line {n} is not a /data path; fix or move the ledger file")
            keys.add(_ledger_key(line))
    return keys


def _strict_lines(raw: bytes, valid):
    """R22 logs: (entries, bytes to keep). Only a torn LAST line (no newline yet: a crash mid-append, never published
    since the append comes first) is tolerated, and cut off; any other malformed line raises ValueError."""
    *lines, tail = raw.split(b"\n")
    entries = []
    for n, line in enumerate(lines, 1):
        try:
            e = json.loads(line)
        except (ValueError, RecursionError):
            e = None
        if not valid(e):
            raise ValueError(f"log line {n} is malformed; fix or move the file")
        entries.append(e)
    if tail:
        try:
            e = json.loads(tail)
        except (ValueError, RecursionError):
            e = None
        if not valid(e):
            return entries, len(raw) - len(tail)
        entries.append(e)
    return entries, len(raw)


def _append_strict(file, line: bytes, valid, accept):
    """Append one line to a strict R22 log under an exclusive flock when accept(entries) is True; fsynced."""
    file.parent.mkdir(parents=True, exist_ok=True)
    created = not file.exists()
    with open(file, "a+b") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        raw = f.read()
        entries, keep = _strict_lines(raw, valid)
        if not accept(entries):
            return False
        if keep < len(raw):
            f.truncate(keep)  # the torn tail only
        lead = b"\n" if keep and not raw[:keep].endswith(b"\n") else b""
        f.write(lead + line + b"\n")
        f.flush()
        os.fsync(f.fileno())
    if created:
        _fsync_dir(file.parent)
    return True


def _album_entry(e):
    return isinstance(e, dict) and type(e.get("t")) in (int, float) and isinstance(e.get("name"), str) \
        and isinstance(e.get("object"), str)


def _key_entry(e):
    return isinstance(e, dict) and type(e.get("t")) in (int, float)


# One lock for every Store in the process (flock covers other processes); the file is re-read on each add.
_LEDGER_LOCK = threading.Lock()


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.uploads = self.root / "uploads"
        self._kv_lock = threading.Lock()
        self._events_lock = threading.Lock()
        self._pwd_lock = threading.Lock()
        self._album_halted = False  # R22: set when the halt marker could not be written; refuses album requests
        # Set by __main__ (R22): album_export on with an album_iv, and the robot's firmware version (dev_start).
        self.album_enabled = False
        self.firmware = lambda: None
        ledger = self.root / LEDGER
        if ledger.exists():
            _ledger_keys(ledger.read_bytes())  # refuse to start on a corrupt ledger

    def write_atomic(self, name, data: bytes):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, target)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        _fsync_dir(target.parent)

    def resolve_upload(self, obj):
        if not isinstance(obj, str) or not _OBJECT_CHARS.fullmatch(obj) or obj.startswith("/"):
            raise ValueError("upload object name rejected")
        parts = [p for p in obj.split("/") if p]  # PROTOCOL §5: collapse the double slash on disk only
        if not parts or any(p in (".", "..") for p in parts):
            raise ValueError("upload object name rejected")
        base = self.uploads.resolve()
        path = base.joinpath(*parts).resolve()
        if path == base or not path.is_relative_to(base):
            raise ValueError("upload object name rejected")
        return path

    def ledger_add(self, path) -> bool:
        """Record a 4/6 name. True only the first time ever, and only once it is on disk (R3)."""
        if not isinstance(path, str) or any(c in path for c in "\r\n\x00") or not _LEDGER_LINE.fullmatch(path.strip()):
            raise ValueError("ledger path rejected")
        key = _ledger_key(path)
        with _LEDGER_LOCK:
            return _append_line(self.root / LEDGER, path.encode(), accept=lambda raw: key not in _ledger_keys(raw))

    def album_request_add(self, entry: dict, accept) -> bool:
        """R22: append one album 4/6 request ({"t", "name", "object"}, never the pwd) when accept(entries) is True,
        under the ledger lock and fsynced, before the publish. A torn last line is cut off; any other malformed line
        raises ValueError (the guard then denies every album request)."""
        # shortcut: the log is never pruned (about 100 bytes a request, a few hundred a day at most); prune it if
        # it ever gets large
        with _LEDGER_LOCK:
            return _append_strict(self.root / ALBUM_LOG, json.dumps(entry, separators=(",", ":")).encode(),
                                  _album_entry, accept)

    def key_request_add(self, t, accept) -> bool:
        """R22: append one 14/1 ({"t"}) when accept(entries) is True, as album_request_add."""
        with _LEDGER_LOCK:
            return _append_strict(self.root / KEY_LOG, json.dumps({"t": t}).encode(), _key_entry, accept)

    # ---- R22 album safety state ----

    def album_halt_reason(self):
        """Why the album export is halted, or None. Fails closed: an unreadable marker or state counts as halted."""
        try:
            if os.path.lexists(self.root / ALBUM_HALTED):
                try:
                    text = (self.root / ALBUM_HALTED).read_bytes()[:300].decode("utf-8", "replace").strip()
                except OSError:
                    text = ""
                return text or "halted"
            if (self.root / ALBUM_STATE).exists():
                state = self.read_json(ALBUM_STATE)
                if not isinstance(state, dict):
                    return f"/data/{ALBUM_STATE} does not parse"
                if "halted" in state:  # written there when the marker could not be (halt_album)
                    return str(state["halted"])[:300] or "halted"
        except OSError:
            return "album state not readable"
        if self._album_halted:
            return "halted (the halt marker could not be written)"
        return None

    def album_halted(self) -> bool:
        return self.album_halt_reason() is not None

    def halt_album(self, reason):
        """R22: write /data/album_halted (fsynced) before anything else; if that fails, stay halted in memory (the
        guard refuses every album request). Only removing the file by hand clears it."""
        self._album_halted = True  # until the marker is on disk
        try:
            self.write_atomic(ALBUM_HALTED, reason.encode()[:300] + b"\n")
            self._album_halted = False  # the marker holds it now; removing it by hand resumes
        except OSError as e:
            log.error("album halt marker not written (%s); trying /data/%s", type(e).__name__, ALBUM_STATE)
            try:  # the second path: a "halted" key in the state (a state that does not parse is halted already)
                state = self.read_json(ALBUM_STATE) if (self.root / ALBUM_STATE).exists() else {}
                if isinstance(state, dict):
                    self.write_atomic(ALBUM_STATE, json.dumps({**state, "halted": reason[:300]}).encode())
            except OSError as e2:
                log.error("album halt not written anywhere (%s): album requests stay refused until restart only",
                          type(e2).__name__)
        log.warning("album export halted: %s. Check the robot's album, then remove /data/%s by hand", reason,
                    ALBUM_HALTED)

    def last_firmware(self):
        try:
            fw = (self.root / LAST_FIRMWARE).read_text().strip()
        except (OSError, UnicodeDecodeError):
            return None
        return fw[:64] if fw and "\n" not in fw else None

    def tracked_parts(self):
        """Station parts ever seen above 0 % or 0 h (station.maintenance_items)."""
        try:
            names = (self.root / TRACKED_PARTS).read_text().split()
        except (OSError, UnicodeDecodeError):
            return set()
        return {n for n in names if _PART.fullmatch(n)}

    def remember_tracked_parts(self, parts):
        new = self.tracked_parts() | {p for p in parts if isinstance(p, str) and _PART.fullmatch(p)}
        if new != self.tracked_parts():
            self.write_atomic(TRACKED_PARTS, ("\n".join(sorted(new)) + "\n").encode())

    def remember_firmware(self, fw):
        if isinstance(fw, str) and fw and "\n" not in fw and fw != self.last_firmware():
            self.write_atomic(LAST_FIRMWARE, fw.encode() + b"\n")

    def pwd_proven(self) -> bool:
        """The canary passed on the firmware the robot reports now (another version: not proven)."""
        fw = self.firmware()
        try:
            return isinstance(fw, str) and bool(fw) and (self.root / PWD_PROVEN).read_text().strip() == fw
        except (OSError, UnicodeDecodeError):
            return False

    def prove_pwd(self):
        fw = self.firmware()
        if not isinstance(fw, str) or not fw or "\n" in fw:
            log.warning("pwd canary: a photo came back encrypted, but the firmware version is unknown; not recorded")
            return
        if not self.pwd_proven():
            self.write_atomic(PWD_PROVEN, fw.encode() + b"\n")
            log.info("pwd canary: a photo fetched with a pwd came back encrypted (firmware %s)", fw)

    def canary_failed(self) -> bool:
        return os.path.lexists(self.root / CANARY_FAILED)

    def fail_canary(self, reason):
        """R22: no more pwds on photos, and the album halts. Both markers are removed by hand only."""
        try:
            self.write_atomic(CANARY_FAILED, reason.encode()[:300] + b"\n")
        except OSError as e:
            log.error("pwd canary marker not written (%s)", type(e).__name__)
        self.halt_album(reason)

    def canary_pending(self, now=None, exclude=None) -> bool:
        """A canary 4/6 (an obstacle photo, or the photo canary's album file) with a pwd sent less than
        CANARY_PENDING ago whose upload has not been taken yet. exclude: the object of the request being checked."""
        now = time.time() if now is None else now
        photo = (self.photo_canary() or {}).get("name")
        return any(k != exclude and isinstance(e, dict) and (k.startswith("aiimg_") or e.get("name") == photo)
                   and type(e.get("t")) in (int, float) and now - e["t"] < CANARY_PENDING
                   for k, e in self._pwds().items())

    def photo_canary(self):
        """The photo canary record, or None (missing, or a name not of the Take photo form)."""
        d = self.read_json(PHOTO_CANARY)
        ok = isinstance(d, dict) and isinstance(d.get("name"), str) and PHOTO_CANARY_NAME.fullmatch(d["name"])
        return d if ok else None

    def photo_canary_offer(self, name, fw, t) -> bool:
        """Record a new candidate unless the current one was sent less than CANARY_PENDING ago and has no result yet
        (one outstanding; a crash mid-wait frees it after that)."""
        if not PHOTO_CANARY_NAME.fullmatch(name):
            raise ValueError("not a Take photo album name")
        old = self.photo_canary()
        sent = old.get("sent") if old is not None else None
        if type(sent) in (int, float) and old.get("result") is None and t - sent < CANARY_PENDING:
            return False
        self.write_atomic(PHOTO_CANARY, json.dumps({"name": name, "fw": fw, "t": t, "sent": None,
                                                    "result": None}).encode())
        return True

    def photo_canary_update(self, **fields):
        old = self.photo_canary()
        if old is not None:
            self.write_atomic(PHOTO_CANARY, json.dumps({**old, **fields}).encode())

    # ---- pwds of uploads in flight (never logged) ----

    def _pwds(self):
        d = self.read_json(UPLOAD_PWDS)
        return d if isinstance(d, dict) else {}

    def upload_pwd(self, obj):
        e = self._pwds().get(obj)
        p = e.get("pwd") if isinstance(e, dict) else e
        return p if isinstance(p, str) else None

    def upload_pwd_set(self, obj, pwd, name=None) -> bool:
        """Recorded (0600, fsynced) before the 4/6 is sent, so a late or leftover arrival can still be opened. Never
        replaces an entry: False (nothing written) when obj already has one. name: the robot path asked for."""
        with self._pwd_lock:
            d = self._pwds()
            if obj in d:
                return False
            d[obj] = {"pwd": pwd, "t": time.time(), "name": name}
            self.write_atomic(UPLOAD_PWDS, json.dumps(dict(list(d.items())[-UPLOAD_PWDS_MAX:])).encode())
            return True

    def quarantined_upload(self, name):
        """(file, object, pwd) of the newest quarantined upload of robot path `name` whose pwd is still recorded
        (a fetch that failed for a passing reason), or None."""
        d = self._pwds()
        try:
            files = sorted((self.root / QUARANTINE).iterdir(), reverse=True)
        except OSError:
            return None
        for f in files:
            obj = f.name.split("_", 1)[-1]
            e = d.get(obj)
            if isinstance(e, dict) and e.get("name") == name and isinstance(e.get("pwd"), str) and f.is_file():
                return f, obj, e["pwd"]
        return None

    def upload_pwd_drop(self, obj):
        with self._pwd_lock:
            d = self._pwds()
            if d.pop(obj, None) is not None:
                self.write_atomic(UPLOAD_PWDS, json.dumps(d).encode())

    def quarantine(self, path):
        """Move an upload into /data/album_quarantine/ (0700) instead of deleting it; keeps the newest
        QUARANTINE_FILES and QUARANTINE_BYTES. Returns the new path, or None (then the file stays where it was)."""
        folder = self.root / QUARANTINE
        try:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(folder, 0o700)
            target = folder / f"{time.time_ns()}_{Path(path).name}"
            os.replace(path, target)
            _fsync_dir(folder)
        except OSError as e:
            log.error("upload %s not quarantined (%s); left in place", Path(path).name, type(e).__name__)
            return None
        log.warning("upload kept in /data/%s/%s", QUARANTINE, target.name)
        try:
            files = sorted((p for p in folder.iterdir() if p.is_file()), key=lambda p: p.name)
            sizes = {p: p.stat().st_size for p in files}
            while files[0] != target and (len(files) > QUARANTINE_FILES or sum(sizes.values()) > QUARANTINE_BYTES):
                old = files.pop(0)
                old.unlink(missing_ok=True)
                sizes.pop(old)
        except OSError:
            pass
        return target

    def ledger_has(self, path) -> bool:
        """True when the path was ever requested (R3), with or without its leading slash. Read only."""
        file = self.root / LEDGER
        return isinstance(path, str) and file.exists() and _ledger_key(path) in _ledger_keys(file.read_bytes())

    def ledger_import(self, file) -> int:
        """Merge another setup's ledger into ours (R3). Raises on a missing or malformed file. Returns lines added."""
        raw = Path(file).read_bytes()
        _ledger_keys(raw)  # validates every line first: nothing is merged from a bad file
        return sum(self.ledger_add(line.strip()) for line in raw.decode("utf-8").split("\n") if line.strip())

    def append_event(self, siid, eiid, arguments, t=None):
        event = {"t": int(time.time()) if t is None else t, "siid": siid, "eiid": eiid, "arguments": arguments}
        file = self.root / EVENTS
        with self._events_lock:
            _append_line(file, json.dumps(event, separators=(",", ":")).encode())
            lines = file.read_bytes().splitlines()
            if len(lines) > EVENTS_CAP:
                self.write_atomic(EVENTS, b"\n".join(lines[-EVENTS_CAP:]) + b"\n")

    def read_events(self, limit=None, siid=None, eiid=None, since=None):
        """Newest first. Filters (siid/eiid compared as strings, t >= since) apply before limit.

        An event identical to an earlier one (same siid, eiid, arguments) is a robot resend: only the first
        copy counts (observed fw 4.3.9: unacked events are resent every 30 s, and an ack can be lost on restart)."""
        file = self.root / EVENTS
        if not file.exists() or (limit is not None and limit <= 0):
            return []
        first = {}
        for raw in file.read_bytes().splitlines():
            try:
                ev = json.loads(raw)
            except ValueError:
                continue  # torn line from a crash mid-append
            if not isinstance(ev, dict):
                continue
            if siid is not None and str(ev.get("siid")) != str(siid):
                continue
            if eiid is not None and str(ev.get("eiid")) != str(eiid):
                continue
            key = json.dumps([ev.get("siid"), ev.get("eiid"), ev.get("arguments")], sort_keys=True, default=str)
            first.setdefault(key, ev)
        out = [ev for ev in reversed(first.values()) if since is None or ev.get("t", 0) >= since]
        return out if limit is None else out[:limit]

    def _kv(self):
        file = self.root / KV
        # A corrupt file raises rather than being replaced by {} on the next write.
        return json.loads(file.read_text()) if file.exists() else {}

    def kv_get(self, key, default=None):
        with self._kv_lock:
            return self._kv().get(key, default)

    def kv_all(self):
        with self._kv_lock:
            return self._kv()

    def kv_set(self, updates: dict, max_keys=None):
        """Merge and write atomically. False (nothing written) when the result would exceed max_keys."""
        with self._kv_lock:
            data = self._kv()
            data.update(updates)
            if max_keys is not None and len(data) > max_keys:
                return False
            self.write_atomic(KV, json.dumps(data, ensure_ascii=False).encode())
            return True

    def did(self):
        file = self.root / DID_FILE
        value = file.read_text().strip() if file.exists() else ""
        return value if _DID.fullmatch(value) else None

    def set_did(self, did):
        if not isinstance(did, str) or not _DID.fullmatch(did):
            raise ValueError("device id must be decimal digits")  # R7: never "unknown"
        self.write_atomic(DID_FILE, did.encode())

    def read_json(self, name):
        """Parsed JSON of a file under the root, or None when it is missing or unreadable. Never logs the content."""
        try:
            return json.loads((self.root / name).read_bytes())
        except (OSError, ValueError, RecursionError):
            return None
