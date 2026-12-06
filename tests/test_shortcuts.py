"""PLAN3 slice B: shortcuts over action 4/8 (mova_local/shortcuts.py). Code-built lists and tasks only."""
import base64
import json
import asyncio
from types import SimpleNamespace

import pytest
from test_cloud_api import run

from mova_local.commands import RateLimited
from mova_local import guard as guard_mod
from mova_local import mapdata, shortcuts
from mova_local.guard import Denied, Guard
from mova_local.store import Store


def b64(text):
    return base64.b64encode(text.encode()).decode()


def item(sid, name, state="-1", prop=""):
    return {"id": sid, "name": b64(name), "state": state, "property": prop}


LIST = [item(25, "custom"), item(32, "zz-a"), item(34, "zz-b", prop="pin")]
ROOM = [3, 1, 20, 1, 2, 33, 0]  # room 3, suction 1, water 20, once, vacuum and mop, packed 33, mop temp 0
ZONE = [-2, 1, 20, 1, 0, -100, -200, 300, 400, 0, 33, 0]
TASKS = [[ROOM], [ZONE, [-1, 2, 10, 2, 0, 1, 0]]]


class FakeCtx:
    """ctx.call: optional real guard (internal origin), scripted 4.48 / 8.2 / GET_COMMAND_BY_ID / EDIT replies."""

    def __init__(self, lst=LIST, schedules="", tasks=TASKS, edit="0", guard=None):
        self.values = {(4, 48): json.dumps(lst), (8, 2): schedules}
        self.tasks, self.edit, self.guard = tasks, edit, guard
        self.map = mapdata.decode({"seg_inf": {"3": {"type": 1}, "4": {"type": 2}}})
        self.calls = []

    async def call(self, method, params, key=None, period=1.0):
        if self.guard is not None:
            params = self.guard.check(method, params, guard_mod.INTERNAL)
        self.calls.append((method, params, key, period))
        if method == "get_properties":
            return [{"siid": p["siid"], "piid": p["piid"], "code": 0, "value": self.values[(p["siid"], p["piid"])]}
                    for p in params]
        body = json.loads(params["in"][0]["value"])
        if body["cmd"] == "GET_COMMAND_BY_ID":
            return {"code": 0, "out": [{"piid": 10, "value": json.dumps(self.tasks)}]}
        return {"code": 0, "out": [{"piid": 10, "value": self.edit}]}

    def sent(self, n=-1):
        method, params, key, period = self.calls[n]
        assert method == "action" and (params["siid"], params["aiid"]) == (4, 8)
        (i,) = params["in"]
        assert i["piid"] == 10 and i["value"] == json.dumps(json.loads(i["value"]), separators=(",", ":"))
        return json.loads(i["value"]), key, period

    def edits(self):
        return [self.sent(n)[0] for n, c in enumerate(self.calls) if c[0] == "action"
                and json.loads(c[1]["in"][0]["value"])["cmd"] == "EDIT_COMMAND"]


@pytest.fixture
def prov(tmp_path):
    return shortcuts.Shortcuts(Guard(Store(tmp_path / "g")), Store(tmp_path), map_id=lambda: 7)


def do(p, ctx, path, body=None, method="POST"):
    h, _ = p.routes[(method, path)]
    return run(h(ctx, SimpleNamespace(query=""), body))


def journal(tmp_path):
    f = tmp_path / shortcuts.JOURNAL
    return [json.loads(line) for line in f.read_text().splitlines()] if f.exists() else []


# ---------- codec ----------

def test_decode_list():
    out = shortcuts.decode_list(json.dumps(LIST + [{"id": "x"}, item(200, "far"), {"id": 40, "name": "!!"}]))
    assert out == [
        {"id": 25, "name": "custom", "running": False, "pinned": False},
        {"id": 32, "name": "zz-a", "running": False, "pinned": False},
        {"id": 34, "name": "zz-b", "running": False, "pinned": True}]
    assert shortcuts.decode_list(json.dumps([item(33, "r", state="1", prop="x,pin")]))[0] | {} == {
        "id": 33, "name": "r", "running": True, "pinned": True}
    assert shortcuts.decode_list("") == [] and shortcuts.decode_list("[]") == []
    for junk in (None, "{}", "x", 5):
        assert shortcuts.decode_list(junk) is None


def test_free_id_is_the_lowest_from_32():
    assert shortcuts.free_id([25, 32, 34]) == 33
    assert shortcuts.free_id([25]) == 32
    assert shortcuts.free_id(list(range(32, 129))) is None


# ---------- routes ----------

def test_peer_classes(prov):
    assert {k: v[1] for k, v in prov.routes.items()} == {
        ("GET", "/api/shortcuts"): "ha", ("POST", "/api/shortcuts/tasks"): "ha", ("POST", "/api/shortcuts/run"): "ha",
        ("POST", "/api/shortcuts/create"): "ha", ("POST", "/api/shortcuts/edit"): "ha",
        ("POST", "/api/shortcuts/rename"): "ha", ("POST", "/api/shortcuts/pin"): "ha",
        ("POST", "/api/shortcuts/delete"): "ingress"}
    assert prov.commands == {} and prov.send_commands == {} and list(prov.configs(None)) == []


def test_list_and_tasks(prov):
    ctx = FakeCtx()
    status, body, _ = do(prov, ctx, "/api/shortcuts", method="GET")
    assert status == 200 and [s["id"] for s in body["shortcuts"]] == [25, 32, 34] and body["max"] == 10
    status, body, _ = do(prov, ctx, "/api/shortcuts/tasks", {"id": 32})
    assert (status, body["tasks"]) == (200, TASKS)
    assert ctx.sent()[0] == {"cmd": "GET_COMMAND_BY_ID", "params": {"id": 32}}
    assert do(prov, ctx, "/api/shortcuts/tasks", {"id": 33})[0] == 404


def test_create(prov, tmp_path):
    ctx = FakeCtx()
    status, body, _ = do(prov, ctx, "/api/shortcuts/create", {"name": "zz-test é", "tasks": TASKS})
    assert status == 200 and body["id"] == 33
    sent, key, period = ctx.sent()
    assert sent == {"cmd": "EDIT_COMMAND", "params": {"id": 33, "name": b64("zz-test é"), "tasks": TASKS, "type": 1,
                                                      "mapId": 7}}
    assert (key, period) == (shortcuts.EDIT_KEY, 2.0)
    (line,) = journal(tmp_path)
    assert (line["op"], line["id"], line["name"], line["tasks"]) == ("create", 33, "zz-test é", TASKS)


def test_create_without_a_selected_map_sends_map_id_minus_one(tmp_path):
    p = shortcuts.Shortcuts(None, Store(tmp_path))
    ctx = FakeCtx()
    do(p, ctx, "/api/shortcuts/create", {"name": "n", "tasks": [[[-1, 1, 20, 1, 0, 33, 0]]]})
    assert ctx.sent()[0]["params"]["mapId"] == -1


def test_create_refusals(prov):
    full = [item(i, f"s{i}") for i in range(32, 42)]
    for ctx, body, status in (
            (FakeCtx(lst=full), {"name": "n", "tasks": TASKS}, 409),
            (FakeCtx(), {"name": "zz-a", "tasks": TASKS}, 409),  # duplicate name
            (FakeCtx(), {"name": "n", "tasks": [[[9, 1, 20, 1, 0, 33, 0]]]}, 400)):  # room 9 is not on the map
        assert do(prov, ctx, "/api/shortcuts/create", body)[0] == status, body
        assert ctx.edits() == []
    ctx = FakeCtx()
    ctx.map = None
    assert do(prov, ctx, "/api/shortcuts/create", {"name": "n", "tasks": [[ROOM]]})[0] == 409  # rooms need a map
    assert do(prov, ctx, "/api/shortcuts/create", {"name": "n", "tasks": [[[-1, 1, 20, 1, 0, 33, 0]]]})[0] == 200
    live = FakeCtx().map  # no live frame: the saved map's rooms are used instead
    prov.saved_model = lambda: live
    assert do(prov, ctx, "/api/shortcuts/create", {"name": "n2", "tasks": [[ROOM]]})[0] == 200
    assert do(prov, ctx, "/api/shortcuts/create", {"name": "n3", "tasks": [[[9, 1, 20, 1, 0, 33, 0]]]})[0] == 400
    ctx.map = {**live, "rooms": {}}  # a docked frame after a map edit carries no rooms: the saved map still answers
    assert do(prov, ctx, "/api/shortcuts/create", {"name": "n4", "tasks": [[ROOM]]})[0] == 200
    ctx.map = {**live, "rooms": {"9": {}}}  # a docked frame listing other rooms only: the saved map still answers
    assert do(prov, ctx, "/api/shortcuts/create", {"name": "n5", "tasks": [[ROOM]]})[0] == 200
    assert do(prov, ctx, "/api/shortcuts/create", {"name": "n6", "tasks": [[[9, 1, 20, 1, 0, 33, 0]]]})[0] == 400


BAD_TASKS = [[], [[]], "x", [[ROOM[:6]]], [[ROOM + [0]]], [[[0] + ROOM[1:]]], [[[256] + ROOM[1:]]],
             [[ROOM[:1] + [4] + ROOM[2:]]], [[ROOM[:2] + [0] + ROOM[3:]]], [[ROOM[:2] + [33] + ROOM[3:]]],
             [[ROOM[:3] + [0] + ROOM[4:]]], [[ROOM[:4] + [4] + ROOM[5:]]], [[ROOM[:5] + [4096, 0]]],
             [[ROOM[:6] + [2]]], [[ROOM[:6] + [True]]], [[ROOM[:6] + [0.0]]],
             [[ZONE[:5] + [300, 0, 100, 100] + ZONE[9:]]], [[ZONE[:5] + [0, 0, 40000, 100] + ZONE[9:]]],
             [[ZONE[:11]]], [[[-3] + ROOM[1:]]], [[ROOM]] * 11, [[ROOM] * 33]]


@pytest.mark.parametrize("body", [{"name": "", "tasks": TASKS}, {"name": " ", "tasks": TASKS},
                                  {"name": "a\nb", "tasks": TASKS}, {"name": "x" * 33, "tasks": TASKS},
                                  {"name": 5, "tasks": TASKS}, {"name": "n"}, {"name": "n", "tasks": TASKS, "id": 40}]
                         + [{"name": "n", "tasks": t} for t in BAD_TASKS])
def test_create_bad_bodies(prov, body):
    ctx = FakeCtx()
    assert do(prov, ctx, "/api/shortcuts/create", body)[0] == 400 and ctx.calls == []


def test_edit_journals_the_old_tasks_first(prov, tmp_path):
    ctx = FakeCtx()
    new = [[[4, 0, 5, 2, 1, 1, 1]]]
    assert do(prov, ctx, "/api/shortcuts/edit", {"id": 32, "tasks": new})[0] == 200
    assert ctx.edits() == [{"cmd": "EDIT_COMMAND", "params": {"id": 32, "tasks": new, "type": 2, "mapId": 7}}]
    (line,) = journal(tmp_path)
    assert (line["op"], line["id"], line["tasks"]) == ("edit", 32, TASKS)
    assert do(prov, ctx, "/api/shortcuts/edit", {"id": 25, "tasks": new})[0] == 409  # custom clean


def test_rename(prov, tmp_path):
    ctx = FakeCtx()
    assert do(prov, ctx, "/api/shortcuts/rename", {"id": 32, "name": "zz-c"})[0] == 200
    assert ctx.edits() == [{"cmd": "EDIT_COMMAND", "params": {"id": 32, "name": b64("zz-c"), "type": 3}}]
    assert journal(tmp_path)[0]["name"] == "zz-a"
    for body, status in (({"id": 25, "name": "x"}, 409), ({"id": 32, "name": "zz-b"}, 409),
                         ({"id": 33, "name": "x"}, 404), ({"id": 32, "name": ""}, 400)):
        assert do(prov, ctx, "/api/shortcuts/rename", body)[0] == status, body
    assert len(ctx.edits()) == 1


def test_pin_and_unpin(prov, tmp_path):
    ctx = FakeCtx()
    assert do(prov, ctx, "/api/shortcuts/pin", {"id": 32, "pin": True})[0] == 200
    assert do(prov, ctx, "/api/shortcuts/pin", {"id": 34, "pin": False})[0] == 200
    assert ctx.edits() == [
        {"cmd": "EDIT_COMMAND", "params": {"id": 32, "name": "zz-a", "state": "-1", "type": 2, "task": [],
                                           "property": "pin"}},
        {"cmd": "EDIT_COMMAND", "params": {"id": 34, "name": "zz-b", "state": "-1", "type": 2, "task": [],
                                           "property": ""}}]
    assert [line["tasks"] for line in journal(tmp_path)] == [TASKS, TASKS]  # kept: the pin form may drop them
    assert do(prov, ctx, "/api/shortcuts/pin", {"id": 32, "pin": 1})[0] == 400


def test_refused_or_unconfirmed_edit_is_502(prov):
    for edit in ("1", "", None):
        ctx = FakeCtx(edit=edit)
        status, body, _ = do(prov, ctx, "/api/shortcuts/rename", {"id": 32, "name": "q"})
        assert status == 502 and body["ok"] is False and "result" in body


def test_edits_wait_two_seconds_between_them(prov):
    """The rate limit is the seam's: every edit uses one key with a 2 s period, reads another."""
    ctx = FakeCtx()
    do(prov, ctx, "/api/shortcuts/edit", {"id": 32, "tasks": [[ROOM]]})
    keys = [(c[2], c[3]) for c in ctx.calls if c[0] == "action"]
    assert keys == [(shortcuts.READ_KEY, 1.0), (shortcuts.EDIT_KEY, 2.0)]


# ---------- delete (class X) ----------

def test_delete_with_ticket_through_the_real_guard(tmp_path):
    g = Guard(Store(tmp_path / "g"))
    p = shortcuts.Shortcuts(g, Store(tmp_path), map_id=lambda: 7)
    ctx = FakeCtx(guard=g)
    status, body, _ = do(p, ctx, "/api/shortcuts/delete", {"id": 32, "confirm": "zz-a"})
    assert status == 200 and body["ok"]
    assert ctx.edits() == [{"cmd": "EDIT_COMMAND", "params": {"id": 32, "type": 4}}]
    (line,) = journal(tmp_path)
    assert (line["op"], line["id"], line["name"], line["tasks"], line["map_id"]) == ("delete", 32, "zz-a", TASKS, 7)
    # the ticket was single use: the same call again is denied by the guard
    (delete,) = [c[1] for c in ctx.calls if c[0] == "action" and '"type":4' in c[1]["in"][0]["value"]]
    with pytest.raises(Denied):
        g.check("action", delete, guard_mod.INTERNAL)


def test_delete_without_ticket_is_denied_by_the_guard(tmp_path):
    g = Guard(Store(tmp_path))
    params = {"siid": 4, "aiid": 8, "in": [{"piid": 10, "value": json.dumps(
        {"cmd": "EDIT_COMMAND", "params": {"id": 32, "type": 4}}, separators=(",", ":"))}]}
    with pytest.raises(Denied):
        g.check("action", params, guard_mod.INTERNAL)


def test_delete_refusals_send_no_edit(prov, tmp_path):
    used = f"5-1-08:00-1111111-1-7-0-{32 << 8}-0"
    cases = (({"id": 32, "confirm": "zz-A"}, FakeCtx(), 400), ({"id": 25, "confirm": "custom"}, FakeCtx(), 409),
             ({"id": 33, "confirm": "x"}, FakeCtx(), 404), ({"id": 32}, FakeCtx(), 400),
             ({"id": 32, "confirm": "zz-a"}, FakeCtx(schedules=used), 409),
             ({"id": 32, "confirm": "zz-a"}, FakeCtx(tasks="not a list"), 502))
    for body, ctx, status in cases:
        got, resp, _ = do(prov, ctx, "/api/shortcuts/delete", body)
        assert got == status and ctx.edits() == [], body
    _, resp, _ = do(prov, FakeCtx(schedules=used), "/api/shortcuts/delete", {"id": 32, "confirm": "zz-a"})
    assert resp["schedules"] == [5]
    assert journal(tmp_path) == []


def test_delete_used_by_a_schedule_with_ignore(prov):
    used = f"5-1-08:00-1111111-1-7-0-{32 << 8}-0"
    ctx = FakeCtx(schedules=used)
    status, body, _ = do(prov, ctx, "/api/shortcuts/delete", {"id": 32, "confirm": "zz-a", "ignore_schedules": True})
    assert status == 200 and body["schedules"] == [5]
    assert ctx.edits() == [{"cmd": "EDIT_COMMAND", "params": {"id": 32, "type": 4}}]


def test_guard_accepts_every_other_edit(tmp_path):
    """Create, edit, rename and pin pass the real guard without a ticket (R17 internal)."""
    g = Guard(Store(tmp_path / "g"))
    p = shortcuts.Shortcuts(g, Store(tmp_path), map_id=lambda: 7)
    ctx = FakeCtx(guard=g)
    for path, body in (("/api/shortcuts/create", {"name": "n", "tasks": TASKS}),
                       ("/api/shortcuts/edit", {"id": 32, "tasks": TASKS}),
                       ("/api/shortcuts/rename", {"id": 32, "name": "m"}),
                       ("/api/shortcuts/pin", {"id": 32, "pin": True})):
        assert do(p, ctx, path, body)[0] == 200, path
    assert len(ctx.edits()) == 4


# ---------- the real seam: route registration, rate limits, peer classes ----------

def test_real_seam_rate_limits_and_peer_classes(tls_files, tmp_path, monkeypatch):
    import asyncio

    from conftest import DID
    from test_cloud_api import app_ctx, ctrl, reply
    from test_cruise import stored
    from test_seams import post

    from mova_local import commands, cruise, httpd, web
    from mova_local.provider import Context

    monkeypatch.setattr(commands, "REFRESH_DELAY", 60)  # no read-back inside this test

    async def answer(c, method, value):
        cmd = await ctrl(c)
        assert cmd["method"] == method, cmd
        await reply(c, cmd["id"], value)
        return cmd

    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            sc = shortcuts.Shortcuts(app.guard, Store(tmp_path / "b"), map_id=lambda: 7)
            ctx = Context(app.robot, [sc, cruise.Cruise(map_id=lambda: 7)])
            server = await web.serve("127.0.0.1", 0, app.robot.state, ctx=ctx)  # routes register without error
            port = server.sockets[0].getsockname()[1]
            lst = [{"siid": 4, "piid": 48, "code": 0, "value": json.dumps(LIST)}]
            try:
                task = asyncio.create_task(post(port, "/api/shortcuts/rename", {"id": 32, "name": "q"}))
                await answer(c, "get_properties", lst)
                cmd = await answer(c, "action", {"code": 0, "out": [{"piid": 10, "value": "0"}]})
                assert (cmd["params"]["siid"], cmd["params"]["aiid"]) == (4, 8)
                assert (await task)[0] == 200
                task = asyncio.create_task(post(port, "/api/shortcuts/rename", {"id": 32, "name": "r"}))
                await answer(c, "get_properties", lst)  # the read goes out, the edit does not (2 s per edit)
                assert (await task)[0] == 429
                await c.nothing(0.2)

                body = {"time": "08:00", "days": [], "enabled": False, "points": [[1, 2]]}
                r85 = [{"siid": 8, "piid": 5, "code": 0, "value": stored([])}]
                task = asyncio.create_task(post(port, "/api/cruise/create", body))
                await answer(c, "get_properties", r85)
                cmd = await answer(c, "set_properties", [{"siid": 8, "piid": 5, "code": 0}])
                assert cmd["params"][0]["did"] == DID and (cmd["params"][0]["siid"], cmd["params"][0]["piid"]) == (8, 5)
                await answer(c, "get_properties", [{**r85[0], "value": stored([{"id": "1"}])}])
                assert (await task)[0] == 200
                task = asyncio.create_task(post(port, "/api/cruise/delete", {"id": 1}))
                await answer(c, "get_properties", [{**r85[0], "value": stored([{"id": "1"}])}])
                assert (await task)[0] == 429  # the delete shares the 2 s write key
                await c.nothing(0.2)

                # class X from loopback (not the ingress proxy): refused before the body is read
                status, resp = await post(port, "/api/shortcuts/delete", {"id": 32, "confirm": "zz-a"})
                assert status == 403 and resp["ok"] is False
                await c.nothing(0.2)
                monkeypatch.setattr(web, "INGRESS_PEERS", {"127.0.0.1"})  # positive control: now it is the proxy
                task = asyncio.create_task(post(port, "/api/shortcuts/delete", {"id": 32, "confirm": "wrong"}))
                await answer(c, "get_properties", lst)
                assert (await task)[0] == 400  # past the gate; the typed name is wrong, nothing deleted
                await c.nothing(0.2)
            finally:
                await httpd.stop(server)
                await ctx.commands.stop()
    run(go())


def test_run_starts_the_shortcut_through_the_start_shortcut_path(tmp_path, prov):
    """POST /api/shortcuts/run: id from a fresh 4.48, then tasks' start_shortcut (4/1 status 25, piid 10 "<id>")."""
    class RunCtx(FakeCtx):
        async def call(self, method, params, key=None, period=1.0):
            if method == "action" and (params["siid"], params["aiid"]) == (4, 1):
                self.calls.append((method, params, key, period))
                return {"code": 0, "out": []}
            return await super().call(method, params, key, period)
    ctx = RunCtx()
    ctx.cache = {(4, 48): (json.dumps(LIST), 0.0)}
    h, cls = prov.routes[("POST", "/api/shortcuts/run")]
    assert cls == "ha"

    status, body, _ = asyncio.run(h(ctx, SimpleNamespace(query=""), {"id": 34}))
    assert status == 200 and body == {"ok": True, "id": 34, "sent": True}
    (start,) = [c[1] for c in ctx.calls if c[0] == "action"]
    assert start["in"] == [{"piid": 1, "value": 25}, {"piid": 10, "value": "34"}]
    for body, want in (({"id": 99}, 404), ({"id": "34"}, 400), ({}, 400), ({"id": 34, "x": 1}, 400)):
        ctx.calls.clear()
        assert do(prov, ctx, "/api/shortcuts/run", body)[0] == want, body
        assert not [c for c in ctx.calls if c[0] == "action"]

    class Fails(RunCtx):  # the answer is the robot's: a refused start is not "sent"
        async def call(self, method, params, key=None, period=1.0):
            if method == "action" and (params["siid"], params["aiid"]) == (4, 1):
                if self.limited:
                    raise RateLimited()
                return {"code": -1}
            return await super().call(method, params, key, period)
    bad = Fails()
    bad.cache, bad.limited = ctx.cache, False
    assert do(prov, bad, "/api/shortcuts/run", {"id": 34})[0] == 502
    bad.limited = True
    with pytest.raises(RateLimited):  # web.py answers 429
        do(prov, bad, "/api/shortcuts/run", {"id": 34})
