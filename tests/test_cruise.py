"""PLAN3 slice B: cruise schedules in 8.5 (mova_local/cruise.py). Code-built lists only."""
import base64
import json
import zlib
from types import SimpleNamespace

import pytest
from test_cloud_api import run

from mova_local import cruise
from mova_local import guard as guard_mod
from mova_local.guard import Guard
from mova_local.store import Store


def stored(items):
    """8.5 as the robot keeps it: base64url of zlib of the JSON list (LIVE_FACTS3: "[]" read this way)."""
    return base64.urlsafe_b64encode(zlib.compress(json.dumps(items).encode())).decode()


def one(text):
    return json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))


A = {"id": "1", "enable": 1, "mapId": 7, "hour": "08:00", "week": "0111110", "loop": 1, "spoint": [],
     "tpoint": [[10, 20, 0, 1]]}
B = {**A, "id": "3", "enable": 0, "week": "0000000", "loop": 0}


class FakeCtx:
    """8.5 reads answer from `states` in order (the last one repeats); writes and deletes answer `code`."""

    def __init__(self, *states, code=0, guard=None):
        self.states, self.code, self.guard, self.calls = list(states), code, guard, []

    async def call(self, method, params, key=None, period=1.0):
        if self.guard is not None:
            params = self.guard.check(method, params, guard_mod.INTERNAL)
        self.calls.append((method, params, key, period))
        if method == "get_properties":
            value = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            return [{"siid": 8, "piid": 5, "code": 0, "value": value}]
        if method == "set_properties":
            return [{"siid": 8, "piid": 5, "code": self.code}]
        return {"code": self.code}

    def writes(self):
        return [(m, p, k, t) for m, p, k, t in self.calls if m != "get_properties"]


@pytest.fixture
def prov():
    return cruise.Cruise(map_id=lambda: 7)


def do(p, ctx, path, body=None, method="POST"):
    h, peer = p.routes[(method, path)]
    assert peer == "ha"
    return run(h(ctx, SimpleNamespace(query=""), body))


BODY = {"time": "08:00", "days": [1, 2, 3, 4, 5], "enabled": True, "points": [[10, 20]]}


def test_codec():
    assert cruise.decode(stored([])) == [] and cruise.decode(stored([A, B])) == [A, B]
    assert cruise.decode(stored([A]).rstrip("=")) == [A]  # padding is optional on read
    for junk in (None, "", "!!", base64.urlsafe_b64encode(b"not zlib").decode(), stored({"a": 1}), 5):
        assert cruise.decode(junk) is None, junk
    assert one(cruise.encode(A)) == A and "=" not in cruise.encode(A) and "+" not in cruise.encode(A)
    assert cruise.encode(A) == base64.urlsafe_b64encode(json.dumps(A, separators=(",", ":")).encode()).decode() \
        .rstrip("=")


def test_list(prov):
    status, body, _ = do(prov, FakeCtx(stored([A, B])), "/api/cruise", method="GET")
    assert status == 200 and body["tasks"] == [A, B] and (body["max_tasks"], body["max_points"]) == (10, 20)
    assert do(prov, FakeCtx("??"), "/api/cruise", method="GET")[0] == 409


def test_create_is_one_uncompressed_item_with_the_next_id(prov):
    ctx = FakeCtx(stored([A, B]), stored([A, B, {**A, "id": "4"}]))
    status, body, _ = do(prov, ctx, "/api/cruise/create", {**BODY, "points": [[10, 20], [-30, 40]]})
    assert status == 200 and body["id"] == 4 and body["ids"] == [1, 3, 4]
    ((method, params, key, period),) = ctx.writes()
    assert (method, key, period) == ("set_properties", cruise.WRITE_KEY, 2.0)
    (p,) = params
    assert (p["siid"], p["piid"]) == (8, 5)
    assert one(p["value"]) == {"id": "4", "enable": 1, "mapId": 7, "hour": "08:00", "week": "0111110", "loop": 1,
                               "spoint": [], "tpoint": [[10, 20, 0, 1], [-30, 40, 0, 1]]}


def test_create_once_disabled_and_first_id(prov):
    ctx = FakeCtx(stored([]), stored([{**A, "id": "1"}]))
    status, body, _ = do(prov, ctx, "/api/cruise/create", {**BODY, "days": [], "enabled": False})
    assert status == 200
    item = one(ctx.writes()[0][1][0]["value"])
    assert (item["id"], item["enable"], item["week"], item["loop"]) == ("1", 0, "0000000", 0)


def test_create_refusals(prov):
    full = stored([{**A, "id": str(i)} for i in range(1, 11)])
    assert do(prov, FakeCtx(full), "/api/cruise/create", BODY)[0] == 409
    assert do(prov, FakeCtx("??"), "/api/cruise/create", BODY)[0] == 409
    assert do(cruise.Cruise(), FakeCtx(stored([])), "/api/cruise/create", BODY)[0] == 409  # no selected map


@pytest.mark.parametrize("body", [
    {**BODY, "points": []}, {**BODY, "points": [[1, 2]] * 21}, {**BODY, "points": [[1, 2, 3]]},
    {**BODY, "points": [[1, True]]}, {**BODY, "points": [[1, 40000]]}, {**BODY, "points": [[1.0, 2]]},
    {**BODY, "time": "24:00"}, {**BODY, "days": [7]}, {**BODY, "days": [1, 1]}, {**BODY, "enabled": 1},
    {k: v for k, v in BODY.items() if k != "points"}, {**BODY, "x": 1},
])
def test_create_bad_bodies(prov, body):
    ctx = FakeCtx(stored([]))
    assert do(prov, ctx, "/api/cruise/create", body)[0] == 400 and ctx.calls == []


def test_toggle_sends_the_same_item_with_enable_flipped(prov):
    ctx = FakeCtx(stored([A, B]), stored([{**A, "enable": 0}, B]))
    status, body, _ = do(prov, ctx, "/api/cruise/enable", {"id": 1, "enabled": False})
    assert status == 200
    assert one(ctx.writes()[0][1][0]["value"]) == {**A, "enable": 0}
    flipped = {k: B[k] for k in reversed(list(B))}  # the robot's key order is not ours: still echoed
    ctx = FakeCtx(stored([A, flipped]), stored([A, {**flipped, "enable": 1}]))
    assert do(prov, ctx, "/api/cruise/enable", {"id": 3, "enabled": True})[0] == 200
    assert one(ctx.writes()[0][1][0]["value"]) == {**B, "enable": 1}
    ctx = FakeCtx(stored([A, {**B, "extra": 1}]))
    assert do(prov, ctx, "/api/cruise/enable", {"id": 3, "enabled": True})[0] == 409  # unknown key: not echoed
    assert do(prov, ctx, "/api/cruise/enable", {"id": 9, "enabled": True})[0] == 404
    assert do(prov, ctx, "/api/cruise/enable", {"id": 1, "enabled": "no"})[0] == 400
    assert ctx.writes() == []


def test_delete_is_8_2_with_the_id_string(prov):
    ctx = FakeCtx(stored([A, B]), stored([A]))
    status, body, _ = do(prov, ctx, "/api/cruise/delete", {"id": 3})
    assert status == 200 and body["ids"] == [1]
    ((method, params, key, period),) = ctx.writes()
    assert (method, params, key, period) == ("action", {"siid": 8, "aiid": 2, "in": [{"piid": 3, "value": "3"}]},
                                             cruise.WRITE_KEY, 2.0)
    assert do(prov, FakeCtx(stored([A])), "/api/cruise/delete", {"id": 3})[0] == 404


def test_ids_that_are_not_digit_strings_block_every_write(prov):
    ctx = FakeCtx(stored([A, {**B, "id": 3}]))
    assert do(prov, ctx, "/api/cruise", method="GET")[0] == 200  # reading still works
    for path, body in (("/api/cruise/create", BODY), ("/api/cruise/enable", {"id": 1, "enabled": False}),
                       ("/api/cruise/delete", {"id": 1})):
        assert do(prov, ctx, path, body)[0] == 409, path
    assert ctx.writes() == []


def test_read_back_problems_are_502_with_the_list_before(prov):
    before = stored([A, B])
    ctx = FakeCtx(before, stored([{**A, "id": "4"}]))  # B lost, and the new item has id 4 but A is gone too
    status, body, _ = do(prov, ctx, "/api/cruise/create", BODY)
    assert status == 502 and body["lost"] == [1, 3] and body["before"] == before
    ctx = FakeCtx(before, before)  # the robot said yes but kept nothing
    status, body, _ = do(prov, ctx, "/api/cruise/create", BODY)
    assert status == 502 and "missing" in body["error"]
    ctx = FakeCtx(before, before)
    status, body, _ = do(prov, ctx, "/api/cruise/delete", {"id": 3})
    assert status == 502 and "still" in body["error"]
    ctx = FakeCtx(before, code=-1)
    assert do(prov, ctx, "/api/cruise/delete", {"id": 3})[0] == 502


def test_through_the_real_guard(tmp_path):
    g = Guard(Store(tmp_path))
    p = cruise.Cruise(map_id=lambda: 7)
    ctx = FakeCtx(stored([A]), stored([A, {**A, "id": "2"}]), guard=g)
    assert do(p, ctx, "/api/cruise/create", BODY)[0] == 200
    ctx = FakeCtx(stored([A]), stored([]), guard=g)
    assert do(p, ctx, "/api/cruise/delete", {"id": 1})[0] == 200
