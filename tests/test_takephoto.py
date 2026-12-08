"""Take photo (takephoto.py, VIDEO.md §6): the vendor app's exact action inside the camera's own viewer."""
import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from mova_local import camera, takephoto
from mova_local.guard import INTERNAL, Guard
from mova_local.store import Store

PIN = "1234"
DOCKED = {(2, 1): (13, 0), (3, 2): (1, 0), (4, 7): (0, 0)}  # charging completed, on the charger, no task
PATH = "/data/image/upload/1765101234567.jpg"
NOON = datetime(2026, 12, 8, 12, 0)


class Robot:
    """The guard (as robot.call), then the robot's answers to the camera actions."""

    def __init__(self, store, take_reply=None):
        self.guard, self.sent = Guard(store), []
        self.take_reply = take_reply or {"code": 0, "out": [{"piid": 5, "value": PATH}]}

    async def call(self, method, params, timeout=None, origin=INTERNAL):
        safe = self.guard.check(method, params, origin)
        self.sent.append(safe)
        piid = safe["in"][0]["piid"]
        if (safe["aiid"], piid) == (4, 1102):
            return {"code": 0, "out": [{"piid": 1102, "value": json.dumps({"code": 2, "fail": 0})}]}
        if (safe["aiid"], piid) == (1, 5):
            return self.take_reply
        return {"code": 0}


class Album:
    def __init__(self):
        self.soon, self.taken = [], []

    def check_soon(self, delay):
        self.soon.append(delay)

    def photo_taken(self, path):
        self.taken.append(path)


def make(tmp_path, cache=None, pin=PIN, **kw):
    store = Store(tmp_path)
    robot = Robot(store, **kw)
    cam = camera.Camera(robot, store, pin)
    album = Album()
    tp = takephoto.TakePhoto(cam, connected_at=lambda: 0.0, album=album, now=lambda: NOON, settle=0.0)
    ctx = SimpleNamespace(cache=dict(DOCKED if cache is None else cache))
    return tp, robot, ctx, album, cam


def values(robot):
    return [(p["aiid"], p["in"][0]["piid"], json.loads(p["in"][0]["value"])) for p in robot.sent]


def test_take_photo_sends_the_vendor_apps_action_inside_a_viewer(tmp_path):
    tp, robot, ctx, album, cam = make(tmp_path)
    assert asyncio.run(tp.take(ctx)) == PATH and tp.error is None and tp.last_path == PATH
    sent = values(robot)
    assert [(a, p, v["operType"] if a == 1 else None) for a, p, v in sent] == [
        (4, 1102, None), (1, 1, "monitor"), (1, 5, "takephoto"), (1, 1, "monitor")]
    session = sent[0][2]["session"]
    # main_models_Monitor.js:165-170 + sendAction :113-123: the value, then the session merged in
    assert robot.sent[2]["in"][0]["value"] == json.dumps(
        {"operType": "takephoto", "operation": "start", "session": session}, separators=(",", ":"))
    assert robot.sent[2]["siid"] == 10001 and sent[3][2]["operation"] == "end" and cam.viewers == 0
    assert album.taken == [PATH] and album.soon == []  # the album export decides (photo canary or a check)


def test_a_reply_without_a_path_still_asks_an_album_check(tmp_path):
    tp, robot, ctx, album, _ = make(tmp_path, take_reply={"code": 0})
    assert asyncio.run(tp.take(ctx)) is None and tp.error is None
    assert album.taken == [] and album.soon == [takephoto.ALBUM_CHECK_AFTER]


@pytest.mark.parametrize("cache, reason", [
    ({**DOCKED, (2, 1): (23, 0)}, "remote control"),
    ({**DOCKED, (2, 1): (1, 0)}, "not finished on the dock"),
    ({(2, 1): (13, 0)}, "not finished on the dock"),
    ({**DOCKED, (5, 4): (json.dumps([{"id": 1, "en": True, "st": "11:00", "et": "13:00", "wk": 127, "ss": 0}]), 0)},
     "Do Not Disturb"),
    ({**DOCKED, (5, 4): (json.dumps([{"id": 1, "en": True, "st": "22:00", "et": "12:30", "wk": 127, "ss": 0}]), 0)},
     "Do Not Disturb"),
])
def test_refused_when_not_docked_in_remote_control_or_in_dnd(tmp_path, cache, reason):
    tp, robot, ctx, album, _ = make(tmp_path, cache)
    assert asyncio.run(tp.take(ctx)) is None and reason in tp.error
    assert robot.sent == [] and album.soon == album.taken == []  # nothing at all was sent


def test_a_dnd_period_off_or_elsewhere_does_not_refuse(tmp_path):
    tasks = [{"id": 1, "en": False, "st": "11:00", "et": "13:00", "wk": 127, "ss": 0},
             {"id": 2, "en": True, "st": "22:00", "et": "08:00", "wk": 127, "ss": 0}]
    tp, robot, ctx, *_ = make(tmp_path, {**DOCKED, (5, 4): (json.dumps(tasks), 0)})
    assert asyncio.run(tp.take(ctx)) == PATH


def test_refused_without_a_pin(tmp_path):
    tp, robot, ctx, *_ = make(tmp_path, pin="")
    assert list(tp.configs(ctx)) == [] and asyncio.run(tp.take(ctx)) is None and "PIN" in tp.error
    assert robot.sent == []
    tp, robot, ctx, _, cam = make(tmp_path / "b")
    cam._save_setup(**{camera.NO_PIN: "yes"})
    assert asyncio.run(tp.take(ctx)) is None and "no camera PIN" in tp.error and robot.sent == []
    tp, robot, ctx, _, cam = make(tmp_path / "c")
    cam._set_latch(1, 1)
    assert asyncio.run(tp.take(ctx)) is None and "latch" in tp.error and robot.sent == []


def test_a_refused_photo_closes_the_viewer_and_asks_no_album_check(tmp_path):
    tp, robot, ctx, album, cam = make(tmp_path, take_reply={"code": -1})
    assert asyncio.run(tp.take(ctx)) is None and "code -1" in tp.error
    assert values(robot)[-1][2]["operation"] == "end" and cam.viewers == 0 and album.soon == album.taken == []


def test_button_and_send_command(tmp_path):
    tp, robot, ctx, album, _ = make(tmp_path)
    assert list(tp.configs(ctx)) == [("button", "take_photo", {"name": "Take photo", "icon": "mdi:camera"})]
    asyncio.run(tp.commands["button/take_photo"](ctx, b"press"))
    asyncio.run(tp.send_commands["take_photo"](ctx, {"x": 1}))  # params refused: nothing sent
    asyncio.run(tp.send_commands["take_photo"](ctx, {}))
    assert sum(1 for a, p, _ in values(robot) if (a, p) == (1, 5)) == 2 and album.taken == [PATH, PATH]


def test_album_check_soon_moves_only_the_timer(tmp_path):
    from mova_local import album
    store = Store(tmp_path)
    ex = album.AlbumExport(None, Guard(store), store, tmp_path / "media", "ab" * 16, monotonic=lambda: 100.0)
    ex._next = 100.0 + 6 * 3600
    ex.check_soon(60)
    assert ex._next == 160.0
    ex.check_soon(600)
    assert ex._next == 160.0  # never later than already planned
