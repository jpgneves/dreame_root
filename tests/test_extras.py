"""EXTRAS slice 1: the JSON gate (§2.1), the extras endpoints (§3) and the 8.2 schedule codec (§3.4)."""
import asyncio
import json
import logging

import pytest
from conftest import DID, http_request
from test_cloud_api import app_ctx, ctrl, reply, run

from mova_local import extras, httpd, web
from mova_local.extras import ROOM, decode, encode, pack

# EXTRAS §3.4 test vectors: (entry, encode arguments)
V1 = ("1-1-08:30-0111110-1-0-20-297795617-0", dict(id=1, time="08:30", days=[1, 2, 3, 4, 5], enabled=True,
                                                    suction=1, route=1, water=20, clean_type=2, times=1))
V2 = ("3-0-23:05-0000000-0-0-32-868220996-0", dict(id=3, time="23:05", days=[], enabled=False,
                                                    suction=3, route=4, water=32, clean_type=4, times=3))
V3 = ("10-1-00:00-1000001-1-0-1-549453842-0", dict(id=10, time="00:00", days=[0, 6], enabled=True,
                                                    suction=0, route=2, water=1, clean_type=1, times=2))
ROOM_CODE = 1394675973
ROOM_FIELDS = dict(room=5, times=1, route=1, suction=1, clean_type=2, mop_effect=3, water=20, mop_temp=0)
ZONES = "4-1-07:00-1111111-1-0-0-0-D:[[-100,200,300,400]]"
COMMON = {"id", "enabled", "enable", "time", "days", "once", "map_id", "type", "settings"}
JSON = {"Content-Type": "application/json"}
HOUSE = {"time": "08:30", "days": [1, 2, 3, 4, 5], "enabled": True, "kind": "house", "suction": 1, "route": 1,
         "water": 20, "clean_type": 2, "times": 1}
S0 = f"{V2[0]};{V3[0]}"  # ids 3 and 10
NEW = "11-1-08:30-0111110-1-0-20-297795617-0"  # HOUSE as id 11


def backups(root):
    """The schedule backup files in root, oldest first (by the epoch-ms in the name)."""
    found = [(int(m[1]), f) for f in root.iterdir() if (m := extras.BACKUP.fullmatch(f.name))]
    return [f for _, f in sorted(found)]


# codec

@pytest.mark.parametrize("entry, args", [V1, V2, V3])
def test_entry_vectors_encode_and_decode(entry, args):
    assert encode(**args) == entry
    d = decode(entry)
    assert set(d) == COMMON and d["type"] == "whole-house"
    assert (d["id"], d["time"], d["days"], d["enabled"], d["enable"], d["once"], d["map_id"]) == \
        (args["id"], args["time"], args["days"], args["enabled"], int(args["enabled"]), not args["days"], 0)
    assert set(d["settings"]) == {"suction", "route", "clean_type", "times", "water", "mop_effect", "mop_temp"}
    assert (d["settings"]["times"], d["settings"]["water"], d["settings"]["mop_effect"], d["settings"]["mop_temp"]) \
        == (args["times"], args["water"], 3, 0)


def test_whole_house_names():
    assert decode(V1[0])["settings"] == {"suction": "Standard", "route": "Standard", "clean_type": "vacuum_and_mop",
                                              "times": 1, "water": 20, "mop_effect": 3, "mop_temp": 0}
    s = decode(V2[0])["settings"]
    assert (s["suction"], s["route"], s["clean_type"]) == ("Max", "Quick", "mop_after_vacuum")
    s = decode(V3[0])["settings"]
    assert (s["suction"], s["route"], s["clean_type"]) == ("Quiet", "Intensive", "vacuum")
    s = decode("1-1-08:30-0000000-0-0-84-" + str(pack({"route": 9, "custom": 7, "suction": 5}, extras.MOP)) + "-0")["settings"]
    assert (s["route"], s["clean_type"], s["suction"], s["water"]) == (9, 7, 5, 84 & 63)  # no name: stays a number
    s = decode(f"1-1-08:30-0000000-0-0-0-{(1 << 31) | (3 << 28) | (2 << 22) | (1 << 4) | 1}-0")["settings"]
    assert (s["mop_temp"], s["times"], s["mop_effect"]) == (1, 3, 2)  # top bits, by hand from the §3.4 table


def test_room_code_vector():
    assert pack(ROOM_FIELDS, ROOM) == ROOM_CODE
    d = decode(f"2-2-09:15-0000010-1-0-0-0-{ROOM_CODE},{pack({**ROOM_FIELDS, 'room': 6, 'clean_type': 0}, ROOM)}")
    assert set(d) == COMMON and d["type"] == "rooms" and d["enabled"] is True and d["days"] == [5]
    assert d["settings"] == {"rooms": [
        {"room": 5, "times": 1, "route": "Standard", "suction": "Standard", "clean_type": "vacuum_and_mop",
         "mop_effect": 3, "water": 20, "mop_temp": 0},
        {"room": 6, "times": 1, "route": "Standard", "suction": "Standard", "clean_type": "vacuum",
         "mop_effect": 3, "water": 20, "mop_temp": 0}]}


def test_zones_with_negative_coordinates_decode():
    d = decode(ZONES)
    assert set(d) == COMMON and d["type"] == "zones" and d["settings"] == {"zones": [[-100, 200, 300, 400]]}
    assert d["days"] == list(range(7)) and d["once"] is False


def test_cleangenius_and_quick_decode():
    mop = pack({"route": 2, "custom": 9}, extras.MOP)
    d = decode(f"5-1-10:00-0000000-0-0-0-{mop}-261,6")
    assert set(d) == COMMON and d["type"] == "cleangenius"
    assert d["settings"] == {"turbidity": 1, "smart_clean_mode": 2, "rooms": [5, 6]}
    assert decode(f"5-1-10:00-0000000-0-0-0-{pack({'custom': 10}, extras.MOP)}-0")["settings"]["rooms"] == []
    d = decode(f"6-1-10:00-0000000-0-0-0-{pack({'quick': 7, 'custom': 2}, extras.MOP)}-0")
    assert set(d) == COMMON and d["type"] == "quick" and d["settings"] == {"command_id": 7}
    # first match wins: D: before CleanGenius, CleanGenius before quick
    assert decode(f"7-1-10:00-0000000-0-0-0-{mop}-D:[]")["type"] == "zones"
    assert decode(f"7-1-10:00-0000000-0-0-0-{pack({'custom': 9, 'quick': 3}, extras.MOP)}-0")["type"] == "cleangenius"


@pytest.mark.parametrize("entry", [
    "garbage", "", "1-1-08:30-0111110-1-0-20-297795617", "1-1-24:00-0000000-0-0-0-0-0", "1-1-8:30-0000000-0-0-0-0-0",
    "1-1-08:30-000000-0-0-0-0-0", "1-1-08:30-00000002-0-0-0-0-0", "x-1-08:30-0000000-0-0-0-0-0",
    "1-1-08:30-0000000-0-0-0-4294967296-0", "1-1-08:30-0000000-0-0-0-0-D:[1", "1-1-08:30-0000000-0-0-0-0-D:{}",
    "1-1-08:30-0000000-0-0-0-0-5,a", "1-1-08:30-0000000-0-0-0-0-D:" + "[" * 100000, "1-1-08:30-0000000-0-0-٣-0-0",
])
def test_unparsable_entry_is_unknown(entry):
    d = decode(entry)
    assert set(d) == COMMON | {"raw"} and d["type"] == "unknown" and d["settings"] == {} and d["raw"] == entry


def test_entry_list_and_ids():
    assert extras.entries(" ;" + V1[0] + " ; ;" + ZONES + ";") == [V1[0], ZONES]
    assert extras.entries("") == [] and extras.ids("") == []
    assert extras.ids(f"{V1[0]};garbage;{ZONES}") == [1, 4]


# gate (EXTRAS §2.1)

class FakeReq:
    def __init__(self, peer, body=b"{}", method="POST"):
        self.peer, self.method, self.headers, self._body, self.reads = peer, method, {"content-type": "application/json"}, body, 0

    async def body(self):
        self.reads += 1
        return self._body

    async def json(self):
        self.reads += 1
        return json.loads(self._body)


@pytest.mark.parametrize("peer", ["127.0.0.1", "::1", "172.30.32.2", "172.30.32.1", "::ffff:172.30.32.1",
                                  "::ffff:127.0.0.1"])
def test_gate_accepts_the_four_peers(peer):
    body, error = asyncio.run(web.json_object(FakeReq(peer, b'{"a": 1}'), web.EXTRAS_PEERS))
    assert (body, error) == ({"a": 1}, None)


@pytest.mark.parametrize("peer", ["192.168.1.5", "172.30.32.3", "172.30.33.1", "::ffff:192.168.1.5", None, "::2"])
def test_gate_refuses_other_peers_before_reading(peer):
    req = FakeReq(peer)
    body, error = asyncio.run(web.json_object(req, web.EXTRAS_PEERS))
    assert body is None and error[0] == 403 and req.reads == 0


def test_command_still_refuses_ha_core():
    sent = []

    async def command(*a):
        sent.append(a)
    req = FakeReq("172.30.32.1", b'{"action": {"siid": 7, "aiid": 1}}')
    status, body, _ = asyncio.run(web.run_command(req, command))
    assert status == 403 and sent == [] and req.reads == 0
    status, _, _ = asyncio.run(web.run_command(FakeReq("172.30.32.2", req._body), command))  # positive control
    assert status == 200 and len(sent) == 1


async def post(app, name, body, headers=JSON, method="POST", target=None):
    port = app.web.sockets[0].getsockname()[1]
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    status, hdrs, data = await http_request(port, method, target or f"/api/extras/{name}", raw, headers, tls=False)
    return status, json.loads(data), hdrs


async def exchange(app, c, name, body, *results):
    """POST, answer the robot's commands in order with results. Returns (status, body, commands); nothing else sent."""
    task = asyncio.create_task(post(app, name, body))
    cmds = []
    for result in results:
        cmd = await ctrl(c)
        cmds.append(cmd)
        await reply(c, cmd["id"], result)
    status, resp, _ = await task
    await c.nothing()
    return status, resp, cmds


def props(value=None, code=0):
    return [{"did": DID, "siid": 8, "piid": 2, "code": code, **({"value": value} if value is not None else {})}]


READ = {"method": "get_properties", "params": [{"did": DID, "siid": 8, "piid": 2}]}
SET_OK = [{"did": DID, "siid": 8, "piid": 2, "code": 0}]


def write(value):
    return {"method": "set_properties", "params": [{"did": DID, "siid": 8, "piid": 2, "value": value}]}


def sent(cmd):
    return {"method": cmd["method"], "params": cmd["params"]}


def test_gate_over_http(tls_files, tmp_path, monkeypatch):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            status, body, hdrs = await post(app, "obstacle_ignore", b"", method="GET")
            assert status == 405 and hdrs["allow"] == "POST"
            for headers in ({}, {"Content-Type": "text/plain"}, {"Content-Type": "application/x-www-form-urlencoded"}):
                status, body, _ = await post(app, "obstacle_ignore", {"x": 1, "y": 1, "type": 1, "ignore": True}, headers)
                assert status == 415 and body["ok"] is False
            for raw in (b"not json", b"[1, 2]", b'"x"', b"null", b"1", b"\xff\xfe", b"[" * 100000, b""):
                status, body, _ = await post(app, "obstacle_ignore", raw)
                assert status == 400 and body["ok"] is False, raw[:10]
            status, body, _ = await post(app, "obstacle_ignore", b" " * (httpd.JSON_BODY_MAX + 1))
            assert status == 413
            status, body, _ = await post(app, "nope", {})
            assert status == 404
            await c.nothing()
            # positive control through the ingress prefix and a charset parameter
            task = asyncio.create_task(post(app, "", {"x": 1, "y": 2, "type": 3, "ignore": True},
                                            {"Content-Type": "application/json; charset=utf-8"},
                                            target="/api/hassio_ingress/tok/api/extras/obstacle_ignore"))
            cmd = await ctrl(c)
            await reply(c, cmd["id"], {"code": 0})
            assert (await task)[0] == 200
            monkeypatch.setattr(web, "EXTRAS_PEERS", {"172.30.32.1"})  # the test client (127.0.0.1) is now outside
            status, body, _ = await post(app, "obstacle_ignore", {"x": 1, "y": 2, "type": 3, "ignore": True})
            assert status == 403 and body["ok"] is False
            await c.nothing()  # the robot received nothing
    run(go())


# validation (EXTRAS §3): every rule gets a 400 and nothing reaches the robot

ZONE = [0, 0, 100, 100]
OBST = {"x": 1, "y": 2, "type": 3, "ignore": True}
BAD = {
    "add_zone": [{}, {"zones": []}, {"zones": [ZONE] * 6}, {"zones": "x"}, {"zones": [ZONE], "x": 1},
                 {"zones": [[0, 0, 1]]}, {"zones": [[0, 0, 1, 1, 1]]}, {"zones": [[0, 0, 1, True]]},
                 {"zones": [[0, 0, 1, 1.0]]}, {"zones": [[0, 0, 1, "1"]]}, {"zones": [[0, 0, 100000, 1]]},
                 {"zones": [[-100000, 0, 1, 1]]}, {"zones": [[5, 0, 5, 1]]}, {"zones": [[0, 5, 1, 5]]},
                 {"zones": [[6, 0, 5, 1]]}, {"zones": [ZONE, [0, 0, 1, 1, 1]]}, {"zones": [[0, 0, 1, None]]}],
    "obstacle_ignore": [{}, {k: v for k, v in OBST.items() if k != "ignore"}, {**OBST, "z": 1},
                        {**OBST, "x": 100000}, {**OBST, "x": -100000}, {**OBST, "y": 100000}, {**OBST, "x": True},
                        {**OBST, "y": 1.5}, {**OBST, "type": -1}, {**OBST, "type": 100000}, {**OBST, "type": True},
                        {**OBST, "ignore": 1}, {**OBST, "ignore": "true"}],
    "schedule": [{}, {k: v for k, v in HOUSE.items() if k != "time"}, {k: v for k, v in HOUSE.items() if k != "kind"},
                 {**HOUSE, "extra": 1}, {**HOUSE, "id": 0}, {**HOUSE, "id": 10000}, {**HOUSE, "id": True},
                 {**HOUSE, "id": "1"}, {**HOUSE, "id": None}, {**HOUSE, "time": "24:00"}, {**HOUSE, "time": "8:30"},
                 {**HOUSE, "time": "08:60"}, {**HOUSE, "time": 830}, {**HOUSE, "time": "08:30\n"},
                 {**HOUSE, "days": [7]}, {**HOUSE, "days": [-1]}, {**HOUSE, "days": [1, 1]}, {**HOUSE, "days": [True]},
                 {**HOUSE, "days": [1.0]}, {**HOUSE, "days": "12345"}, {**HOUSE, "enabled": 1},
                 {**HOUSE, "enabled": "true"}, {**HOUSE, "kind": "rooms"}, {**HOUSE, "suction": 4},
                 {**HOUSE, "suction": -1}, {**HOUSE, "suction": True}, {**HOUSE, "route": 0}, {**HOUSE, "route": 5},
                 {**HOUSE, "water": 0}, {**HOUSE, "water": 33}, {**HOUSE, "water": 20.0}, {**HOUSE, "clean_type": 0},
                 {**HOUSE, "clean_type": 5}, {**HOUSE, "times": 0}, {**HOUSE, "times": 4}, {**HOUSE, "times": True}],
    "schedule_enable": [{}, {"id": 1}, {"enabled": True}, {"id": 1, "enabled": 1}, {"id": True, "enabled": True},
                        {"id": 0, "enabled": True}, {"id": 10000, "enabled": True}, {"id": 1, "enabled": True, "x": 1}],
    "schedule_delete": [{}, {"id": "1"}, {"id": True}, {"id": 0}, {"id": 10000}, {"id": 1.0}, {"id": 1, "x": 1}],
}


@pytest.mark.parametrize("name", sorted(BAD))
def test_every_validation_rule_is_400(tls_files, tmp_path, name):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            app.robot.cache[(2, 1)] = (1, 0)  # sweeping: add_zone's 409 cannot hide a missing 400
            for body in BAD[name]:
                status, resp, _ = await post(app, name, body)
                assert (status, resp["ok"]) == (400, False), body
            await c.nothing()
    run(go())


# add_zone and obstacle_ignore

def test_add_zone_only_while_cleaning(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            body = {"zones": [[-500, 100, 200, 900], [0, 0, 1, 1]]}
            for value, name in ((None, "unknown"), (6, "CHARGING"), (3, "PAUSED"), (999, "unknown"), (True, "unknown")):
                if value is not None:
                    app.robot.cache[(2, 1)] = (value, 0)
                status, resp, _ = await post(app, "add_zone", body)
                assert status == 409 and resp["ok"] is False and name in resp["error"], value
            await c.nothing()  # nothing published
            for state in (1, 7, 12):
                app.robot.cache[(2, 1)] = (state, 0)
                status, resp, cmds = await exchange(app, c, "add_zone", body, {"code": 0, "out": []})
                assert (status, resp) == (200, {"ok": True, "result": {"code": 0, "out": []}})
                assert sent(cmds[0]) == {"method": "action", "params": {"did": DID, "siid": 6, "aiid": 2, "in": [
                    {"piid": 4, "value": '{"addclean":[[-500,100,200,900],[0,0,1,1]]}'}]}}
            status, resp, _ = await exchange(app, c, "add_zone", body, {"code": -1})
            assert status == 502 and resp == {"ok": False, "error": "robot returned a non-zero code", "result": {"code": -1}}
    run(go())


def test_obstacle_ignore_on_and_off(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            for ignore, flag in ((True, 1), (False, 0)):
                status, resp, cmds = await exchange(app, c, "obstacle_ignore",
                                                    {"x": -99999, "y": 99999, "type": 0, "ignore": ignore}, {"code": 0})
                assert status == 200 and resp["ok"] is True
                assert cmds[0]["params"]["in"] == [{"piid": 4, "value": f'{{"obstacleignore":[-99999,99999,0,{flag}]}}'}]
            c.close()
            await asyncio.sleep(0.1)
            status, resp, _ = await post(app, "obstacle_ignore", OBST)
            assert status == 503 and resp == {"ok": False, "error": "robot offline"}
    run(go())


# schedules (EXTRAS §3.5-§3.8)

def test_schedule_create_reads_backs_up_writes_and_reads_back(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            task = asyncio.create_task(post(app, "schedule", HOUSE))
            read = await ctrl(c)
            assert sent(read) == READ
            assert backups(tmp_path) == []
            await reply(c, read["id"], props(S0))
            wrote = await ctrl(c)
            assert sent(wrote) == write(NEW)  # single form: the one new entry
            assert backups(tmp_path)[-1].read_text() == S0  # saved before the write
            await reply(c, wrote["id"], SET_OK)
            back = await ctrl(c)
            assert sent(back) == READ
            await reply(c, back["id"], props(f"{S0};{NEW}"))
            status, resp, _ = await task
            assert (status, resp) == (200, {"ok": True, "result": SET_OK, "entry": NEW, "ids": [3, 10, 11]})
            await c.nothing()
    run(go())


def test_schedule_first_id_and_empty_list(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            status, resp, cmds = await exchange(app, c, "schedule", {**HOUSE, "days": [], "enabled": False},
                                                props(""), SET_OK, props("1-0-08:30-0000000-0-0-20-297795617-0"))
            assert status == 200 and resp["entry"] == "1-0-08:30-0000000-0-0-20-297795617-0" and resp["ids"] == [1]
            assert backups(tmp_path)[-1].read_text() == ""
    run(go())


def test_schedule_lost_ids_are_502_with_before(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            status, resp, _ = await exchange(app, c, "schedule", HOUSE, props(S0), SET_OK, props(NEW))
            assert (status, resp) == (502, {"ok": False, "error": "schedules lost", "lost": [3, 10], "before": S0,
                                            "ids": [11]})
            # delete: the deleted id is expected to go, any other is lost
            status, resp, _ = await exchange(app, c, "schedule_delete", {"id": 3}, props(S0), {"code": 0}, props(""))
            assert status == 502 and resp["lost"] == [10] and resp["before"] == S0
    run(go())


def test_schedule_replace(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            entry = encode(**{**V1[1], "id": 3})
            status, resp, cmds = await exchange(app, c, "schedule", {**HOUSE, "id": 3}, props(S0), SET_OK,
                                                props(f"{entry};{V3[0]}"))
            assert sent(cmds[1]) == write(entry)
            assert (status, resp["entry"], resp["ids"]) == (200, entry, [3, 10])
            status, resp, _ = await exchange(app, c, "schedule", {**HOUSE, "id": 4}, props(S0))
            assert status == 400 and "4" in resp["error"]  # not in the fresh 8.2
    run(go())


@pytest.mark.parametrize("existing", [
    ZONES, f"4-1-07:00-1111111-1-0-0-0-{ROOM_CODE}",
    f"4-1-07:00-1111111-1-0-0-{pack({'custom': 9}, extras.MOP)}-0", f"4-1-07:00-1111111-1-0-0-{pack({'quick': 2}, extras.MOP)}-0",
    "4-3-08:30-0111110-1-0-20-297795617-0", "4-1-garbage",
])
def test_replace_refuses_entries_that_are_not_editable_whole_house(tls_files, tmp_path, existing):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            status, resp, cmds = await exchange(app, c, "schedule", {**HOUSE, "id": 4}, props(f"{V2[0]};{existing}"))
            assert status == 409 and resp["ok"] is False and len(cmds) == 1  # read only, nothing written
            assert backups(tmp_path) == []
    run(go())


def test_eleventh_schedule_is_409(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            ten = ";".join(encode(**{**V3[1], "id": i}) for i in range(1, 11))
            status, resp, cmds = await exchange(app, c, "schedule", HOUSE, props(ten))
            assert status == 409 and len(cmds) == 1
            nine = ten.rsplit(";", 1)[0]
            status, resp, cmds = await exchange(app, c, "schedule", HOUSE, props(nine), SET_OK, props(ten))
            assert status == 200 and resp["entry"].startswith("10-")  # positive control: highest id + 1
    run(go())


def test_concurrent_schedule_requests_run_one_after_the_other(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            first = asyncio.create_task(post(app, "schedule", HOUSE))
            second = asyncio.create_task(post(app, "schedule_delete", {"id": 3}))
            read = await ctrl(c)
            await c.nothing(0.3)  # the other request waits for the lock: no second read yet
            await reply(c, read["id"], props(S0))
            cmd = await ctrl(c)
            assert cmd["method"] in ("set_properties", "action")
            await reply(c, cmd["id"], SET_OK if cmd["method"] == "set_properties" else {"code": 0})
            back = await ctrl(c)
            assert sent(back) == READ
            await c.nothing(0.3)  # still the first request
            after = f"{S0};{NEW}" if cmd["method"] == "set_properties" else V3[0]
            await reply(c, back["id"], props(after))
            read = await ctrl(c)  # now the second request starts with its own fresh read
            assert sent(read) == READ
            await reply(c, read["id"], props(after))
            cmd2 = await ctrl(c)
            assert cmd2["method"] != cmd["method"]
            await reply(c, cmd2["id"], SET_OK if cmd2["method"] == "set_properties" else {"code": 0})
            back = await ctrl(c)
            await reply(c, back["id"], props(f"{V3[0]};{NEW}"))
            assert (await first)[0] == 200 and (await second)[0] == 200
            await c.nothing()
    run(go())


def test_robot_refusal_and_unreadable_list(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            refused = [{"did": DID, "siid": 8, "piid": 2, "code": -1}]
            status, resp, cmds = await exchange(app, c, "schedule", HOUSE, props(S0), refused)
            assert (status, resp) == (502, {"ok": False, "error": "robot returned a non-zero code", "result": refused})
            for bad in (props(code=-1), props(5), [], {"code": 0}, [{"siid": 8, "piid": 3, "code": 0, "value": S0}]):
                status, resp, cmds = await exchange(app, c, "schedule", HOUSE, bad)
                assert (status, resp) == (409, {"ok": False, "error": "schedule list unreadable"}), bad
                assert len(cmds) == 1
            # a failed read-back after a write is 502 with the saved string
            status, resp, _ = await exchange(app, c, "schedule", HOUSE, props(S0), SET_OK, props(code=-3))
            assert (status, resp) == (502, {"ok": False, "error": "schedule read-back failed", "before": S0})
    run(go())


def test_schedule_enable_changes_only_the_enable_field(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            rooms = f"5-0-09:00-0010000-1-0-0-0-{ROOM_CODE}, 7"
            fresh = f"{S0};  {rooms} ;6-3-08:30-0111110-1-0-20-297795617-0;7-1-09:00-0000000-1-0-0-0"
            on = f"5-1-09:00-0010000-1-0-0-0-{ROOM_CODE}, 7"
            status, resp, cmds = await exchange(app, c, "schedule_enable", {"id": 5, "enabled": True},
                                                props(fresh), SET_OK, props(fresh.replace(rooms, on)))
            assert sent(cmds[1]) == write(on)
            assert (status, resp["entry"], resp["ids"]) == (200, on, [3, 10, 5, 6, 7])
            status, resp, cmds = await exchange(app, c, "schedule_enable", {"id": 10, "enabled": False},
                                                props(fresh), SET_OK, props(fresh))
            assert sent(cmds[1]) == write("10-0-00:00-1000001-1-0-1-549453842-0")
            for target in (6, 7):  # enable field 3, or not nine fields
                status, resp, cmds = await exchange(app, c, "schedule_enable", {"id": target, "enabled": True},
                                                    props(fresh))
                assert status == 409 and len(cmds) == 1
            status, resp, cmds = await exchange(app, c, "schedule_enable", {"id": 8, "enabled": True}, props(fresh))
            assert status == 400 and len(cmds) == 1
    run(go())


def test_schedule_delete_sends_8_1(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            status, resp, cmds = await exchange(app, c, "schedule_delete", {"id": 10}, props(S0), {"code": 0},
                                                props(V2[0]))
            assert sent(cmds[1]) == {"method": "action", "params": {"did": DID, "siid": 8, "aiid": 1,
                                                                     "in": [{"piid": 3, "value": "10"}]}}
            assert (status, resp) == (200, {"ok": True, "result": {"code": 0}, "ids": [3]})
            assert backups(tmp_path)[-1].read_text() == S0
            status, resp, cmds = await exchange(app, c, "schedule_delete", {"id": 4}, props(S0))
            assert status == 400 and len(cmds) == 1
    run(go())


def test_list_write_form(tls_files, tmp_path, monkeypatch):
    monkeypatch.setattr(extras, "WRITE_FORM", "list")

    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            entry = encode(**{**V1[1], "id": 3})
            status, _, cmds = await exchange(app, c, "schedule", {**HOUSE, "id": 3}, props(f" {S0};"), SET_OK,
                                             props(f"{entry};{V3[0]}"))
            assert status == 200 and sent(cmds[1]) == write(f"{entry};{V3[0]}")  # target replaced in place
            status, _, cmds = await exchange(app, c, "schedule", HOUSE, props(S0), SET_OK, props(f"{S0};{NEW}"))
            assert status == 200 and sent(cmds[1]) == write(f"{S0};{NEW}")  # new entry appended
            status, _, cmds = await exchange(app, c, "schedule_enable", {"id": 3, "enabled": True}, props(S0), SET_OK,
                                             props(S0))
            assert sent(cmds[1]) == write(f"3-1-23:05-0000000-0-0-32-868220996-0;{V3[0]}")
    run(go())


def test_no_schedule_string_in_the_log(tls_files, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)

    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            await exchange(app, c, "schedule", HOUSE, props(S0), SET_OK, props(f"{S0};{NEW}"))
            await exchange(app, c, "schedule", HOUSE, props(S0), SET_OK, props(NEW))  # lost ids
            await exchange(app, c, "schedule", HOUSE, props(S0), [{"siid": 8, "piid": 2, "code": -1}])
            await exchange(app, c, "schedule_enable", {"id": 3, "enabled": True}, props(S0), SET_OK, props(code=-1))
            await exchange(app, c, "schedule_delete", {"id": 3}, props(S0), {"code": 0}, props(V3[0]))
            await exchange(app, c, "schedule", {**HOUSE, "id": 4}, props(ZONES))
    run(go())
    assert "lost" in caplog.text  # positive control: the capture sees this module's lines
    for fragment in ("297795617", "868220996", "549453842", "23:05", "08:30", "0111110", "1000001", "D:["):
        assert fragment not in caplog.text, fragment


def test_read_back_error_leaves_out_ids(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            task = asyncio.create_task(post(app, "schedule", HOUSE))
            for result in (props(S0), SET_OK):
                cmd = await ctrl(c)
                await reply(c, cmd["id"], result)
            assert sent(await ctrl(c)) == READ
            c.close()  # the robot drops while the read-back waits: RobotOffline
            status, resp, _ = await task
            assert (status, resp) == (502, {"ok": False, "error": "schedule read-back failed", "before": S0})
    run(go())


def test_schedule_written_entry_missing_on_read_back_is_502(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            status, resp, _ = await exchange(app, c, "schedule", HOUSE, props(S0), SET_OK, props(S0))
            assert (status, resp) == (502, {"ok": False, "error": "written schedule missing", "before": S0,
                                            "ids": [3, 10]})
    run(go())


def test_schedule_new_id_past_9999_is_409_and_sends_nothing(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            top = "9999-" + NEW.split("-", 1)[1]
            status, resp, cmds = await exchange(app, c, "schedule", HOUSE, props(top))
            assert status == 409 and resp["ok"] is False and len(cmds) == 1
            assert backups(tmp_path) == []
    run(go())


def test_failed_read_back_is_502_for_writes_and_keeps_200_for_delete(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            for bad in (props(code=-3), props(5), []):
                status, resp, _ = await exchange(app, c, "schedule", {**HOUSE, "id": 3}, props(S0), SET_OK, bad)
                assert (status, resp) == (502, {"ok": False, "error": "schedule read-back failed", "before": S0}), bad
                status, resp, _ = await exchange(app, c, "schedule_enable", {"id": 3, "enabled": True}, props(S0),
                                                 SET_OK, bad)
                assert (status, resp) == (502, {"ok": False, "error": "schedule read-back failed", "before": S0}), bad
                # delete keeps rule 5 as written: no ids, same status
                status, resp, _ = await exchange(app, c, "schedule_delete", {"id": 3}, props(S0), {"code": 0}, bad)
                assert (status, resp) == (200, {"ok": True, "result": {"code": 0}}), bad
    run(go())


def test_schedule_backups_are_timestamped_and_only_the_newest_five_kept(tls_files, tmp_path):
    for ms in range(1, 7):  # six older backups
        (tmp_path / f"schedules_before_write.{ms}.txt").write_text(f"old {ms}")
    others = ["schedules_before_write.txt", "schedules_before_write.x1.txt", "schedules_before_write.1.txt.bak",
              ".schedules_before_write.2.txt.tmp"]  # not the exact pattern: never touched
    for name in others:
        (tmp_path / name).write_text("keep")

    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            for _ in range(2):  # two writes in a row get two distinct names
                status, _, _ = await exchange(app, c, "schedule", {**HOUSE, "id": 3}, props(S0), SET_OK, props(S0))
                assert status == 200
    run(go())
    kept = backups(tmp_path)
    assert [f.read_text() for f in kept] == ["old 4", "old 5", "old 6", S0, S0]
    assert int(extras.BACKUP.fullmatch(kept[-1].name)[1]) > int(extras.BACKUP.fullmatch(kept[-2].name)[1]) > 6
    assert all((tmp_path / name).read_text() == "keep" for name in others)
