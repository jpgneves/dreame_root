"""Safety audit of 9bffad6, entity side: setting gates fail closed on unknown values; absurd ints never raise."""
import asyncio
import json

import pytest
from test_commands import FakeRobot, run

from mova_local import entities as ent
from mova_local.commands import Commands

SMART_OFF = '[{"k":"SmartHost","v":0},{"k":"CleanRoute","v":1}]'
KNOWN = {(4, 50): SMART_OFF, (4, 23): 0x030200, (4, 26): 0, (4, 7): 0, (2, 2): 0, (4, 25): 0}


def cache(values):
    return {k: (v, 0) for k, v in values.items()}


GATED = {"cleangenius": [(4, 50), (4, 7)], "suction_level": [(4, 50), (4, 26), (4, 23)],
         "mop_pad_humidity": [(4, 50), (4, 26), (4, 23), (4, 7)], "mop_temperature": [(4, 50), (4, 26), (4, 23)]}


@pytest.mark.parametrize("suffix", GATED)
def test_select_fails_closed_on_each_unknown_input(suffix):
    assert ent.select_available(cache(KNOWN), suffix)
    for key in GATED[suffix]:
        values = {k: v for k, v in KNOWN.items() if k != key}
        assert not ent.select_available(cache(values), suffix), key
    assert not ent.select_available({}, suffix)


def test_cleangenius_needs_its_own_setting_in_4_50():
    assert not ent.select_available(cache({**KNOWN, (4, 50): '[{"k":"CleanRoute","v":1}]'}), "cleangenius")


@pytest.mark.parametrize("key", [(2, 2), (4, 25)])
def test_self_clean_fails_closed(key):
    assert ent.button_available(cache(KNOWN), "self_clean")
    assert not ent.button_available(cache({k: v for k, v in KNOWN.items() if k != key}), "self_clean")


@pytest.mark.parametrize("suffix, payload", [("suction_level", b"turbo"), ("mop_temperature", b"warm"),
                                             ("cleangenius", b"off"), ("mop_pad_humidity", b"wet")])
def test_writes_refused_on_an_empty_cache(tmp_path, suffix, payload):
    async def go():
        robot = FakeRobot(tmp_path)
        cmd = Commands(robot)
        cmd.select(suffix, payload)
        cmd.press("self_clean")
        await asyncio.sleep(0.05)
        assert robot.calls == [] and robot.reads == []
        await cmd.stop()
    run(go())


HUGE = 10 ** 400


@pytest.mark.parametrize("key", [(4, 64), (4, 40), (3, 1), (2, 1), (4, 23), (4, 4), (28, 1), (4, 7), (12, 1)])
@pytest.mark.parametrize("value", [HUGE, -HUGE, 2 ** 64])
def test_absurd_ints_never_raise(key, value):
    c = cache({**KNOWN, (4, 64): 50, (4, 40): 4, key: value})
    ent.sensors(c)
    ent.vacuum(c)
    ent.problem(c)
    for s in ent.SELECTS:
        ent.select(c, s)
        ent.select_available(c, s)
    assert ent.num(c, key) is None


def test_drying_left_integer_safe():
    assert ent.drying_left(cache({(4, 64): 50, (4, 40): 4})) == 120
    assert ent.drying_left(cache({(4, 64): 101, (4, 40): 4})) is None
    assert ent.drying_left(cache({(4, 64): 50, (4, 40): -1})) is None


@pytest.mark.parametrize("start", [HUGE, -HUGE, -5, 2 ** 63, 253402300800])
def test_cleaning_history_absurd_event_values(start):
    events = [{"arguments": [{"piid": 8, "value": start}, {"piid": 2, "value": HUGE}, {"piid": 10, "value": '{"multime":%d}' % HUGE}]},
              {"arguments": [{"piid": 8, "value": 1700000000}, {"piid": 2, "value": 12}]}]
    state, records = ent.cleaning_history(events)
    assert state is not None and len(records) >= 1
    json.dumps(records)


# phase 3 slice C settings rows: odd robot values never raise and never build a write from an unknown input
PHASE3 = {(15, 1): 3, (28, 95): 9, (28, 44): 0, (28, 45): 2, (28, 76): 0, (28, 83): 1, (28, 38): 1, (4, 36): 1,
          (4, 33): 0, (4, 12): 0, (4, 22): 0b1011, (28, 18): 1, (7, 5): 0, (7, 10): "KO", (7, 15): "EN,IT",
          (4, 50): '[{"k":"MonitorPromptLevel","v":2},{"k":"PetPartClean","v":1}]', (4, 40): 2}


@pytest.mark.parametrize("key", sorted(PHASE3))
@pytest.mark.parametrize("value", [HUGE, -HUGE, 2 ** 64, -1, True, None, "x" * 300, [1], {"a": 1}])
def test_settings_phase3_odd_values_never_raise(key, value):
    from mova_local import settings as st
    c = cache({**PHASE3, key: value})
    prov = st.Settings()
    list(prov.configs(type("C", (), {"cache": c})))
    prov.states(type("C", (), {"cache": c}))
    for suffix, component in st.ENTITIES.items():
        if not st.exists(c, suffix):
            continue
        payloads = {"switch": [b"ON", b"OFF"], "number": [b"5", b"15"], "text": [b"21:00"]}.get(component) \
            or [o.encode() for o in st.options(c, suffix)]
        for p in payloads:
            for params in st.plan(c, suffix, p) or ():
                assert all(type(i["value"]) in (int, str) for i in params), suffix


def test_settings_coupled_writes_fail_closed_without_4_22():
    from mova_local import settings as st
    c = cache({(28, 83): 0, (28, 18): 0})
    assert st.plan(c, "intelligent_stain_cleaning", b"ON") is None  # needs 4.22 value 2
    assert st.plan(c, "dynamic_obstacle_cleaning", b"ON") == [[{"siid": 28, "piid": 18, "value": 1}]]
