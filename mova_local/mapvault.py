"""Map vault (PHASE2 §B3): copies of the robot's recovery uploads, kept on our side, and the backup wait.

Layout: <data>/mapvault/<map id>/<UTC>-<sha256[:8]>[.list], never overwritten (os.link refuses an existing name).
- `.list`: a copy of the recovery list (upload /8, a JSON list of {"id", "info": [{"objname", ...}]}), one copy in
  the folder of every map id it names.
- no suffix: a recovery archive, i.e. a stored upload whose object name is an `objname` of the newest list.
  Which object name the robot gives an archive is [unpinned] until Q2; nothing here assumes one.
- `<name>.saved9`: a copy of upload /9 taken when a backup before an edit (or a manual backup) succeeded. Its
  archive is "kept": pruning never removes it. Otherwise each map keeps its newest KEEP lists and KEEP archives.

The same bytes are stored once per map (the existing name is reused). A new upload of an archive (new file time)
is still a new arrival, so a backup of an unchanged map proves itself.

Restore serving: issue(map id, name) allows GET/HEAD of /mapvault/<map id>-<name> on the upload port for
ISSUE_TTL seconds; uploads.Uploads serves it to device_ip only, by exact issued name (served_file()).

Wiring for slice W (one Vault, shared):
    vault = mapvault.Vault(store)
    uploads.Uploads(store, cfg.device_ip, vault=vault)
    mapedit.MapEdit(guard, store, vault, ...)   (see mapedit.py)
"""
import asyncio
import hashlib
import logging
import os
import re
import tempfile
import time

from . import mapdata

log = logging.getLogger(__name__)

VAULT = "mapvault"
KEEP = 20
ISSUE_TTL = 300.0  # inferred: the robot fetches soon after 6.10; long enough for a slow download to start
BACKUP_WAIT = 60.0
STEP = 2.0
FRESH_SLACK = 1.0  # s: file times can trail time.time() by a clock tick
LIST_SUFFIX, SNAPSHOT_SUFFIX = ".list", ".saved9"
MAP_PREFIX = "/iot/tmp/000000/"
RECOVERY_LIST = "8"  # PROTOCOL §7: upload /8 is the recovery list
BACKUP_STATUS = (6, 14)  # 2 running, 3 success, 4 fail [T dreame/types.py:986-993]
ENTRY = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}(\.list)?")


class BackupFailed(Exception):
    pass


def _map_id(v):
    """A map id as stored by the robot (int or decimal str) -> int, else None."""
    if type(v) is str and v.isdigit() and len(v) <= 10:
        v = int(v)
    return v if type(v) is int and 0 <= v < 2 ** 31 else None


class Vault:
    def __init__(self, store, clock=time.monotonic, now=time.time):
        self.store, self.root, self._clock, self._now = store, store.root / VAULT, clock, now
        self._issued = {}  # served name -> (path, deadline)
        self.arrivals = []  # (seq, map id, entry name, upload mtime_ns), one per archive upload seen
        self._list = self._newest_list()
        self._seen = {k for k in (self._stat(o) for _, o in self._list) if k}  # a restart sees no old arrivals

    # ---- copies ----

    def on_upload(self, prefix, obj, path):
        """Called (in a thread) after every stored upload. Never raises for robot data; disk errors do raise."""
        if prefix == MAP_PREFIX and obj.rsplit("/", 1)[-1] == RECOVERY_LIST:
            data = path.read_bytes()
            entries = mapdata.recovery_maps(data)
            ids = {_map_id(i) for i in (self._ids(data) or [])} - {None}
            for map_id in sorted(ids):
                self._copy(data, map_id, LIST_SUFFIX)
            self._list = [(m, e["objname"]) for e in entries if (m := _map_id(e["map_id"])) is not None
                          and isinstance(e["objname"], str)]
        for map_id, objname in self._list:
            key = self._stat(objname)
            if key is None or key in self._seen:
                continue
            self._seen.add(key)
            name = self._copy(self.store.resolve_upload(objname).read_bytes(), map_id, "")
            self.arrivals.append((len(self.arrivals) + 1, map_id, name, key[1]))
            log.info("map vault: archive for map %d stored as %s", map_id, name)  # names only (Q2)

    @staticmethod
    def _ids(data):
        doc = mapdata._load(data)
        return [i.get("id") for i in doc if isinstance(i, dict)] if isinstance(doc, list) else None

    def _stat(self, objname):
        try:
            p = self.store.resolve_upload(objname)
            st = p.stat()
        except (ValueError, OSError):
            return None
        return (str(p), st.st_mtime_ns, st.st_size)

    def _newest_list(self):
        lists = sorted(self.root.glob(f"*/*{LIST_SUFFIX}"), key=lambda p: p.name) if self.root.exists() else []
        if not lists:
            return []
        return [(m, e["objname"]) for e in mapdata.recovery_maps(lists[-1].read_bytes())
                if (m := _map_id(e["map_id"])) is not None and isinstance(e["objname"], str)]

    def _copy(self, data, map_id, suffix):
        folder = self.root / str(map_id)
        folder.mkdir(parents=True, exist_ok=True)
        sha = hashlib.sha256(data).hexdigest()[:8]
        same = sorted(folder.glob(f"*-{sha}{suffix}"))
        if same:
            return same[0].name
        name = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(self._now())) + f"-{sha}{suffix}"
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            try:
                os.link(tmp, folder / name)  # never replaces an existing file
            except FileExistsError:
                pass
        finally:
            os.unlink(tmp)
        self._prune(folder, suffix)
        return name

    def _prune(self, folder, suffix):
        issued = {path for path, _ in self._issued.values()}  # an archive chosen for a restore stays
        names = sorted(p.name for p in folder.iterdir() if ENTRY.fullmatch(p.name)
                       and p.name.endswith(LIST_SUFFIX) == bool(suffix) and p not in issued
                       and not (folder / (p.name + SNAPSHOT_SUFFIX)).exists())
        for old in names[:-KEEP]:
            (folder / old).unlink(missing_ok=True)

    def entries(self, map_id=None):
        """Newest first: {"map_id", "name", "kind": "archive" | "list", "time", "size", "kept"}."""
        out = []
        for folder in self.root.iterdir() if self.root.exists() else ():
            m = _map_id(folder.name)
            if m is None or (map_id is not None and m != map_id):
                continue
            for p in folder.iterdir():
                if ENTRY.fullmatch(p.name):
                    out.append({"map_id": m, "name": p.name, "kind": "list" if p.name.endswith(LIST_SUFFIX)
                                else "archive", "time": p.name[:16], "size": p.stat().st_size,
                                "kept": (folder / (p.name + SNAPSHOT_SUFFIX)).exists()})
        return sorted(out, key=lambda e: e["name"], reverse=True)

    def pin(self, map_id, name, snapshot):
        """Keep this archive for ever, with the /9 bytes of that moment beside it (b"" when there was none)."""
        self.store.write_atomic(f"{VAULT}/{map_id}/{name}{SNAPSHOT_SUFFIX}", snapshot or b"")

    # ---- restore serving ----

    def _archive(self, map_id, name):
        if type(map_id) is not int or _map_id(map_id) is None or not isinstance(name, str) \
                or not ENTRY.fullmatch(name) or name.endswith(LIST_SUFFIX):
            return None
        path = self.root / str(map_id) / name
        return path if path.is_file() else None

    def issue(self, map_id, name):
        """Allow the robot to fetch one archive; returns the served name (`<map id>-<name>`)."""
        path = self._archive(map_id, name)
        if path is None:
            raise ValueError("no such archive in the vault")
        served = f"{map_id}-{name}"
        self._issued[served] = (path, self._clock() + ISSUE_TTL)
        return served

    def served_file(self, served):
        path, deadline = self._issued.get(served, (None, 0))
        return path if deadline > self._clock() and path.is_file() else None

    # ---- backup before an edit (B3 step 2) ----

    async def backup(self, ctx, map_id, snapshot, sleep=asyncio.sleep):
        """6/3 for map_id, then wait for a new archive of that map and 6.14 = success. Returns the kept name."""
        start, since = len(self.arrivals), int((self._now() - FRESH_SLACK) * 1e9)
        result = await ctx.call("action", {"siid": 6, "aiid": 3, "in": [{"piid": 4, "value": str(map_id)}]})
        if not isinstance(result, dict) or result.get("code", 0) != 0:
            raise BackupFailed("the robot refused the backup")
        deadline = self._clock() + BACKUP_WAIT
        while True:
            # an old upload a list names for the first time is an arrival too; only one made after 6/3 counts
            name = next((n for _, m, n, t in self.arrivals[start:] if m == map_id and t >= since), None)
            if name is not None:  # one 6.14 read per step, only once an archive landed
                items = await ctx.call("get_properties", [{"siid": BACKUP_STATUS[0], "piid": BACKUP_STATUS[1]}])
                status = next((i.get("value") for i in items or () if isinstance(i, dict) and i.get("code") == 0
                               and (i.get("siid"), i.get("piid")) == BACKUP_STATUS), None)
                if status == 3:
                    self.pin(map_id, name, snapshot)
                    return name
                if status not in (0, 2):
                    raise BackupFailed("backup status error")
            if self._clock() >= deadline:
                raise BackupFailed("no new archive within 60 s" if name is None else "the backup did not finish")
            await sleep(STEP)
