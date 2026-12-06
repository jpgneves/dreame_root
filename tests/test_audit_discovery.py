"""Safety audit of 9bffad6, discovery side: E13 interlock from HA's entity registry over the Supervisor WebSocket,
re-checked while blocked; a bad robot value never stops discovery; the safety poll only with the `all` set."""
import asyncio
import base64
import contextlib
import dataclasses
import hashlib
import json
import logging
import re

import pytest
from conftest import DID, Client, running
from test_cloud_api import ctrl, reply
from test_discovery import BASE, ha_ctx
from test_discovery_all import P, SHADOW, by_entity, push
from test_robot import CFG, CTRL, NOW, RESULT, ROBOT, items_for

from mova_local import discovery, entities, hass_ws, robot as r
from mova_local.broker import Broker
from mova_local.guard import Guard
from mova_local.robot import Robot
from mova_local.store import Store

TOKEN = "token-placeholder-1234"
REAL = dict(device_name="MOVA V50", discovery_set="all")
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(discovery, "TICK", 0.05)


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 15))


def server_frame(obj):
    data = json.dumps(obj).encode()
    n = len(data)
    head = bytes([0x81, n]) if n < 126 else bytes([0x81, 126]) + n.to_bytes(2, "big")
    return head + data


@contextlib.asynccontextmanager
async def fake_ws(answers):
    """A stand-in for HA core's WebSocket: auth, then one answer per connection from `answers` (a list, the last
    one repeats). An answer None never replies."""
    seen = []

    async def handle(rd, w):
        try:
            head = (await rd.readuntil(b"\r\n\r\n")).decode("latin-1")
            key = re.search(r"Sec-WebSocket-Key: (\S+)", head).group(1)
            accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
            w.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode())
            w.write(server_frame({"type": "auth_required", "ha_version": "x"}))
            auth = await hass_ws.recv(rd, w)
            ok = auth == {"type": "auth", "access_token": TOKEN}
            w.write(server_frame({"type": "auth_ok" if ok else "auth_invalid"}))
            query = await hass_ws.recv(rd, w)
            seen.append(query)
            answer = answers[min(len(seen), len(answers)) - 1]
            if answer is None:
                await asyncio.sleep(30)
            w.write(server_frame({"id": query["id"], "type": "result", **answer}))
            await w.drain()
        except (EOFError, OSError, asyncio.CancelledError):
            pass
        finally:
            w.close()
    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    try:
        yield f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/core/websocket", seen
    finally:
        server.close()


FREE = {"success": False, "error": {"code": "not_found", "message": "Entity not found"}}
OURS = {"success": True, "result": {"entity_id": f"sensor.{P}_state", "platform": "mqtt",
                                    "unique_id": f"mova_local_{DID}_state"}}
OTHER_MQTT = {"success": True, "result": {"platform": "mqtt", "unique_id": "someone_else_state"}}
HELD = {"success": True, "result": {"platform": "dreame_vacuum", "unique_id": "x"}}
BROKEN = {"success": False, "error": {"code": "unknown_error", "message": "x"}}


@pytest.mark.parametrize("answer, published, errors", [
    (FREE, True, 0), (OURS, True, 0), (OTHER_MQTT, False, 1), (HELD, False, 1), (BROKEN, False, 0)])
def test_interlock_from_the_registry(tls_files, tmp_path, monkeypatch, caplog, answer, published, errors):
    caplog.set_level(logging.INFO)
    monkeypatch.setenv("SUPERVISOR_TOKEN", TOKEN)

    async def go():
        async with fake_ws([answer]) as (url, seen):
            monkeypatch.setattr(discovery, "HA_WS", url)
            async with ha_ctx(tls_files, tmp_path, **REAL) as (ha, ctx):
                await ha.until(lambda: f"sensor.{P}_schedules" in by_entity(ha))
                await asyncio.sleep(0.3)
                assert (f"sensor.{P}_state" in by_entity(ha)) is published
                if not published:
                    assert not any(f"mova_local_{DID}_state/" in p.topic for p in ha.pubs)
                assert seen[0]["type"] == "config/entity_registry/get"
                assert seen[0]["entity_id"] == f"sensor.{P}_state"
        assert len([x for x in caplog.records if x.levelno >= logging.ERROR]) == errors
        assert TOKEN not in caplog.text
    run(go())


def test_interlock_rechecked_while_blocked(tls_files, tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERVISOR_TOKEN", TOKEN)
    monkeypatch.setattr(discovery, "RECHECK", 0.3)

    async def go():
        async with fake_ws([HELD, BROKEN, FREE]) as (url, seen):
            monkeypatch.setattr(discovery, "HA_WS", url)
            async with ha_ctx(tls_files, tmp_path, **REAL) as (ha, (app, c, a, b)):
                await ha.until(lambda: f"sensor.{P}_state" in by_entity(ha), timeout=5)
                assert len(seen) == 3  # held, error, free: one MQTT session throughout
                assert len(ha.connects) == 1
                topic = f"{BASE}/vacuum/command"
                await ha.until(lambda: any(topic in [t for t, _ in s.topics] for s in ha.subs))
                ha.send(topic, b"locate")
                cmd = await ctrl(c)
                assert (cmd["params"]["siid"], cmd["params"]["aiid"]) == (7, 1)
                await asyncio.sleep(0.5)
                assert len(seen) == 3  # no more checks once published
    run(go())


@pytest.mark.parametrize("token, answer", [(TOKEN + "x", FREE), (TOKEN, None)])
def test_interlock_fails_closed_on_bad_auth_or_no_answer(tls_files, tmp_path, monkeypatch, token, answer):
    monkeypatch.setenv("SUPERVISOR_TOKEN", token)
    monkeypatch.setattr(discovery, "INTERLOCK_TIMEOUT", 0.3)

    async def go():
        async with fake_ws([answer]) as (url, seen):
            monkeypatch.setattr(discovery, "HA_WS", url)
            async with ha_ctx(tls_files, tmp_path, **REAL) as (ha, ctx):
                await ha.until(lambda: f"sensor.{P}_schedules" in by_entity(ha))
                await asyncio.sleep(0.6)
                assert not any(f"mova_local_{DID}_state" in p.topic for p in ha.pubs)
    run(go())


# 6. a bad robot value never stops discovery

def test_a_failing_state_part_is_logged_once_and_the_rest_continues(tls_files, tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="mova_local.discovery")

    def broken(c):
        raise OverflowError("x")
    monkeypatch.setattr(entities, "problem", broken)

    async def go():
        async with ha_ctx(tls_files, tmp_path, **SHADOW) as (ha, (app, c, a, b)):
            await push(c, ((3, 1), 61))
            await ha.until(lambda: ha.retained.get(f"{BASE}/sensor/battery_level/state") == b"61")
            await push(c, ((3, 1), 62))
            await ha.until(lambda: ha.retained.get(f"{BASE}/sensor/battery_level/state") == b"62")
            assert app.discovery._task is not None and not app.discovery._task.done()
            assert f"{BASE}/binary_sensor/problem/state" not in ha.retained
    run(go())
    lines = [x.getMessage() for x in caplog.records if "OverflowError" in x.getMessage()]
    assert len(lines) == 1 and "problem" in lines[0]


def test_absurd_robot_values_keep_discovery_publishing(tls_files, tmp_path):
    huge = 10 ** 400

    async def go():
        async with ha_ctx(tls_files, tmp_path, **SHADOW) as (ha, (app, c, a, b)):
            await push(c, ((4, 64), huge), ((4, 40), huge), ((2, 1), huge), ((4, 23), huge), ((4, 50), huge),
                       ((4, 7), huge), ((3, 2), huge), ((4, 4), huge), ((28, 1), huge), ((4, 63), huge))
            await push(c, ((3, 1), 55))
            await ha.until(lambda: ha.retained.get(f"{BASE}/sensor/battery_level/state") == b"55")
            assert not app.discovery._task.done()
    run(go())


# 7. the safety poll runs only with discovery_set `all`

@pytest.mark.parametrize("discovery_set, entity", [("extras", False), ("all", True)])
def test_safety_poll_only_with_the_all_set(tls_files, tmp_path, monkeypatch, discovery_set, entity):
    monkeypatch.setattr(r, "SAFETY_IDLE", 0.2)
    monkeypatch.setattr(r, "SAFETY_BUSY", 0.2)

    async def go():
        b = Broker(DID)
        Robot(b, Guard(Store(tmp_path)), dataclasses.replace(CFG, discovery_set=discovery_set), clock=lambda: NOW,
              poll_delay=0.3)  # the client subscribes to /ctrl/ before the first read
        async with running(tls_files, broker=b) as (_, port):
            c = await Client.open(port, ROBOT)
            await c.subscribe(CTRL, RESULT)
            blocks = [r.CORE, r.EXTRA] + ([r.ENTITY, r.CORE, r.ENTITY] if entity else [])
            for block in blocks:
                seen = []
                while len(seen) < len(block):
                    cmd = await ctrl(c)
                    seen += [(p["siid"], p["piid"]) for p in cmd["params"]]
                    await reply(c, cmd["id"], items_for(cmd, {(3, 2): 1, (4, 7): 0}))
                assert seen == list(block)
            if not entity:
                await c.nothing(0.6)  # no ENTITY block and no timed poll
            c.close()
    run(go())
