"""Voice packs (EXTRAS §5): the catalogue in the share folder, the pack files the robot fetches, and the
install through property 7.4. A name is checked against a strict pattern before any path is built, and the
resolved file must sit directly in the folder (symlinks resolved). Pack values are never logged (§2.5).
"""
import asyncio
import hashlib
import json
import logging
import os
import re
import stat
from pathlib import Path

from .extras import docked, docked_now
from .tables import PROPERTIES
from .web import ROBOT_ERRORS, failed

log = logging.getLogger(__name__)

FOLDER = Path("/share/mova-voices")  # EXTRAS §8: fixed; read at call time, so tests point it at a temp folder
CATALOG = "catalog.json"
FIRST_READ, READ_EVERY, INSTALL_WAIT = 5.0, 10.0, 120.0  # EXTRAS §5.2 step 6, seconds
VOICE_ID, VOICE_STATUS, VOICE_CHANGE = (PROPERTIES[n] for n in ("voice_packet_id", "voice_change_status", "voice_change"))
_KEY = re.compile(r"[A-Za-z0-9_-]{1,64}")
_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}\.pack")
_MD5 = re.compile(r"[0-9a-fA-F]{32}")


def pack_file(name):
    """The regular file folder/name, or None. Pattern first, then resolve(): a symlink out of the folder is refused."""
    if not (isinstance(name, str) and _NAME.fullmatch(name)):
        return None
    try:
        base = FOLDER.resolve()
        path = (base / name).resolve()
        return path if path.parent == base and path.is_file() else None
    except (OSError, RuntimeError):  # RuntimeError: a symlink loop before Python 3.13
        return None


def catalogue():
    """Valid catalogue entries that have a pack file, in catalogue order: [{key, label, md5, size}].
    Never raises: a missing, unreadable or odd catalogue gives no entries (EXTRAS §5.2)."""
    try:
        raw = json.loads((FOLDER / CATALOG).read_bytes())
    except (OSError, ValueError, RecursionError):
        return []
    data = raw.get("data") if isinstance(raw, dict) else None
    voices = data.get("voices") if isinstance(data, dict) else None
    out, seen = [], set()
    for v in voices if isinstance(voices, list) else []:
        key = v.get("id") if isinstance(v, dict) else None
        if not (isinstance(key, str) and _KEY.fullmatch(key)):
            log.info("voice catalogue: an entry without a valid id skipped")
            continue
        md5, size = v.get("md5sum"), v.get("size")
        if not (isinstance(md5, str) and _MD5.fullmatch(md5) and type(size) is int and size > 0) \
                or key.upper() in seen:  # keys compare upper-case, so a second spelling is a duplicate
            log.info("voice catalogue: entry %s skipped", key)
            continue
        if pack_file(f"{key}.pack") is None:
            continue
        seen.add(key.upper())
        name = v.get("name")
        default = name.get("default") if isinstance(name, dict) else None
        out.append({"key": key, "label": f"{key} {default.strip() if isinstance(default, str) else ''}".strip(),
                    "md5": md5, "size": size})
    return out


def open_pack(entry):
    """(open binary file at offset 0, size) of folder/<key>.pack when its real size and MD5 equal the catalogue's
    (EXTRAS §5.2 step 3), else None. Opened once without following a symlink; the checks and the caller's reads use
    that one descriptor, so a file swapped after the check is never what is read. Blocking: run it in a thread."""
    name = f"{entry['key']}.pack"
    if pack_file(name) is None:
        return None
    try:
        # O_NONBLOCK: a FIFO swapped in never blocks the open; no effect on a regular file
        fd = os.open(FOLDER.resolve() / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:  # ELOOP: the name is a symlink now
        return None
    f = None
    try:
        st = os.fstat(fd)
        if stat.S_ISREG(st.st_mode) and st.st_size == entry["size"]:  # a directory or FIFO swapped in: refused
            f = os.fdopen(fd, "rb")
            if hashlib.file_digest(f, "md5").hexdigest() == entry["md5"].lower():
                f.seek(0)
                return f, st.st_size
    except OSError:
        pass
    if f is not None:
        f.close()
    else:
        os.close(fd)
    return None


def file_matches(entry):
    """EXTRAS §5.2 step 3: the file's real size and MD5 equal the catalogue's."""
    opened = open_pack(entry)
    if opened is not None:
        opened[0].close()
    return opened is not None


class Voices:
    def __init__(self, robot, cfg):
        self.robot, self.cfg = robot, cfg
        self._installing = False  # EXTRAS §5.2: one install at a time

    async def install(self, option):
        """The voice-pack select (EXTRAS §5.2). Never raises; logs keys, codes and outcomes only."""
        if self._installing:
            log.info("voice pack install already running; this selection is ignored")
            return
        self._installing = True
        try:
            await self._install(option)
        except (*ROBOT_ERRORS, OSError) as e:
            log.warning("voice pack install failed: %s", type(e).__name__)
        finally:
            self._installing = False

    async def _install(self, option):
        entry = next((e for e in catalogue() if e["label"] == option), None)
        if entry is None:
            log.info("voice pack select: not a catalogue option; nothing written")
            return
        key = entry["key"]
        if not docked(self.robot.cache):
            log.info("voice pack %s: robot not docked; nothing written", key)
            return
        if not await asyncio.to_thread(file_matches, entry):
            log.warning("voice pack %s: file size or MD5 differs from the catalogue; nothing written", key)
            return
        # the hash took a while and the cache may lag: one fresh 2.1 read; no await between this check and the write
        if not await docked_now(self.robot):
            log.info("voice pack %s: robot not docked now; nothing written", key)
            return
        url = f"http://{self.cfg.advertise_host}:{self.cfg.upload_http_port}/voice/{key}.pack"
        value = json.dumps({"id": key, "url": url, "md5": entry["md5"], "size": entry["size"]}, separators=(",", ":"))
        result = await self.robot.call("set_properties", [{"siid": VOICE_CHANGE[0], "piid": VOICE_CHANGE[1], "value": value}])
        if failed(result):
            log.warning("voice pack %s: the robot refused the change", key)
            return
        log.info("voice pack %s: change sent, waiting for the robot", key)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + INSTALL_WAIT
        await asyncio.sleep(FIRST_READ)
        while True:
            try:
                await self.robot.get_properties([VOICE_ID, VOICE_STATUS])
            except ROBOT_ERRORS as e:  # the robot may restart its audio while it installs; keep watching
                log.info("voice pack %s: read-back failed (%s)", key, type(e).__name__)
            active, status = (self.robot.cache.get(k, (None,))[0] for k in (VOICE_ID, VOICE_STATUS))
            # 7.3 meaning unknown (§11 item 8): a plain int is logged as is, anything else by type only (§2.5)
            log.info("voice pack %s: change status %s", key, status if type(status) is int else type(status).__name__)
            if isinstance(active, str) and active.upper() == key.upper():
                log.info("voice pack %s installed", key)
                return
            if loop.time() + READ_EVERY > deadline:
                log.warning("voice pack %s: not active after %.0f s", key, INSTALL_WAIT)
                return
            await asyncio.sleep(READ_EVERY)
