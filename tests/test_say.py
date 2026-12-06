"""EXTRAS slice 4: POST /api/say (§6.3, §6.4, §6.6) against a fake Supervisor, a fake hub and a fake robot."""
import asyncio
import contextlib
import io
import json
import logging
import os
import shutil
import sys
import wave

import pytest
from conftest import http_request
from test_camera import PIN, op, until
from test_cloud_api import app_ctx, ctrl, reply, run

from mova_local import camera, httpd, say, web

TOKEN = "supervisor-token-placeholder-5f3a91"
MESSAGE = "Dinner is ready in five minutes"
AUDIO = b"ID3 synthetic tts audio " * 40
FLV = b"FLV\x01\x04\x00\x00\x00\x09" + b"\x08" * 300
TTS_PATH = "/api/tts_proxy/0123abcd_en_-_tts.piper.mp3"
JSON = {"Content-Type": "application/json"}


@contextlib.asynccontextmanager
async def fake_supervisor(tts_status=200, tts_reply=None, audio_status=200, audio=AUDIO):
    """HA core behind the Supervisor: tts_get_url, then the tts_proxy file. Records every request."""
    seen = []

    async def handle(req):
        body = await req.body()
        seen.append((req.method, req.path, dict(req.headers), body))
        if req.path == "/core/api/tts_get_url":
            reply_ = tts_reply if tts_reply is not None else {"url": "http://ha.example.test" + TTS_PATH, "path": TTS_PATH}
            return tts_status, reply_, {}
        if req.path == "/core" + TTS_PATH:
            return audio_status, audio, {"Content-Type": "audio/mpeg"}
        return 404, {"message": "not found"}, {}
    server = await httpd.serve("127.0.0.1", 0, handle)
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/core", seen
    finally:
        await httpd.stop(server)


@contextlib.asynccontextmanager
async def fake_hub(order, status=200, hold=None):
    """The external hub's POST /talk: appends "hub" to the robot's order list; waits on hold when given."""
    seen = []

    async def handle(req):
        body = await req.body()
        seen.append((req.method, req.path, dict(req.headers), body))
        order.append(("hub", {}))
        if hold is not None:
            await hold.wait()
        return status, "played" if status == 200 else "talk failed", {}
    server = await httpd.serve("127.0.0.1", 0, handle)
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/live.flv", seen
    finally:
        await httpd.stop(server)


async def robot(c, seen, start_code=0, answer_start=True, end_code=0, answer_end=True, end_delay=0.0, monitor_code=0):
    """Answers like the robot: PIN unlock code 2, intercom start/end and monitor start with the given codes (or
    nothing), everything else 0."""
    while True:
        cmd = await ctrl(c, timeout=30)
        kind, value = op(cmd)
        seen.append((kind, value))
        what = (value.get("operType"), value.get("operation"))
        code = 2 if kind == (4, 1102) else {("intercom", "start"): start_code, ("intercom", "end"): end_code,
                                             ("monitor", "start"): monitor_code}.get(what, 0)
        if (what == ("intercom", "start") and not answer_start) or (what == ("intercom", "end") and not answer_end):
            continue
        if what == ("intercom", "end"):
            await asyncio.sleep(end_delay)
        await reply(c, cmd["id"], {"code": code, "out": []})


def steps(seen):
    return ["hub" if k == "hub" else "unlock" if k == (4, 1102) else f"{v['operType']} {v['operation']}"
            for k, v in seen if k != (1, 6)]


ALL = ["unlock", "monitor start", "intercom start", "hub", "intercom end", "monitor end"]


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("SUPERVISOR_TOKEN", TOKEN)
    flvs = []

    async def transcode(audio):  # ffmpeg stubbed; the real one is tested below
        flvs.append(audio)
        return FLV
    monkeypatch.setattr(say, "transcode", transcode)
    return flvs


async def post(app, body, headers=JSON):
    port = app.web.sockets[0].getsockname()[1]
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    status, _, data = await http_request(port, "POST", "/api/say", raw, headers, tls=False)
    return status, json.loads(data), data


@contextlib.asynccontextmanager
async def setup(tls_files, tmp_path, monkeypatch, sup=None, hub=None, bot=None, **opts):
    """App with the fakes wired in. Yields (app, robot client, order list, supervisor requests, hub requests)."""
    order = []
    async with fake_supervisor(**(sup or {})) as (ha, sup_seen):
        monkeypatch.setattr(say, "HA", ha)
        async with fake_hub(order, **(hub or {})) as (rt_url, hub_seen):
            opts = {"camera_pin": PIN, "rt_url": rt_url, **opts}
            async with app_ctx(tls_files, tmp_path, **opts) as (app, c, _, _):
                task = asyncio.create_task(robot(c, order, **(bot or {}))) if c is not None else None
                try:
                    yield app, c, order, sup_seen, hub_seen
                finally:
                    if task is not None:
                        task.cancel()


def test_say_plays_in_order_and_keeps_the_token_to_the_supervisor(tls_files, tmp_path, monkeypatch, env, caplog):
    caplog.set_level(logging.DEBUG)

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, sup, hub):
            status, body, raw = await post(app, {"message": f"  {MESSAGE} ", "language": "en-GB"})
            assert status == 200 and body == {"ok": True, "status": 200, "hub": "played"}
            assert TOKEN.encode() not in raw
            assert steps(order) == ALL
            (_, mon_start), (_, ic_start), (_, ic_end), (_, mon_end) = \
                [(k, v) for k, v in order if k == (1, 1)]
            session = mon_start["session"]
            assert ic_start == {"operType": "intercom", "operation": "start", "need_record_sound": False,
                                "session": session}
            assert list(ic_start) == ["operType", "operation", "need_record_sound", "session"]  # no token fields
            assert ic_end == {"operType": "intercom", "operation": "end", "session": session}
            assert mon_end["operation"] == "end" and mon_end["session"] == session
            assert [(m, p) for m, p, _, _ in sup] == [("POST", "/core/api/tts_get_url"), ("GET", "/core" + TTS_PATH)]
            assert all(h["authorization"] == f"Bearer {TOKEN}" for _, _, h, _ in sup)
            assert json.loads(sup[0][3]) == {"engine_id": "tts.piper", "message": MESSAGE, "language": "en-GB"}
            assert env == [AUDIO]
            [(method, path, headers, data)] = hub
            assert (method, path, headers["content-type"], data) == ("POST", "/talk", "video/x-flv", FLV)
            assert "authorization" not in headers and TOKEN not in json.dumps(headers)
            assert app.camera.viewers == 0 and not app.say._busy
    run(go())
    assert "say:" in caplog.text  # positive control: the capture sees this module
    assert TOKEN not in caplog.text and MESSAGE not in caplog.text


def test_engine_and_no_language(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, sup, hub):
            status, _, _ = await post(app, {"message": "hi", "engine": "tts.home_assistant_cloud"})
            assert status == 200
            assert json.loads(sup[0][3]) == {"engine_id": "tts.home_assistant_cloud", "message": "hi"}
    run(go())


@pytest.mark.parametrize("body", [
    {}, {"engine": "tts.piper"}, {"message": ""}, {"message": "   "}, {"message": "x" * 1001}, {"message": 5},
    {"message": None}, {"message": "hi", "volume": 3}, {"message": "hi", "engine": "tts.x/../y"},
    {"message": "hi", "engine": "stt.piper"}, {"message": "hi", "engine": "tts.Piper"},
    {"message": "hi", "engine": "tts.piper\n"}, {"message": "hi", "engine": None},
    {"message": "hi", "language": "e"}, {"message": "hi", "language": "en\n"}, {"message": "hi", "language": 7},
    {"message": "hi", "language": "en-US-x"}])
def test_bad_body_400_and_no_ha_call(tls_files, tmp_path, monkeypatch, env, body):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, sup, hub):
            status, resp, _ = await post(app, body)
            assert status == 400 and resp["ok"] is False
            assert sup == [] and order == [] and hub == []
            status, _, _ = await post(app, {"message": "x" * 1000})  # positive control: the limit itself passes
            assert status == 200
    run(go())


@pytest.mark.parametrize("raw, headers, code, error", [
    (b"{not json", JSON, 400, "body is not valid JSON"), (b'["message"]', JSON, 400, "body must be a JSON object"),
    (b'{"message": "hi"}', {"Content-Type": "text/plain"}, 415, "Content-Type must be application/json")])
def test_gate_refusals(tls_files, tmp_path, monkeypatch, env, raw, headers, code, error):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, sup, hub):
            status, body, _ = await post(app, raw, headers)
            assert status == code and body["error"] == error and sup == [] and order == []
    run(go())


def test_peer_outside_the_allowlist_403(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, sup, hub):
            monkeypatch.setattr(web, "EXTRAS_PEERS", {"172.30.32.1"})  # the test client (127.0.0.1) is now outside
            status, body, _ = await post(app, {"message": "hi"})
            assert status == 403 and body["ok"] is False and sup == [] and order == []
            monkeypatch.setattr(web, "EXTRAS_PEERS", {"127.0.0.1"})
            status, _, _ = await post(app, {"message": "hi"})
            assert status == 200  # positive control
    run(go())


def test_get_is_405(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, sup, hub):
            port = app.web.sockets[0].getsockname()[1]
            status, hdrs, _ = await http_request(port, "GET", "/api/say", tls=False)
            assert status == 405 and hdrs["allow"] == "POST" and sup == []
    run(go())


@pytest.mark.parametrize("opts", [{"camera_pin": ""}, {"rt_url": ""}])
def test_404_without_real_time_video(tls_files, tmp_path, monkeypatch, env, opts):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, **opts) as (app, c, order, sup, hub):
            status, _, _ = await post(app, {"message": "hi"})
            assert status == 404 and sup == [] and order == []
    run(go())


def test_missing_token_500_and_no_ha_call(tls_files, tmp_path, monkeypatch, env):
    monkeypatch.delenv("SUPERVISOR_TOKEN")

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, sup, hub):
            status, _, _ = await post(app, {"message": "hi"})
            assert status == 500 and sup == [] and order == []
            monkeypatch.setenv("SUPERVISOR_TOKEN", "two words")  # would split the header line
            status, _, _ = await post(app, {"message": "hi"})
            assert status == 500 and sup == []
            monkeypatch.setenv("SUPERVISOR_TOKEN", TOKEN)  # read at call time: positive control
            status, _, _ = await post(app, {"message": "hi"})
            assert status == 200
    run(go())


def test_tts_error_502_with_status_and_body_without_the_token(tls_files, tmp_path, monkeypatch, env):
    sup = {"tts_status": 401, "tts_reply": {"message": f"bad token {TOKEN} " + "x" * 300}}

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, sup=sup) as (app, c, order, seen, hub):
            status, body, raw = await post(app, {"message": "hi"})
            assert status == 502 and body["ok"] is False and body["status"] == 401
            assert body["body"].startswith('{"message":"bad token ') and len(body["body"]) == 200
            assert TOKEN.encode() not in raw
            assert len(seen) == 1 and order == [] and hub == []  # no audio fetch, nothing to the robot
    run(go())


@pytest.mark.parametrize("path", [
    "/api/tts_proxy/../../addons/self/info", "/api/tts_proxy/..", "/api/tts_proxy/.", "/api/tts_proxy/a/b.mp3",
    "//evil.example.test/api/tts_proxy/x.mp3", "http://evil.example.test/api/tts_proxy/x.mp3",
    "/api/tts_proxy/x.mp3\n", "/api/tts_proxy/x y.mp3", "/api/tts_proxy/", "/api/states", "/api/tts_proxy/x%2f.mp3",
    "/api/tts_proxy/" + "a" * 201, 5, None])
def test_tts_path_outside_the_pattern_is_not_fetched(tls_files, tmp_path, monkeypatch, env, path):
    sup = {"tts_reply": {"url": "http://evil.example.test/x.mp3", "path": path}}
    calls = []
    fetch = say.fetch

    async def recording(method, url, *args):  # counts requests the fake server could not parse, too
        calls.append(url)
        return await fetch(method, url, *args)
    monkeypatch.setattr(say, "fetch", recording)

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, sup=sup) as (app, c, order, seen, hub):
            calls.clear()  # start-up's own Supervisor reads are not the say's
            seen.clear()
            status, body, _ = await post(app, {"message": "hi"})
            assert status == 502 and body["ok"] is False
            assert len(calls) == 1 and calls[0].endswith("/core/api/tts_get_url")
            assert [p for _, p, _, _ in seen] == ["/core/api/tts_get_url"] and order == [] and hub == []
    run(go())


@pytest.mark.parametrize("reply_", [{"url": "x"}, [TTS_PATH], "path"])
def test_tts_reply_without_a_path_502(tls_files, tmp_path, monkeypatch, env, reply_):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, sup={"tts_reply": reply_}) as (app, c, order, seen, hub):
            status, _, _ = await post(app, {"message": "hi"})
            assert status == 502 and len(seen) == 1 and order == []
    run(go())


@pytest.mark.parametrize("sup", [{"audio": b""}, {"audio_status": 404}, {"audio_status": 302}])
def test_empty_or_failed_audio_502(tls_files, tmp_path, monkeypatch, env, sup):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, sup=sup) as (app, c, order, seen, hub):
            status, body, _ = await post(app, {"message": "hi"})
            assert status == 502 and body["ok"] is False and len(seen) == 2 and order == [] and env == []
    run(go())


def test_supervisor_unreachable_502(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, seen, hub):
            monkeypatch.setattr(say, "HA", "http://127.0.0.1:9/core")
            status, body, _ = await post(app, {"message": "hi"})
            assert status == 502 and body["error"] == "Home Assistant not reachable" and order == []
    run(go())


def test_transcode_failure_500_and_no_robot_call(tls_files, tmp_path, monkeypatch, env):
    async def broken(audio):
        raise camera.ClipFailed("ffmpeg exit 1, 0 bytes")
    monkeypatch.setattr(say, "transcode", broken)

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, seen, hub):
            status, body, _ = await post(app, {"message": "hi"})
            assert status == 500 and body == {"ok": False, "error": "audio conversion failed"} and order == []
    run(go())


def test_hub_error_502_and_intercom_end_still_sent(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, hub={"status": 500}) as (app, c, order, seen, hub):
            status, body, _ = await post(app, {"message": "hi"})
            assert status == 502 and body == {"ok": False, "status": 500, "hub": "talk failed"}
            assert steps(order) == ALL and app.camera.viewers == 0
    run(go())


def test_hub_unreachable_502_and_intercom_end_still_sent(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, rt_url="http://127.0.0.1:9/live.flv") as (app, c, order, _, _):
            status, body, _ = await post(app, {"message": "hi"})
            assert status == 502 and body["error"] == "hub not reachable"
            assert steps(order) == [s for s in ALL if s != "hub"] and app.camera.viewers == 0
    run(go())


def test_intercom_start_timeout_still_sends_intercom_end(tls_files, tmp_path, monkeypatch, env):
    monkeypatch.setattr(camera, "CALL_TIMEOUT", 0.3)

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, bot={"answer_start": False}) as (app, c, order, _, hub):
            status, _, _ = await post(app, {"message": "hi"})
            assert status == 504 and hub == []
            assert steps(order) == ["unlock", "monitor start", "intercom start", "intercom end", "monitor end"]
    run(go())


def test_intercom_start_refused_502_and_intercom_end_sent(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, bot={"start_code": -1}) as (app, c, order, _, hub):
            status, body, _ = await post(app, {"message": "hi"})
            assert status == 502 and body["error"] == "intercom start refused" and hub == []
            assert steps(order) == ["unlock", "monitor start", "intercom start", "intercom end", "monitor end"]
    run(go())


@pytest.mark.parametrize("bot", [{"answer_end": False}, {"end_code": -1}])
def test_failed_intercom_end_still_ends_the_monitor(tls_files, tmp_path, monkeypatch, env, bot):
    monkeypatch.setattr(camera, "CALL_TIMEOUT", 0.3)

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, bot=bot) as (app, c, order, _, hub):
            status, body, _ = await post(app, {"message": "hi"})
            assert status == 200 and body["ok"] is True  # the hub played; the end is logged, not fatal
            assert steps(order) == ALL and app.camera.viewers == 0 and not app.say._busy
    run(go())


def test_monitor_start_refused_502_and_no_intercom(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, bot={"monitor_code": -1}) as (app, c, order, _, hub):
            status, body, _ = await post(app, {"message": "hi"})
            assert status == 502 and body["error"] == "camera start failed" and hub == []
            assert steps(order) == ["unlock", "monitor start"] and app.camera.viewers == 0
    run(go())


def test_viewer_opened_during_tts_409_and_left_alone(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, _, hub):
            async def transcode(audio):  # a live viewer arrives after the up-front check
                await app.camera.open_viewer()
                return FLV
            monkeypatch.setattr(say, "transcode", transcode)
            status, body, _ = await post(app, {"message": "hi"})
            assert status == 409 and body["error"] == "real-time video is open" and hub == []
            assert steps(order) == ["unlock", "monitor start"] and app.camera.viewers == 1  # its session untouched
            await app.camera.close_viewer()
    run(go())


def test_cancel_mid_talk_still_ends_intercom_and_monitor(tls_files, tmp_path, monkeypatch, env):
    hold = asyncio.Event()

    async def go():
        bot = {"end_delay": 0.3}
        async with setup(tls_files, tmp_path, monkeypatch, hub={"hold": hold}, bot=bot) as (app, c, order, _, hub):
            task = asyncio.create_task(app.say.handle({"message": "hi"}))
            await until(lambda: hub)  # the hub is playing
            task.cancel()
            await until(lambda: "intercom end" in steps(order))
            task.cancel()  # a second cancel while intercom end waits for its reply: the cleanup is shielded
            with pytest.raises(asyncio.CancelledError):
                await task
            await until(lambda: steps(order) == ALL)
            assert app.camera.viewers == 0 and not app.say._busy
            hold.set()
    run(go())


def test_total_timeout_504_and_cleanup(tls_files, tmp_path, monkeypatch, env):
    monkeypatch.setattr(say, "TOTAL", 0.5)
    hold = asyncio.Event()

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, hub={"hold": hold}) as (app, c, order, _, hub):
            status, _, _ = await post(app, {"message": "hi"})
            assert status == 504 and steps(order) == ALL and app.camera.viewers == 0
            hold.set()
    run(go())


def test_robot_offline_503(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, robot=False) as (app, c, order, seen, hub):
            status, body, _ = await post(app, {"message": "hi"})
            assert status == 503 and body["error"] == "robot offline" and hub == []
            assert app.camera.viewers == 0 and not app.say._busy
    run(go())


def test_live_viewer_open_409(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, seen, hub):
            await app.camera.open_viewer()
            status, body, _ = await post(app, {"message": "hi"})
            assert status == 409 and body["error"] == "real-time video is open" and seen == [] and hub == []
            with pytest.raises(camera.Busy):  # the same refusal inside the viewer lock (no race window)
                await app.camera.open_viewer(exclusive=True)
            assert app.camera.viewers == 1
            await app.camera.close_viewer()
            status, _, _ = await post(app, {"message": "hi"})
            assert status == 200  # positive control
    run(go())


def test_clips_running_409(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, seen, hub):
            app.camera._task = asyncio.create_task(asyncio.sleep(30))  # stands in for the clip loop
            status, body, _ = await post(app, {"message": "hi"})
            assert status == 409 and body["error"] == "near-live clips are running" and seen == [] and order == []
            app.camera._task.cancel()
    run(go())


def test_second_say_while_one_runs_409(tls_files, tmp_path, monkeypatch, env):
    hold = asyncio.Event()

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, hub={"hold": hold}) as (app, c, order, seen, hub):
            first = asyncio.create_task(post(app, {"message": "first"}))
            await until(lambda: hub)
            status, body, _ = await post(app, {"message": "second"})
            assert status == 409 and body["error"] == "another audio operation is running"
            hold.set()
            assert (await first)[0] == 200
            assert len(seen) == 2 and len(hub) == 1  # the second never reached HA
    run(go())


def test_hub_url():
    assert say.hub_url("http://192.0.2.5:8080/live.flv") == "http://192.0.2.5:8080/talk"
    assert say.hub_url("http://192.0.2.5:8080") == "http://192.0.2.5:8080/talk"
    assert say.hub_url("http://hub.example.test/a/live.flv?x=1") == "http://hub.example.test/a/talk"


# the HTTP client

@contextlib.asynccontextmanager
async def raw_server(answer):
    async def client(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(answer)
        await writer.drain()
        writer.close()
    server = await asyncio.start_server(client, "127.0.0.1", 0)
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/x"
    finally:
        server.close()


@pytest.mark.parametrize("answer, expected", [
    (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5;x=1\r\nhello\r\n6\r\n world\r\n0\r\n\r\n", (200, b"hello world")),
    (b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nabc", (200, b"abc")),
    (b"HTTP/1.0 200 OK\r\n\r\nuntil close", (200, b"until close")),
    (b"HTTP/1.1 302 Found\r\nLocation: http://evil.example.test/\r\nContent-Length: 0\r\n\r\n", (302, b""))])
def test_fetch_bodies_and_no_redirect(answer, expected):
    async def go():
        async with raw_server(answer) as url:
            assert await say.fetch("GET", url) == expected
    run(go())


@pytest.mark.parametrize("answer", [
    b"HTTP/1.1 200 OK\r\nContent-Length: 11\r\n\r\n",
    b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nB\r\n",
    b"HTTP/1.1 200 OK\r\n\r\n" + b"z" * 11])
def test_fetch_caps_bodies(monkeypatch, answer):
    monkeypatch.setattr(say, "BODY_MAX", 10)

    async def go():
        async with raw_server(answer) as url:
            with pytest.raises(ValueError):
                await say.fetch("GET", url)
    run(go())


# ffmpeg

def wav(seconds=0.5):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes(b"\x00\x10" * int(22050 * seconds))
    return buf.getvalue()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_real_ffmpeg_makes_an_audio_only_flv():
    out = run(say.transcode(wav()))
    assert out[:3] == b"FLV" and out[4] == 0x04  # flags: audio, no video
    pos = 13  # first tag, after the 9-byte header and PreviousTagSize0
    while out[pos] != 8:  # skip the script tag (onMetaData) to the first audio tag
        pos += 11 + int.from_bytes(out[pos + 1:pos + 4]) + 4
    data = out[pos + 11:]
    assert data[0] >> 4 == 10 and data[1] == 0  # AAC, sequence header first
    asc = data[2:4]  # AudioSpecificConfig: sampling index 8 = 16 kHz, channel config 1 = mono
    assert ((asc[0] & 7) << 1 | asc[1] >> 7, asc[1] >> 3 & 15) == (8, 1)
    with pytest.raises(camera.ClipFailed):
        run(say.transcode(b"not audio at all"))


def test_ffmpeg_timeout_kills_it(monkeypatch, tmp_path):
    pidfile = tmp_path / "pid"
    fake = tmp_path / "slow-ffmpeg"
    fake.write_text(f"#!{sys.executable}\nimport os, time\nopen({str(pidfile)!r}, 'w').write(str(os.getpid()))\n"
                    "time.sleep(30)\n")
    fake.chmod(0o755)
    monkeypatch.setattr(camera, "FFMPEG", str(fake))
    monkeypatch.setattr(say, "FFMPEG_TIMEOUT", 1.0)
    with pytest.raises(TimeoutError):
        run(say.transcode(b"x"))
    with pytest.raises(ProcessLookupError):
        os.kill(int(pidfile.read_text()), 0)  # reaped, not left running


def test_rt_flv_is_409_while_a_say_holds_the_exclusive_viewer(tls_files, tmp_path, monkeypatch, env):
    hold = asyncio.Event()

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, hub={"hold": hold}) as (app, c, order, _, hub):
            task = asyncio.create_task(post(app, {"message": "hi"}))
            await until(lambda: hub)  # the hub is playing inside the say's viewer
            with pytest.raises(camera.Busy):
                await app.camera.open_viewer()
            port = app.web.sockets[0].getsockname()[1]
            status, _, _ = await http_request(port, "GET", "/api/live/rt.flv", tls=False)
            assert status == 409 and app.camera.viewers == 1
            hold.set()
            assert (await task)[0] == 200
            assert steps(order) == ALL  # one monitor pair: no second viewer joined
            await app.camera.open_viewer()  # positive control: the flag is cleared with the say's viewer
            assert app.camera.viewers == 1
            await app.camera.close_viewer()
    run(go())


def test_ffmpeg_children_get_only_path_and_pcm_reads_flv_capped(monkeypatch, tmp_path):
    monkeypatch.setenv("SUPERVISOR_TOKEN", TOKEN)
    calls = []

    class Proc:
        returncode = 0

        async def communicate(self, data=None):
            return b"out", b""

    async def fake_exec(*args, **kw):
        calls.append((args, kw))
        return Proc()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    run(say.to_pcm(FLV))
    run(say.transcode(AUDIO))
    run(camera.remux(tmp_path / "in.h264", tmp_path / "out.ts", 0.0))
    assert len(calls) == 3
    for args, kw in calls:
        assert kw["env"] == {"PATH": os.environ.get("PATH", "/usr/bin:/bin")} and TOKEN not in str(kw["env"])
    pcm = list(calls[0][0])
    i = pcm.index("-i")
    assert pcm[i - 4:i] == ["-f", "flv", "-t", "30"] and pcm[i + 1] == "pipe:0"
    assert "flv" not in calls[1][0][:calls[1][0].index("-i")]  # TTS audio is not FLV: no input format forced


@pytest.mark.parametrize("via", ["handle", "http"])
def test_shutdown_ends_a_running_say_before_the_camera_stops(tls_files, tmp_path, monkeypatch, env, via):
    from mova_local.__main__ import stop
    hold = asyncio.Event()

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, hub={"hold": hold}, bot={"end_delay": 0.3}) as (
                app, c, order, _, hub):
            # http: the say runs in the web server's connection task, as in the add-on
            task = asyncio.create_task(app.say.handle({"message": "hi"}) if via == "handle" else post(app, {"message": "hi"}))
            await until(lambda: hub)  # the hub is playing
            await asyncio.wait_for(stop(app), 10)
            assert steps(order) == ALL  # intercom end, answered, before monitor end; monitor end once
            assert app.camera.viewers == 0 and not app.say._busy
            await asyncio.gather(task, return_exceptions=True)
            hold.set()
    run(go())
