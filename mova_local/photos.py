"""Obstacle photos for getDeiviceFile (HA-INTEGRATION §7): cache, one 4/6 per path ever, late arrivals.

The 4/6 goes through robot.call, so the guard checks it and writes the ledger line before the publish
(RULES R2, R3). This module never touches the ledger itself and never retries.
"""
import asyncio
import json
import logging
import os
import re
import time

from .broker import RobotOffline
from .guard import INTERNAL, Denied
from .robot import RobotError

log = logging.getLogger(__name__)

# HA-INTEGRATION §7 pattern; the id is capped so the object name aiimg_<id>.jpg fits the guard's 128 characters.
FILENAME = re.compile(r"data/record/ai_image/((?!\.)[A-Za-z0-9_.-]{1,118})\.jpg")
UPLOAD_TIMEOUT = 10.0  # §7: action timeout 10 s
ANSWER_WITHIN = 12.0  # §7: the integration's call times out after 15 s
POLL = 0.25  # inferred: seconds between checks for the uploaded file


class Photos:
    def __init__(self, robot, store, request=True, monotonic=time.monotonic):
        self.robot, self.store, self.request, self._mono = robot, store, request, monotonic
        self._lock = asyncio.Lock()  # inferred: one photo request at a time is enough

    def _take(self, cache, arrival):
        """Move a finished upload into the cache (late arrivals included), then return the cached bytes or None."""
        if arrival.is_file():  # the upload server renames .part only when complete
            cache.parent.mkdir(parents=True, exist_ok=True)
            os.replace(arrival, cache)
        return cache.read_bytes() if cache.is_file() else None

    async def get(self, filename):
        """JPEG bytes for data/record/ai_image/<id>.jpg, or None (the caller answers 404)."""
        # observed (live, fw 4.3.9): the integration sends the name with a leading slash
        m = FILENAME.fullmatch(filename.removeprefix("/")) if isinstance(filename, str) else None
        if m is None:
            log.info("photo name not accepted: %.80r", filename)
            return None
        filename = filename.removeprefix("/")
        cache = self.store.resolve_upload(f"data/record/ai_image/{m[1]}.jpg")
        arrival = self.store.resolve_upload(f"camera/aiimg_{m[1]}.jpg")  # /upload/camera/... (PROTOCOL §6)
        data = self._take(cache, arrival)
        if data is not None or not self.request:  # inferred: obstacle_photos off still serves what is on disk
            return data
        async with self._lock:
            start = self._mono()  # the full wait starts once this request holds the lock, not while it queues
            data = self._take(cache, arrival)
            if data is not None:
                return data
            value = json.dumps({"name": "/" + filename, "object": f"aiimg_{m[1]}.jpg", "pwd": ""},
                               separators=(",", ":"))
            try:
                result = await self.robot.call("action", {"siid": 4, "aiid": 6, "in": [{"piid": 10, "value": value}]},
                                               UPLOAD_TIMEOUT, INTERNAL)
            except Denied as e:
                log.info("photo not requested: %s", e)  # R3: asked once already, never again
                return None
            except (RobotOffline, RobotError):
                # inferred: offline before the send leaves the ledger untouched; any later arrival is still
                # picked up by the late-arrival check on the next call
                log.info("photo request failed")
                return None
            except TimeoutError:
                result = None  # sent: the robot may still upload, so keep watching
            if isinstance(result, dict) and result.get("code", 0) != 0:
                # inferred: -2 (file missing) or -3 (queue full) means no upload is coming
                log.info("robot refused the photo upload, code %.16r", result.get("code"))
                return None
            while self._mono() - start < ANSWER_WITHIN:
                await asyncio.sleep(POLL)
                data = self._take(cache, arrival)
                if data is not None:
                    return data
            log.info("photo not uploaded in time; a late arrival is served on a later call")
            return None
