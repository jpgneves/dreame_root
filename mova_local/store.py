"""All /data file access: one root, atomic writes, contained upload paths."""
import fcntl
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path

LEDGER = "ai_image_requests.txt"
EVENTS = "events.jsonl"
KV = "kv.json"
DID_FILE = "device_id"
EVENTS_CAP = 2000

# Object names are data from the robot: strict charset first, then resolve() (R5).
_OBJECT_CHARS = re.compile(r"[A-Za-z0-9._/-]+")
_DID = re.compile(r"[0-9]+")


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


# One lock for every Store in the process (flock covers other processes); the file is re-read on each add.
_LEDGER_LOCK = threading.Lock()


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.uploads = self.root / "uploads"
        self._kv_lock = threading.Lock()
        self._events_lock = threading.Lock()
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
