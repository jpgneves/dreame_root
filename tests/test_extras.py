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
                 {**HOUSE, "clean_type": 5}, {**HOUSE, "times": 0}, {**HOUSE, "times": 4}, {**HOUSE, "times": True},
                 {**HOUSE, "kind": []}, {**HOUSE, "kind": {}}],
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


def test_refused_map_edit_is_502(tls_files, tmp_path):
    """PLAN3 B2: code 0 with out piid 6 > 0 is a refusal."""
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            refused = {"code": 0, "out": [{"piid": 6, "value": 1}]}
            status, resp, _ = await exchange(app, c, "obstacle_ignore", OBST, refused)
            assert status == 502 and resp == {"ok": False, "error": "the robot refused the edit (value 1)",
                                              "result": refused}
            ok = {"code": 0, "out": [{"piid": 6, "value": 0}]}
            assert (await exchange(app, c, "obstacle_ignore", OBST, ok))[:2] == (200, {"ok": True, "result": ok})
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


# room and zone schedules (PHASE2 §A9, slice F9)

ROOM_ITEM = {"room": 5, "times": 1, "route": 1, "suction": 1, "clean_type": 2, "water": 20}  # = ROOM_CODE
ROOMS = {"time": "09:15", "days": [5], "enabled": True, "kind": "rooms",
         "rooms": [ROOM_ITEM, {**ROOM_ITEM, "room": 6, "clean_type": 0}]}
MAP = 7  # the selected map id the room tests use (placeholder)
ROOMS_ENTRY = f"11-1-09:15-0000010-1-{MAP}-0-0-{ROOM_CODE},{pack({**ROOM_FIELDS, 'room': 6, 'clean_type': 0}, ROOM)}"
ZONE_BODY = {"time": "07:00", "days": list(range(7)), "enabled": True, "kind": "zones", "zones": [[-100, 200, 300, 400]]}
ZONES_ENTRY = "11-1-07:00-1111111-1-0-0-0-D:[[-100,200,300,400]]"  # ZONES as id 11
NAMES = {"suction": extras.SUCTION, "route": extras.ROUTE, "clean_type": extras.ROOM_TYPE}


def reencode(d):
    """A decoded rooms or zones entry back to its string. Holds only for entries written as this add-on writes them:
    mode and mop 0, enable 0 or 1 (decode drops mode and mop, and keeps only `enabled`)."""
    common = dict(id=d["id"], time=d["time"], days=d["days"], enabled=d["enabled"])
    if d["type"] == "zones":
        return extras.encode_zones(**common, zones=d["settings"]["zones"])
    back = {k: {name: n for n, name in table.items()} for k, table in NAMES.items()}
    return extras.encode_rooms(**common, rooms=[
        {k: back[k].get(v, v) if k in back else v for k, v in r.items() if k not in ("mop_effect", "mop_temp")}
        for r in d["settings"]["rooms"]], map_id=d["map_id"])


def test_room_and_zone_encoders_match_the_decoder():
    entry = extras.encode_rooms(id=2, time="09:15", days=[5], enabled=True, rooms=[ROOM_ITEM])
    assert entry == f"2-1-09:15-0000010-1-0-0-0-{ROOM_CODE}"  # the §3.4 room-code vector
    assert extras.encode_zones(id=4, time="07:00", days=list(range(7)), enabled=True,
                               zones=[[-100, 200, 300, 400]]) == ZONES  # the §3.4 zones vector
    built = [
        entry, ROOMS_ENTRY, ZONES, ZONES_ENTRY,
        extras.encode_rooms(id=9999, time="23:59", days=[], enabled=False, rooms=[
            {"room": 255, "times": 3, "route": 4, "suction": 3, "clean_type": 3, "water": 32},
            {"room": 1, "times": 1, "route": 2, "suction": 0, "clean_type": 1, "water": 1}]),
        extras.encode_zones(id=1, time="00:00", days=[0, 6], enabled=False,
                            zones=[[-99999, -99999, 99999, 99999], [0, 0, 1, 1]]),
    ]
    for e in built:
        d = decode(e)
        assert d["type"] in ("rooms", "zones") and d["map_id"] == (MAP if e == ROOMS_ENTRY else 0), e
        assert reencode(d) == e
    d = decode(built[4])
    assert d["once"] is True and d["enabled"] is False and d["settings"]["rooms"][0] == {
        "room": 255, "times": 3, "route": "Quick", "suction": "Max", "clean_type": "mop_after_vacuum",
        "mop_effect": 3, "water": 32, "mop_temp": 0}
    assert extras.encode_zones(id=1, time="00:00", days=[], enabled=True, zones=[[1, 2, 3, 4]]).endswith(
        "-D:[[1,2,3,4]]")  # compact JSON: no space can reach the robot


def test_room_schedule_create_backs_up_writes_and_reads_back(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            app.extras.rooms = lambda: {5, 6, 7}
            app.extras.map_id = lambda: MAP
            status, resp, cmds = await exchange(app, c, "schedule", ROOMS, props(S0), SET_OK,
                                                props(f"{S0};{ROOMS_ENTRY}"))
            assert [sent(x) for x in cmds] == [READ, write(ROOMS_ENTRY), READ]
            assert (status, resp) == (200, {"ok": True, "result": SET_OK, "entry": ROOMS_ENTRY, "ids": [3, 10, 11]})
            assert backups(tmp_path)[-1].read_text() == S0
            # zones need no map
            app.extras.rooms = lambda: None
            status, resp, cmds = await exchange(app, c, "schedule", ZONE_BODY, props(S0), SET_OK,
                                                props(f"{S0};{ZONES_ENTRY}"))
            assert sent(cmds[1]) == write(ZONES_ENTRY) and (status, resp["ids"]) == (200, [3, 10, 11])
            assert len(backups(tmp_path)) == 2
    run(go())


def test_room_schedule_needs_rooms_on_the_map(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            status, resp, _ = await post(app, "schedule", ROOMS)  # default: no map known
            assert status == 409 and "map" in resp["error"]
            app.extras.rooms = lambda: {5}
            app.extras.map_id = lambda: MAP
            status, resp, _ = await post(app, "schedule", ROOMS)  # room 6 is not on the map
            assert status == 400 and "6" in resp["error"]
            await c.nothing()  # nothing read, nothing written
            assert backups(tmp_path) == []
            app.extras.rooms = lambda: {"5", "6"}  # str ids, as mapimg keys them: positive control
            app.extras.map_id = lambda: MAP
            status, resp, _ = await exchange(app, c, "schedule", ROOMS, props(S0), SET_OK, props(f"{S0};{ROOMS_ENTRY}"))
            assert status == 200
    run(go())


ROOMS_BAD = [
    {k: v for k, v in ROOMS.items() if k != "rooms"}, {**ROOMS, "rooms": []}, {**ROOMS, "rooms": ROOM_ITEM},
    {**ROOMS, "rooms": [{**ROOM_ITEM, "room": r} for r in range(1, 34)]}, {**ROOMS, "rooms": [ROOM_ITEM, ROOM_ITEM]},
    {**ROOMS, "suction": 1}, {**ROOMS, "zones": [ZONE]}, {**ROOMS, "kind": "house"}, {**ROOMS, "kind": "room"},
    {**ROOMS, "time": "24:00"}, {**ROOMS, "days": [7]}, {**ROOMS, "enabled": 1}, {**ROOMS, "id": True},
    {**ROOMS, "rooms": [5]}, {**ROOMS, "rooms": [{**ROOM_ITEM, "x": 1}]},
    {**ROOMS, "rooms": [{k: v for k, v in ROOM_ITEM.items() if k != "water"}]},
    {**ROOMS, "rooms": [{**ROOM_ITEM, "mop_effect": 3}]},
] + [{**ROOMS, "rooms": [{**ROOM_ITEM, k: v}]} for k, v in (
    ("room", 0), ("room", 256), ("room", True), ("room", "5"), ("times", 0), ("times", 4), ("route", 0),
    ("route", 5), ("suction", -1), ("suction", 4), ("clean_type", -1), ("clean_type", 4), ("clean_type", True),
    ("water", 0), ("water", 33), ("water", 20.0))]
ZONES_BAD = [{k: v for k, v in ZONE_BODY.items() if k != "zones"}, {**ZONE_BODY, "rooms": [ROOM_ITEM]},
             {**ZONE_BODY, "suction": 1}, {**ZONE_BODY, "kind": "zone"}] + [
    {**ZONE_BODY, "zones": b["zones"]} for b in BAD["add_zone"] if set(b) == {"zones"}]


def test_room_and_zone_validation_is_400(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            app.extras.rooms = lambda: set(range(1, 256))  # the map cannot hide a missing 400
            app.extras.map_id = lambda: MAP
            for body in ROOMS_BAD + ZONES_BAD:
                status, resp, _ = await post(app, "schedule", body)
                assert (status, resp["ok"]) == (400, False), body
            await c.nothing()
            assert backups(tmp_path) == []
    run(go())


def test_replace_keeps_the_kind(tls_files, tmp_path):
    room4 = f"4-0-07:00-1111111-1-0-0-0-{ROOM_CODE}"
    zone4 = "4-0-07:00-1111111-1-0-0-0-D:[[0,0,1,1]]"

    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            app.extras.rooms = lambda: {5, 6}
            app.extras.map_id = lambda: MAP
            for existing, body, entry in ((room4, ROOMS, ROOMS_ENTRY.replace("11-", "4-", 1)),
                                          (zone4, ZONE_BODY, ZONES_ENTRY.replace("11-", "4-", 1))):
                fresh = f"{V2[0]};{existing}"
                status, resp, cmds = await exchange(app, c, "schedule", {**body, "id": 4}, props(fresh), SET_OK,
                                                    props(f"{V2[0]};{entry}"))
                assert sent(cmds[1]) == write(entry) and (status, resp["ids"]) == (200, [3, 4])
            refused = ((V1[0].replace("1-", "4-", 1), ROOMS), (room4, ZONE_BODY), (zone4, ROOMS),
                       (room4.replace("4-0-", "4-3-", 1), ROOMS), (zone4.replace("4-0-", "4-3-", 1), ZONE_BODY),
                       (f"4-1-07:00-1111111-1-0-0-{pack({'custom': 9}, extras.MOP)}-261", ROOMS),
                       (f"4-1-07:00-1111111-1-0-0-{pack({'quick': 2}, extras.MOP)}-{ROOM_CODE}", ROOMS))
            for existing, body in refused:
                status, resp, cmds = await exchange(app, c, "schedule", {**body, "id": 4},
                                                    props(f"{V2[0]};{existing}"))
                assert status == 409 and len(cmds) == 1, existing  # read only, nothing written
    run(go())


def test_room_and_zone_entries_toggle_byte_for_byte(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            fresh = f"{S0};{ROOMS_ENTRY};{ZONES_ENTRY.replace('11-', '12-', 1)}"
            for target, entry in ((11, ROOMS_ENTRY), (12, ZONES_ENTRY.replace("11-", "12-", 1))):
                off = entry.replace(f"{target}-1-", f"{target}-0-", 1)
                status, resp, cmds = await exchange(app, c, "schedule_enable", {"id": target, "enabled": False},
                                                    props(fresh), SET_OK, props(fresh.replace(entry, off)))
                assert sent(cmds[1]) == write(off) and (status, resp["entry"]) == (200, off)
                status, resp, cmds = await exchange(app, c, "schedule_delete", {"id": target}, props(fresh),
                                                    {"code": 0}, props(fresh.replace(f";{entry}", "")))
                assert status == 200 and target not in resp["ids"] and len(resp["ids"]) == 3
    run(go())


def test_largest_room_and_zone_entries_reach_the_robot(tls_files, tmp_path):
    rooms = [{"room": r, "times": 3, "route": 4, "suction": 3, "clean_type": 3, "water": 32} for r in range(224, 256)]
    zones = [[-99999, -99999, 99999, 99999]] * 5

    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            app.extras.rooms = lambda: set(range(1, 256))
            app.extras.map_id = lambda: MAP
            for body, entry in (({**ROOMS, "rooms": rooms}, extras.encode_rooms(11, "09:15", [5], True, rooms, MAP)),
                                ({**ZONE_BODY, "zones": zones}, extras.encode_zones(11, "07:00", list(range(7)), True,
                                                                                    zones))):
                status, resp, cmds = await exchange(app, c, "schedule", body, props(S0), SET_OK, props(f"{S0};{entry}"))
                assert sent(cmds[1]) == write(entry) and status == 200
                assert decode(entry)["type"] == body["kind"] and reencode(decode(entry)) == entry
    run(go())


def test_room_schedule_needs_the_selected_map_id(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            app.extras.rooms = lambda: {5, 6}  # map_id stays the default: no selected map known
            for body in (ROOMS, SHORTCUT, GENIUS):
                status, resp, _ = await post(app, "schedule", body)
                assert status == 409 and "map" in resp["error"], body
            await c.nothing()
            assert backups(tmp_path) == []
    run(go())


# shortcut and CleanGenius schedules (PLAN3 §1 "Schedules 8.2", tasks.md @41450700, @41447614)

SHORTCUT = {"time": "06:45", "days": [0, 6], "enabled": False, "kind": "shortcut", "shortcut": 33}
SHORTCUT_ENTRY = f"11-0-06:45-1000001-1-{MAP}-0-{33 << 8}-0"
GENIUS = {"time": "10:00", "days": [], "enabled": True, "kind": "cleangenius", "smart_clean_mode": 2, "turbidity": 1,
          "room_ids": []}
GENIUS_ENTRY = f"11-1-10:00-0000000-0-{MAP}-0-{2 | 9 << 4}-0"
SHORTCUT_LIST = json.dumps([{"id": 33, "name": "eg==", "state": "-1", "property": ""}])


def test_shortcut_and_cleangenius_entries_decode_as_their_kind():
    d = decode(SHORTCUT_ENTRY)
    assert (d["type"], d["settings"], d["map_id"], d["enabled"]) == ("quick", {"command_id": 33}, MAP, False)
    d = decode(GENIUS_ENTRY)
    assert (d["type"], d["settings"], d["once"]) == (
        "cleangenius", {"turbidity": 1, "smart_clean_mode": 2, "rooms": []}, True)
    d = decode(extras.encode_cleangenius(4, "10:00", [1], True, 3, 2, [5, 6], MAP))
    assert d["settings"] == {"turbidity": 2, "smart_clean_mode": 3, "rooms": [5, 6]} and d["map_id"] == MAP


def list48(value=SHORTCUT_LIST, code=0):
    return [{"did": DID, "siid": 4, "piid": 48, "code": code, **({"value": value} if value is not None else {})}]


READ48 = {"method": "get_properties", "params": [{"did": DID, "siid": 4, "piid": 48}]}


def test_shortcut_schedule_create(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            app.extras.map_id = lambda: MAP
            app.robot.cache[(4, 48)] = (SHORTCUT_LIST, 0)  # stale cache: the fresh read decides
            status, resp, cmds = await exchange(app, c, "schedule", SHORTCUT, list48(code=-1))
            assert status == 409 and "shortcut" in resp["error"] and [sent(x) for x in cmds] == [READ48]
            status, resp, cmds = await exchange(app, c, "schedule", SHORTCUT, list48("[]"))
            assert status == 400 and "33" in resp["error"]  # not in the robot's list now
            status, resp, cmds = await exchange(app, c, "schedule", SHORTCUT, list48(), props(S0), SET_OK,
                                                props(f"{S0};{SHORTCUT_ENTRY}"))
            assert [sent(x) for x in cmds] == [READ48, READ, write(SHORTCUT_ENTRY), READ]
            assert (status, resp["ids"]) == (200, [3, 10, 11])
            # replacing it keeps the kind; a whole-house body cannot overwrite it
            fresh = f"{S0};{SHORTCUT_ENTRY}"
            on = SHORTCUT_ENTRY.replace("11-0-", "11-1-", 1)
            status, resp, cmds = await exchange(app, c, "schedule", {**SHORTCUT, "id": 11, "enabled": True},
                                                list48(), props(fresh), SET_OK, props(f"{S0};{on}"))
            assert sent(cmds[2]) == write(on) and status == 200
            status, resp, cmds = await exchange(app, c, "schedule", {**HOUSE, "id": 11}, props(fresh))
            assert status == 409 and len(cmds) == 1
    run(go())


def test_cleangenius_schedule_create(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            app.extras.map_id = lambda: MAP
            status, resp, cmds = await exchange(app, c, "schedule", GENIUS, props(S0), SET_OK,
                                                props(f"{S0};{GENIUS_ENTRY}"))
            assert sent(cmds[1]) == write(GENIUS_ENTRY) and status == 200
            body = {**GENIUS, "turbidity": 2, "smart_clean_mode": 3, "room_ids": [5, 6]}
            status, resp, _ = await post(app, "schedule", body)
            assert status == 409 and "map" in resp["error"]  # rooms need the map's room ids
            app.extras.rooms = lambda: {5}
            status, resp, _ = await post(app, "schedule", body)
            assert status == 400 and "6" in resp["error"]
            await c.nothing()
            app.extras.rooms = lambda: {5, 6}
            entry = f"11-1-10:00-0000000-0-{MAP}-0-{3 | 10 << 4}-5,6"
            status, resp, cmds = await exchange(app, c, "schedule", body, props(S0), SET_OK, props(f"{S0};{entry}"))
            assert sent(cmds[1]) == write(entry) and status == 200
    run(go())


NEW_KIND_BAD = [
    {**SHORTCUT, "shortcut": 0}, {**SHORTCUT, "shortcut": 10000}, {**SHORTCUT, "shortcut": True},
    {**SHORTCUT, "shortcut": "33"}, {k: v for k, v in SHORTCUT.items() if k != "shortcut"}, {**SHORTCUT, "rooms": []},
    {**GENIUS, "smart_clean_mode": 1}, {**GENIUS, "smart_clean_mode": 4}, {**GENIUS, "turbidity": 0},
    {**GENIUS, "turbidity": 3}, {**GENIUS, "turbidity": True}, {**GENIUS, "room_ids": [0]},
    {**GENIUS, "room_ids": [256]}, {**GENIUS, "room_ids": [5, 5]}, {**GENIUS, "room_ids": "5"},
    {**GENIUS, "room_ids": list(range(1, 34))}, {k: v for k, v in GENIUS.items() if k != "room_ids"},
    {**GENIUS, "kind": "genius"},
]


def test_shortcut_and_cleangenius_validation_is_400(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            app.extras.rooms = lambda: set(range(1, 256))
            app.extras.map_id = lambda: MAP
            app.robot.cache[(4, 48)] = (SHORTCUT_LIST, 0)
            for body in NEW_KIND_BAD:
                status, resp, _ = await post(app, "schedule", body)
                assert (status, resp["ok"]) == (400, False), body
            await c.nothing()
    run(go())
