"""PHASE2 §A5, §B3, §B4, §E F5: map edits (class R with undo, class X with typed confirmation and a ticket).

The real guard checks every call the provider makes, so a ticket that does not match fails here as it would live.
Every map, room, name and coordinate is built here by code.
"""
import asyncio
import base64
import json
from types import SimpleNamespace

import pytest
from conftest import DID

from mova_local import frames, guard, mapedit, web
from mova_local.frames import Frame
from mova_local.guard import INTERNAL, Denied, Guard
from mova_local.mapedit import MapEdit
from mova_local.commands import RateLimited as mapedit_ratelimited
from mova_local.mapvault import Vault
from mova_local.store import Store

HOST, PORT = "192.0.2.10", 19980
LIST_OBJ, ARCHIVE_OBJ = f"ali_dreame//{DID}/8", f"ali_dreame//{DID}/10"


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 10))


def b64(s):
    return base64.b64encode(s.encode()).decode()


TAIL = {"ris": 2,
        "seg_inf": {"1": {"name": b64("Atelier"), "type": 0, "index": 0, "roomID": 11, "material": 1},
                    "2": {"type": 4, "index": 0}, "3": {"type": 4, "index": 1}},
        "delsr": [],
        "vw": {"line": [[0, 0, 100, 0]], "rect": [[1, 2, 3, 4]], "mop": [], "addcpt": [[9, 9, 9, 9, 1]], "nocpt": [],
               "cliff": []},
        "whmp": [400, -500]}


def frame(map_id, tail):
    return Frame(map_id, 1, ord("I"), 0, 0, 0, 0, 0, 0, 50, 3, 1, -100, -100, b"\x01\x02\x03",
                 json.dumps(tail).encode())


def saved_doc(tail=TAIL, curr=7):
    return json.dumps({"curr_id": curr, "mapstr": [
        {"map": frames.encode(frame(7, tail)), "name": "Ground", "angle": 0, "mapobj": "o1"},
        {"map": frames.encode(frame(8, {"seg_inf": {"1": {"type": 1}}})), "name": "Upstairs", "angle": 90}]})


DOCKED = {(3, 2): 1, (4, 1): 13, (4, 7): 0, (4, 17): 0, (4, 25): 0, (6, 11): 0, (6, 14): 0, (6, 7): 1}


class Ctx:
    """ctx stand-in: every call goes through the real guard (INTERNAL origin), as provider.Context does."""

    def __init__(self, g, store, vault, props=None, backup_works=True):
        self.guard, self.store, self.vault = g, store, vault
        self.props, self.backup_works = dict(props or DOCKED), backup_works
        self.code = 0  # what the robot answers to edits and 6.10
        self.out = None  # the out list of action replies (PLAN3 B2: 6/2 piid 6), None = no out
        self.sent, self.cache = [], {}

    def value(self, s, p):
        return None

    async def call(self, method, params, key=None, period=1.0):
        safe = self.guard.check(method, params, INTERNAL)
        self.sent.append((method, safe))
        if method == "get_properties":
            return [{"siid": i["siid"], "piid": i["piid"], "code": 0, "value": self.props[(i["siid"], i["piid"])]}
                    if (i["siid"], i["piid"]) in self.props else {"siid": i["siid"], "piid": i["piid"], "code": -1}
                    for i in safe]
        if method == "action" and (safe["siid"], safe["aiid"]) == (6, 3) and self.backup_works:
            for obj, data in ((ARCHIVE_OBJ, b"fresh-%d" % len(self.sent)),
                              (LIST_OBJ, json.dumps([{"id": 7, "info": [{"objname": ARCHIVE_OBJ}]}]).encode())):
                path = self.store.resolve_upload(obj)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                self.vault.on_upload("/iot/tmp/000000/", obj, path)
            self.props[(6, 14)] = 3
        if method == "action" and (safe["siid"], safe["aiid"]) == (6, 3):
            return {"code": 0}
        if method == "action":
            return {"code": self.code} if self.out is None else {"code": self.code, "out": self.out}
        return [{"siid": 6, "piid": 10, "code": self.code}]

    def robot_calls(self):
        return [(m, p) for m, p in self.sent if m != "get_properties"]


class Env:
    def __init__(self, tmp_path, destructive=False, live_tail=None, **kw):
        self.store = Store(tmp_path)
        self.vault = Vault(self.store)
        self.guard = Guard(self.store, advertise_host=HOST, upload_port=PORT)
        self.file = tmp_path / "uploads" / "nine"
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(saved_doc())
        live = frame(7, {"fsm": 1} if live_tail is None else live_tail)
        self.live = live
        self.p = MapEdit(self.guard, self.store, self.vault, lambda: self.file, lambda: self.live, HOST, PORT,
                         destructive_enabled=destructive, sleep=self._sleep)
        self.ctx = Ctx(self.guard, self.store, self.vault, **kw)
        self.n = 0
        self.routes = {path: h for (_, path), (h, _) in self.p.routes.items()}

    async def _sleep(self, s):
        self.vault._clock = (lambda t: lambda: t)(self.vault._clock() + s)

    def post(self, path, body):
        return run(self.routes[path](self.ctx, None, body))

    def get(self, path):
        return run(self.routes[path](self.ctx, None, None))

    def new_upload_of_9(self):
        self.n += 1
        self.file.write_text(saved_doc() + " " * self.n)  # a new stat key: the robot uploaded /9 again

    def edits(self):
        f = self.store.root / "map_edits.jsonl"
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def edit_value(call):
    method, params = call
    assert method == "action" and (params["siid"], params["aiid"]) == (6, 2)
    (item,) = params["in"]
    assert item["piid"] == 4
    return json.loads(item["value"])


# ---- class R builders and routes ---------------------------------------------------------------------------------

def test_rename_room_exact_json_and_inverse(tmp_path):
    e = Env(tmp_path)
    status, body, _ = e.post("/api/mapedit/room/rename", {"map_id": 7, "room": 2, "name": "Café"})
    assert status == 200, body
    (call,) = e.ctx.robot_calls()
    assert call[1]["in"][0]["value"] == json.dumps(
        {"nsr": {"2": {"name": b64("Café"), "type": 0, "index": 0}}, "mapid": 7}, separators=(",", ":"))
    (rec,) = e.edits()
    assert rec["kind"] == "rename_room" and rec["map_id"] == 7
    assert rec["inverse"] == {"nsr": {"2": {"type": 4, "index": 0}}, "mapid": 7}
    e.new_upload_of_9()
    e.post("/api/mapedit/room/rename", {"map_id": 7, "room": 1, "name": "Studio"})
    assert edit_value(e.ctx.robot_calls()[-1])["nsr"]["1"] == {"name": b64("Studio"), "type": 0, "index": 0,
                                                               "roomID": 11}


def test_set_room_type_takes_the_next_free_index(tmp_path):
    e = Env(tmp_path)
    assert e.post("/api/mapedit/room/type", {"map_id": 7, "room": 1, "type": 4})[0] == 200
    # PLAN3 A: the app's form, every typed or named room as read plus the changed one
    assert edit_value(e.ctx.robot_calls()[-1]) == {"nsr": {"1": {"type": 4, "index": 2, "roomID": 11},
                                                           "2": {"type": 4, "index": 0}, "3": {"type": 4, "index": 1}},
                                                   "mapid": 7}
    assert e.edits()[-1]["inverse"]["nsr"]["1"] == {"name": b64("Atelier"), "type": 0, "index": 0, "roomID": 11}


def test_hide_and_show_room(tmp_path):
    e = Env(tmp_path)
    assert e.post("/api/mapedit/room/hidden", {"map_id": 7, "room": 3, "hidden": True})[0] == 200
    assert edit_value(e.ctx.robot_calls()[-1]) == {"delsr": [3], "mapid": 7}
    assert e.edits()[-1]["inverse"] == {"delsr": [], "mapid": 7}


def test_zones_always_send_the_full_set(tmp_path):
    e = Env(tmp_path)
    assert e.post("/api/mapedit/zones", {"map_id": 7, "no_go": [[10, 20, 30, 40], [-5, -5, 5, 5]]})[0] == 200
    sent = edit_value(e.ctx.robot_calls()[-1])
    # no mapid (Tasshack device.py:6589-6606); PLAN3 A: every other vw key echoed, new rects get angle 0
    assert sent == {"vw": {**TAIL["vw"], "rect": [[10, 20, 30, 40, 0], [-5, -5, 5, 5, 0]]}}
    assert e.edits()[-1]["inverse"] == {"vw": TAIL["vw"]}


def test_router_map_name_rotation_and_select(tmp_path):
    e = Env(tmp_path)
    for path, body, want, inverse in (
            ("/api/mapedit/router", {"map_id": 7, "x": 1, "y": -2}, {"wrp": [1, -2]}, {"wrp": [400, -500]}),
            ("/api/mapedit/map/rename", {"map_id": 8, "name": "Attic"}, {"nrism": {"8": {"name": "Attic"}}},
             {"nrism": {"8": {"name": "Upstairs"}}}),
            ("/api/mapedit/map/rotate", {"map_id": 8, "rotation": 180}, {"smra": {"8": {"ra": 180}}},
             {"smra": {"8": {"ra": 90}}}),
            ("/api/mapedit/map/select", {"map_id": 8}, {"sm": {}, "mapid": 8}, {"sm": {}, "mapid": 7})):
        e.new_upload_of_9()
        status, body_, _ = e.post(path, body)
        assert status == 200, (path, body_)
        assert edit_value(e.ctx.robot_calls()[-1]) == want
        assert e.edits()[-1]["inverse"] == inverse


@pytest.mark.parametrize("path, body", [
    ("/api/mapedit/room/rename", {"map_id": 7, "room": 2, "name": ""}),
    ("/api/mapedit/room/rename", {"map_id": 7, "room": 2, "name": "a\nb"}),
    ("/api/mapedit/room/rename", {"map_id": 7, "room": 2, "name": "x" * 41}),
    ("/api/mapedit/room/rename", {"map_id": 7, "room": 9, "name": "Nope"}),
    ("/api/mapedit/room/rename", {"map_id": 7, "room": True, "name": "Bool"}),
    ("/api/mapedit/room/rename", {"map_id": 7, "room": 2, "name": "x", "extra": 1}),
    ("/api/mapedit/room/rename", {"map_id": 99, "room": 2, "name": "No map"}),
    ("/api/mapedit/room/type", {"map_id": 7, "room": 2, "type": 0}),
    ("/api/mapedit/room/type", {"map_id": 7, "room": 2, "type": 99}),
    ("/api/mapedit/room/hidden", {"map_id": 7, "room": 2, "hidden": 1}),
    ("/api/mapedit/zones", {"map_id": 7}),
    ("/api/mapedit/zones", {"map_id": 7, "walls": [[1, 2, 3]]}),
    ("/api/mapedit/zones", {"map_id": 7, "walls": [[1, 2, 3, 10 ** 6]]}),
    ("/api/mapedit/zones", {"map_id": 7, "walls": [[1, 2, 3, 4.5]]}),
    ("/api/mapedit/zones", {"map_id": 7, "rect": [[1, 2, 3, 4]]}),
    ("/api/mapedit/zones", {"map_id": 7, "no_go": [[1, 2, 3, 4]] * 51}),
    ("/api/mapedit/router", {"map_id": 7, "x": "1", "y": 2}),
    ("/api/mapedit/map/rename", {"map_id": 8, "name": "\u0000"}),
    ("/api/mapedit/map/rotate", {"map_id": 8, "rotation": 45}),
    ("/api/mapedit/map/select", {"map_id": 99}),
])
def test_bad_requests_send_nothing(tmp_path, path, body):
    e = Env(tmp_path)
    assert e.post(path, body)[0] == 400
    assert e.ctx.robot_calls() == [] and e.edits() == []


def test_tail_edits_only_on_the_selected_map(tmp_path):
    e = Env(tmp_path)
    status, body, _ = e.post("/api/mapedit/room/rename", {"map_id": 8, "room": 1, "name": "X"})
    assert status == 409 and "selected" in body["error"] and e.ctx.robot_calls() == []


def test_no_inverse_no_edit(tmp_path):
    e = Env(tmp_path)
    e.file.write_text(saved_doc(tail={k: v for k, v in TAIL.items() if k != "whmp"}))
    status, body, _ = e.post("/api/mapedit/router", {"map_id": 7, "x": 1, "y": 2})
    assert status == 409 and "undo" in body["error"] and e.ctx.robot_calls() == []


def test_refused_with_a_temporary_map_or_without_a_saved_list(tmp_path):
    e = Env(tmp_path, live_tail={"suw": 5})
    assert e.post("/api/mapedit/room/hidden", {"map_id": 7, "room": 3, "hidden": True})[0] == 409
    e = Env(tmp_path / "b")
    e.file.unlink()
    assert e.post("/api/mapedit/room/hidden", {"map_id": 7, "room": 3, "hidden": True})[0] == 409
    assert e.ctx.robot_calls() == []


def test_second_edit_waits_for_the_robot_to_upload_the_edited_map(tmp_path):
    e = Env(tmp_path)
    assert e.post("/api/mapedit/room/hidden", {"map_id": 7, "room": 3, "hidden": True})[0] == 200
    status, body, _ = e.post("/api/mapedit/room/hidden", {"map_id": 7, "room": 2, "hidden": True})
    assert status == 409 and len(e.ctx.robot_calls()) == 1
    e.p._clock = (lambda t: lambda: t)(e.p._clock() + mapedit.STALE_AFTER + 1)
    assert e.post("/api/mapedit/room/hidden", {"map_id": 7, "room": 2, "hidden": True})[0] == 200


def test_undo_is_a_stack_of_inverses(tmp_path):
    e = Env(tmp_path)
    assert e.post("/api/mapedit/undo", {})[0] == 409  # nothing to undo
    e.post("/api/mapedit/room/hidden", {"map_id": 7, "room": 3, "hidden": True})
    e.new_upload_of_9()
    e.post("/api/mapedit/map/rotate", {"map_id": 8, "rotation": 270})
    status, listing, _ = e.get("/api/mapedit/edits")
    assert status == 200 and [x["kind"] for x in listing["edits"]] == ["rotate_map", "hide_room"]
    assert [x["undone"] for x in listing["edits"]] == [False, False]
    assert e.post("/api/mapedit/undo", {"id": 1})[0] == 409  # only the newest edit can be undone
    assert e.post("/api/mapedit/undo", {})[0] == 200
    assert edit_value(e.ctx.robot_calls()[-1]) == {"smra": {"8": {"ra": 90}}}
    e.new_upload_of_9()
    assert e.post("/api/mapedit/undo", {"id": 1})[0] == 200
    assert edit_value(e.ctx.robot_calls()[-1]) == {"delsr": [], "mapid": 7}
    assert [x["undone"] for x in e.get("/api/mapedit/edits")[1]["edits"]] == [True, True]
    assert e.post("/api/mapedit/undo", {})[0] == 409


def test_send_commands_selected_map_and_map_rotation(tmp_path):
    e = Env(tmp_path)
    run(e.p.send_commands["map_rotation"](e.ctx, {"map_id": 8, "rotation": 90}))
    assert edit_value(e.ctx.robot_calls()[-1]) == {"smra": {"8": {"ra": 90}}}
    e.new_upload_of_9()
    run(e.p.send_commands["selected_map"](e.ctx, {"map_id": 8}))
    assert edit_value(e.ctx.robot_calls()[-1]) == {"sm": {}, "mapid": 8}
    e.new_upload_of_9()
    for name, params in (("selected_map", {"map_id": "8"}), ("selected_map", {}), ("map_rotation", {"rotation": 1}),
                         ("map_rotation", {"map_id": 8, "rotation": 90, "x": 1}), ("selected_map", {"map_id": True})):
        run(e.p.send_commands[name](e.ctx, params))
    assert len(e.ctx.robot_calls()) == 2


def test_class_r_routes_are_ha_and_class_x_routes_ingress(tmp_path):
    e = Env(tmp_path)
    for (method, path), (_, peer) in e.p.routes.items():
        assert path.startswith(("/api/mapedit/", "/api/mapvault"))
        assert peer == ("ingress" if path.startswith("/api/mapedit/x/") else "ha"), path
    assert not any("x/" in n or "merge" in n or "delete" in n for n in e.p.send_commands)
    assert e.p.commands == {} and e.p.poll == ()
    assert len(web._provider_routes(SimpleNamespace(providers=[e.p]))) == len(e.p.routes)  # no clash, all valid


# ---- vault routes ---------------------------------------------------------------------------------------------

def test_manual_backup_and_vault_listing(tmp_path):
    e = Env(tmp_path)
    status, body, _ = e.post("/api/mapvault/backup", {"map_id": 7})
    assert status == 200 and body["name"]
    assert e.ctx.robot_calls()[0][1] == {"siid": 6, "aiid": 3, "in": [{"piid": 4, "value": "7"}]}
    status, listing, _ = e.get("/api/mapvault")
    assert status == 200 and any(x["name"] == body["name"] and x["kept"] for x in listing["entries"])
    e = Env(tmp_path / "b", backup_works=False)
    status, body, _ = e.post("/api/mapvault/backup", {"map_id": 7})
    assert status == 409 and "archive" in body["error"]
    assert e.post("/api/mapvault/backup", {"map_id": 8})[0] == 409  # not the selected map


# ---- class X ----------------------------------------------------------------------------------------------------

X = [("/api/mapedit/x/merge", {"map_id": 7, "rooms": [2, 3], "confirm": "Kitchen"}),
     ("/api/mapedit/x/split", {"map_id": 7, "room": 2, "line": [0, 0, 10, 10], "confirm": "Kitchen"}),
     ("/api/mapedit/x/delete", {"map_id": 7, "confirm": "Ground"}),
     ("/api/mapedit/x/temp", {"action": "discard", "confirm": "temporary map"}),
     ("/api/mapedit/x/mapping", {"mode": "fast", "confirm": "Ground"}),
     ("/api/mapedit/x/restore", {"map_id": 7, "name": "20261205T000000Z-00000000", "confirm": "Ground"})]


@pytest.mark.parametrize("path, body", X)
def test_class_x_refused_until_restore_is_proven(tmp_path, path, body):
    e = Env(tmp_path)
    status, reply, _ = e.post(path, body)
    assert status == 409 and reply["error"].startswith("destructive map edits are off")
    assert e.ctx.sent == [] and e.guard._tickets == {}


def test_x_params_without_a_ticket_are_denied_by_the_guard(tmp_path):
    e = Env(tmp_path)
    for method, params in (("action", mapedit.edit_params(mapedit.merge(7, 2, 3))),
                           ("action", mapedit.mapping_params("fast")),
                           ("set_properties", mapedit.restore_params(7, f"http://{HOST}:{PORT}/mapvault/7-x"))):
        with pytest.raises(Denied, match="R14"):
            run(e.ctx.call(method, params))


def test_merge_backs_up_then_sends_with_a_one_use_ticket(tmp_path):
    e = Env(tmp_path, destructive=True)
    status, body, _ = e.post(*X[0])
    assert status == 200, body
    calls = e.ctx.robot_calls()
    assert calls[0][1] == {"siid": 6, "aiid": 3, "in": [{"piid": 4, "value": "7"}]}
    assert edit_value(calls[1]) == {"msr": [2, 3], "mapid": 7}
    with pytest.raises(Denied, match="R14"):  # used once
        run(e.ctx.call("action", mapedit.edit_params(mapedit.merge(7, 2, 3))))
    assert body["backup"] in [x["name"] for x in e.vault.entries(7) if x["kept"]]


def test_split_and_delete_and_temp_payloads(tmp_path):
    e = Env(tmp_path, destructive=True)
    assert e.post(*X[1])[0] == 200
    assert edit_value(e.ctx.robot_calls()[-1]) == {"dsrid": [0, 0, 10, 10, 2], "mapid": 7}
    e = Env(tmp_path / "d", destructive=True)
    assert e.post(*X[2])[0] == 200
    assert edit_value(e.ctx.robot_calls()[-1]) == {"cm": {}, "mapid": 7}
    for action, cw in (("save", 5), ("discard", 0)):
        e = Env(tmp_path / action, destructive=True, live_tail={"suw": 6})
        assert e.post("/api/mapedit/x/temp", {"action": action, "confirm": "temporary map"})[0] == 200
        assert edit_value(e.ctx.robot_calls()[-1]) == {"cw": cw}
    e = Env(tmp_path / "replace", destructive=True, live_tail={"suw": 6})
    assert e.post("/api/mapedit/x/temp", {"action": "replace", "map_id": 7, "confirm": "Ground"})[0] == 200
    assert edit_value(e.ctx.robot_calls()[-1]) == {"cw": 1, "mapid": 7}
    assert [c[1]["aiid"] for c in e.ctx.robot_calls()] == [3, 2]  # replace backs up first


def test_mapping_payloads(tmp_path):
    for mode, items in (("fast", [{"piid": 1, "value": 21}]),
                        ("clean", [{"piid": 1, "value": 2}, {"piid": 10, "value": "3"}])):
        e = Env(tmp_path / mode, destructive=True)
        assert e.post("/api/mapedit/x/mapping", {"mode": mode, "confirm": "Ground"})[0] == 200
        assert e.ctx.robot_calls()[-1][1] == {"siid": 4, "aiid": 1, "in": items}


def test_restore_backs_up_then_writes_the_vault_url(tmp_path):
    e = Env(tmp_path, destructive=True)
    e.post("/api/mapvault/backup", {"map_id": 7})
    old = e.vault.arrivals[-1][2]
    e.ctx.props[(6, 14)] = 0
    e.ctx.sent.clear()
    status, body, _ = e.post("/api/mapedit/x/restore", {"map_id": 7, "name": old, "confirm": "Ground"})
    assert status == 200, body
    method, params = e.ctx.robot_calls()[-1]
    assert method == "set_properties" and params == [{"siid": 6, "piid": 10, "value": json.dumps(
        {"map_id": 7, "map_url": f"http://{HOST}:{PORT}/mapvault/7-{old}"}, separators=(",", ":"))}]
    assert e.ctx.robot_calls()[0][1]["aiid"] == 3  # a fresh backup first
    assert e.vault.served_file(f"7-{old}") is not None
    list_name = next(x["name"] for x in e.vault.entries(7) if x["kind"] == "list")
    assert e.post("/api/mapedit/x/restore", {"map_id": 7, "name": list_name, "confirm": "Ground"})[0] == 400


def test_a_class_x_edit_seals_older_edits_from_undo(tmp_path):
    """A restore (or any class X op) replaces the map: an older edit's inverse was taken from the old map."""
    e = Env(tmp_path, destructive=True)
    e.post("/api/mapedit/map/rotate", {"map_id": 8, "rotation": 270})
    e.new_upload_of_9()
    e.post("/api/mapvault/backup", {"map_id": 7})
    old = e.vault.arrivals[-1][2]
    e.ctx.props[(6, 14)] = 0
    assert e.post("/api/mapedit/x/restore", {"map_id": 7, "name": old, "confirm": "Ground"})[0] == 200
    calls = len(e.ctx.robot_calls())
    status, body, _ = e.post("/api/mapedit/undo", {})
    assert status == 409 and len(e.ctx.robot_calls()) == calls, body
    listing = e.get("/api/mapedit/edits")[1]["edits"]
    assert [(x["kind"], x["undone"], x["sealed"]) for x in listing] == [("rotate_map", False, True)]


@pytest.mark.parametrize("props, live, why", [
    ({(3, 2): 2}, None, "dock"),
    ({(4, 7): 1}, None, "task"),
    ({(4, 1): 2}, None, "task"),
    ({(6, 11): 2}, None, "restore"),
    ({(6, 14): 2}, None, "backup"),
    ({(4, 7): None}, None, "read"),
    ({}, {"suw": 5}, "temporary"),
    ({}, "none", "live map"),
])
def test_class_x_preconditions_from_a_fresh_read(tmp_path, props, live, why):
    p = {**DOCKED, **props}
    p = {k: v for k, v in p.items() if v is not None}
    e = Env(tmp_path, destructive=True, props=p, live_tail=live if isinstance(live, dict) else None)
    if live == "none":
        e.live = None
    status, body, _ = e.post(*X[0])
    assert status == 409 and why in body["error"], body
    assert e.ctx.robot_calls() == [] and e.guard._tickets == {}


def test_confirmation_must_match_the_name_the_server_reads(tmp_path):
    e = Env(tmp_path, destructive=True)
    for path, body in X:
        status, reply, _ = e.post(path, {**body, "confirm": body["confirm"] + "x"})
        assert status == 400 and "confirm" in reply["error"], path
    assert e.ctx.sent == [] and e.guard._tickets == {}


def test_delete_needs_multi_floor_on_and_temp_needs_a_temporary_map(tmp_path):
    e = Env(tmp_path, destructive=True, props={**DOCKED, (6, 7): 0})
    status, body, _ = e.post(*X[2])
    assert status == 409 and "multi-floor" in body["error"] and e.ctx.robot_calls() == []
    e = Env(tmp_path / "t", destructive=True)
    status, body, _ = e.post("/api/mapedit/x/temp", {"action": "save", "confirm": "temporary map"})
    assert status == 409 and "temporary" in body["error"]


def test_failed_backup_refuses_except_merge_split_override(tmp_path):
    e = Env(tmp_path, destructive=True, backup_works=False)
    status, body, _ = e.post(*X[2])
    assert status == 409 and "backup" in body["error"]
    assert [c[1]["aiid"] for c in e.ctx.robot_calls()] == [3]
    assert e.post("/api/mapedit/x/delete", {**X[2][1], "no_backup": True})[0] == 400
    e = Env(tmp_path / "m", destructive=True, backup_works=False)
    status, body, _ = e.post("/api/mapedit/x/merge", {**X[0][1], "no_backup": True})
    assert status == 200 and edit_value(e.ctx.robot_calls()[-1]) == {"msr": [2, 3], "mapid": 7}
    assert body["backup"] is None
    assert [c[1].get("aiid") for c in e.ctx.robot_calls()] == [3, 2]  # tried; the override forgives the failure


def test_ticket_kinds_match_the_guard(tmp_path):
    assert set(mapedit.X_KINDS.values()) <= set(guard.TICKET_KINDS)


def test_robot_refusal_is_502_and_never_counts(tmp_path):
    e = Env(tmp_path)
    e.ctx.code = -3
    status, body, _ = e.post("/api/mapedit/room/hidden", {"map_id": 7, "room": 3, "hidden": True})
    assert status == 502 and "-3" in body["error"]
    assert e.get("/api/mapedit/edits")[1]["edits"] == []  # the refused edit is void, not on the undo stack
    assert e.post("/api/mapedit/undo", {})[0] == 409
    e.ctx.code = 0
    assert e.post("/api/mapedit/room/hidden", {"map_id": 7, "room": 3, "hidden": True})[0] == 200  # no /9 gate
    e.ctx.code = -3
    assert e.post("/api/mapedit/undo", {})[0] == 502
    assert [x["undone"] for x in e.get("/api/mapedit/edits")[1]["edits"]] == [False]
    e = Env(tmp_path / "x", destructive=True)
    e.post("/api/mapvault/backup", {"map_id": 7})
    old = e.vault.arrivals[-1][2]
    e.ctx.code = -1
    status, body, _ = e.post("/api/mapedit/x/restore", {"map_id": 7, "name": old, "confirm": "Ground"})
    assert status == 502  # Q1 must not read a refused 6.10 as a pass


def test_rate_limited_edit_is_void(tmp_path):
    e = Env(tmp_path)

    async def limited(method, params, key=None, period=1.0):
        raise mapedit_ratelimited("action: rate limit")
    e.ctx.call = limited
    with pytest.raises(mapedit_ratelimited):
        e.post("/api/mapedit/room/hidden", {"map_id": 7, "room": 3, "hidden": True})
    assert e.get("/api/mapedit/edits")[1]["edits"] == []


def test_preflight_runs_again_after_the_backup(tmp_path):
    e = Env(tmp_path, destructive=True)
    assert e.post(*X[0])[0] == 200
    reads = [p for m, p in e.ctx.sent if m == "get_properties" and len(p) > 1]
    assert len(reads) == 2


# ---- audit 05/12 ----

def test_rooms_journal_lines_do_not_break_undo(tmp_path):
    e = Env(tmp_path)
    e.post("/api/mapedit/room/hidden", {"map_id": 7, "room": 3, "hidden": True})
    with open(e.store.root / "map_edits.jsonl", "a") as f:  # a rooms.py (F6) line: no id
        f.write(json.dumps({"time": 1, "kind": "order", "payload": {}, "inverse": {}}) + "\n")
    e.new_upload_of_9()
    status, body, _ = e.post("/api/mapedit/undo", {})
    assert status == 200, body
    assert edit_value(e.ctx.robot_calls()[-1]) == {"delsr": [], "mapid": 7}


def test_x_ticket_revoked_when_the_call_fails(tmp_path):
    e = Env(tmp_path, destructive=True)
    real = e.ctx.call

    async def failing(method, params, key=None, period=1.0):
        if method == "action" and (params["siid"], params["aiid"]) == (6, 2):
            raise TimeoutError
        return await real(method, params, key, period)
    e.ctx.call = failing
    with pytest.raises(TimeoutError):
        e.post(*X[0])
    with pytest.raises(Denied, match="R14"):  # the ticket did not survive the failed call
        run(real("action", mapedit.edit_params(mapedit.merge(7, 2, 3))))


# ---- PLAN3 B2: out piid 6 > 0 is a refusal even with code 0 ----------------------------------------------------

def test_refused_edit_is_502_and_leaves_no_journal_entry(tmp_path):
    e = Env(tmp_path)
    e.ctx.out = [{"piid": 6, "value": 2}]
    status, body, _ = e.post("/api/mapedit/room/hidden", {"map_id": 7, "room": 3, "hidden": True})
    assert status == 502 and "refused" in body["error"]
    assert e.get("/api/mapedit/edits")[1]["edits"] == []  # journaled before the send, voided after
    assert e.post("/api/mapedit/undo", {})[0] == 409
    e.ctx.out = [{"piid": 6, "value": 0}]
    assert e.post("/api/mapedit/room/hidden", {"map_id": 7, "room": 3, "hidden": True})[0] == 200
    e.ctx.out = [{"piid": 6, "value": 1}]
    assert e.post("/api/mapedit/undo", {})[0] == 502  # a refused undo is not marked done
    assert [x["undone"] for x in e.get("/api/mapedit/edits")[1]["edits"]] == [False]


def test_unconfirmed_edit_reply_is_accepted(tmp_path, caplog):
    caplog.set_level("INFO")
    e = Env(tmp_path)
    e.ctx.out = []
    assert e.post("/api/mapedit/room/hidden", {"map_id": 7, "room": 3, "hidden": True})[0] == 200
    assert "map edit reply unconfirmed" in caplog.messages


def test_refused_class_x_edit_writes_no_barrier(tmp_path):
    e = Env(tmp_path, destructive=True)
    e.ctx.out = [{"piid": 6, "value": 3}]
    assert e.post(*X[0])[0] == 502
    assert not any("barrier" in r for r in e.edits())


def test_mapping_reply_keeps_the_code_only_check(tmp_path):
    e = Env(tmp_path, destructive=True)
    e.ctx.out = [{"piid": 6, "value": 3}]  # a refusal on a 6/2 reply; the 4/1 reply is checked by code only
    status, _, _ = e.post("/api/mapedit/x/mapping", {"mode": "fast", "confirm": "Ground"})
    assert status == 200
