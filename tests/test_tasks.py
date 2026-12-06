"""PHASE2 §A4 / §E F3: cleaning tasks (zone, spot, go-to, follow path, shortcuts) as provider send_commands.

Fake ctx for the payload and validation tables; one end-to-end run through the real guard. Fixtures are built by
code: coordinates are small made-up numbers, shortcut names are made-up words.
"""
import asyncio
import base64
import json

import pytest
from conftest import DID
from test_cloud_api import app_ctx, ctrl, reply, run

from mova_local import tasks
from mova_local.provider import Context

SMART_HOST = "SmartHost"


def b64(s):
    return base64.b64encode(s.encode()).decode()


def genius_list(v):
    return json.dumps([{"k": "AutoDry", "v": 1}, {"k": SMART_HOST, "v": v}])


class FakeCtx:
    def __init__(self, values=None, result=None):
        self.cache = {k: (v, 0) for k, v in (values or {}).items()}
        self.calls = []
        self.result = {"code": 0} if result is None else result

    def value(self, s, p):
        item = self.cache.get((s, p))
        return None if item is None else item[0]

    async def call(self, method, params, key=None, period=1.0):
        self.calls.append((method, params, key, period))
        if method == "set_properties":  # the seam's read-back, as the robot would answer it
            for i in params:
                if (i["siid"], i["piid"]) == (4, 50):
                    w = json.loads(i["value"])
                    items = [x for x in json.loads(self.value(4, 50) or "[]") if x["k"] != w["k"]]
                    self.cache[(4, 50)] = (json.dumps(items + [w]), 0)
            return [{"siid": i["siid"], "piid": i["piid"], "code": 0} for i in params]
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def send(ctx, name, params):
    return run(tasks.Tasks.send_commands[name](ctx, params))


def task_call(ctx):
    acts = [c for c in ctx.calls if c[0] == "action"]
    assert len(acts) == 1
    method, params, key, period = acts[0]
    assert (params["siid"], params["aiid"]) == (4, 1) and period == tasks.CLEAN_PERIOD
    items = {i["piid"]: i["value"] for i in params["in"]}
    assert set(items) == {1, 10} and type(items[1]) is int and type(items[10]) is str
    return items[1], items[10]


SETTINGS = {(4, 4): 2, (28, 1): 30}  # suction level 2; wetness 30 -> wet (3)


# ---- exact payloads ---------------------------------------------------------------------------------------------

def test_clean_zone_payload():
    ctx = FakeCtx(SETTINGS)
    send(ctx, "clean_zone", {"zones": [[-500, -400, 500, 600], [1000, 1000, 1300, 1200]], "repeats": 2})
    status, value = task_call(ctx)
    assert status == 19
    assert value == '{"areas":[[-500,-400,500,600,2,2,3],[1000,1000,1300,1200,2,2,3]]}'


def test_clean_zone_single_flat_zone_and_defaults():
    ctx = FakeCtx()  # no 4.4, no 28.1: suction 1, water 2 (as clean_segment)
    send(ctx, "clean_zone", {"zones": [0, 0, 1000, 1000]})
    assert task_call(ctx) == (19, '{"areas":[[0,0,1000,1000,1,1,2]]}')


def test_clean_spot_payload():
    ctx = FakeCtx({(4, 4): 0, (28, 1): 3})  # suction 0; wetness 3 -> slightly dry (1)
    send(ctx, "clean_spot", {"points": [[100, -200], [300, 400]], "repeats": 3})
    assert task_call(ctx) == (20, '{"points":[[100,-200,3,0,1],[300,400,3,0,1]]}')
    ctx = FakeCtx(SETTINGS)
    send(ctx, "clean_spot", {"points": [5, 6]})
    assert task_call(ctx) == (20, '{"points":[[5,6,1,2,3]]}')


def test_goto_payload():
    ctx = FakeCtx()
    send(ctx, "goto", {"x": 1000, "y": -20})
    assert task_call(ctx) == (23, '{"tpoint":[[1000,-20,0,0]]}')


def test_follow_path_payload():
    ctx = FakeCtx()
    send(ctx, "follow_path", {"points": [[0, 0], [100, 200], [-300, 50]]})
    assert task_call(ctx) == (22, '{"tpoint":[[0,0,0,1],[100,200,0,1],[-300,50,0,1]]}')


SHORTCUTS = json.dumps([{"id": 32, "name": b64("Kitchen quick"), "state": "-1"},
                        {"id": 33, "name": b64("Évier"), "state": "0"}])


def test_start_shortcut_payload():
    ctx = FakeCtx({(4, 48): SHORTCUTS})
    send(ctx, "start_shortcut", {"id": 33})
    assert task_call(ctx) == (25, "33")


def test_out_of_range_suction_falls_back_like_clean_segment():
    ctx = FakeCtx({(4, 4): 7, (28, 1): True})
    send(ctx, "clean_spot", {"points": [[1, 2]]})
    assert task_call(ctx) == (20, '{"points":[[1,2,1,1,2]]}')


# ---- refusals ---------------------------------------------------------------------------------------------------

REFUSED = [
    ("clean_zone", {}),
    ("clean_zone", {"zones": []}),
    ("clean_zone", {"zones": [[0, 0, 1000]]}),
    ("clean_zone", {"zones": [[0, 0, 1000, 1000, 5]]}),
    ("clean_zone", {"zones": [[0, 0, 1000.0, 1000]]}),
    ("clean_zone", {"zones": [[0, 0, True, 1000]]}),
    ("clean_zone", {"zones": [[0, 0, "1000", 1000]]}),
    ("clean_zone", {"zones": [[0, 0, 40000, 1000]]}),
    ("clean_zone", {"zones": [[0, -32768, 1000, 1000]]}),
    ("clean_zone", {"zones": [[0, 0, 100, 1000]]}),  # a side of 100 mm or less (Tasshack: 2 x grid)
    ("clean_zone", {"zones": [[0, 0, 1000, 50]]}),
    ("clean_zone", {"zones": [[0, 0, 1000, 1000]] * 11}),
    ("clean_zone", {"zones": [[[0, 0], 0, 1000, 1000]]}),
    ("clean_zone", {"zones": [[0, 0, 1000, 1000]], "repeats": 0}),
    ("clean_zone", {"zones": [[0, 0, 1000, 1000]], "repeats": 4}),
    ("clean_zone", {"zones": [[0, 0, 1000, 1000]], "repeats": True}),
    ("clean_zone", {"zones": [[0, 0, 1000, 1000]], "repeats": 1.0}),
    ("clean_zone", {"zones": [[0, 0, 1000, 1000]], "suction": 3}),
    ("clean_zone", {"zones": "0,0,1000,1000"}),
    ("clean_spot", {}),
    ("clean_spot", {"points": []}),
    ("clean_spot", {"points": [[1]]}),
    ("clean_spot", {"points": [[1, 2, 3]]}),
    ("clean_spot", {"points": [[1, False]]}),
    ("clean_spot", {"points": [[1, 2.5]]}),
    ("clean_spot", {"points": [[33000, 0]]}),
    ("clean_spot", {"points": [[1, 2]] * 11}),
    ("clean_spot", {"points": [[1, 2]], "repeats": 9}),
    ("clean_spot", {"points": [[1, 2]], "status": 21}),
    ("goto", {}),
    ("goto", {"x": 1}),
    ("goto", {"x": 1, "y": True}),
    ("goto", {"x": 1.5, "y": 2}),
    ("goto", {"x": 1, "y": 2, "z": 3}),
    ("goto", {"x": -40000, "y": 0}),
    ("goto", {"points": [[1, 2]]}),
    ("follow_path", {}),
    ("follow_path", {"points": []}),
    ("follow_path", {"points": [[1, 2]] * 21}),
    ("follow_path", {"points": [[1, 2]], "repeats": 1}),
    ("follow_path", {"points": [[1, "2"]]}),
    ("start_shortcut", {}),
    ("start_shortcut", {"id": 24}),
    ("start_shortcut", {"id": 129}),
    ("start_shortcut", {"id": True}),
    ("start_shortcut", {"id": "33"}),
    ("start_shortcut", {"id": 33.0}),
    ("start_shortcut", {"id": 34}),  # not in the 4.48 list
    ("start_shortcut", {"id": 33, "x": 1}),
]


@pytest.mark.parametrize("name,params", REFUSED)
def test_refused_sends_nothing(name, params, caplog):
    ctx = FakeCtx({**SETTINGS, (4, 48): SHORTCUTS})
    caplog.set_level("INFO", logger="mova_local.tasks")
    send(ctx, name, params)
    assert ctx.calls == []
    assert any("refused" in r.getMessage() for r in caplog.records)


def test_shortcut_refused_without_a_list():
    ctx = FakeCtx()
    send(ctx, "start_shortcut", {"id": 33})
    assert ctx.calls == []


def test_status_never_comes_from_params():
    """No input reaches piid 1 = 21 (fast mapping) or 2 (mapping): the status is fixed per command."""
    assert tasks.STATUS == {"clean_zone": 19, "clean_spot": 20, "follow_path": 22, "goto": 23,
                            "start_shortcut": 25}
    assert set(tasks.Tasks.send_commands) == set(tasks.STATUS)
    for name in tasks.STATUS:
        assert "mapping" not in name


def test_refusal_logs_no_values(caplog):
    ctx = FakeCtx()
    caplog.set_level("INFO", logger="mova_local.tasks")
    send(ctx, "goto", {"x": 31337, "y": "secret-ish"})
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "31337" not in text and "secret-ish" not in text


def test_non_zero_code_is_logged_not_raised(caplog):
    ctx = FakeCtx(result={"code": -1})
    caplog.set_level("INFO", logger="mova_local.tasks")
    send(ctx, "goto", {"x": 0, "y": 1000})
    assert any("code" in r.getMessage() for r in caplog.records)


def test_one_rate_key_for_all_tasks():
    ctx = FakeCtx({(4, 48): SHORTCUTS})
    send(ctx, "goto", {"x": 0, "y": 1000})
    send(ctx, "start_shortcut", {"id": 32})
    keys = {c[2] for c in ctx.calls if c[0] == "action"}
    assert keys == {tasks.TASK_KEY}


# ---- CleanGenius off first (Q10) --------------------------------------------------------------------------------

@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(tasks, "WATCH", 0.01)
    monkeypatch.setattr(tasks, "OPEN_WAIT", 0.2)


def writes_450(ctx):
    return [json.loads(c[1][0]["value"]) for c in ctx.calls if c[0] == "set_properties"
            and (c[1][0]["siid"], c[1][0]["piid"]) == (4, 50)]


def test_genius_untouched_when_constant_off(quick):
    assert tasks.CLEANGENIUS_OFF_FIRST is False  # the live test (Q10) decides
    ctx = FakeCtx({(4, 50): genius_list(2)})
    send(ctx, "clean_zone", {"zones": [[0, 0, 1000, 1000]]})
    send(ctx, "clean_spot", {"points": [[0, 0]]})
    assert writes_450(ctx) == []


def test_genius_off_then_restored_after_the_task(monkeypatch, quick):
    monkeypatch.setattr(tasks, "CLEANGENIUS_OFF_FIRST", True)
    ctx = FakeCtx({(4, 50): genius_list(2), (4, 1): 13, (4, 7): 0})

    async def go():
        h = asyncio.create_task(tasks.Tasks.send_commands["clean_zone"](ctx, {"zones": [[0, 0, 1000, 1000]]}))
        await asyncio.sleep(0.05)
        assert writes_450(ctx) == [{"k": SMART_HOST, "v": 0}]
        order = [c[0] for c in ctx.calls]
        assert order == ["set_properties", "action"]  # off before the task
        assert ctx.calls[0][2] != ctx.calls[1][2]
        ctx.cache[(4, 50)] = (genius_list(0), 0)
        ctx.cache[(4, 1)] = (19, 0)  # the task is seen open
        await asyncio.sleep(0.05)
        assert len(writes_450(ctx)) == 1  # not restored while it runs
        ctx.cache[(4, 1)] = (13, 0)  # closed
        await asyncio.wait_for(h, 1)
        assert writes_450(ctx) == [{"k": SMART_HOST, "v": 0}, {"k": SMART_HOST, "v": 2}]
        restore_key = ctx.calls[-1][2]
        assert restore_key not in (ctx.calls[0][2], tasks.TASK_KEY)
    run(go())


def test_genius_restored_at_once_when_the_task_fails(monkeypatch, quick):
    monkeypatch.setattr(tasks, "CLEANGENIUS_OFF_FIRST", True)
    for result in ({"code": -1}, TimeoutError()):
        ctx = FakeCtx({(4, 50): genius_list(1)}, result=result)
        try:
            send(ctx, "clean_spot", {"points": [[0, 0]]})
        except TimeoutError:
            pass
        assert writes_450(ctx) == [{"k": SMART_HOST, "v": 0}, {"k": SMART_HOST, "v": 1}]


def test_genius_restored_when_the_task_never_opens(monkeypatch, quick):
    monkeypatch.setattr(tasks, "CLEANGENIUS_OFF_FIRST", True)
    ctx = FakeCtx({(4, 50): genius_list(1), (4, 1): 13, (4, 7): 0})
    send(ctx, "clean_zone", {"zones": [[0, 0, 1000, 1000]]})
    assert writes_450(ctx)[-1] == {"k": SMART_HOST, "v": 1}


def test_genius_not_restored_over_a_user_change(monkeypatch, quick):
    monkeypatch.setattr(tasks, "CLEANGENIUS_OFF_FIRST", True)
    ctx = FakeCtx({(4, 50): genius_list(2), (4, 1): 13, (4, 7): 0})

    async def go():
        h = asyncio.create_task(tasks.Tasks.send_commands["clean_zone"](ctx, {"zones": [[0, 0, 1000, 1000]]}))
        await asyncio.sleep(0.05)
        ctx.cache[(4, 1)] = (19, 0)
        await asyncio.sleep(0.05)
        ctx.cache[(4, 50)] = (genius_list(1), 0)  # the user turned it on again meanwhile
        ctx.cache[(4, 1)] = (13, 0)
        await asyncio.wait_for(h, 1)
        assert writes_450(ctx) == [{"k": SMART_HOST, "v": 0}]
    run(go())


def test_genius_path_skipped_when_off_and_for_other_tasks(monkeypatch, quick):
    monkeypatch.setattr(tasks, "CLEANGENIUS_OFF_FIRST", True)
    ctx = FakeCtx({(4, 50): genius_list(0)})
    send(ctx, "clean_zone", {"zones": [[0, 0, 1000, 1000]]})
    ctx2 = FakeCtx({(4, 50): genius_list(2), (4, 48): SHORTCUTS})
    send(ctx2, "goto", {"x": 0, "y": 1000})
    send(ctx2, "follow_path", {"points": [[0, 1000]]})
    send(ctx2, "start_shortcut", {"id": 32})
    assert writes_450(ctx) == [] and writes_450(ctx2) == []


# ---- shortcut list (4.48) ---------------------------------------------------------------------------------------

def test_shortcut_list_parse():
    assert tasks.shortcuts(SHORTCUTS) == [{"id": 32, "name": "Kitchen quick", "running": False},
                                          {"id": 33, "name": "Évier", "running": True}]
    assert tasks.shortcuts("") == []
    assert tasks.shortcuts("[]") == []


@pytest.mark.parametrize("value", [None, 5, True, "not json", "{}", '"x"', "[[[[" * 400, "x" * 70000])
def test_shortcut_list_unreadable(value):
    assert tasks.shortcuts(value) is None


def test_shortcut_list_skips_bad_items():
    value = json.dumps([{"id": 32, "name": b64("ok")}, {"id": True, "name": b64("a")}, {"id": 24, "name": b64("b")},
                        {"id": 40, "name": "!!!"}, {"id": 41, "name": base64.b64encode(b"\xff\xfe").decode()},
                        {"id": 42}, "x", [1], {"id": 43, "name": b64("n" * 300)}])
    assert tasks.shortcuts(value) == [{"id": 32, "name": "ok", "running": False},
                                      {"id": 43, "name": "n" * tasks.NAME_MAX, "running": False}]


def test_shortcut_sensor_existence_and_state():
    p = tasks.Tasks()
    assert list(p.configs(FakeCtx())) == []  # existence rule
    assert p.poll == ((4, 48),)
    assert p.commands == {} and p.routes == {}
    ctx = FakeCtx({(4, 48): SHORTCUTS})
    [(component, suffix, config)] = list(p.configs(ctx))
    assert (component, suffix) == ("sensor", "shortcuts") and config["name"] == "Shortcuts"
    assert not any("topic" in k or k in ("unique_id", "device") for k in config)
    state, attrs, available = p.states(ctx)["shortcuts"]
    assert (state, available) == ("2", True) and attrs["shortcuts"][1]["id"] == 33
    state, attrs, available = p.states(FakeCtx({(4, 48): "garbage"}))["shortcuts"]
    assert (state, attrs, available) == (None, None, False)
    assert p.states(FakeCtx()) == {}


# ---- through the real guard -------------------------------------------------------------------------------------

def test_zone_clean_passes_the_guard(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            ctx = Context(app.robot, [tasks.Tasks()])
            app.robot.cache[(4, 4)] = (1, 0)
            task = asyncio.create_task(ctx.commands.extra["clean_zone"]({"zones": [[0, 0, 1000, 1000]]}))
            cmd = await ctrl(c)
            assert cmd["method"] == "action"
            assert cmd["params"] == {"did": DID, "siid": 4, "aiid": 1, "in": [
                {"piid": 1, "value": 19}, {"piid": 10, "value": '{"areas":[[0,0,1000,1000,1,1,2]]}'}]}
            await reply(c, cmd["id"], {"code": 0})
            await task
    run(go())


def test_genius_restored_over_a_stale_cache(monkeypatch, quick):
    """A failed read-back still shows the old value: that is no user change, the restore is written."""
    monkeypatch.setattr(tasks, "CLEANGENIUS_OFF_FIRST", True)
    ctx = FakeCtx({(4, 50): genius_list(2), (4, 1): 13, (4, 7): 0})

    async def go():
        h = asyncio.create_task(tasks.Tasks.send_commands["clean_zone"](ctx, {"zones": [[0, 0, 1000, 1000]]}))
        await asyncio.sleep(0.05)
        ctx.cache[(4, 50)] = (genius_list(2), 0)
        ctx.cache[(4, 1)] = (19, 0)
        await asyncio.sleep(0.05)
        ctx.cache[(4, 1)] = (13, 0)
        await asyncio.wait_for(h, 1)
        assert writes_450(ctx)[-1] == {"k": SMART_HOST, "v": 2}
    run(go())


# ---- through the real seam: MQTT send_command and the sensor ----------------------------------------------------

def test_send_command_topic_and_shortcut_sensor(tls_files, tmp_path, monkeypatch):
    from test_seams import BASE, push, seam_ctx

    from mova_local import commands, discovery
    monkeypatch.setattr(discovery, "TICK", 0.05)
    monkeypatch.setattr(commands, "REFRESH_DELAY", 0.05)
    monkeypatch.setattr(tasks, "CLEAN_PERIOD", 0.2)

    async def go():
        async with seam_ctx(tls_files, tmp_path, [tasks.Tasks()]) as s:
            topic = f"{BASE}/vacuum/send_command"
            config = f"homeassistant/sensor/mova_local_{DID}_shadow_shortcuts/config"
            await s.ha.until(lambda: any(topic in [t for t, _ in p.topics] for p in s.ha.subs))
            await push(s.c, ((4, 48), SHORTCUTS))
            await s.ha.until(lambda: config in s.ha.retained)
            await s.ha.until(lambda: s.ha.retained.get(f"{BASE}/sensor/shortcuts/state") == b"2")
            attrs = json.loads(s.ha.retained[f"{BASE}/sensor/shortcuts/attributes"])
            assert [i["id"] for i in attrs["shortcuts"]] == [32, 33]

            for bad in (b"start_fast_mapping", b'{"command": "start_fast_mapping"}',
                        b'{"command": "clean_zone", "zones": [[0, 0, 1000, 1000]], "status": 21}',
                        b'{"command": "start_shortcut", "id": 21}'):
                s.ha.send(topic, bad)
            await s.c.nothing(0.3)

            s.ha.send(topic, b'{"command": "goto", "x": 0, "y": 1000}')
            cmd = await ctrl(s.c)
            assert (cmd["method"], cmd["params"]) == ("action", {"did": DID, "siid": 4, "aiid": 1, "in": [
                {"piid": 1, "value": 23}, {"piid": 10, "value": '{"tpoint":[[0,1000,0,0]]}'}]})
            await reply(s.c, cmd["id"], {"code": 0})
            cmd = await ctrl(s.c)  # the seam's read-back
            assert cmd["method"] == "get_properties"
            await reply(s.c, cmd["id"], [])
            await asyncio.sleep(tasks.CLEAN_PERIOD)  # one task start per CLEAN_PERIOD
            s.ha.send(topic, b'{"command": "start_shortcut", "id": 33}')
            cmd = await ctrl(s.c)
            assert cmd["params"]["in"] == [{"piid": 1, "value": 25}, {"piid": 10, "value": "33"}]
    run(go())
