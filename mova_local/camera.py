"""Camera (VIDEO.md): near-live clips to HLS (§4) and the real-time viewer side (§5.7).

Every camera command is an action on siid 10001 through robot.call, so the one guard sees it. A clip's
4/6 upload is issued to the guard first (guard.issue) and ledgered there (RULES R2, R3); this module never
touches the ledger and never retries a 4/6. Clip ends use `interupt` and the loop never exits with a
clip open (R8). Clips and real-time never run together, and real time keeps the session alive every 20 s
while a viewer exists and sends monitor `end` when the last one leaves (R8).
"""
import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import time
from urllib.parse import urlsplit

from . import httpd
from .broker import RobotOffline
from .guard import Denied
from .robot import RobotError

log = logging.getLogger(__name__)

SIID = 10001
CALL_TIMEOUT = 10.0  # PROTOCOL §4.3: the reference's timeout for camera calls
# VIDEO §4.1 constants
CLIP_S = 10.0
FPS = 15
WINDOW = 6
IDLE_STOP = 45.0
GAP = 6.0
UPLOAD_DELAY = 0.3
NO_PART = 10.0
PART_STALL = 15.0
UPLOAD_MAX = 90.0
FAIL_WAIT = 2.0
FIRST_SEGMENT_WAIT = 25.0  # §4.3
MAX_FAILS = 3  # inferred: consecutive failed clips that end the loop until the next index.m3u8 request
POLL = 0.25  # inferred: seconds between checks for the uploaded clip and the first segment
FFMPEG = "ffmpeg"  # external binary, found on PATH at run time
SPS = b"\x00\x00\x00\x01\x67"
_NAL = re.compile(rb"\x00\x00\x01(.)", re.S)  # emulation prevention keeps 00 00 01 out of NAL payloads
_SEGMENT = re.compile(r"s(0|[1-9][0-9]{0,9})\.ts")
CALL_ERRORS = (RobotOffline, RobotError, TimeoutError, Denied)
# VIDEO §5.7
KEEPALIVE = 20.0
RT_CONNECT_TIMEOUT = 5.0
RT_READ_TIMEOUT = 20.0


class ClipFailed(Exception):
    pass


class Busy(Exception):
    """Clips and real time are mutually exclusive (R8). inferred: the refused side answers HTTP 409."""


def check_rt_url(url):
    """rt_url must be empty or http://host[:port]/path (RULES §2); raises ValueError otherwise."""
    if not url:
        return
    u = urlsplit(url)
    try:
        u.port
    except ValueError:
        raise ValueError("rt_url: bad port") from None
    if u.scheme != "http" or not u.hostname or u.username or u.fragment:
        raise ValueError("rt_url must look like http://<hub host>:<port>/live.flv")


def new_session():
    return secrets.token_hex(16)  # VIDEO §3: 32 lowercase hex characters, any unique value works


def frames(raw):
    """Number of coded pictures (NAL types 1 and 5) in Annex B H.264."""
    return sum(1 for m in _NAL.finditer(raw) if m[1][0] & 0x1F in (1, 5))


def trim(raw):
    """Everything from the first SPS on; clips start mid-GOP (§4.1 step 9). No SPS gives b""."""
    # inferred: without an SPS nothing in the clip can be decoded, so it counts as zero frames
    i = raw.find(SPS)
    return raw[i:] if i >= 0 else b""


async def remux(src, dst, offset):
    """Raw H.264 at FPS to one MPEG-TS segment whose timestamps continue at offset seconds (§4.1 step 10)."""
    # inferred: frame N at N/FPS s (the spec line lost its formula); checked once with a local ffmpeg build
    args = [FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-f", "h264", "-r", str(FPS),
            "-i", str(src), "-c:v", "copy", "-bsf:v", f"setts=ts=N/({FPS}*TB)",
            "-output_ts_offset", f"{offset:.3f}", "-f", "mpegts", str(dst)]
    proc = await asyncio.create_subprocess_exec(*args, stdin=asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
                                                env=child_env())
    _, err = await proc.communicate()
    if proc.returncode != 0:
        raise ClipFailed(f"ffmpeg exit {proc.returncode}: {err.decode(errors='replace')[-200:]}")


def _code(result):
    return result.get("code", 0) if isinstance(result, dict) else 0


def child_env():
    """The environment of an ffmpeg child: PATH only, so SUPERVISOR_TOKEN (EXTRAS §2.6) is never inherited."""
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}


class Camera:
    def __init__(self, robot, store, pin, rt_url="", clock=time.monotonic, wall=time.time):
        check_rt_url(rt_url)
        self.robot, self.store, self.pin, self.rt_url = robot, store, pin, rt_url
        self._clock, self._wall = clock, wall
        self.viewers = 0
        self._rt_lock = asyncio.Lock()
        self._rt = None  # (session, extra fields) of the open monitor
        self._exclusive = False  # the open monitor belongs to an exclusive viewer (say, assistant): no one joins
        self._keep = None
        self.live = store.root / "live"
        self.segments = []  # [(seq, seconds)], oldest first
        self.error = None
        self._seq = 0
        self._offset = 0.0
        self._last_name = 0
        self._last_hit = 0.0
        self._open = None  # clip name being recorded (marked before start: a timeout may still record)
        self._ended = None  # monotonic time the last clip ended
        self._task = None
        self._new_segment = asyncio.Event()

    @property
    def running(self):
        return self._task is not None and not self._task.done()

    # robot commands

    async def _act(self, aiid, piid, value):
        payload = json.dumps(value, separators=(",", ":"))
        return await self.robot.call("action", {"siid": SIID, "aiid": aiid, "in": [{"piid": piid, "value": payload}]},
                                     CALL_TIMEOUT)

    async def unlock(self, session):
        code = hashlib.sha256(self.pin.encode()).hexdigest()  # §3: lowercase sha256 hex of the PIN, never logged
        result = await self._act(4, 1102, {"oldcode": code, "lazymode": 0, "session": session})
        if _code(result) != 2:
            # inferred: "a good PIN answers code 2" is unverified, so another code is logged, not fatal
            log.info("PIN unlock answered code %.16r", _code(result))

    async def _clip_op(self, operation, name, session):
        return await self._act(1, 4, {"operType": "aiReport", "operation": operation, "filename": name,
                                      "session": session})

    async def _interupt(self, session):
        """End the open clip with `interupt` (R8). Errors are logged; the clip stays open until the robot answers."""
        name = self._open
        if name is None:
            return
        try:
            result = await self._clip_op("interupt", name, session)
        except CALL_ERRORS as e:
            log.warning("clip interupt failed: %s", type(e).__name__)
            return
        if _code(result) != 0:  # inferred: logged only; the upload's own code decides whether the clip is good
            log.warning("clip interupt answered code %.16r", _code(result))
        self._open, self._ended = None, self._clock()

    # clip loop

    def hit(self):
        self._last_hit = self._clock()

    def start(self):
        """Start the clip loop unless it runs. Its own task: robot reconnects must not cancel it."""
        if self.viewers:
            raise Busy("real-time video is open")
        if not self.running:
            self._task = asyncio.get_running_loop().create_task(self._loop())

    async def stop(self):
        if self.running:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        async with self._rt_lock:
            if self.viewers:  # inferred: shutdown ends an open monitor too; never leave the encoder running (R8)
                self.viewers = 0
                await self._monitor_end()

    # real time (VIDEO §5.7)

    async def open_viewer(self, exclusive=False):
        """Count one viewer, starting the monitor for the first. Returns the session. exclusive: refuse to share."""
        async with self._rt_lock:
            if self.running:
                raise Busy("near-live clips are running")
            if exclusive and self.viewers:
                raise Busy("real-time video is open")
            if self._exclusive:
                raise Busy("an audio operation is using the camera")
            self.viewers += 1
            if self.viewers > 1:
                return self._rt[0]
            try:
                session = new_session()
                await self.unlock(session)
                # inferred: random values; locally unused, but the robot needs them non-empty
                extra = {"token": secrets.token_hex(16), "channelId": secrets.token_hex(8),
                         "encryptionKey": secrets.token_hex(16)}
                self._rt = (session, extra)
                result = await self._act(1, 1, {"operType": "monitor", "operation": "start", **extra,
                                                "session": session})
                if _code(result) != 0:  # inferred: a refused start counts as "step 3 fails" (§5.7)
                    raise ClipFailed(f"monitor start answered code {_code(result)!r:.16}")
            except BaseException as e:
                self.viewers -= 1  # or later viewers would skip the start
                if isinstance(e, (TimeoutError, asyncio.CancelledError)) and self._rt is not None:
                    await self._monitor_end()  # the robot may have started anyway: never leave it encoding (R8)
                self._rt = None
                raise
            self._exclusive = exclusive
            self._keep = asyncio.get_running_loop().create_task(self._keep_alive(session))
            return session

    async def close_viewer(self):
        async with self._rt_lock:
            if self.viewers == 0:
                return  # stop() already ended the monitor
            self.viewers -= 1
            if self.viewers == 0:
                await self._monitor_end()

    async def intercom(self, session, operation, **fields):
        """EXTRAS §6.3: intercom start/end inside a monitor session. Unlike monitor start, no token fields."""
        return await self._act(1, 1, {"operType": "intercom", "operation": operation, **fields, "session": session})

    async def _monitor_end(self):
        self._exclusive = False  # every teardown (close_viewer, stop, a failed start) comes through here
        if self._keep is not None:
            self._keep.cancel()
            self._keep = None
        session, extra = self._rt
        self._rt = None
        try:
            result = await self._act(1, 1, {"operType": "monitor", "operation": "end", **extra, "session": session})
            if _code(result) != 0:
                log.warning("monitor end answered code %.16r", _code(result))
        except CALL_ERRORS as e:
            log.warning("monitor end failed: %s", type(e).__name__)  # logged, never raised

    async def _keep_alive(self, session):
        while True:
            await asyncio.sleep(KEEPALIVE)
            try:
                result = await self._act(1, 6, {"operType": "keep_alive", "session": session})
            except CALL_ERRORS as e:
                log.warning("keep-alive failed: %s", type(e).__name__)
                continue
            out = result.get("out") if isinstance(result, dict) else None
            if not (isinstance(out, list) and out and isinstance(out[0], dict) and out[0].get("value") == "ok"):
                log.warning("keep-alive reply not ok: %.80r", result)

    async def _upstream(self, read_timeout=None):
        """Connect to the hub and read its response head within read_timeout (default RT_READ_TIMEOUT).
        Returns (status, reader, writer)."""
        # inferred: a plain HTTP/1.1 GET with Connection: close; the spec gives only the timeouts
        u = urlsplit(self.rt_url)
        reader, writer = await asyncio.wait_for(asyncio.open_connection(u.hostname, u.port or 80),
                                                RT_CONNECT_TIMEOUT)
        try:
            target = (u.path or "/") + (f"?{u.query}" if u.query else "")
            writer.write(f"GET {target} HTTP/1.1\r\nHost: {u.netloc}\r\nConnection: close\r\n\r\n".encode())
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), read_timeout or RT_READ_TIMEOUT)
            head = head.decode("latin-1")
            status = int(head.split(" ", 2)[1])
            if "transfer-encoding:" in head.lower():
                # shortcut: our hub streams close-delimited; add chunked decoding if another hub needs it
                raise ValueError("chunked upstream not supported")
        except BaseException:
            writer.close()
            raise
        return status, reader, writer

    async def _rt_response(self):
        if not (self.rt_url and self.pin):
            return 404, {"error": "real-time video not configured"}, {}
        try:
            await self.open_viewer()
        except Busy as e:
            return 409, {"error": str(e)}, {}
        except (ClipFailed, *CALL_ERRORS) as e:
            log.warning("real-time start failed: %s", e)
            return 502, {"error": "camera start failed"}, {}  # inferred: status for a failed open

        async def close():
            await asyncio.shield(self.close_viewer())  # always close, even when the response is cancelled
        try:
            status, reader, writer = await self._upstream()
        except (OSError, TimeoutError, ValueError, IndexError, asyncio.IncompleteReadError,
                asyncio.LimitOverrunError) as e:
            await close()
            log.warning("hub not reachable: %s", type(e).__name__)
            return 502, {"error": "hub not reachable"}, {}
        if status != 200:
            writer.close()
            await close()
            return 502, {"error": f"hub answered {status}"}, {}

        async def read():
            try:
                return await asyncio.wait_for(reader.read(httpd.CHUNK), RT_READ_TIMEOUT)
            except (OSError, TimeoutError):
                return b""

        async def close_all():
            writer.close()
            await close()
        return 200, httpd.Stream(read, close_all), {"Content-Type": "video/x-flv", "Cache-Control": "no-cache"}

    def _reset(self):
        self.live.mkdir(parents=True, exist_ok=True)
        for f in self.live.iterdir():
            if f.is_file():
                f.unlink()
        self.segments, self._seq, self._offset, self.error = [], 0, 0.0, None

    def _name(self):
        ms = max(int(self._wall() * 1000), self._last_name + 1)  # never reuse a name, even within one ms
        self._last_name = ms
        return f"lv{ms}"

    async def _loop(self):
        session = new_session()
        try:
            self._reset()
            if not self.pin:
                raise ClipFailed("no camera PIN configured")
            await self.unlock(session)
            fails = 0
            while self._clock() - self._last_hit < IDLE_STOP:
                if self._open is not None:  # the last interupt failed: retry once, never record over an open clip
                    await self._interupt(session)
                    if self._open is not None:
                        raise ClipFailed("clip interupt failed twice")
                if self._ended is not None:
                    await asyncio.sleep(max(0.0, self._ended + GAP - self._clock()))
                try:
                    await self._clip(session, self._name())
                    fails = 0
                except (ClipFailed, OSError, ValueError, *CALL_ERRORS) as e:
                    self.error = str(e)[:200]
                    log.warning("clip failed: %s", self.error)
                    await self._interupt(session)
                    fails += 1
                    if fails >= MAX_FAILS:  # a wrong PIN or a busy robot would fail forever; the next viewer retries
                        raise ClipFailed(f"{fails} clips failed in a row, last: {self.error}") from None
                    await asyncio.sleep(FAIL_WAIT)
            log.info("clip loop idle, stopping")
        except (ClipFailed, *CALL_ERRORS) as e:
            self.error = str(e)[:200]
            log.warning("clip loop stopped: %s", self.error)
        finally:
            await self._interupt(session)  # never leave the robot recording (§4.1 step 4)

    async def _clip(self, session, name):
        await self.unlock(session)  # §4.1: without it, clips after the first came back -2
        self._open = name
        result = await self._clip_op("start", name, session)
        if _code(result) != 0:  # inferred: VIDEO only says this of the 4/6; a refused start makes no clip either
            raise ClipFailed(f"aiReport start answered code {_code(result)!r:.16}")
        await asyncio.sleep(CLIP_S)
        await self._interupt(session)
        if self._open is not None:
            raise ClipFailed("interupt not answered")
        await asyncio.sleep(UPLOAD_DELAY)
        path, obj = f"/data/log/ai_record/{name}.h264", f"live_{name}.h264"
        self.robot.guard.issue(path)
        value = json.dumps({"name": path, "object": obj, "pwd": ""}, separators=(",", ":"))
        result = await self.robot.call("action", {"siid": 4, "aiid": 6, "in": [{"piid": 10, "value": value}]},
                                       CALL_TIMEOUT)
        if _code(result) != 0:
            raise ClipFailed(f"upload request answered code {_code(result)!r:.16}")
        upload = await self._wait_upload(obj)
        try:
            raw = trim(upload.read_bytes())
            n = frames(raw)
            if n == 0:
                raise ClipFailed("clip has no frames")
            await self._segment(name, raw, n / FPS)
        finally:
            upload.unlink(missing_ok=True)  # clips are throwaway

    async def _wait_upload(self, obj):
        final = self.store.resolve_upload(f"camera/{obj}")
        part = final.with_name(final.name + ".part")
        start = last_change = self._clock()
        size = None
        while not final.is_file():
            now = self._clock()
            if part.exists():
                s = part.stat().st_size
                if s != size:
                    size, last_change = s, now
            if size is None and now - start > NO_PART:
                raise ClipFailed("no upload started")
            if size is not None and now - last_change > PART_STALL:
                raise ClipFailed("upload stalled")
            if now - start > UPLOAD_MAX:
                raise ClipFailed("upload too slow")
            await asyncio.sleep(POLL)
        return final

    async def _segment(self, name, raw, seconds):
        src = self.live / f"{name}.h264"
        seq = self._seq
        dst, tmp = self.live / f"s{seq}.ts", self.live / f"s{seq}.ts.tmp"
        src.write_bytes(raw)
        try:
            await remux(src, tmp, self._offset)
            os.replace(tmp, dst)
        finally:
            src.unlink(missing_ok=True)
            tmp.unlink(missing_ok=True)
        self._seq, self._offset = seq + 1, self._offset + seconds
        self.segments.append((seq, seconds))
        while len(self.segments) > WINDOW:
            old, _ = self.segments.pop(0)
            (self.live / f"s{old}.ts").unlink(missing_ok=True)
        self.error = None
        self._new_segment.set()

    # HTTP (VIDEO §4.3)

    def playlist(self):
        target = int(max(s for _, s in self.segments)) + 1
        lines = ["#EXTM3U", "#EXT-X-VERSION:3", f"#EXT-X-TARGETDURATION:{target}",
                 f"#EXT-X-MEDIA-SEQUENCE:{self.segments[0][0]}"]
        for seq, seconds in self.segments:
            lines += [f"#EXTINF:{seconds:.3f},", f"s{seq}.ts"]  # relative: works behind the ingress prefix
        return "\n".join(lines) + "\n"

    def status(self):
        # inferred: seq = number of the next segment, i.e. how many this loop has made
        return {"running": self.running, "segments": len(self.segments), "seq": self._seq, "error": self.error}

    async def handle(self, method, name):
        """(status, body, headers) for GET /api/live/<name>."""
        if method != "GET":
            return 405, {"error": "method not allowed"}, {"Allow": "GET"}
        if name == "status":
            return 200, self.status(), {}
        if name == "index.m3u8":
            return await self._index()
        if name == "rt.flv":
            return await self._rt_response()
        m = _SEGMENT.fullmatch(name)
        if m is None:
            return 404, {"error": "not found"}, {}
        self.hit()
        seq = int(m[1])
        if not any(s == seq for s, _ in self.segments):
            return 404, {"error": "not found"}, {}
        try:
            data = (self.live / f"s{seq}.ts").read_bytes()
        except FileNotFoundError:
            return 404, {"error": "not found"}, {}
        return 200, data, {"Content-Type": "video/mp2t"}

    async def _index(self):
        if not self.pin:
            return 404, {"error": "no camera PIN configured"}, {}  # inferred: same answer as rt.flv (§5.7)
        self.hit()
        try:
            self.start()
        except Busy as e:
            return 409, {"error": str(e)}, {}
        deadline = self._clock() + FIRST_SEGMENT_WAIT
        while not self.segments and self.running and self._clock() < deadline:
            self._new_segment.clear()
            try:
                await asyncio.wait_for(self._new_segment.wait(), POLL)
            except TimeoutError:
                pass
        if not self.segments:
            # inferred: 503 while no segment exists yet; the player retries
            return 503, {"error": self.error or "no segment yet"}, {}
        return 200, self.playlist(), {"Content-Type": "application/vnd.apple.mpegurl"}
