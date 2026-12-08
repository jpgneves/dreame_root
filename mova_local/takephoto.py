"""Take photo (VIDEO.md §6): puts one camera photo into the robot's own album, for the album export (RULES R22).

The vendor app (movahome-plugin r2582a, analysis/mods/main_models_Monitor.js:165-170 takePhoto) sends action 10001
aiid 1 (CAMERA_OPERATE, :58) with one piid 5 item (TAKE_PHOTO, :51) whose value is {"operType": "takephoto",
"operation": "start"} with the monitor session merged in last (sendAction, :113-123), while its live video runs. So
this opens the camera's own viewer (camera.Camera.open_viewer: PIN unlock, monitor start, keep-alive), sends that
one action through Camera._act, logs the reply (expected: a path under /data/image/upload/, VIDEO.md §6), and
closes the viewer. It writes nothing else. The robot moves the photo into /data/fileManage/ itself; the album export
is then told (album.AlbumExport.photo_taken): before the pwd proof that file becomes the photo canary (asked for
album.CANARY_AFTER s later), else an album check runs in ALBUM_CHECK_AFTER s. Its guard limits and halt hold.

Refused, with a log line and `error` in /api/state, unless: the robot is finished on the dock
(photo_export.finished_on_dock; this also excludes remote control), its Do Not Disturb is not active now
(settings.dnd_tasks: an enabled period covering the add-on's local time; the weekday mask is not read [inferred]:
any enabled period counts every day), and the camera has a PIN (camera_pin set, no "no PIN" marker, no PIN latch).

HA: a button "Take photo" (discovery set `all`, as every provider entity) and `vacuum.send_command take_photo`.
"""
import asyncio
import logging
import re
import time
from datetime import datetime

from . import entities as ent
from . import photo_export, settings
from .camera import CALL_ERRORS, Busy, ClipFailed, _code

log = logging.getLogger(__name__)

TAKE = (1, 5)  # aiid CAMERA_OPERATE, piid TAKE_PHOTO (main_models_Monitor.js:51, :58)
SETTLE = 3.0  # inferred: s between the monitor start and the photo (the app takes it once its video plays)
ALBUM_CHECK_AFTER = 60.0
PHOTO_PATH = re.compile(r"/data/image/upload/[0-9A-Za-z_.-]{1,64}\.jpg")


def _minutes(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def dnd_active(c, now):
    """True when an enabled 5.4 period covers now (a datetime); None when 5.4 is unknown."""
    tasks = settings.dnd_tasks(c)
    if tasks is None:
        return None
    t = now.hour * 60 + now.minute
    for task in tasks:
        st, et = _minutes(task["st"]), _minutes(task["et"])
        if task["en"] and (st <= t < et if st < et else (t >= st or t < et)):
            return True
    return False


class TakePhoto:
    name = "take_photo"
    poll = ()
    routes = {}

    def __init__(self, camera, connected_at=lambda: None, album=None, now=datetime.now, settle=SETTLE):
        self.camera, self.connected_at, self.album, self._now, self._settle = camera, connected_at, album, now, settle
        self.commands = {"button/take_photo": self._press}
        self.send_commands = {"take_photo": self._command}
        self._lock = asyncio.Lock()
        self.error = self.last_path = self.last_at = None

    def configs(self, ctx):
        if self.camera.pin:  # without a PIN the camera cannot be opened
            yield "button", "take_photo", {"name": "Take photo", "icon": "mdi:camera"}

    def states(self, ctx):
        return {"take_photo": (None, None, bool(self.camera.pin))}

    def status(self):
        return {"error": self.error, "last_path": self.last_path, "last_at": self.last_at}

    async def _press(self, ctx, payload):
        await self.take(ctx)

    async def _command(self, ctx, params):
        if params:
            log.info("take_photo refused: it takes no params")
            return
        await self.take(ctx)

    def _refusal(self, ctx):
        c = ctx.cache
        if ent.num(c, (2, 1)) == ent.State.REMOTE_CONTROL:
            return "the robot is in remote control"
        if not photo_export.finished_on_dock(c, self.connected_at()):
            return "the robot is not finished on the dock"
        if dnd_active(c, self._now()):
            return "the robot's Do Not Disturb is on now"
        if not self.camera.pin:
            return "no camera PIN: set camera_pin"
        if self.camera.no_pin is not None:
            return "the robot has no camera PIN (or its PIN removal is unconfirmed)"
        if self.camera.pin_state is not None:
            return "camera PIN checks are stopped (PIN latch): clear it on the setup page"
        return None

    async def take(self, ctx):
        """One photo. Returns the robot's path, or None (the reason is in self.error and the log)."""
        if self._lock.locked():
            log.info("take_photo refused: one is in progress")
            return None
        async with self._lock:
            self.error = self._refusal(ctx)
            if self.error is not None:
                log.info("take_photo refused: %s", self.error)
                return None
            try:
                session = await self.camera.open_viewer()
            except (Busy, ClipFailed, *CALL_ERRORS) as e:
                self.error = f"camera not opened: {e if isinstance(e, (Busy, ClipFailed)) else type(e).__name__}"
                log.info("take_photo: %s", self.error)
                return None
            try:
                await asyncio.sleep(self._settle)
                result = await self.camera._act(*TAKE, {"operType": "takephoto", "operation": "start",
                                                         "session": session})
            except CALL_ERRORS as e:
                self.error = f"take photo failed: {type(e).__name__}"
                log.warning("take_photo: %s", self.error)
                return None
            finally:
                await self.camera.close_viewer()
            path = _path(result)
            log.info("take_photo answered code %.16r, path %s", _code(result), path or "not seen")
            if _code(result) != 0:
                self.error = f"the robot answered code {_code(result)!r:.16}"
                return None
            self.last_path, self.last_at = path, self._now().isoformat(timespec="seconds")
            if self.album is not None and path is not None:
                self.album.photo_taken(path)  # the guard issues only an exact /data/image/upload/<17 digits>.jpg
            elif self.album is not None:
                self.album.check_soon(ALBUM_CHECK_AFTER)
            return path


def _path(result):
    """The first /data/image/upload/<name>.jpg in the reply's out values (a string, or one JSON level), or None."""
    out = result.get("out") if isinstance(result, dict) else None
    for item in out if isinstance(out, list) else ():
        value = item.get("value") if isinstance(item, dict) else None
        m = PHOTO_PATH.search(value) if isinstance(value, str) else None
        if m:
            return m[0]
    return None
