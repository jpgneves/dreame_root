"""EXTRAS slice 5: POST /api/assistant (§6.3, §6.5, §6.6) against a fake Supervisor, a fake hub and a fake robot."""
import asyncio
import contextlib
import io
import json
import logging
import math
import os
import shutil
import subprocess
import sys
import time
import wave

import pytest
from conftest import http_request
from test_camera import PIN, until
from test_cloud_api import app_ctx, run
from test_say import robot

from mova_local import camera, httpd, say, web

TOKEN = "supervisor-token-placeholder-5f3a91"
HEARD = "turn on the kitchen light"
REPLY = "The kitchen light is on now"
HUB_FLV = b"FLV\x01\x05\x00\x00\x00\x09" + b"\x00" * 4
PIECE = b"\x09" * 1000
PCM = b"\x00\x08" * 16000  # 1 s of a constant level
TALK_FLV = b"FLV\x01\x04\x00\x00\x00\x09" + b"\x08" * 300
TTS_PATH = "/api/tts_proxy/0123abcd_en_-_tts.piper.mp3"
AUDIO = b"ID3 synthetic tts audio " * 40
JSON = {"Content-Type": "application/json"}
BODY = {"seconds": 0.3, "language": "en-GB", "stt": "stt.whisper", "agent": "conversation.home_llm", "tts": "tts.piper",
        "voice": "en_GB-alan-low"}
STT_OK = {"text": f"  {HEARD} ", "result": "success"}
CONV_OK = {"response": {"speech": {"plain": {"speech": REPLY}}}, "conversation_id": "conv-1"}
SPEECH = "format=wav; codec=pcm; sample_rate=16000; bit_rate=16; channel=1; language=en-GB"


@contextlib.asynccontextmanager
async def fake_hub(order, listen_status=200, talk_status=200, hold=None, stall=False):
    """The hub: GET /live.flv streams until the client goes; POST /talk plays. Both append to the robot's order."""
    state = {"closed": 0, "listen_at": None, "closed_at": None, "talk": []}

    async def handle(req):
        body = await req.body()
        if req.method == "GET" and req.path == "/live.flv":
            order.append(("hub", "listen"))
            state["listen_at"] = time.monotonic()
            if listen_status != 200:
                return listen_status, {"error": "x"}, {}
            first = [HUB_FLV]

            async def read():
                if first:
                    return first.pop()
                await asyncio.sleep(30 if stall else 0.01)
                return PIECE

            async def close():
                state["closed"] += 1
                state["closed_at"] = time.monotonic()
            return 200, httpd.Stream(read, close), {"Content-Type": "video/x-flv"}
        if req.method == "POST" and req.path == "/talk":
            order.append(("hub", "talk"))
            state["talk"].append((dict(req.headers), body))
            if hold is not None:
                await hold.wait()
            return talk_status, "played" if talk_status == 200 else "talk failed", {}
        return 404, {"error": "not found"}, {}
    server = await httpd.serve("127.0.0.1", 0, handle)
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/live.flv", state
    finally:
        await httpd.stop(server)


@contextlib.asynccontextmanager
async def fake_supervisor(hub, stt=STT_OK, conv=CONV_OK, stt_status=200, conv_status=200, tts_status=200,
                          tts_path=TTS_PATH):
    """HA core behind the Supervisor: STT, conversation, TTS. STT answers only after the hub stream was closed."""
    seen = []

    async def handle(req):
        body = await req.body(limit=say.BODY_MAX)
        seen.append((req.method, req.path, dict(req.headers), body))
        if req.path.startswith("/core/api/stt/"):
            await until(lambda: hub["closed"], 3)  # the recording's stream is closed before STT is asked
            return stt_status, stt, {}
        if req.path == "/core/api/conversation/process":
            return conv_status, conv, {}
        if req.path == "/core/api/tts_get_url":
            if tts_status != 200:
                return tts_status, {"message": f"denied {TOKEN}"}, {}
            return tts_status, {"url": "http://ha.example.test" + tts_path, "path": tts_path}, {}
        if req.path == "/core" + TTS_PATH:
            return 200, AUDIO, {"Content-Type": "audio/mpeg"}
        return 404, {"message": "not found"}, {}
    server = await httpd.serve("127.0.0.1", 0, handle)
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/core", seen
    finally:
        await httpd.stop(server)


def steps(order):
    out = []
    for kind, value in order:
        if kind == "hub":
            out.append(f"hub {value}")
        elif kind == "mark":
            out.append(value)
        elif kind == (4, 1102):
            out.append("unlock")
        elif kind != (1, 6):
            out.append(f"{value['operType']} {value['operation']}")
    return out


ALL = ["unlock", "monitor start", "intercom start", "hub listen", "intercom end", "intercom start", "hub talk",
       "intercom end", "monitor end"]
LISTEN_ONLY = ["unlock", "monitor start", "intercom start", "hub listen", "intercom end", "monitor end"]


@pytest.fixture
def env(monkeypatch):
    """Token set, short recordings allowed, ffmpeg stubbed (the real one is tested below). Returns the stub inputs."""
    monkeypatch.setenv("SUPERVISOR_TOKEN", TOKEN)
    monkeypatch.setattr(say, "SECONDS_MIN", 0.1)
    monkeypatch.setattr(say, "MIC_DELAY", 0.05)
    seen = {"pcm": [], "tts": [], "pcm_out": PCM}

    async def to_pcm(flv):
        seen["pcm"].append(flv)
        return seen["pcm_out"]

    async def transcode(audio):
        seen["tts"].append(audio)
        return TALK_FLV
    monkeypatch.setattr(say, "to_pcm", to_pcm)
    monkeypatch.setattr(say, "transcode", transcode)
    return seen


@contextlib.asynccontextmanager
async def setup(tls_files, tmp_path, monkeypatch, sup=None, hub=None, bot=None, **opts):
    """App with the fakes wired in. Yields (app, order, supervisor requests, hub state)."""
    order = []
    async with fake_hub(order, **(hub or {})) as (rt_url, hub_state):
        async with fake_supervisor(hub_state, **(sup or {})) as (ha, sup_seen):
            monkeypatch.setattr(say, "HA", ha)
            opts = {"camera_pin": PIN, "rt_url": rt_url, **opts}
            async with app_ctx(tls_files, tmp_path, **opts) as (app, c, _, _):
                task = asyncio.create_task(robot(c, order, **(bot or {}))) if c is not None else None
                try:
                    yield app, order, sup_seen, hub_state
                finally:
                    if task is not None:
                        task.cancel()


async def post(app, body=BODY, headers=JSON, path="/api/assistant"):
    port = app.web.sockets[0].getsockname()[1]
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    status, _, data = await http_request(port, "POST", path, raw, headers, tls=False)
    return status, json.loads(data), data


def ha_paths(seen):
    return [p for _, p, _, _ in seen]


_WRITES = None  # list while a test records file writes (an audit hook cannot be removed, so it is gated)


def _audit(event, args):
    if event == "open" and _WRITES is not None:
        path, mode, flags = args
        if (isinstance(mode, str) and set(mode) & set("wax+")) or \
                (isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND)):
            _WRITES.append(path)


sys.addaudithook(_audit)


def test_write_recorder_sees_writes(tmp_path):
    global _WRITES
    _WRITES = []
    try:
        (tmp_path / "probe").write_bytes(b"x")
        os.close(os.open(tmp_path / "probe2", os.O_WRONLY | os.O_CREAT))
        (tmp_path / "probe").read_bytes()
    finally:
        writes, _WRITES = _WRITES, None
    assert [os.fspath(w) for w in writes] == [str(tmp_path / "probe"), str(tmp_path / "probe2")]


def test_one_viewer_listen_then_speak_in_order(tls_files, tmp_path, monkeypatch, env, caplog):
    caplog.set_level(logging.DEBUG)

    async def go():
        global _WRITES
        async with setup(tls_files, tmp_path, monkeypatch) as (app, order, sup, hub):
            before = sorted(tmp_path.rglob("*"))
            _WRITES = []
            try:
                status, body, raw = await post(app)
            finally:
                writes, _WRITES = _WRITES, None
            assert status == 200 and body == {"ok": True, "heard": HEARD, "reply": REPLY}
            assert writes == [] and sorted(tmp_path.rglob("*")) == before  # no audio on disk, nowhere
            assert TOKEN.encode() not in raw
            assert steps(order) == ALL
            mon_start, ic1, ic1_end, ic2, ic2_end, mon_end = [v for k, v in order if k == (1, 1)]
            session = mon_start["session"]
            assert ic1 == {"operType": "intercom", "operation": "start", "need_record_sound": True, "session": session}
            assert ic2 == {"operType": "intercom", "operation": "start", "need_record_sound": False, "session": session}
            assert ic1_end == ic2_end == {"operType": "intercom", "operation": "end", "session": session}
            assert mon_end["operation"] == "end" and mon_end["session"] == session
            # the FLV read stopped at `seconds`, and the stream was closed (before STT, see fake_supervisor)
            assert hub["closed"] == 1 and 0.3 <= hub["closed_at"] - hub["listen_at"] < 1.3
            [flv] = env["pcm"]
            assert flv.startswith(HUB_FLV) and len(flv) < 200 * len(PIECE)
            assert ha_paths(sup) == ["/core/api/stt/stt.whisper", "/core/api/conversation/process",
                                     "/core/api/tts_get_url", "/core" + TTS_PATH]
            assert all(h["authorization"] == f"Bearer {TOKEN}" for _, _, h, _ in sup)
            _, _, stt_headers, wav_body = sup[0]
            assert stt_headers["x-speech-content"] == SPEECH
            with wave.open(io.BytesIO(wav_body)) as w:
                assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 16000)
                assert w.readframes(w.getnframes()) == PCM
            assert json.loads(sup[1][3]) == {"text": HEARD, "language": "en-GB", "agent_id": "conversation.home_llm"}
            assert json.loads(sup[2][3]) == {"engine_id": "tts.piper", "message": REPLY, "language": "en-GB",
                                             "options": {"voice": "en_GB-alan-low"}}
            assert env["tts"] == [AUDIO]
            [(headers, data)] = hub["talk"]
            assert (headers["content-type"], data) == ("video/x-flv", TALK_FLV)
            assert "authorization" not in headers and TOKEN not in json.dumps(headers)
            assert app.camera.viewers == 0 and not app.say._busy
    run(go())
    assert "assistant: recorded" in caplog.text  # positive control: the capture sees this module
    assert TOKEN not in caplog.text and HEARD not in caplog.text and REPLY not in caplog.text


def test_conversation_id_reused_within_300_s_only(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, order, sup, hub):
            def conv_bodies():
                return [json.loads(b) for _, p, _, b in sup if p == "/core/api/conversation/process"]
            assert (await post(app))[0] == 200
            assert "conversation_id" not in conv_bodies()[-1]
            hub["closed"] = 0
            assert (await post(app))[0] == 200
            assert conv_bodies()[-1]["conversation_id"] == "conv-1"
            app.say._conversation = ("conv-1", time.monotonic() - 301)
            hub["closed"] = 0
            assert (await post(app))[0] == 200
            assert "conversation_id" not in conv_bodies()[-1]
    run(go())


@pytest.mark.parametrize("stt", [{"text": "", "result": "success"}, {"text": "   ", "result": "success"},
                                 {"text": HEARD, "result": "error"}, {"result": "success"}, "not json"])
def test_nothing_heard_200_and_no_conversation(tls_files, tmp_path, monkeypatch, env, stt):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, sup={"stt": stt}) as (app, order, sup, hub):
            status, body, _ = await post(app)
            assert status == 200 and body == {"ok": True, "heard": "", "reply": ""}
            assert ha_paths(sup) == ["/core/api/stt/stt.whisper"]
            assert steps(order) == LISTEN_ONLY and app.camera.viewers == 0  # exactly one monitor end
    run(go())


@pytest.mark.parametrize("conv", [{"response": {"speech": {}}}, {"response": {"speech": {"plain": {"speech": " "}}}},
                                  [], "not json"])
def test_empty_reply_200_and_nothing_spoken(tls_files, tmp_path, monkeypatch, env, conv):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, sup={"conv": conv}) as (app, order, sup, hub):
            status, body, _ = await post(app)
            assert status == 200 and body == {"ok": True, "heard": HEARD, "reply": ""}
            assert ha_paths(sup) == ["/core/api/stt/stt.whisper", "/core/api/conversation/process"]
            assert steps(order) == LISTEN_ONLY and hub["talk"] == []
    run(go())


def test_long_reply_is_cut_for_tts_and_no_voice_option(tls_files, tmp_path, monkeypatch, env):
    long = "x" * 1500
    conv = {"response": {"speech": {"plain": {"speech": long}}}}

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, sup={"conv": conv}) as (app, order, sup, hub):
            body = {k: v for k, v in BODY.items() if k not in ("voice", "language")}
            status, resp, _ = await post(app, body)
            assert status == 200 and resp["reply"] == long
            assert json.loads(sup[1][3])["language"] == "en"  # the default
            # no language in the body: the speech engine is asked without one and uses its own
            assert json.loads(sup[2][3]) == {"engine_id": "tts.piper", "message": "x" * 1000}
            assert sup[0][2]["x-speech-content"].endswith("; language=en")
            status, _, _ = await post(app, {**BODY, "voice": ""})
            assert status == 200 and "options" not in json.loads(sup[-2][3])
    run(go())


@pytest.mark.parametrize("raw", [
    {**BODY, "seconds": "abc"}, b'{"seconds": NaN, "stt": "stt.a", "agent": "conversation.a", "tts": "tts.a"}',
    b'{"seconds": Infinity, "stt": "stt.a", "agent": "conversation.a", "tts": "tts.a"}',
    {**BODY, "seconds": True}, {**BODY, "seconds": None}, {**BODY, "seconds": [3]},
    {**BODY, "stt": "stt.x/../y"}, {**BODY, "stt": "tts.whisper"}, {**BODY, "stt": "stt.Whisper"},
    {**BODY, "agent": "conversation.x/../y"}, {**BODY, "agent": "stt.whisper"}, {**BODY, "agent": None},
    {**BODY, "tts": "tts.piper\n"}, {**BODY, "tts": "conversation.home_llm"},
    {k: v for k, v in BODY.items() if k != "stt"}, {k: v for k, v in BODY.items() if k != "agent"},
    {k: v for k, v in BODY.items() if k != "tts"}, {**BODY, "volume": 3},
    {**BODY, "language": "e"}, {**BODY, "language": "en\n"}, {**BODY, "language": 7},
    {**BODY, "voice": "v" * 65}, {**BODY, "voice": "a\nb"}, {**BODY, "voice": 5}])
def test_bad_body_400_and_nothing_called(tls_files, tmp_path, monkeypatch, env, raw):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, order, sup, hub):
            status, resp, _ = await post(app, raw)
            assert status == 400 and resp["ok"] is False
            assert sup == [] and order == [] and hub["talk"] == []
            status, _, _ = await post(app, {**BODY, "voice": "v" * 64, "seconds": 0})  # positive control
            assert status == 200
    run(go())


def test_clamp_seconds():
    assert say.clamp_seconds(1) == 3 and say.clamp_seconds(-5) == 3 and say.clamp_seconds(100) == 15
    assert say.clamp_seconds(6) == 6 and say.clamp_seconds(4.5) == 4.5 and say.clamp_seconds(10 ** 400) == 15
    assert say.clamp_seconds(-(10 ** 400)) == 3
    for bad in (math.nan, math.inf, -math.inf, True, False, "6", None, [6], {"s": 6}):
        assert say.clamp_seconds(bad) is None


@pytest.mark.parametrize("raw, headers, code", [
    (b"{not json", JSON, 400), (b'["stt"]', JSON, 400), (json.dumps(BODY).encode(), {"Content-Type": "text/plain"}, 415)])
def test_gate_refusals(tls_files, tmp_path, monkeypatch, env, raw, headers, code):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, order, sup, hub):
            status, _, _ = await post(app, raw, headers)
            assert status == code and sup == [] and order == []
    run(go())


def test_peer_outside_the_allowlist_403_and_get_405(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, order, sup, hub):
            port = app.web.sockets[0].getsockname()[1]
            status, hdrs, _ = await http_request(port, "GET", "/api/assistant", tls=False)
            assert status == 405 and hdrs["allow"] == "POST"
            monkeypatch.setattr(web, "EXTRAS_PEERS", {"172.30.32.1"})  # the test client (127.0.0.1) is now outside
            status, _, _ = await post(app)
            assert status == 403 and sup == [] and order == []
            monkeypatch.setattr(web, "EXTRAS_PEERS", {"127.0.0.1"})
            assert (await post(app))[0] == 200  # positive control
    run(go())


@pytest.mark.parametrize("opts", [{"camera_pin": ""}, {"rt_url": ""}])
def test_404_without_real_time_video(tls_files, tmp_path, monkeypatch, env, opts):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, **opts) as (app, order, sup, hub):
            assert (await post(app))[0] == 404 and sup == [] and order == []
    run(go())


def test_missing_token_500_and_no_robot_call(tls_files, tmp_path, monkeypatch, env):
    monkeypatch.delenv("SUPERVISOR_TOKEN")

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, order, sup, hub):
            status, body, _ = await post(app)
            assert status == 500 and body["error"] == "no Home Assistant API token" and sup == [] and order == []
    run(go())


def test_live_viewer_open_409(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, order, sup, hub):
            await app.camera.open_viewer()
            sent = len(order)
            status, body, _ = await post(app)
            assert status == 409 and body["error"] == "real-time video is open"
            assert sup == [] and len(order) == sent and app.camera.viewers == 1
            await app.camera.close_viewer()
            assert (await post(app))[0] == 200  # positive control
    run(go())


def test_clips_running_409(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, order, sup, hub):
            app.camera._task = asyncio.create_task(asyncio.sleep(30))  # stands in for the clip loop
            status, body, _ = await post(app)
            assert status == 409 and body["error"] == "near-live clips are running" and sup == [] and order == []
            app.camera._task.cancel()
    run(go())


def test_say_and_assistant_exclude_each_other(tls_files, tmp_path, monkeypatch, env):
    hold = asyncio.Event()

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, hub={"hold": hold}) as (app, order, sup, hub):
            first = asyncio.create_task(post(app))  # the assistant holds on the hub's /talk
            await until(lambda: hub["talk"])
            status, body, _ = await post(app, {"message": "hi"}, path="/api/say")
            assert status == 409 and body["error"] == "another audio operation is running"
            status, body, _ = await post(app)
            assert status == 409 and body["error"] == "another audio operation is running"
            hold.set()
            assert (await first)[0] == 200
            assert len(hub["talk"]) == 1 and ha_paths(sup).count("/core/api/tts_get_url") == 1
            # and the other way round: an assistant request while say plays
            hold.clear()
            say_task = asyncio.create_task(post(app, {"message": "hi"}, path="/api/say"))
            await until(lambda: len(hub["talk"]) == 2)
            status, body, _ = await post(app)
            assert status == 409 and body["error"] == "another audio operation is running"
            hold.set()
            assert (await say_task)[0] == 200
    run(go())


def test_hub_stream_non_200_502_and_cleanup(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, hub={"listen_status": 500}) as (app, order, sup, hub):
            status, body, _ = await post(app)
            assert status == 502 and body == {"ok": False, "error": "hub answered 500"}
            assert steps(order) == LISTEN_ONLY and sup == [] and env["pcm"] == []
            assert app.camera.viewers == 0 and not app.say._busy
    run(go())


def test_hub_stream_unreachable_502_and_cleanup(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, rt_url="http://127.0.0.1:9/live.flv") as (app, order, sup, _):
            status, body, _ = await post(app)
            assert status == 502 and body["error"] == "hub stream failed"
            assert steps(order) == [s for s in LISTEN_ONLY if s != "hub listen"] and sup == []
    run(go())


def test_hub_stream_stall_502_and_cleanup(tls_files, tmp_path, monkeypatch, env):
    monkeypatch.setattr(say, "RECORD_READ_TIMEOUT", 0.2)

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, hub={"stall": True}) as (app, order, sup, hub):
            started = time.monotonic()
            status, body, _ = await post(app, {**BODY, "seconds": 3})
            assert status == 502 and body["error"] == "hub stream failed" and time.monotonic() - started < 2
            assert steps(order) == LISTEN_ONLY and sup == []
    run(go())


def test_recording_stops_at_the_byte_cap(tls_files, tmp_path, monkeypatch, env):
    monkeypatch.setattr(say, "RECORD_MAX", 5000)

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, order, sup, hub):
            started = time.monotonic()
            status, _, _ = await post(app, {**BODY, "seconds": 5})
            assert status == 200 and time.monotonic() - started < 3
            assert [len(f) for f in env["pcm"]] == [5000]
    run(go())


DENIED = {"message": f"denied {TOKEN}"}  # HA echoing the token must not leak it


@pytest.mark.parametrize("sup, path, status", [
    ({"stt_status": 500, "stt": DENIED}, "/api/stt/stt.whisper", 500),
    ({"conv_status": 404, "conv": DENIED}, "/api/conversation/process", 404), ({"tts_status": 401}, "/api/tts_get_url", 401)])
def test_ha_failure_502_with_path_and_status(tls_files, tmp_path, monkeypatch, env, sup, path, status):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, sup=sup) as (app, order, seen, hub):
            code, body, raw = await post(app)
            assert code == 502 and body["ok"] is False and body["path"] == path and body["status"] == status
            assert body["body"].startswith('{"message":"denied ') and TOKEN.encode() not in raw
            assert ha_paths(seen)[-1] == "/core" + path
            assert steps(order) == LISTEN_ONLY and hub["talk"] == []  # nothing spoken, the viewer closed
    run(go())


def test_path_capped_in_502(tls_files, tmp_path, monkeypatch, env):
    long = "/api/tts_proxy/" + "a" * 200  # the longest path the pattern accepts; HA answers 404 for it

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, sup={"tts_path": long}) as (app, order, seen, hub):
            status, body, _ = await post(app)
            assert status == 502 and body["status"] == 404 and body["path"] == long[:200]
            assert ha_paths(seen)[-1] == "/core" + long  # positive control: that path was fetched
    run(go())


def test_supervisor_unreachable_502_with_path(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, order, sup, hub):
            monkeypatch.setattr(say, "HA", "http://127.0.0.1:9/core")
            status, body, _ = await post(app)
            assert status == 502 and body["error"] == "Home Assistant not reachable"
            assert body["path"] == "/api/stt/stt.whisper" and steps(order) == LISTEN_ONLY
    run(go())


def test_hub_talk_error_502_with_the_same_body(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, hub={"talk_status": 500}) as (app, order, sup, hub):
            status, body, _ = await post(app)
            assert status == 502 and body == {"ok": False, "heard": HEARD, "reply": REPLY}
            assert steps(order) == ALL and app.camera.viewers == 0
    run(go())


def test_conversion_failure_500_and_short_recording_500(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, order, sup, hub):
            env["pcm_out"] = b"\x00" * 100  # under 1000 bytes of WAV
            status, body, _ = await post(app)
            assert status == 500 and body == {"ok": False, "error": "recording is empty"}
            assert steps(order) == LISTEN_ONLY and sup == []

            async def broken(flv):
                raise camera.ClipFailed("ffmpeg exit 1, 0 bytes")
            monkeypatch.setattr(say, "to_pcm", broken)
            hub["closed"] = 0
            status, body, _ = await post(app)
            assert status == 500 and body == {"ok": False, "error": "audio conversion failed"} and sup == []
            assert app.camera.viewers == 0 and not app.say._busy
    run(go())


def test_listening_intercom_refused_502_and_cleanup(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, bot={"start_code": -1}) as (app, order, sup, hub):
            status, body, _ = await post(app)
            assert status == 502 and body["error"] == "intercom start refused" and sup == []
            assert steps(order) == ["unlock", "monitor start", "intercom start", "intercom end", "monitor end"]
    run(go())


def test_listening_intercom_start_timeout_still_sends_end(tls_files, tmp_path, monkeypatch, env):
    monkeypatch.setattr(camera, "CALL_TIMEOUT", 0.3)

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, bot={"answer_start": False}) as (app, order, sup, hub):
            status, _, _ = await post(app)
            assert status == 504 and sup == []
            assert steps(order) == ["unlock", "monitor start", "intercom start", "intercom end", "monitor end"]
    run(go())


def test_cancel_mid_recording_still_ends_intercom_and_closes_the_viewer(tls_files, tmp_path, monkeypatch, env):
    async def go():
        bot = {"end_delay": 0.3}
        async with setup(tls_files, tmp_path, monkeypatch, bot=bot) as (app, order, sup, hub):
            intercom = app.camera.intercom

            async def marking(session, operation, **fields):
                result = await intercom(session, operation, **fields)
                if operation == "end":
                    order.append(("mark", "intercom end answered"))
                return result
            close_viewer = app.camera.close_viewer

            async def closing():  # marked app-side: the fake robot answers one command at a time
                order.append(("mark", "viewer close"))
                await close_viewer()
            monkeypatch.setattr(app.camera, "intercom", marking)
            monkeypatch.setattr(app.camera, "close_viewer", closing)
            task = asyncio.create_task(app.say.assistant({**BODY, "seconds": 5}))
            await until(lambda: ("hub", "listen") in order)  # recording
            task.cancel()
            await until(lambda: "intercom end" in steps(order))
            task.cancel()  # a second cancel while intercom end waits for its reply: the cleanup is shielded
            with pytest.raises(asyncio.CancelledError):
                await task
            # monitor end waits for the intercom end reply, even after the second cancel
            await until(lambda: steps(order) == LISTEN_ONLY[:-1] + ["intercom end answered", "viewer close",
                                                                     "monitor end"])
            await until(lambda: hub["closed"] == 1)
            assert app.camera.viewers == 0 and not app.say._busy and sup == []
    run(go())


@pytest.mark.parametrize("seconds, hub_opts, expected", [
    (5, {}, LISTEN_ONLY),  # the total runs out while listening
    (0.3, {"hold": True}, ALL)])  # ... while the hub plays the reply
def test_total_timeout_504_and_cleanup(tls_files, tmp_path, monkeypatch, env, seconds, hub_opts, expected):
    monkeypatch.setattr(say, "ASSISTANT_TOTAL", 1.0)

    async def go():
        hold = asyncio.Event()
        hub_opts_ = {"hold": hold} if hub_opts else {}
        async with setup(tls_files, tmp_path, monkeypatch, hub=hub_opts_) as (app, order, sup, hub):
            status, body, _ = await post(app, {**BODY, "seconds": seconds})
            assert status == 504 and body["ok"] is False
            assert steps(order) == expected and app.camera.viewers == 0 and not app.say._busy
            hold.set()
    run(go())


def test_robot_offline_503(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, robot=False) as (app, order, sup, hub):
            status, body, _ = await post(app)
            assert status == 503 and body["error"] == "robot offline" and sup == []
            assert app.camera.viewers == 0 and not app.say._busy
    run(go())


# real ffmpeg

@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_real_ffmpeg_hub_flv_to_wav():
    # an FLV like the hub's: a video track and AAC audio (a 440 Hz tone, 1 s)
    flv = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=5",
         "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000", "-t", "1", "-c:v", "flv1", "-c:a", "aac",
         "-f", "flv", "pipe:1"], capture_output=True, check=True, timeout=60).stdout
    pcm = run(say.to_pcm(flv))
    seconds, peak, rms = say.levels(pcm)
    assert 0.9 < seconds < 1.2 and peak > 1000 and rms > 500
    cut = run(say.to_pcm(flv[:len(flv) * 2 // 3 + 7]))  # a recording always ends mid-tag
    assert 0.3 < say.levels(cut)[0] < seconds
    wav = say.to_wav(pcm)
    with wave.open(io.BytesIO(wav)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) == (1, 2, 16000, len(pcm) // 2)
    with pytest.raises(camera.ClipFailed):
        run(say.to_pcm(b"not a flv"))


def test_levels():
    assert say.levels(b"") == (0.0, 0, 0.0)
    seconds, peak, rms = say.levels(b"\x00\x10\x00\xf0" * 8000)  # +4096, -4096
    assert (seconds, peak, rms) == (1.0, 4096, 4096.0)
