"""Camera (VIDEO.md): near-live clips to HLS (§4) and the real-time viewer side (§5.7).

Every camera command is an action on siid 10001 through robot.call, so the one guard sees it. A clip's
4/6 upload is issued to the guard first (guard.issue) and ledgered there (RULES R2, R3); this module never
touches the ledger and never retries a 4/6. Clip ends use `interupt` and the loop never exits with a
clip open (R8). Clips and real-time never run together, and real time keeps the session alive every 20 s
while a viewer exists and sends monitor `end` when the last one leaves (R8).

PLAN3 (slice D): the PIN latch (B1; a hard latch, code 3 or one try left, survives a PIN change and needs the setup
page's clear), the PIN change (§2: change_pin, settled at the first verify after a restart with a pending key in
setup.json; routes in onboard.py), and FillLight, a provider for the fill light of live video.
Slice W wiring: onboard.Onboard(store, options, camera=camera) and providers [..., camera_mod.FillLight(camera)].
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

from . import guard, httpd, replies
from .broker import RobotOffline
from .guard import SETUP_FILE, Denied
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
RT_ATTEMPTS = 2  # live 06/12: a cold first pull after an idle spell often gets no video; the next one streams
# PLAN3 B1: {code, fail, pin_check}; while it holds, no PIN verify is sent. PIN-equivalent (pin_check falls to 10^4
# guesses for a 4-digit PIN), so it is written 0600 like setup.json (Store.write_atomic).
PIN_LATCH = "pin_latch.json"
HARD_FAIL = 4  # failed tries after which one more locks the camera (5 lock, camera.md): such a latch needs a clear
# PLAN3 §2 PIN change
NEW_PIN = re.compile(r"[0-9]{4}")  # camera.md: the app's PIN has 4 digits (this.digit = 4)
PENDING = "camera_pin_pending"  # setup.json key: the new PIN between the 1101 and its confirming verify
PIN_CHANGE_PERIOD = 600.0  # one PIN change per 10 min
FILL = (10001, 9)  # fill-light brightness: "40".."100", "101" = auto (camera.md; live 06/12 reads "101")
FILL_MIN, FILL_MAX, FILL_AUTO = 40, 100, "101"


class ClipFailed(Exception):
    pass


class PinLocked(ClipFailed):
    """The robot answered a wrong PIN (1) or a locked camera (3): no verify is sent until the latch is cleared."""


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


def _shape(result):
    """For live test T0: top keys, out piids, value types and JSON key names. Never a value (an echo holds the hash)."""
    if not isinstance(result, dict):
        return type(result).__name__
    items = []
    for i in result.get("out") if isinstance(result.get("out"), list) else ():
        value = i.get("value") if isinstance(i, dict) else None
        try:
            decoded = json.loads(value) if isinstance(value, str) else value
        except (ValueError, RecursionError):
            decoded = None
        keys = sorted(decoded)[:8] if isinstance(decoded, dict) else None
        items.append((i.get("piid") if isinstance(i, dict) else None, type(value).__name__, keys))
    return f"{sorted(result)[:8]} out {items[:4]}"[:300]


def _near_lock(reply):
    """A wrong answer whose fail count leaves one try or none before the lock."""
    return reply[0] == replies.PIN_WRONG and type(reply[1]) is int and reply[1] >= HARD_FAIL


def _wire(pin):
    """§3: the lowercase sha256 hex of a PIN, as 1102 and 1101 carry it. Never logged."""
    return hashlib.sha256(pin.encode()).hexdigest()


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
        self._changing = False  # a PIN change is in flight: no verify, clip or viewer may start (PLAN3 §2)
        self._last_change = None  # monotonic start of the last PIN change attempt

    @property
    def running(self):
        return self._task is not None and not self._task.done()

    # robot commands

    async def _act(self, aiid, piid, value):
        payload = json.dumps(value, separators=(",", ":"))
        return await self.robot.call("action", {"siid": SIID, "aiid": aiid, "in": [{"piid": piid, "value": payload}]},
                                     CALL_TIMEOUT)

    # PIN latch (PLAN3 B1): 5 wrong verifies lock the camera (camera.md), so the first wrong answer stops them all
    _latched = None  # in-memory copy: the latch holds even when its file cannot be written

    def _pin_check(self):
        """sha256 of the PIN's wire hash: tells a changed PIN apart. Not a secret-free value: a 4-digit PIN falls to
        10^4 guesses, so the latch file is PIN-equivalent (0600)."""
        wire = hashlib.sha256(self.pin.encode()).hexdigest()
        return hashlib.sha256(wire.encode()).hexdigest()

    @property
    def pin_state(self):
        """None, or {"code": 1 wrong | 3 locked, "fail": failed tries or None} while verifies are stopped.
        A changed PIN drops a latch, except a hard one (code 3, or fail >= HARD_FAIL): one more try could lock the
        camera, so only the operator's clear (reset_pin_latch) ends it (S0 audit)."""
        latch = self._latched or self.store.read_json(PIN_LATCH)
        if not isinstance(latch, dict):
            return None
        code, fail = latch.get("code"), latch.get("fail")
        hard = code == replies.PIN_LOCKED or (type(fail) is int and fail >= HARD_FAIL)
        if not hard and latch.get("pin_check") != self._pin_check():
            return None  # one for an older PIN: unlock drops it
        return {"code": code, "fail": fail}

    def clear_pin_latch(self):
        self._latched = None
        (self.store.root / PIN_LATCH).unlink(missing_ok=True)

    def _set_latch(self, code, fail):
        self._latched = {"code": code, "fail": fail, "pin_check": self._pin_check()}
        try:
            self.store.write_atomic(PIN_LATCH, json.dumps(self._latched).encode())
        except OSError as e:
            log.warning("PIN latch not saved (%s): it holds until the add-on restarts", type(e).__name__)
        log.warning("PIN verify answered code %s (failed tries %s): camera verifies stopped", code, fail)

    async def unlock(self, session):
        """Verify the PIN (10001/4 piid 1102). Returns the reply's code (2 = good) or None for an unknown shape.
        Raises PinLocked on code 1 or 3, and from then on without sending, until the PIN changes or the latch is
        cleared."""
        state = self.pin_state
        if state is not None:
            raise PinLocked(f"camera PIN {'wrong' if state['code'] == replies.PIN_WRONG else 'locked'}: "
                            "verifies stopped until the PIN changes or the latch is cleared")
        if self._changing:
            raise ClipFailed("a camera PIN change is in progress")
        pending = self.pin_pending
        if pending is not None:  # PLAN3 §2 step 7: settle an unfinished change before any verify with self.pin
            if await self._settle(pending, session) == "latched":
                raise PinLocked("camera PIN: neither the new nor the old PIN was accepted; verifies stopped")
            return replies.PIN_OK
        self.clear_pin_latch()
        code = hashlib.sha256(self.pin.encode()).hexdigest()  # §3: lowercase sha256 hex of the PIN, never logged
        result = await self._act(4, 1102, {"oldcode": code, "lazymode": 0, "session": session})
        reply = replies.pin_reply(result)
        if reply is not None and reply[0] in (replies.PIN_WRONG, replies.PIN_LOCKED):
            code, fail = reply
            self._set_latch(code, fail)
            raise PinLocked(f"camera PIN {'wrong' if code == replies.PIN_WRONG else 'locked'} (failed tries {fail})")
        if reply is not None and reply[0] == replies.PIN_OK:
            log.debug("PIN verify answered code 2")
        else:
            # unknown shape or code: logged and not fatal, as before B1 (working video is never broken)
            log.info("PIN unlock answered code %.16r, reply shape %s", _code(result) if reply is None else reply[0],
                     _shape(result))
        return None if reply is None else reply[0]

    # PIN change (PLAN3 §2). setup.json is the onboard file (D1); the PIN lives there, never in the add-on options.

    def _setup(self):
        data = self.store.read_json(SETUP_FILE)
        if data is None and not (self.store.root / SETUP_FILE).exists():
            return {}
        if not isinstance(data, dict):
            raise ClipFailed("setup.json cannot be read")
        return data

    def _save_setup(self, **changes):
        """Merge changes into setup.json; a None value drops the key. One write, so PIN and pending move together."""
        data = {**self._setup(), **changes}
        self.store.write_atomic(SETUP_FILE, json.dumps({k: v for k, v in data.items() if v is not None}).encode())

    @property
    def pin_pending(self):
        """The new PIN of an unsettled change, or None."""
        try:
            value = self._setup().get(PENDING)
        except ClipFailed:
            return None  # an unreadable setup.json must not stop video; onboard reports it
        return value if isinstance(value, str) and NEW_PIN.fullmatch(value) else None

    def reset_pin_latch(self):
        """The setup page's "clear": verifies may be sent again (the next one may cost a try if the PIN is wrong)."""
        self.clear_pin_latch()
        log.info("PIN latch cleared by hand")

    async def _verify(self, pin, session):
        """One 1102 verify without lazymode (PLAN3 §2 step 3). Returns (code, fail) or None. Sends nothing while
        latched; the callers latch on the answer (S0 audit: every 1102 goes through the latch)."""
        if self.pin_state is not None:
            raise PinLocked("camera PIN verifies are stopped until the latch is cleared")
        result = await self._act(4, guard.PIN_VERIFY, {"oldcode": _wire(pin), "session": session})
        reply = replies.pin_reply(result)
        if reply is None:
            log.info("PIN check reply shape %s", _shape(result))
        return reply

    async def _settle(self, new, session):
        """PLAN3 §2 steps 5-6: verify the new PIN once, then the old one once. "changed" commits the new PIN,
        "unchanged" keeps the old one, "latched" stops verifies (code 3 stops at once). Each drops the pending key.
        When the robot answered neither verify, raises the call error and keeps the pending key."""
        answers, error = [], None
        for pin in dict.fromkeys((new, self.pin)):  # once each, even if they are the same
            try:
                reply = await self._verify(pin, session)
            except CALL_ERRORS as e:
                log.warning("PIN check failed: %s", type(e).__name__)
                error = e
                continue
            answers.append(reply)
            if reply is not None and reply[0] == replies.PIN_OK:
                if pin == new:
                    self.pin = new  # in memory first: if the file write fails, the next restart settles again
                    self._save_setup(camera_pin=new, **{PENDING: None})
                    log.info("camera PIN changed")
                    return "changed"
                self._save_setup(**{PENDING: None})
                log.info("camera PIN change did not take: the old PIN still works")
                return "unchanged"
            if reply is not None and (reply[0] == replies.PIN_LOCKED or _near_lock(reply)):
                break  # code 3, or a wrong answer with one try left before the lock: no further try
        if not answers:
            raise error
        code, fail = next((r for r in reversed(answers) if r is not None), (None, None))
        self._set_latch(code, fail)
        self._save_setup(**{PENDING: None})
        return "latched"

    async def change_pin(self, new):
        """PLAN3 §2 steps 3-6: verify the current PIN (must answer 2), store the new one as pending in setup.json,
        send 1101 with a "pin" ticket, then settle. Returns "changed", "unchanged" or "latched".
        Refuses before sending anything: ValueError (not 4 digits, or the same PIN), Busy (camera in use, a change
        within 10 min, an unsettled change), PinLocked (latched), ClipFailed (setup.json unreadable)."""
        if not (isinstance(new, str) and NEW_PIN.fullmatch(new)) or not self.pin or new == self.pin:
            raise ValueError("the new PIN must be 4 digits and differ from the current one")
        if self.running or self.viewers or self._changing:
            raise Busy("the camera is in use; close the video first")
        now = self._clock()
        if self._last_change is not None and now - self._last_change < PIN_CHANGE_PERIOD:
            raise Busy(f"one PIN change per {int(PIN_CHANGE_PERIOD // 60)} minutes; try again later")
        if self.pin_state is not None:
            raise PinLocked("camera PIN verifies are stopped; clear the latch first")
        if self._setup().get(PENDING) is not None:
            raise Busy("an earlier PIN change is not settled yet; open the video once to settle it")
        self._changing, self._last_change = True, now
        try:
            session = new_session()
            reply = await self._verify(self.pin, session)
            if reply is not None and reply[0] in (replies.PIN_WRONG, replies.PIN_LOCKED):
                self._set_latch(*reply)
                raise PinLocked("the robot did not accept the current PIN; verifies stopped")
            if reply is None or reply[0] != replies.PIN_OK:
                raise ClipFailed("the robot did not confirm the current PIN; nothing changed")
            self._save_setup(**{PENDING: new})
            value = json.dumps({"oldcode": _wire(self.pin), "newcode": _wire(new), "session": session},
                               separators=(",", ":"))
            params = {"siid": SIID, "aiid": 4, "in": [{"piid": guard.PIN_CHANGE, "value": value}]}
            ticket = guard.digest("action", params)
            self.robot.guard.issue_edit("pin", ticket)
            try:
                result = await self.robot.call("action", params, CALL_TIMEOUT)
                log.info("PIN change answered, reply shape %s", _shape(result))  # app expects out value 1 [unpinned]
            except Denied:  # refused before it was sent: nothing to settle, no try spent
                self.robot.guard.revoke("pin", ticket)
                self._save_setup(**{PENDING: None})
                raise
            except (RobotOffline, RobotError, TimeoutError) as e:
                log.warning("PIN change reply lost or refused (%s): checking both PINs", type(e).__name__)
            return await self._settle(new, session)
        finally:
            self._changing = False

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
        if self._changing:
            raise Busy("a camera PIN change is in progress")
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
            if self._changing:
                raise Busy("a camera PIN change is in progress")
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

        closed = []

        async def close():
            if not closed:  # once: a second close_viewer would release another viewer
                closed.append(True)
                await asyncio.shield(self.close_viewer())  # always close, even when the response is cancelled
        try:
            for attempt in range(RT_ATTEMPTS):
                try:
                    status, reader, writer = await self._upstream()
                except (OSError, TimeoutError, ValueError, IndexError, asyncio.IncompleteReadError,
                        asyncio.LimitOverrunError) as e:
                    await close()
                    log.warning("hub not reachable: %s", type(e).__name__)
                    return 502, {"error": "hub not reachable"}, {}
                if status != 502 or attempt == RT_ATTEMPTS - 1:
                    break
                writer.close()  # 502 = the puller got no video: retry on the same open monitor
                log.info("real-time video: no data on the first pull, retrying once")
        except BaseException:  # live 06/12: a caller's timeout cancelled this wait and the viewer was never released
            await close()
            raise
        if status != 200:
            writer.close()
            await close()
            hint = " (the robot sends no live video during Do Not Disturb)" if status == 502 else ""  # live 06/12
            return 502, {"error": f"hub answered {status}{hint}"}, {}

        async def read():
            try:
                return await asyncio.wait_for(reader.read(httpd.CHUNK), RT_READ_TIMEOUT)
            except (OSError, TimeoutError):
                return b""

        async def close_all():
            writer.close()
            await close()
        return 200, httpd.Stream(read, close_all), {"Content-Type": "video/x-flv", "Cache-Control": "no-cache"}

    async def pull_frame(self):
        """First piece of the real-time stream (pre-flight video check, PHASE2 D5), or b"". Nothing is pulled while
        someone views (Q15: two pulls at once are untested)."""
        if self.viewers:
            return b""
        status, body, _ = await self._rt_response()
        if status != 200:
            return b""
        try:
            async for piece in body:
                return piece
            return b""
        finally:
            await body.aclose()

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
                except PinLocked:
                    raise  # a latch ends the loop at once: no more rounds (S0 report)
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


class FillLight:
    """Fill-light brightness in live video (PLAN3 slice D; camera.md: action 10001/3 piid 9, value JSON
    {"value": "40".."100" | "101" = auto} with the monitor session merged in, as every 10001 action of the app).
    It needs an open monitor session: Tasshack offers the number and the auto switch only while
    stream_session is set (types.py:2096-2099, 2287-2288) and sends that session (device.py:3766-3783, 6171-6182),
    and guard R20 denies a null session. So both entities are available only while a real-time viewer is open, and
    the session sent is that viewer's. The auto switch mirrors the app's toggle: on = "101", off = "40".
    Entities: number `video_fill_light` (40-100 %), switch `video_fill_light_auto`; both exist once 10001.9 was read.

    Slice W wiring: providers = [..., camera_mod.FillLight(camera)]   (the Camera instance of __main__)"""
    name = "fill_light"
    poll = (FILL,)
    send_commands = {}
    routes = {}

    def __init__(self, cam):
        self.camera = cam
        self.commands = {"number/video_fill_light": self._on_number, "switch/video_fill_light_auto": self._on_auto}

    def _session(self):
        rt = self.camera._rt
        return rt[0] if self.camera.viewers and rt is not None else None

    def configs(self, ctx):
        if ctx.value(*FILL) is None:
            return
        yield "number", "video_fill_light", {"name": "Video Fill Light", "icon": "mdi:brightness-percent",
                                             "min": FILL_MIN, "max": FILL_MAX, "step": 1, "mode": "slider",
                                             "unit_of_measurement": "%", "entity_category": "config"}
        yield "switch", "video_fill_light_auto", {"name": "Video Fill Light Auto", "icon": "mdi:brightness-auto",
                                                  "entity_category": "config"}

    def states(self, ctx):
        value, live = ctx.value(*FILL), self._session() is not None
        level = int(value) if isinstance(value, str) and value.isdigit() and len(value) <= 3 else None
        manual = level is not None and FILL_MIN <= level <= FILL_MAX
        return {"video_fill_light": (str(level) if manual else None, None, live and manual),
                "video_fill_light_auto": ("ON" if value == FILL_AUTO else "OFF", {"value": value}, live)}

    async def _on_number(self, ctx, payload):
        try:
            f = float(payload.decode("ascii"))
        except (UnicodeDecodeError, ValueError):
            return
        if f.is_integer() and FILL_MIN <= f <= FILL_MAX:
            await self._send(ctx, str(int(f)))

    async def _on_auto(self, ctx, payload):
        value = {b"ON": FILL_AUTO, b"OFF": str(FILL_MIN)}.get(payload)
        if value is not None:
            await self._send(ctx, value)

    async def _send(self, ctx, value):
        session = self._session()
        if session is None:
            log.info("fill light refused: no real-time viewer open")
            return
        body = json.dumps({"session": session, "value": value}, separators=(",", ":"))
        result = await ctx.call("action", {"siid": SIID, "aiid": 3, "in": [{"piid": FILL[1], "value": body}]},
                                key="video_fill_light")
        if _code(result) != 0:
            log.info("fill light answered code %.16r", _code(result))
        await ctx.call("get_properties", [{"siid": FILL[0], "piid": FILL[1]}])  # an action gets no seam re-read
