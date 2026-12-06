"""EXTRAS slice 2: discovery buttons and sensors (§4.2, §4.5) and mop again (§4.3)."""
import asyncio
import json
import logging
import os
from types import SimpleNamespace

import pytest
from conftest import DID
from test_cloud_api import ROBOT_STATUS, ctrl, dumps, reply, run
from test_discovery import BASE, ha_ctx

from mova_local import discovery, extras, frames
from mova_local.discovery import Discovery

MAP_REQUEST = {"did": DID, "siid": 6, "aiid": 1,
               "in": [{"piid": 2, "value": '{"req_type":1,"frame_type":"I","force_type":1}'}]}
AREAS = [[-1200, 300, 400, 2500], [7, 8, 9, 10]]
MULTIME = 1700000123


def frame(tail, kind="I"):
    return frames.encode(frames.Frame(0, 1, ord(kind), 0, 0, 0, 0, 0, 0, 50, 1, 1, 0, 0, b"\x00",
                                      json.dumps(tail).encode()))


def tail(**kw):
    return {"multime": MULTIME, "dos": 2, "decmap": frame({"CleanArea": AREAS}), "other": "x", **kw}


SENT = json.dumps({"MopAgain": 2, "timestamp": MULTIME, "CleanArea": AREAS}, separators=(",", ":"))


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(discovery, "TICK", 0.05)
    monkeypatch.setattr(extras, "UPLOAD_WAIT", 1.0)
    monkeypatch.setattr(extras, "UPLOAD_POLL", 0.05)


# configs and buttons (§4.1, §4.2)

def test_configs_pin_the_entity_ids(tls_files, tmp_path):
    async def go():
        async with ha_ctx(tls_files, tmp_path, device_name="MOVA V50") as (ha, (app, c, aport, bport)):
            await ha.until(lambda: f"homeassistant/sensor/mova_local_{DID}_schedules/config" in ha.retained)
            cfgs = {t: json.loads(v) for t, v in ha.retained.items() if t.endswith("/config")}
            pinned = {v["default_entity_id"]: v for v in cfgs.values() if "default_entity_id" in v}
            assert set(pinned) == {
                "button.mova_v50_voice_test_sound", "button.mova_v50_find_pet", "button.mova_v50_mop_again_dirty_areas",
                "button.mova_v50_cancel_mop_again", "button.mova_v50_skip_current_area",
                "sensor.mova_v50_schedules", "sensor.mova_v50_extra_zone_status", "sensor.mova_v50_second_clean_status"}
            for eid, v in pinned.items():
                domain, suffix = eid.split(".")[0], eid.split(".")[1][len("mova_v50_"):]
                assert v["unique_id"] == f"mova_local_{DID}_{suffix}"
                assert v["availability_topic"] == f"{BASE}/availability" and v["device"]["name"] == "MOVA V50"
                if domain == "button":
                    assert (v["command_topic"], v["payload_press"]) == (f"{BASE}/button/{suffix}/press", "press")
                else:
                    assert v["state_topic"] == f"{BASE}/sensor/{suffix}/state"
                    assert v["json_attributes_topic"] == f"{BASE}/sensor/{suffix}/attributes"
            assert len(cfgs) == len(pinned) + 2  # the antiscalant pair keeps its ids unpinned (§9 item 2)
    run(go())


def test_slug_of_the_device_name():
    d = Discovery(SimpleNamespace(discovery_set="extras", discovery_prefix="homeassistant", device_name=" MOVA  V50 Ultra!",
                                  device_model="m"), None, SimpleNamespace(firmware=None), None, None)
    ids = {v.get("default_entity_id") for v in d.configs(DID).values()}
    assert "sensor.mova_v50_ultra_schedules" in ids


@pytest.mark.parametrize("suffix, siid, aiid, ins", [
    ("voice_test_sound", 7, 2, []),
    ("find_pet", 4, 1, [{"piid": 1, "value": 22}, {"piid": 10, "value": '{"findpet":""}'}]),
    ("cancel_mop_again", 6, 2, [{"piid": 4, "value": '{"cr":0}'}]),
    ("skip_current_area", 6, 2, [{"piid": 4, "value": '{"skipclean":1}'}]),
])
def test_button_press_sends_the_exact_command(tls_files, tmp_path, suffix, siid, aiid, ins):
    topic = f"{BASE}/button/{suffix}/press"

    async def go():
        async with ha_ctx(tls_files, tmp_path) as (ha, (app, c, aport, bport)):
            await ha.until(lambda: ha.subs)
            checks = []
            real = app.robot.guard.check
            app.robot.guard.check = lambda method, params, origin: checks.append(origin) or real(method, params, origin)
            ha.send(topic, b"press", retain=True)  # replayed by the broker at connect: never a robot command
            ha.send(topic, b"other")
            await c.nothing(0.3)
            ha.send(topic, b"press")
            cmd = await ctrl(c)
            assert cmd["method"] == "action" and cmd["params"] == {"did": DID, "siid": siid, "aiid": aiid, "in": ins}
            assert checks == ["internal"]
            await reply(c, cmd["id"], {"code": 0})
            await c.nothing(0.2)
    run(go())


def test_mop_again_button_and_retained_press(tls_files, tmp_path):
    topic = f"{BASE}/button/mop_again_dirty_areas/press"

    async def go():
        async with ha_ctx(tls_files, tmp_path) as (ha, (app, c, aport, bport)):
            await ha.until(lambda: ha.subs)
            app.robot.cache[(2, 1)] = (6, 0)
            ha.send(topic, b"press", retain=True)
            await c.nothing(0.3)
            ha.send(topic, b"press")
            assert (await ctrl(c))["params"] == MAP_REQUEST
    run(go())


# sensors (§4.5)

def sensors(cache):
    d = Discovery(SimpleNamespace(discovery_set="extras"), None, SimpleNamespace(cache={k: (v, 0) for k, v in cache.items()}),
                  None, None)
    return d.sensors()


@pytest.mark.parametrize("status, result, text", [
    (None, None, None), (1, None, "going to extra area"), (2, 0, "cleaning extra area"), (1, 2, "going to extra area"),
    (0, 1, "extra area unreachable"), (None, 2, "extra cleaning completed"), (0, 0, "idle"), (3, None, "idle"),
    (None, 7, "idle"), ("1", None, None), (True, None, None),
])
def test_extra_zone_status(status, result, text):
    cache = {k: v for k, v in (((27, 10), status), ((27, 11), result)) if v is not None}
    state, attributes = sensors(cache)["extra_zone_status"]
    assert state == text
    known = lambda v: v if type(v) is int else None
    assert attributes == {"status": known(status), "result": known(result)}


@pytest.mark.parametrize("value, text", [(None, None), (1, "running"), (0, "idle"), (2, "idle"), (True, None), ("1", None)])
def test_second_clean_status(value, text):
    state, attributes = sensors({} if value is None else {(27, 8): value})["second_clean_status"]
    assert state == text and attributes == {"value": value if type(value) is int else None}


def test_schedules_sensor():
    assert sensors({})["schedules"][0] is None
    assert sensors({(8, 2): 5})["schedules"][0] is None
    assert sensors({(8, 2): ""})["schedules"] == ("0", {"schedules": []})
    s = "1-1-08:30-0111110-1-0-20-297795617-0; garbage"
    state, attributes = sensors({(8, 2): s})["schedules"]
    assert state == "2" and attributes == {"schedules": [extras.decode("1-1-08:30-0111110-1-0-20-297795617-0"),
                                                         extras.decode("garbage")]}


def test_sensors_follow_pushes(tls_files, tmp_path):
    second = f"{BASE}/sensor/second_clean_status"

    async def go():
        async with ha_ctx(tls_files, tmp_path) as (ha, (app, c, aport, bport)):
            await ha.until(lambda: ha.retained.get(f"{BASE}/availability") == b"online")
            await asyncio.sleep(0.2)
            assert not [t for t in ha.retained if "/sensor/" in t and t.endswith(("/state", "/attributes"))]  # all unknown
            push = {"id": 1, "data": {"method": "properties_changed", "params": [
                {"did": DID, "siid": 27, "piid": 8, "value": 1}, {"did": DID, "siid": 27, "piid": 10, "value": 2},
                {"did": DID, "siid": 8, "piid": 2, "value": "1-1-08:30-0111110-1-0-20-297795617-0"}]}}
            await c.publish(ROBOT_STATUS, dumps(push))
            await ha.until(lambda: ha.retained.get(f"{second}/state") == b"running")
            assert json.loads(ha.retained[f"{second}/attributes"]) == {"value": 1}
            assert ha.retained[f"{BASE}/sensor/extra_zone_status/state"] == b"cleaning extra area"
            assert ha.retained[f"{BASE}/sensor/schedules/state"] == b"1"
            assert json.loads(ha.retained[f"{BASE}/sensor/schedules/attributes"])["schedules"][0]["id"] == 1
            push["data"]["params"] = [{"did": DID, "siid": 27, "piid": 8, "value": 0}]
            await c.publish(ROBOT_STATUS, dumps(push))
            await ha.until(lambda: ha.retained.get(f"{second}/state") == b"idle")
    run(go())


# mop again (§4.3)

def mop_ctx(tls_files, tmp_path):
    from test_cloud_api import app_ctx
    return app_ctx(tls_files, tmp_path)


async def press(app, c, map_reply, state=6):
    """Dock, press, answer the 6/1 with map_reply; returns the task."""
    app.robot.cache[(2, 1)] = (state, 0)
    task = asyncio.create_task(app.extras.mop_again())
    cmd = await ctrl(c)
    assert cmd["method"] == "action" and cmd["params"] == MAP_REQUEST
    await reply(c, cmd["id"], map_reply)
    return task


async def answer_state(c, value=6, code=0):
    """The fresh 2.1 read right before a 4/1 or 7.4: answered with value (none when code is not 0)."""
    cmd = await ctrl(c)
    assert cmd["method"] == "get_properties" and cmd["params"] == [{"did": DID, "siid": 2, "piid": 1}]
    await reply(c, cmd["id"], [{"siid": 2, "piid": 1, "code": code, **({"value": value} if code == 0 else {})}])


def last_sent(app):
    file = app.store.root / extras.LAST_MOP_AGAIN
    return file.read_text() if file.exists() else None


async def expect_clean(c):
    await answer_state(c)
    cmd = await ctrl(c)
    assert cmd["method"] == "action" and cmd["params"] == {"did": DID, "siid": 4, "aiid": 1, "in": [
        {"piid": 1, "value": 2}, {"piid": 10, "value": SENT}]}
    await reply(c, cmd["id"], {"code": 0})


def test_mop_again_inline_frame_then_same_multime_refused(tls_files, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)

    async def go():
        async with mop_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            task = await press(app, c, {"code": 0, "out": [{"piid": 1, "value": frame(tail())}]})
            await expect_clean(c)
            await task
            assert last_sent(app) == str(MULTIME)
            # the same dirty areas again (same multime): 6/1 only, nothing after it
            task = await press(app, c, {"code": 0, "out": [{"piid": 1, "value": frame(tail())}]})
            await task
            await c.nothing(0.3)
            # a new multime is sent again (positive control for the refusal above)
            task = await press(app, c, {"code": 0, "out": [{"piid": 1, "value": frame(tail(multime=MULTIME + 1))}]})
            await answer_state(c)
            cmd = await ctrl(c)
            assert json.loads(cmd["params"]["in"][1]["value"])["timestamp"] == MULTIME + 1
            await reply(c, cmd["id"], {"code": 0})
            await task
        assert str(MULTIME) not in caplog.text and "-1200" not in caplog.text  # §2.5: no tail values logged
    run(go())


def test_mop_again_dos_defaults_to_one(tls_files, tmp_path):
    async def go():
        async with mop_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            t = tail()
            del t["dos"]
            task = await press(app, c, {"code": 0, "out": [{"piid": 1, "value": frame(t)}]})
            await answer_state(c)
            cmd = await ctrl(c)
            assert json.loads(cmd["params"]["in"][1]["value"])["MopAgain"] == 1
            await reply(c, cmd["id"], {"code": 0})
            await task
    run(go())


@pytest.mark.parametrize("state", [None, 1, 2, 9, 21, 22, 26, True])
def test_mop_again_not_docked_sends_nothing(tls_files, tmp_path, state):
    async def go():
        async with mop_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            if state is not None:
                app.robot.cache[(2, 1)] = (state, 0)
            await app.extras.mop_again()
            await c.nothing(0.3)
    run(go())


@pytest.mark.parametrize("state", [6, 8, 13, 24, 35, 36])
def test_docked_states(state):
    assert extras.docked({(2, 1): (state, 0)})
    assert not extras.docked({}) and not extras.docked({(2, 1): (state + 100, 0)})


def test_mop_again_falls_back_to_the_last_live_frame(tls_files, tmp_path):
    """A docked robot gives no frame for the map request: the newest live frame the robot sent is used instead."""
    async def go():
        async with mop_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            app.extras.live = lambda: frames.decode(frame(tail()))
            task = await press(app, c, {"code": 0, "out": []})
            await expect_clean(c)
            await task
            assert last_sent(app) == str(MULTIME)
            app.extras.live = lambda: None
            await (await press(app, c, {"code": 0, "out": []}))  # no live frame: nothing sent
            await c.nothing(0.3)
    run(go())


@pytest.mark.parametrize("map_reply", [
    {"code": 0, "out": []},  # no frame
    {"code": -3, "out": [{"piid": 1, "value": frame(tail())}]},  # robot refused the map request
    {"code": 0, "out": [{"piid": 1, "value": "not a frame"}]},
    {"code": 0, "out": [{"piid": 1, "value": frame(tail(), kind="P")}]},  # not an I-frame
    {"code": 0, "out": [{"piid": 1, "value": frame(tail()) + ",key"}]},  # encrypted
    {"code": 0, "out": [{"piid": [1], "value": 1}, {"piid": 3, "value": "../../kv.json"}]},  # junk, bad object name
], ids=["empty", "refused", "garbage", "p-frame", "encrypted", "bad-name"])
def test_mop_again_no_frame_sends_nothing(tls_files, tmp_path, map_reply):
    async def go():
        async with mop_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            await (await press(app, c, map_reply))
            await c.nothing(0.3)
    run(go())


@pytest.mark.parametrize("t", [
    {k: v for k, v in tail().items() if k != "decmap"},
    {k: v for k, v in tail().items() if k != "multime"},
    tail(multime="1700000123"), tail(multime=True), tail(dos="2"), tail(decmap=5), tail(decmap="not a frame"),
], ids=["no-decmap", "no-multime", "str-multime", "bool-multime", "str-dos", "int-decmap", "bad-decmap"])
def test_mop_again_unusable_tail_sends_nothing(tls_files, tmp_path, t):
    async def go():
        async with mop_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            await (await press(app, c, {"code": 0, "out": [{"piid": 1, "value": frame(t)}]}))
            await c.nothing(0.3)
    run(go())


@pytest.mark.parametrize("inner", [{}, {"CleanArea": []}, {"CleanArea": {"a": 1}}, {"CleanArea": None}],
                         ids=["missing", "empty", "object", "null"])
def test_mop_again_no_clean_area_sends_nothing(tls_files, tmp_path, inner):
    async def go():
        async with mop_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            t = tail(decmap=frame(inner))
            await (await press(app, c, {"code": 0, "out": [{"piid": 1, "value": frame(t)}]}))
            await c.nothing(0.3)
            assert last_sent(app) is None
    run(go())


@pytest.mark.parametrize("value, code", [(1, 0), (9, 0), ("6", 0), (True, 0), (None, -1)],
                         ids=["sweeping", "washing", "str", "bool", "read-failed"])
def test_mop_again_robot_left_the_dock_sends_nothing(tls_files, tmp_path, value, code):
    async def go():
        async with mop_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            # the cache still says docked: only the fresh 2.1 read right before the 4/1 decides
            task = await press(app, c, {"code": 0, "out": [{"piid": 1, "value": frame(tail())}]})
            await answer_state(c, value, code)
            await task
            await c.nothing(0.3)
            assert app.robot.cache[(2, 1)][0] == (6 if code else value)
    run(go())


def test_mop_again_fresh_state_read_without_reply_sends_nothing(tls_files, tmp_path):
    async def go():
        async with mop_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            short_calls(app)
            task = await press(app, c, {"code": 0, "out": [{"piid": 1, "value": frame(tail())}]})
            cmd = await ctrl(c)
            assert cmd["method"] == "get_properties"  # never answered
            await task
            await c.nothing(0.3)
            assert last_sent(app) is None
    run(go())


def test_mop_again_multime_is_not_in_the_key_value_store(tls_files, tmp_path):
    async def go():
        async with mop_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            task = await press(app, c, {"code": 0, "out": [{"piid": 1, "value": frame(tail())}]})
            await expect_clean(c)
            await task
            assert app.store.kv_all() == {}  # never pushed to the integration (getDeviceData)
            assert last_sent(app) == str(MULTIME)
    run(go())


@pytest.mark.parametrize("areas", [
    [1, 2], [[1, 2, "3"]], [[True, 1]], [[1.5, 2]], [[]], [[1] * 17], [[1]] * 65, [[1, None]], [[1], {"a": 1}],
], ids=["flat", "str", "bool", "float", "empty-item", "17-ints", "65-items", "null", "object"])
def test_mop_again_clean_area_of_the_wrong_shape_sends_nothing(tls_files, tmp_path, areas, caplog):
    async def go():
        async with mop_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            t = tail(decmap=frame({"CleanArea": areas}))
            await (await press(app, c, {"code": 0, "out": [{"piid": 1, "value": frame(t)}]}))
            await c.nothing(0.3)
            assert last_sent(app) is None
    with caplog.at_level("INFO", logger="mova_local.extras"):
        run(go())
    assert "CleanArea not usable; nothing sent" in caplog.text


@pytest.mark.parametrize("areas", [[[1]] * 64, [list(range(-8, 8))]], ids=["64-items", "16-ints"])
def test_mop_again_clean_area_at_the_limits_is_sent(tls_files, tmp_path, areas):
    async def go():
        async with mop_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            t = tail(decmap=frame({"CleanArea": areas}))
            task = await press(app, c, {"code": 0, "out": [{"piid": 1, "value": frame(t)}]})
            await answer_state(c)
            cmd = await ctrl(c)
            assert json.loads(cmd["params"]["in"][1]["value"])["CleanArea"] == areas
            await reply(c, cmd["id"], {"code": 0})
            await task
    run(go())


def test_mop_again_waits_for_exactly_that_upload(tls_files, tmp_path):
    uploads = tmp_path / "uploads" / "ali_dreame" / "u" / DID

    async def go():
        async with mop_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            task = await press(app, c, {"code": 0, "out": [{"piid": 3, "value": f"ali_dreame/u/{DID}/1"}]})
            uploads.mkdir(parents=True)
            (uploads / "0").write_text(frame(tail()))  # another object: never used (R9)
            (uploads / "1.part").write_text(frame(tail()))  # still uploading
            await c.nothing(0.3)
            (uploads / "1").write_text(frame(tail()))
            await expect_clean(c)
            await task
    run(go())


def test_mop_again_older_upload_with_the_same_name_is_not_used(tls_files, tmp_path):
    uploads = tmp_path / "uploads" / "obj"

    async def go():
        async with mop_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            uploads.mkdir(parents=True)
            (uploads / "1").write_text(frame(tail()))
            os.utime(uploads / "1", (1, 1))  # written long before this press
            await (await press(app, c, {"code": 0, "out": [{"piid": 3, "value": "/obj/1"}]}))
            await c.nothing(0.3)
    run(go())


def test_mop_again_one_press_at_a_time(tls_files, tmp_path):
    async def go():
        async with mop_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            app.robot.cache[(2, 1)] = (6, 0)
            first = asyncio.create_task(app.extras.mop_again())
            cmd = await ctrl(c)
            await app.extras.mop_again()  # ignored while the first runs
            await c.nothing(0.2)
            await reply(c, cmd["id"], {"code": 0, "out": [{"piid": 1, "value": frame(tail())}]})
            await expect_clean(c)
            await first
    run(go())


def short_calls(app):
    real = app.robot.call
    app.robot.call = lambda method, params, *a, **k: real(method, params, 0.2)


def test_mop_again_map_request_without_reply_sends_nothing(tls_files, tmp_path):
    async def go():
        async with mop_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            short_calls(app)
            app.robot.cache[(2, 1)] = (6, 0)
            task = asyncio.create_task(app.extras.mop_again())
            assert (await ctrl(c))["params"] == MAP_REQUEST  # never answered (a docked robot may not)
            await task
            await c.nothing(0.3)
    run(go())


def test_mop_again_clean_without_reply_still_counts_as_sent(tls_files, tmp_path):
    async def go():
        async with mop_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            short_calls(app)
            task = await press(app, c, {"code": 0, "out": [{"piid": 1, "value": frame(tail())}]})
            await answer_state(c)
            cmd = await ctrl(c)  # the 4/1 left; no reply
            assert cmd["params"]["siid"] == 4
            await task
            assert last_sent(app) == str(MULTIME)
            await (await press(app, c, {"code": 0, "out": [{"piid": 1, "value": frame(tail())}]}))
            await c.nothing(0.3)  # the same areas are not sent twice
    run(go())
