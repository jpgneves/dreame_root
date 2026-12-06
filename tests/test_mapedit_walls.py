"""Walls and doors (the app's WallEditPage): decode of walls_info, the move-wall route, its inverse and undo.

Every map, room and coordinate is built here by code; the real guard checks every call (test_mapedit.Ctx).
"""
import copy

import pytest

from mova_local import mapdata, mapedit
from test_mapedit import TAIL, edit_value
from test_mapedit_p3 import env


def wall(x0, y0, x1, y1, **moved):
    w = {"type": 0, "beg_pt_x": x0, "beg_pt_y": y0, "end_pt_x": x1, "end_pt_y": y1, "normal_x": 0.0, "normal_y": 1.0}
    return {**w, **{"_" + k: v for k, v in moved.items()}}


def door(x0, y0, x1, y1):
    return {"door_type": 0, "door_id": 1, "nei_door_id": 2, "door_status": 0,
            "beg_pt_x": x0, "beg_pt_y": y0, "end_pt_x": x1, "end_pt_y": y1}


# rooms 1 and 2 side by side, sharing the wall x = 3000 (stored in opposite directions), a door on it; room 3 above
# room 1 (shares nothing exactly with it)
WALLS_INFO = {"version_flag": 1, "storeys": [{
    "rooms": [{"room_id": 1, "floor_type": 0, "walls": [wall(0, 0, 3000, 0), wall(3000, 0, 3000, 2000),
                                                        wall(3000, 2000, 0, 2000), wall(0, 2000, 0, 0)]},
              {"room_id": 2, "floor_type": 0, "walls": [wall(3000, 0, 6000, 0), wall(6000, 0, 6000, 2000),
                                                        wall(6000, 2000, 3000, 2000), wall(3000, 2000, 3000, 0)]},
              {"room_id": 3, "floor_type": 0, "walls": [wall(0, 2100, 2000, 2100), wall(2000, 2100, 2000, 4000),
                                                        wall(2000, 4000, 0, 4000), wall(0, 4000, 0, 2100)]}],
    "doors": [door(3000, 800, 3000, 1600), door(1000, 2000, 1800, 2000)]}]}
FP_TAIL = {**TAIL, "walls_info": WALLS_INFO}
SHARED = [3000, 0, 3000, 2000]


def post(e, **body):
    return e.post("/api/mapedit/floor_plan/wall", {"map_id": 7, **body})


# ---- decode --------------------------------------------------------------------------------------------------

def test_floor_plan_decodes_rooms_walls_and_doors_in_tail_order():
    fp = mapdata.decode({"walls_info": WALLS_INFO})["floor_plan"]
    assert [r["id"] for r in fp["rooms"]] == [1, 2, 3] and len(fp["doors"]) == 2
    w = fp["rooms"][1]["walls"][3]
    assert w == {"x0": 3000, "y0": 2000, "x1": 3000, "y1": 0, "orig": [3000, 2000, 3000, 0],
                 "raw": WALLS_INFO["storeys"][0]["rooms"][1]["walls"][3]}
    assert fp["doors"][0]["orig"] == [3000, 800, 3000, 1600]
    assert mapdata.decode({"walls_info": WALLS_INFO})["raw"]["walls_info"] == WALLS_INFO


def test_floor_plan_uses_the_moved_coords_and_keeps_the_stored_ones():
    info = copy.deepcopy(WALLS_INFO)
    info["storeys"][0]["rooms"][0]["walls"][1] = wall(3000, 0, 3000, 2000, beg_pt_x=3500, beg_pt_y=0,
                                                      end_pt_x=3500, end_pt_y=2000)
    w = mapdata.decode({"walls_info": info})["floor_plan"]["rooms"][0]["walls"][1]
    assert (w["x0"], w["y0"], w["x1"], w["y1"]) == (3500, 0, 3500, 2000) and w["orig"] == SHARED


def test_floor_plan_reads_the_fix_version_1_lists():
    info = {"fixVersion": 1, "version_flag": 3, "storeys": [{
        "r": [{"i": 4, "f": 0, "w": [[0, 0, 0, 100, 0, 0.0, 1.0], [0, 100, 0, 100, 50, 1.0, 0.0, 120, 0, 120, 50]]}],
        "d": [[0, 9, 0, 10, 0, 20, 0], [0, 8, 0, 10, 5, 20, 5, 10, 7, 20, 7]]}]}
    fp = mapdata.decode({"walls_info": info})["floor_plan"]
    assert fp["rooms"][0]["id"] == 4
    assert [(w["orig"], w["x0"], w["y1"]) for w in fp["rooms"][0]["walls"]] == [
        ([0, 0, 100, 0], 0, 0), ([100, 0, 100, 50], 120, 50)]
    assert [(d["orig"], d["y0"]) for d in fp["doors"]] == [([10, 0, 20, 0], 0), ([10, 5, 20, 5], 7)]


@pytest.mark.parametrize("info", [
    None, [], {}, {"storeys": []}, {"storeys": [{"rooms": []}]}, {"storeys": [{"rooms": [{"room_id": 1}], "doors": []}]},
    {"storeys": [{"rooms": [{"room_id": 1, "walls": [{"beg_pt_x": 1}]}], "doors": []}]},
    {"storeys": [{"rooms": [{"room_id": "1", "walls": []}], "doors": []}]},
    {"storeys": [{"rooms": [], "doors": [{**door(0, 0, 1, 0), "_beg_pt_x": 5}]}]},  # half-moved: unreadable
    {"storeys": [{"rooms": [{"room_id": 1, "walls": [wall(0, 0, True, 0)]}], "doors": []}]},
])
def test_floor_plan_is_none_when_any_part_is_unreadable(info):
    assert mapdata.decode({"walls_info": info})["floor_plan"] is None


def test_floor_plan_absent_is_none_and_empty_lists_are_kept():
    assert mapdata.decode({})["floor_plan"] is None and mapdata.decode(None)["floor_plan"] is None
    assert mapdata.decode({"walls_info": {"storeys": [{"rooms": [], "doors": []}]}})["floor_plan"] == {
        "rooms": [], "doors": []}


# ---- the move (pure) -------------------------------------------------------------------------------------------

def model(info=WALLS_INFO, hidden=()):
    return mapdata.decode({"walls_info": info, "delsr": list(hidden)})


def test_move_a_shared_wall_moves_it_in_both_rooms_with_its_neighbours_and_door():
    payload, inverse = mapedit.move_wall(model(), 1, SHARED, 3500)
    assert payload == {"wallInfoV3": [
        {"i": 1, "w": [[0, 0, 3000, 0, 0, 0, 3500, 0], [3000, 0, 3000, 2000, 3500, 0, 3500, 2000],
                       [3000, 2000, 0, 2000, 3500, 2000, 0, 2000]]},
        {"i": 2, "w": [[3000, 0, 6000, 0, 3500, 0, 6000, 0], [6000, 2000, 3000, 2000, 6000, 2000, 3500, 2000],
                       [3000, 2000, 3000, 0, 3500, 2000, 3500, 0]]}],
        "doorInfoV3": [[3000, 800, 3000, 1600, 3500, 800, 3500, 1600]]}
    assert inverse == {"wallInfoV3": [{"i": r["i"], "w": [i[:4] * 2 for i in r["w"]]} for r in payload["wallInfoV3"]],
                       "doorInfoV3": [[3000, 800, 3000, 1600] * 2]}


def test_move_from_a_moved_position_sends_the_stored_coords_first_and_undoes_to_the_moved_ones():
    m = model()
    payload, _ = mapedit.move_wall(m, 2, [3000, 2000, 3000, 0], 3500)
    info = copy.deepcopy(WALLS_INFO)  # the robot's read-back [inferred form]: `_` keys on the moved items
    for r in payload["wallInfoV3"]:
        room = next(x for x in info["storeys"][0]["rooms"] if x["room_id"] == r["i"])
        for item in r["w"]:
            w = next(w for w in room["walls"] if [w[k] for k in mapdata._PT] == item[:4])
            w.update({"_" + k: v for k, v in zip(mapdata._PT, item[4:])})
    payload2, inverse2 = mapedit.move_wall(model(info), 1, SHARED, 3600)
    assert payload2["wallInfoV3"][0]["w"][1] == [3000, 0, 3000, 2000, 3600, 0, 3600, 2000]
    assert inverse2["wallInfoV3"][0]["w"][1] == [3000, 0, 3000, 2000, 3500, 0, 3500, 2000]


def test_a_horizontal_wall_moves_in_y_and_the_door_on_it_too():
    payload, _ = mapedit.move_wall(model(), 1, [3000, 2000, 0, 2000], 1900)  # stops: room 1's floor (0) below
    assert payload["wallInfoV3"] == [{"i": 1, "w": [[3000, 0, 3000, 2000, 3000, 0, 3000, 1900],
                                                    [3000, 2000, 0, 2000, 3000, 1900, 0, 1900],
                                                    [0, 2000, 0, 0, 0, 1900, 0, 0]]}]
    assert payload["doorInfoV3"] == [[1000, 2000, 1800, 2000, 1000, 1900, 1800, 1900]]


@pytest.mark.parametrize("room, w, position, why", [
    (1, SHARED, 6100, "from 0 to 6000"),       # past the next parallel wall
    (1, SHARED, -100, "from 0 to 6000"),
    (1, [3000, 2000, 0, 2000], 2200, "from 0 to 2100"),  # room 3's floor at 2100 is the stop above
    (1, SHARED, 3050, "100 mm steps"),
    (1, SHARED, 3000, "already there"),
    (1, SHARED, "3500", "an int"),
    (1, SHARED, True, "an int"),
    (2, SHARED, 3500, "not in this room"),     # room 2 stores it the other way round
    (9, SHARED, 3500, "not on the floor plan"),
    (True, SHARED, 3500, "not on the floor plan"),
    (1, [3000, 0, 3000], 3500, "4 stored"),
    (1, [3000, 0, 3000, 2000.0], 3500, "4 stored"),
])
def test_move_limits_and_bad_values_are_refused(room, w, position, why):
    with pytest.raises(mapedit.Refused) as e:
        mapedit.move_wall(model(), room, w, position)
    assert e.value.status == 400 and why in e.value.error


def test_a_lone_wall_reaches_5000_mm_from_where_it_was_stored():
    info = {"storeys": [{"rooms": [{"room_id": 1, "walls": [wall(0, 0, 1000, 0), wall(1000, 0, 1000, 1000),
                                                             wall(1000, 1000, 0, 1000), wall(0, 1000, 0, 0)]}],
                         "doors": []}]}
    assert mapedit.move_wall(model(info), 1, [1000, 0, 1000, 1000], 6000)[0]["wallInfoV3"]
    with pytest.raises(mapedit.Refused):
        mapedit.move_wall(model(info), 1, [1000, 0, 1000, 1000], 6100)
    assert mapedit.move_wall(model(info), 1, [1000, 0, 1000, 1000], 0)[0]["wallInfoV3"]  # onto the stop itself


def test_hidden_rooms_are_refused_and_their_copy_is_not_moved():
    with pytest.raises(mapedit.Refused):
        mapedit.move_wall(model(hidden=[1]), 1, SHARED, 3500)
    payload, _ = mapedit.move_wall(model(hidden=[1]), 2, [3000, 2000, 3000, 0], 3500)
    assert [r["i"] for r in payload["wallInfoV3"]] == [2]


def test_no_floor_plan_is_409():
    with pytest.raises(mapedit.Refused) as e:
        mapedit.move_wall(mapdata.decode({}), 1, SHARED, 3500)
    assert e.value.status == 409


# ---- the route, the guard and undo -----------------------------------------------------------------------------

def test_route_sends_6_2_through_the_guard_journals_the_inverse_and_undo_sends_it(tmp_path):
    e = env(tmp_path, tail=FP_TAIL)
    status, body = post(e, room=1, wall=SHARED, position=3500)[:2]
    assert status == 200, body
    method, params = e.ctx.robot_calls()[-1]
    assert method == "action" and (params["siid"], params["aiid"], params["in"][0]["piid"]) == (6, 2, 4)
    sent = edit_value(e.ctx.robot_calls()[-1])
    assert set(sent) == {"wallInfoV3", "doorInfoV3"} and "mapid" not in sent
    rec = e.edits()[-1]
    assert rec["kind"] == "move_wall" and rec["sent"] == sent and rec["inverse"]["doorInfoV3"] == [
        [3000, 800, 3000, 1600] * 2]
    e.new_upload_of_9()
    assert e.post("/api/mapedit/undo", {})[0] == 200
    assert edit_value(e.ctx.robot_calls()[-1]) == rec["inverse"]


@pytest.mark.parametrize("body", [
    {"room": 1, "wall": SHARED}, {"room": 1, "wall": SHARED, "position": 3500, "door": 1},
    {"room": 1, "wall": SHARED, "position": 3550}])
def test_route_bad_bodies_send_nothing(tmp_path, body):
    e = env(tmp_path, tail=FP_TAIL)
    assert post(e, **body)[0] == 400 and e.ctx.robot_calls() == []


def test_route_refuses_a_map_without_walls_info(tmp_path):
    e = env(tmp_path)  # P3 tail: no walls_info
    assert post(e, room=1, wall=SHARED, position=3500)[0] == 409 and e.ctx.robot_calls() == []


def test_route_refuses_while_a_task_is_open(tmp_path, monkeypatch):
    e = env(tmp_path, tail=FP_TAIL)
    monkeypatch.setattr(mapedit.entities, "task_open", lambda c: True)
    assert post(e, room=1, wall=SHARED, position=3500)[0] == 409 and e.ctx.robot_calls() == []


def test_a_refused_move_is_voided_and_not_undoable(tmp_path):
    e = env(tmp_path, tail=FP_TAIL)
    e.ctx.out = [{"piid": 6, "value": 1}]
    assert post(e, room=1, wall=SHARED, position=3500)[0] == 502
    assert e.post("/api/mapedit/undo", {})[0] == 409


def test_reset_sends_every_moved_wall_and_door_back_to_its_stored_coords():
    info = copy.deepcopy(WALLS_INFO)
    rooms = info["storeys"][0]["rooms"]
    rooms[0]["walls"][1].update({"_beg_pt_x": 3500, "_beg_pt_y": 0, "_end_pt_x": 3500, "_end_pt_y": 2000})
    info["storeys"][0]["doors"][0].update({"_beg_pt_x": 3500, "_beg_pt_y": 800, "_end_pt_x": 3500, "_end_pt_y": 1600})
    m = model(info)
    assert [w["orig"] for r in m["floor_plan"]["rooms"] for w in r["walls"]
            if [w["x0"], w["y0"], w["x1"], w["y1"]] != w["orig"]] == [SHARED]  # the fixture reads as one moved wall
    payload, inverse = mapedit.reset_walls(m)
    assert payload == {"wallInfoV3": [{"i": 1, "w": [SHARED + SHARED]}],
                       "doorInfoV3": [[3000, 800, 3000, 1600, 3000, 800, 3000, 1600]]}
    assert inverse == {"wallInfoV3": [{"i": 1, "w": [SHARED + [3500, 0, 3500, 2000]]}],
                       "doorInfoV3": [[3000, 800, 3000, 1600, 3500, 800, 3500, 1600]]}
    with pytest.raises(mapedit.Refused) as e:
        mapedit.reset_walls(model())  # nothing moved
    assert e.value.status == 409
    assert mapedit.reset_walls(model(info, hidden=(1,)))[0]["wallInfoV3"] == []  # a hidden room's walls stay
