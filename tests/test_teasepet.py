"""PLAN3 slice D: tease-pet sounds (teasepet.py, 7/2 piid 4 684-688) and the video fill light (camera.FillLight,
10001/3 piid 9). ctx.call goes through the real guard (R20) with the INTERNAL origin. Fixtures are built by code."""
import json

import pytest
from test_cloud_api import run

from mova_local import camera, teasepet
from mova_local.guard import INTERNAL, Guard
from mova_local.store import Store

AI = (4, 22)
FILL = (10001, 9)


class Ctx:
    """provider.Context stand-in: values from a dict, calls through the real guard, get_properties answered from it."""

    def __init__(self, tmp_path, values):
        self.values, self.guard, self.sent = dict(values), Guard(Store(tmp_path)), []

    def value(self, siid, piid):
        return self.values.get((siid, piid))

    async def call(self, method, params, key=None, period=1.0):
        out = self.guard.check(method, params, INTERNAL)
        self.sent.append((method, out))
        if method == "get_properties":
            return [{"siid": i["siid"], "piid": i["piid"], "code": 0, "value": self.values.get((i["siid"], i["piid"]))}
                    for i in out]
        if method == "set_properties":
            for i in out:
                self.values[(i["siid"], i["piid"])] = i["value"]
            return [{"code": 0}]
        return {"code": 0}


# ---- tease-pet sounds -----------------------------------------------------------------------------------------

def test_buttons_exist_only_with_4_22(tmp_path):
    p = teasepet.TeasePet()
    assert list(p.configs(Ctx(tmp_path, {}))) == []
    got = list(p.configs(Ctx(tmp_path, {AI: 799})))
    assert [(c, s) for c, s, _ in got] == [("button", f"tease_pet_{n}") for n in teasepet.SOUNDS]
    assert set(p.commands) == {f"button/tease_pet_{n}" for n in teasepet.SOUNDS}
    assert teasepet.SOUNDS == {"meow": 684, "woof": 685, "footsteps": 686, "purring": 687, "tick_tock": 688}


@pytest.mark.parametrize("name, sound", list(teasepet.SOUNDS.items()))
def test_sound_with_pet_bit_on_sends_only_the_sound(tmp_path, name, sound):
    ctx = Ctx(tmp_path, {AI: 799})  # bit 16 set
    run(teasepet.TeasePet().commands[f"button/tease_pet_{name}"](ctx, b"press"))
    assert ctx.sent == [("get_properties", [{"siid": 4, "piid": 22}]),
                        ("action", {"siid": 7, "aiid": 2, "in": [{"piid": 4, "value": sound}]})]


def test_pet_bit_off_is_set_first_keeping_the_other_bits(tmp_path):
    ctx = Ctx(tmp_path, {AI: 799 & ~16})
    run(teasepet.TeasePet().commands["button/tease_pet_woof"](ctx, b"press"))
    assert [m for m, _ in ctx.sent] == ["get_properties", "set_properties", "action"]
    assert ctx.sent[1][1] == [{"siid": 4, "piid": 22, "value": 799}]
    assert ctx.sent[2][1]["in"] == [{"piid": 4, "value": 685}]


@pytest.mark.parametrize("value", [None, "799", 1.5, True, -1])
def test_unreadable_4_22_sends_nothing(tmp_path, value):
    ctx = Ctx(tmp_path, {AI: 799})
    ctx.values[AI] = value
    p = teasepet.TeasePet()
    p.configs(ctx)
    run(p.commands["button/tease_pet_meow"](ctx, b"press"))
    assert [m for m, _ in ctx.sent] == ["get_properties"]


def test_one_sound_per_5_seconds(tmp_path):
    now = [100.0]
    p = teasepet.TeasePet(clock=lambda: now[0])
    ctx = Ctx(tmp_path, {AI: 799})
    run(p.commands["button/tease_pet_meow"](ctx, b"press"))
    now[0] += 4.9
    run(p.commands["button/tease_pet_woof"](ctx, b"press"))  # refused before the 4.22 read
    assert len(ctx.sent) == 2
    now[0] += 0.2
    run(p.commands["button/tease_pet_woof"](ctx, b"press"))
    assert len(ctx.sent) == 4


# ---- fill light -----------------------------------------------------------------------------------------------

def light(tmp_path, values, viewing=True):
    cam = camera.Camera(None, Store(tmp_path), "")
    if viewing:
        cam.viewers, cam._rt = 1, ("ab12", {})
    return cam, camera.FillLight(cam), Ctx(tmp_path, values)


def test_fill_light_entities_exist_only_once_10001_9_was_read(tmp_path):
    cam, p, ctx = light(tmp_path, {})
    assert p.poll == (FILL,) and list(p.configs(ctx)) == []
    cam, p, ctx = light(tmp_path, {FILL: "101"})
    got = {s: (c, cfg) for c, s, cfg in p.configs(ctx)}
    assert set(got) == {"video_fill_light", "video_fill_light_auto"}
    assert got["video_fill_light"][0] == "number"
    assert (got["video_fill_light"][1]["min"], got["video_fill_light"][1]["max"]) == (40, 100)
    assert got["video_fill_light_auto"][0] == "switch"


@pytest.mark.parametrize("value, viewing, number, auto", [
    ("101", True, (None, False), ("ON", True)),
    ("60", True, ("60", True), ("OFF", True)),
    ("60", False, ("60", False), ("OFF", False)),  # no monitor session: Tasshack types.py:2096-2099, 2287-2288
    ("7", True, (None, False), ("OFF", True)),
])
def test_fill_light_states_need_an_open_viewer(tmp_path, value, viewing, number, auto):
    cam, p, ctx = light(tmp_path, {FILL: value}, viewing)
    states = p.states(ctx)
    assert (states["video_fill_light"][0], states["video_fill_light"][2]) == number
    assert (states["video_fill_light_auto"][0], states["video_fill_light_auto"][2]) == auto


@pytest.mark.parametrize("command, payload, value", [
    ("number/video_fill_light", b"60", "60"), ("number/video_fill_light", b"40.0", "40"),
    ("number/video_fill_light", b"100", "100"),
    ("switch/video_fill_light_auto", b"ON", "101"), ("switch/video_fill_light_auto", b"OFF", "40"),
])
def test_fill_light_sends_the_action_with_the_session_then_reads_back(tmp_path, command, payload, value):
    cam, p, ctx = light(tmp_path, {FILL: "101"})
    run(p.commands[command](ctx, payload))
    (m1, action), (m2, read) = ctx.sent
    assert (m1, m2) == ("action", "get_properties") and read == [{"siid": 10001, "piid": 9}]
    assert action["siid"] == 10001 and action["aiid"] == 3
    (item,) = action["in"]
    assert item["piid"] == 9 and json.loads(item["value"]) == {"session": "ab12", "value": value}


@pytest.mark.parametrize("command, payload", [
    ("number/video_fill_light", b"39"), ("number/video_fill_light", b"101"), ("number/video_fill_light", b"6x"),
    ("number/video_fill_light", b"50.5"), ("switch/video_fill_light_auto", b"on"),
])
def test_fill_light_refuses_bad_payloads(tmp_path, command, payload):
    cam, p, ctx = light(tmp_path, {FILL: "101"})
    run(p.commands[command](ctx, payload))
    assert ctx.sent == []


def test_fill_light_sends_nothing_without_a_viewer(tmp_path):
    cam, p, ctx = light(tmp_path, {FILL: "101"}, viewing=False)
    run(p.commands["number/video_fill_light"](ctx, b"60"))
    run(p.commands["switch/video_fill_light_auto"](ctx, b"ON"))
    assert ctx.sent == []


# ---- through the real seam (Discovery): configs accepted, no suffix clash with the built-ins or settings -------

def test_providers_pass_the_seam(tmp_path):
    from test_seams import BASE, DID, _disc

    from mova_local import settings
    cam = camera.Camera(None, Store(tmp_path), "")
    cam.viewers, cam._rt = 1, ("ab12", {})
    d = _disc(tmp_path, settings.Settings(), teasepet.TeasePet(), camera.FillLight(cam))
    d.robot.cache.update({AI: (799, 0), FILL: ("60", 0)})
    topics = d.configs(DID)
    mine = [f"button/mova_local_{DID}_shadow_tease_pet_{n}" for n in teasepet.SOUNDS] + [
        f"number/mova_local_{DID}_shadow_video_fill_light", f"switch/mova_local_{DID}_shadow_video_fill_light_auto"]
    assert all(f"homeassistant/{m}/config" in topics for m in mine)
    routes = d.routes(DID)
    assert f"{BASE}/button/tease_pet_meow/press" in routes and f"{BASE}/number/video_fill_light/set" in routes
    assert d.states(DID)[f"{BASE}/number/video_fill_light/state"] == b"60"
