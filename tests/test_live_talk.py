"""EXTRAS §6.8: POST /api/talk and POST /api/listen inside the live viewer's monitor session, against the fake hub
and fake robot of test_say."""
import asyncio
import base64
import logging
import shutil
import subprocess

import pytest
from test_assistant import post
from test_camera import until
from test_say import setup, steps

from mova_local import camera, say

RECORDING = b"\x00\x00\x00\x1cftypiso5 synthetic browser recording " * 30
BODY = {"audio": base64.b64encode(RECORDING).decode(), "mime": "audio/mp4;codecs=mp4a.40.2"}
OPEN = ["unlock", "monitor start"]
FLV = b"FLV\x01\x04\x00\x00\x00\x09" + b"\x08" * 2000  # over say.TALK_FLV_MIN


@pytest.fixture
def env(monkeypatch):
    seen = []

    async def ffmpeg(data, *output, before=()):  # stubbed; the real one is tested at the end
        seen.append((data, output, before))
        return FLV
    monkeypatch.setattr(say, "_ffmpeg", ffmpeg)
    return seen


def intercoms(order):
    return [v for k, v in order if k != "hub" and v.get("operType") == "intercom"]


def test_talk_and_listen_refuse_without_a_live_viewer_and_send_nothing(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, _, hub):
            status, body, _ = await post(app, BODY, path="/api/talk")
            assert status == 409 and body == {"ok": False, "error": "real-time video is not open"}
            status, body, _ = await post(app, {"on": True}, path="/api/listen")
            assert status == 409 and body == {"ok": False, "error": "real-time video is not open"}
            status, body, _ = await post(app, {"on": False}, path="/api/listen")  # off is always fine
            assert status == 200 and body == {"ok": True, "listening": False}
            assert order == [] and hub == [] and env == [] and app.camera.viewers == 0
    asyncio.run(go())


def test_join_never_starts_a_monitor_and_never_joins_an_exclusive_one(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, _, hub):
            with pytest.raises(camera.Busy):
                await app.camera.open_viewer(join=True)
            assert order == [] and app.camera.viewers == 0
            await app.camera.open_viewer(exclusive=True)  # a say or the assistant
            status, body, _ = await post(app, BODY, path="/api/talk")
            assert status == 409 and body["error"] == "an audio operation is using the camera"
            status, body, _ = await post(app, {"on": True}, path="/api/listen")
            assert status == 409
            assert steps(order) == OPEN and hub == [] and app.camera.viewers == 1
            await app.camera.close_viewer()
    asyncio.run(go())


def test_talk_in_the_live_session_starts_and_ends_one_intercom_and_leaves_the_monitor(tls_files, tmp_path,
                                                                                       monkeypatch, env, caplog):
    caplog.set_level(logging.DEBUG)

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, _, hub):
            session = await app.camera.open_viewer()  # the live video
            status, body, _ = await post(app, BODY, path="/api/talk")
            assert status == 200 and body == {"ok": True, "status": 200, "hub": "played", "listening": False}
            assert steps(order) == OPEN + ["intercom start", "hub", "intercom end"]
            start, end = intercoms(order)
            assert start == {"operType": "intercom", "operation": "start", "need_record_sound": False,
                             "session": session}
            assert end == {"operType": "intercom", "operation": "end", "session": session}
            assert app.camera.viewers == 1  # the live video keeps its monitor
            data, output, before = env[0]
            assert data == RECORDING and output == ("-c:a", "aac", "-b:a", "48k", "-f", "flv")
            assert before == ("-protocol_whitelist", "pipe", "-f", "mp4", "-t", "15")
            assert hub[0][1] == "/talk" and hub[0][3] == FLV
            await app.camera.close_viewer()
            assert steps(order)[-1] == "monitor end"
    asyncio.run(go())
    assert BODY["audio"][:40] not in caplog.text  # lengths, never the audio
    assert "talk: audio %d bytes (mp4), flv %d bytes, hub 200 'played', listening False" % (len(RECORDING), len(FLV)) \
        in caplog.text


def test_listen_holds_one_intercom_and_a_talk_inside_it_only_posts(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, _, hub):
            session = await app.camera.open_viewer()
            status, body, _ = await post(app, {"on": True}, path="/api/listen")
            assert status == 200 and body == {"ok": True, "listening": True}
            assert intercoms(order) == [{"operType": "intercom", "operation": "start", "need_record_sound": True,
                                         "session": session}]
            assert app.camera.viewers == 2  # listening holds its own count
            assert (await post(app, {"on": True}, path="/api/listen"))[1] == {"ok": True, "listening": True}
            status, body, _ = await post(app, BODY, path="/api/talk")
            assert status == 200 and body["listening"] is True
            assert steps(order) == OPEN + ["intercom start", "hub"]  # no second intercom, no end
            status, body, _ = await post(app, {"on": False}, path="/api/listen")
            assert status == 200 and body == {"ok": True, "listening": False}
            assert steps(order) == OPEN + ["intercom start", "hub", "intercom end"] and app.camera.viewers == 1
            assert (await post(app, {"on": False}, path="/api/listen"))[0] == 200
            assert len(intercoms(order)) == 2
            await app.camera.close_viewer()
    asyncio.run(go())


def test_listening_survives_a_short_gap_in_the_video(tls_files, tmp_path, monkeypatch, env):
    monkeypatch.setattr(say, "LISTEN_POLL", 0.02)
    monkeypatch.setattr(say, "LISTEN_GRACE", 0.5)

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, _, hub):
            session = await app.camera.open_viewer()
            await post(app, {"on": True}, path="/api/listen")
            await app.camera.close_viewer()  # Home Assistant's stream drops...
            await asyncio.sleep(0.15)
            assert await app.camera.open_viewer() == session  # ...and pulls again: the same monitor, no new start
            await asyncio.sleep(0.7)
            assert app.say._mic == session and steps(order) == OPEN + ["intercom start"]
            await post(app, {"on": False}, path="/api/listen")
            await app.camera.close_viewer()
    asyncio.run(go())


def test_listening_ends_before_the_monitor_when_the_video_closes(tls_files, tmp_path, monkeypatch, env):
    monkeypatch.setattr(say, "LISTEN_POLL", 0.02)
    monkeypatch.setattr(say, "LISTEN_GRACE", 0.1)

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, _, hub):
            await app.camera.open_viewer()
            await post(app, {"on": True}, path="/api/listen")
            await app.camera.close_viewer()  # the browser left without switching the speaker off
            assert "monitor end" not in steps(order)  # held by the listening count
            await until(lambda: steps(order)[-1] == "monitor end")
            assert steps(order) == OPEN + ["intercom start", "intercom end", "monitor end"]
            assert app.camera.viewers == 0 and app.say._mic is None
    asyncio.run(go())


def test_listening_has_a_time_cap(tls_files, tmp_path, monkeypatch, env):
    monkeypatch.setattr(say, "LISTEN_POLL", 0.02)
    monkeypatch.setattr(say, "LISTEN_MAX", 0.1)

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, _, hub):
            await app.camera.open_viewer()
            await post(app, {"on": True}, path="/api/listen")
            await until(lambda: app.say._mic is None and app.camera.viewers == 1)
            assert steps(order) == OPEN + ["intercom start", "intercom end"]  # the video goes on
            await app.camera.close_viewer()
    asyncio.run(go())


def test_refused_listen_start_sends_the_end_and_releases_its_count(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch, bot={"start_code": 1}) as (app, c, order, _, hub):
            await app.camera.open_viewer()
            status, body, _ = await post(app, {"on": True}, path="/api/listen")
            assert status == 502 and body == {"ok": False, "error": "intercom start refused"}
            assert steps(order) == OPEN + ["intercom start", "intercom end"]
            assert app.camera.viewers == 1 and app.say._mic is None
            await app.camera.close_viewer()
    asyncio.run(go())


def test_shutdown_ends_listening_before_the_monitor(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, _, hub):
            await app.camera.open_viewer()
            await post(app, {"on": True}, path="/api/listen")
            await app.say.stop()
            await app.camera.stop()
            assert steps(order) == OPEN + ["intercom start", "intercom end", "monitor end"]
    asyncio.run(go())


def test_talk_that_takes_too_long_ends_its_intercom_and_leaves_the_monitor(tls_files, tmp_path, monkeypatch, env):
    monkeypatch.setattr(say, "TALK_TOTAL", 0.3)

    async def go():
        hold = asyncio.Event()
        async with setup(tls_files, tmp_path, monkeypatch, hub={"hold": hold}) as (app, c, order, _, hub):
            await app.camera.open_viewer()
            status, body, _ = await post(app, BODY, path="/api/talk")
            assert status == 504
            assert steps(order) == OPEN + ["intercom start", "hub", "intercom end"] and app.camera.viewers == 1
            hold.set()
            await app.camera.close_viewer()
    asyncio.run(go())


@pytest.mark.parametrize("path,body", [
    ("/api/talk", {}), ("/api/talk", {"audio": BODY["audio"]}), ("/api/talk", {**BODY, "extra": 1}),
    ("/api/talk", {"audio": 5, "mime": "audio/mp4"}), ("/api/talk", {"audio": "", "mime": "audio/mp4"}),
    ("/api/talk", {"audio": "not base64!", "mime": "audio/mp4"}),
    ("/api/talk", {"audio": BODY["audio"], "mime": "application/x-mpegurl"}),
    ("/api/talk", {"audio": BODY["audio"], "mime": "concat"}),
    ("/api/talk", {"audio": "A" * (say.TALK_B64_MAX + 4), "mime": "audio/mp4"}),
    ("/api/listen", {}), ("/api/listen", {"on": "true"}), ("/api/listen", {"on": 1}),
    ("/api/listen", {"on": True, "seconds": 5}),
])
def test_bad_bodies_are_refused_before_anything_runs(tls_files, tmp_path, monkeypatch, env, path, body):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, _, hub):
            await app.camera.open_viewer()
            status, answer, _ = await post(app, body, path=path)
            assert status in (400, 413) and answer["ok"] is False
            assert steps(order) == OPEN and hub == [] and env == [] and app.camera.viewers == 1
            await app.camera.close_viewer()
    asyncio.run(go())


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_real_ffmpeg_plays_a_recording_and_refuses_a_playlist(tls_files, tmp_path, monkeypatch):
    clip = tmp_path / "clip.mp4"  # fragmented, as a browser's MediaRecorder writes it
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "sine=f=440:d=1", "-c:a",
                    "aac", "-movflags", "frag_keyframe+empty_moov+default_base_moof", str(clip)], check=True)
    plain = tmp_path / "plain.mp4"  # 15 s with its index at the end: not readable from a pipe
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "anoisesrc=d=15:c=pink",
                    "-c:a", "aac", "-b:a", "128k", str(plain)], check=True)
    canary = tmp_path / "canary.mp4"
    canary.write_bytes(clip.read_bytes())
    playlists = [f"#EXTM3U\n#EXTINF:1,\nfile://{canary}\n", f"ffconcat version 1.0\nfile {canary}\n"]

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, _, hub):
            await app.camera.open_viewer()
            for text in playlists:
                for mime in say.TALK_FORMATS:
                    body = {"audio": base64.b64encode(text.encode()).decode(), "mime": mime}
                    status, answer, _ = await post(app, body, path="/api/talk")
                    assert status == 400 and answer["error"] == "audio: not a playable recording"
            body = {"audio": base64.b64encode(plain.read_bytes()).decode(), "mime": "audio/mp4"}
            status, answer, _ = await post(app, body, path="/api/talk")  # ffmpeg exits 0 with a header only
            assert status == 400 and answer["error"] == "audio: not a playable recording"
            assert steps(order) == OPEN and hub == []
            body = {"audio": base64.b64encode(clip.read_bytes()).decode(), "mime": "audio/mp4"}
            status, answer, _ = await post(app, body, path="/api/talk")
            assert status == 200 and answer["ok"] is True
            assert hub[0][3][:3] == b"FLV" and len(hub[0][3]) > 1000
            await app.camera.close_viewer()
    asyncio.run(go())


def test_talk_refuses_a_conversion_bigger_than_15_s_of_speech(tls_files, tmp_path, monkeypatch):
    """-t 15 cuts by timestamps; a file with squeezed timestamps can still carry minutes of sound (audit 08/12)."""
    async def big(data, *output, before=()):
        return b"FLV\x01\x04\x00\x00\x00\x09" + b"\x08" * say.TALK_FLV_MAX
    monkeypatch.setattr(say, "_ffmpeg", big)

    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, _, hub):
            await app.camera.open_viewer()
            status, body, _ = await post(app, BODY, path="/api/talk")
            assert status == 400 and body == {"ok": False, "error": "audio: not a playable recording"}
            assert hub == [] and "intercom start" not in steps(order)
            await app.camera.close_viewer()
    asyncio.run(go())


def test_talk_leaves_a_running_say_findable_for_stop(tls_files, tmp_path, monkeypatch, env):
    async def go():
        async with setup(tls_files, tmp_path, monkeypatch) as (app, c, order, _, hub):
            await app.camera.open_viewer()
            sentinel = asyncio.get_running_loop().create_future()
            app.say._task = sentinel  # stands for a say in progress
            await post(app, BODY, path="/api/talk")
            assert app.say._task is sentinel
            sentinel.cancel()
            await app.camera.close_viewer()
    asyncio.run(go())
