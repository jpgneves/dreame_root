"""Safety audit of 9bffad6, command side: remote control vs stop/dock/shutdown, fresh reads before routing,
coalescing of never-dropped commands, remote-step rules, cleaning_mode write checks, request_map while docked."""
import asyncio
import json

import pytest
from test_commands import FakeRobot, action, prop, run

from mova_local import commands, entities
from mova_local.broker import RobotOffline
from mova_local.commands import Commands


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(commands, "REFRESH_DELAY", 0.05)
    monkeypatch.setattr(commands, "randrange", lambda n: 7)


def move(v=200, r=0):
    return json.dumps({"command": "remote_control_move_step", "rotation": r, "velocity": v}).encode()


ZERO = move(0, 0)


def steps(robot):
    return [c for c in robot.calls if c[0] == "set_properties" and c[1][0]["piid"] == 15]


def drive(tmp_path, values, body, **kw):
    async def go():
        robot = FakeRobot(tmp_path, values)
        cmd = Commands(robot, **kw)
        try:
            await body(robot, cmd)
        finally:
            await cmd.stop()
    run(go())


# 1. stop, pause and return_to_base drop a queued move and the watchdog; no 0/0 after them


def test_a_move_not_yet_sent_is_dropped_by_a_stop(tmp_path):
    async def body(robot, cmd):
        cmd.send_command(move(200))  # spawned, not yet out
        cmd.vacuum(b"stop")
        await asyncio.sleep(0.1)
        assert robot.calls == [action(4, 2)]
    drive(tmp_path, {}, body)

@pytest.mark.parametrize("word, call", [(b"stop", action(4, 2)), (b"return_to_base", action(3, 1)),
                                        (b"pause", action(2, 2))])
def test_stop_and_dock_drop_remote_moves(tmp_path, monkeypatch, word, call):
    monkeypatch.setattr(commands, "WATCHDOG", 0.3)

    async def body(robot, cmd):
        cmd.send_command(move(200))
        await asyncio.sleep(0.02)  # out
        cmd.send_command(move(250))  # within 200 ms: queued
        cmd.vacuum(word)
        await asyncio.sleep(0.8)  # past the step slot and the watchdog
        assert robot.calls[1:] == [call] and len(steps(robot)) == 1
    drive(tmp_path, {}, body)


def test_shutdown_sends_a_final_stop_only_after_a_recent_move(tmp_path, monkeypatch):
    monkeypatch.setattr(commands, "WATCHDOG", 0.3)

    async def go():
        robot = FakeRobot(tmp_path)
        cmd = Commands(robot)
        cmd.send_command(move(200))
        await asyncio.sleep(0.05)
        await cmd.stop()
        assert [c[1][0]["value"] for c in steps(robot)][-1].startswith('{"spdv":0,"spdw":0')
        robot2 = FakeRobot(tmp_path)
        cmd2 = Commands(robot2)
        cmd2.send_command(move(200))
        await asyncio.sleep(0.6)  # the watchdog stopped it already
        n = len(robot2.calls)
        await cmd2.stop()
        assert len(robot2.calls) == n
        cmd3 = Commands(FakeRobot(tmp_path))
        await cmd3.stop()
        assert cmd3.robot.calls == []
    run(go())


# 2. fresh read before stop/pause routing; plain call when it fails; never longer than 2 s

@pytest.mark.parametrize("word, cached, fresh, call", [
    (b"stop", {(4, 25): 0}, {(4, 25): 2}, action(4, 4, "3,0")),  # cache says idle, robot is drying
    (b"pause", {(4, 25): 0}, {(4, 25): 1}, action(4, 4, "1,0")),  # robot is washing
    (b"stop", {(4, 25): 2}, {(4, 25): 0}, action(4, 2)),  # cache says drying, robot is not
])
def test_stop_pause_route_on_a_fresh_read(tmp_path, word, cached, fresh, call):
    async def body(robot, cmd):
        robot.fresh = fresh
        cmd.vacuum(word)
        await asyncio.sleep(0.05)
        assert robot.calls == [call]
        assert robot.reads[0] == list(commands.FRESH)
    drive(tmp_path, cached, body)


@pytest.mark.parametrize("word, call", [(b"stop", action(4, 2)), (b"pause", action(2, 2))])
def test_stop_pause_plain_when_the_read_fails(tmp_path, monkeypatch, word, call):
    monkeypatch.setattr(commands, "FRESH_TIMEOUT", 0.2)

    async def body(robot, cmd):
        async def hang(pairs, timeout=8.0, origin=None):
            await asyncio.sleep(10)
        robot.get_properties = hang
        t0 = asyncio.get_running_loop().time()
        cmd.vacuum(word)
        while not robot.calls:
            await asyncio.sleep(0.01)
        assert robot.calls == [call] and asyncio.get_running_loop().time() - t0 < 0.5
    drive(tmp_path, {(4, 25): 2}, body)


def test_fresh_read_timeout_is_two_seconds_at_most():
    assert commands.FRESH_TIMEOUT <= 2.0


# 4. identical never-dropped commands within 1 s go out once; the first at once

def test_coalesce_never_dropped(tmp_path, monkeypatch):
    monkeypatch.setattr(commands, "COALESCE", 0.3)

    async def body(robot, cmd):
        for word in (b"stop", b"stop", b"pause", b"return_to_base", b"return_to_base", b"pause"):
            cmd.vacuum(word)
        await asyncio.sleep(0.05)
        assert robot.calls == [action(4, 2), action(2, 2), action(3, 1)]
        await asyncio.sleep(0.3)
        cmd.vacuum(b"stop")
        await asyncio.sleep(0.05)
        assert robot.calls[-1] == action(4, 2) and len(robot.calls) == 4
    drive(tmp_path, {}, body)


def test_coalesce_zero_step(tmp_path, monkeypatch):
    monkeypatch.setattr(commands, "WATCHDOG", 5.0)

    async def body(robot, cmd):
        cmd.send_command(move(200))
        await asyncio.sleep(0.05)
        for _ in range(3):
            cmd.send_command(ZERO)
        await asyncio.sleep(0.05)
        assert len(steps(robot)) == 2
    drive(tmp_path, {}, body)


# 7. remote-step rules

def test_lone_zero_step_writes_nothing(tmp_path):
    async def body(robot, cmd):
        cmd.send_command(ZERO)
        await asyncio.sleep(0.05)
        assert robot.calls == []
    drive(tmp_path, {}, body)


@pytest.mark.parametrize("values, allowed", [
    ({(4, 25): 1}, False), ({(4, 25): 2}, False), ({(2, 2): 1}, False),  # washing, drying, error
    ({(3, 2): 1, (2, 1): 13}, True), ({}, True)])  # docked (leaving the dock), idle
def test_remote_step_refused_while_washing_drying_or_error(tmp_path, monkeypatch, values, allowed):
    monkeypatch.setattr(commands, "WATCHDOG", 5.0)
    assert entities.has_error({(2, 2): (1, 0)})

    async def body(robot, cmd):
        cmd.send_command(move(200))
        await asyncio.sleep(0.05)
        assert len(steps(robot)) == (1 if allowed else 0)
    drive(tmp_path, values, body)


def test_no_read_back_after_remote_steps(tmp_path, monkeypatch):
    monkeypatch.setattr(commands, "WATCHDOG", 0.1)

    async def body(robot, cmd):
        cmd.send_command(move(200))
        await asyncio.sleep(0.4)  # step, watchdog stop, and well past REFRESH_DELAY
        assert len(steps(robot)) == 2 and robot.reads == []
    drive(tmp_path, {}, body)


@pytest.mark.parametrize("error", [RobotOffline, TimeoutError])
def test_watchdog_stop_retried_once(tmp_path, monkeypatch, error):
    monkeypatch.setattr(commands, "WATCHDOG", 0.1)

    async def body(robot, cmd):
        real, tries = robot.call, []

        async def flaky(method, params, timeout=8.0, origin=None):
            if '"spdv":0' in params[0]["value"]:
                tries.append(1)
                raise error()
            return await real(method, params, timeout, origin)
        robot.call = flaky
        cmd.send_command(move(200))
        await asyncio.sleep(0.5)
        assert len(tries) == 2
    drive(tmp_path, {}, body)


def test_remote_steps_have_their_own_bucket(tmp_path, monkeypatch):
    monkeypatch.setattr(commands, "GLOBAL_MAX", 2)
    monkeypatch.setattr(commands, "STEP_PERIOD", 0.0)
    monkeypatch.setattr(commands, "WATCHDOG", 5.0)

    async def body(robot, cmd):
        for v in range(100, 105):
            cmd.send_command(move(v))
            await asyncio.sleep(0.01)
        cmd.vacuum(b"locate")
        cmd.vacuum(b"start")
        await asyncio.sleep(0.05)
        assert len(steps(robot)) == 5 and robot.calls[-2:] == [action(7, 1), action(2, 1)]
    drive(tmp_path, {}, body)


def test_request_map_skipped_when_docked_with_no_task(tmp_path):
    async def body(robot, cmd):
        cmd.send_command(b"request_map")
        await asyncio.sleep(0.05)
        assert robot.calls == []
        robot.cache[(4, 7)] = (1, 0)  # a task opens
        cmd.send_command(b"request_map")
        await asyncio.sleep(0.05)
        assert len(robot.calls) == 1
    drive(tmp_path, {(3, 2): 1, (4, 7): 0}, body)


# 5. cleaning_mode: fresh read of 4.23 right before the write, refused on failure or out of range

SMART_OFF = '[{"k":"SmartHost","v":0},{"k":"CleanRoute","v":1}]'
PLAIN = {(4, 50): SMART_OFF, (4, 23): 0x030200, (4, 26): 0, (4, 7): 0}


def test_cleaning_mode_uses_a_fresh_4_23(tmp_path):
    async def body(robot, cmd):
        robot.fresh = {(4, 23): 0x7F1E01}
        cmd.select("cleaning_mode", b"sweeping")
        await asyncio.sleep(0.05)
        assert robot.reads[0] == [(4, 23)] and robot.calls == [prop(4, 23, 0x7F1E02)]
    drive(tmp_path, PLAIN, body)


def test_cleaning_mode_refused_when_the_read_fails(tmp_path):
    async def body(robot, cmd):
        async def fail(pairs, timeout=8.0, origin=None):
            raise TimeoutError()
        robot.get_properties = fail
        cmd.select("cleaning_mode", b"sweeping")
        await asyncio.sleep(0.05)
        assert robot.calls == []
    drive(tmp_path, PLAIN, body)


@pytest.mark.parametrize("group", [-1, 0x100000000, 10 ** 400])
def test_cleaning_mode_out_of_range_refused(tmp_path, group):
    assert entities.select_write({(4, 23): (group, 0)}, "cleaning_mode", "sweeping") is None

    async def body(robot, cmd):
        robot.fresh = {(4, 23): group}
        cmd.select("cleaning_mode", b"sweeping")
        await asyncio.sleep(0.05)
        assert robot.calls == []
    drive(tmp_path, PLAIN, body)


def test_shutdown_after_a_dock_sends_no_stop(tmp_path):
    async def go():
        robot = FakeRobot(tmp_path)
        cmd = Commands(robot)
        cmd.send_command(move(200))
        await asyncio.sleep(0.02)
        cmd.vacuum(b"return_to_base")
        await asyncio.sleep(0.02)
        await cmd.stop()
        assert robot.calls[-1] == action(3, 1) and len(steps(robot)) == 1
    run(go())


def test_watchdog_retry_skipped_after_a_stop(tmp_path, monkeypatch):
    monkeypatch.setattr(commands, "WATCHDOG", 0.1)

    async def body(robot, cmd):
        real, tries = robot.call, []

        async def slow_fail(method, params, timeout=8.0, origin=None):
            if method == "set_properties" and '"spdv":0' in params[0]["value"]:
                tries.append(1)
                await asyncio.sleep(0.2)
                raise TimeoutError()
            return await real(method, params, timeout, origin)
        robot.call = slow_fail
        cmd.send_command(move(200))
        await asyncio.sleep(0.15)  # watchdog stop in flight
        cmd.vacuum(b"stop")
        await asyncio.sleep(0.5)
        assert len(tries) == 1 and robot.calls[-1] == action(4, 2)
    drive(tmp_path, {}, body)


def test_fresh_read_needs_values(tmp_path):
    async def body(robot, cmd):
        async def no_values(pairs, timeout=8.0, origin=None):
            return [{"siid": s, "piid": p, "code": 0} for s, p in pairs]
        robot.get_properties = no_values
        cmd.vacuum(b"stop")
        await asyncio.sleep(0.05)
        assert robot.calls == [action(4, 2)]  # cache says drying, but the read gave no value: plain stop
    drive(tmp_path, {(4, 25): 2}, body)


@pytest.mark.parametrize("word,call", [("stop", action(4, 2)), ("pause", action(2, 2))])
def test_an_unexpected_read_error_never_swallows_stop_or_pause(tmp_path, word, call):
    async def body(robot, cmd):
        async def broken(pairs, timeout=8.0, origin=None):
            raise ValueError("malformed reply")
        robot.get_properties = broken
        cmd.vacuum(word.encode())
        await asyncio.sleep(0.05)
        assert robot.calls == [call]  # any failure of the read before it: the plain call still goes out
    drive(tmp_path, {(4, 25): 2}, body)


def test_stop_then_dock_reach_the_robot_in_that_order(tmp_path):
    async def body(robot, cmd):
        real = robot.get_properties
        async def slow(pairs, timeout=8.0, origin=None):
            await asyncio.sleep(0.1)  # the fresh read before stop takes a moment
            return await real(pairs, timeout, origin)
        robot.get_properties = slow
        cmd.vacuum(b"stop")
        cmd.vacuum(b"return_to_base")
        await asyncio.sleep(0.4)
        assert [c for c in robot.calls if c in (action(4, 2), action(3, 1))] == [action(4, 2), action(3, 1)]
    drive(tmp_path, {(4, 25): 0}, body)


def test_a_hung_read_delays_the_next_command_by_a_bounded_time_only(tmp_path):
    async def body(robot, cmd):
        async def hang(pairs, timeout=8.0, origin=None):
            await asyncio.sleep(60)
        robot.get_properties = hang
        loop = asyncio.get_running_loop(); t0 = loop.time()
        cmd.vacuum(b"stop")
        cmd.vacuum(b"return_to_base")
        while action(3, 1) not in robot.calls and loop.time() - t0 < 4:
            await asyncio.sleep(0.05)
        assert robot.calls[:2] == [action(4, 2), action(3, 1)]  # stop falls back to plain 4/2 after the read times out
        assert loop.time() - t0 < 3.0
    drive(tmp_path, {}, body)
