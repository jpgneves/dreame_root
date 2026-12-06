"""PLAN3 slice F: furniture edits on a saved map that carries `funiture_info` (mapfurniture_v2, report furniture.md).

Every map, row and coordinate is built here by code; the real guard checks every call (test_mapedit.Ctx).
Row shapes follow the live robot: fids repeat (all 0), robot rows are editType 1, x/y/angle/scale and slots 8/10/11
are floats, w/h ints.
"""
import json

import pytest

from mova_local import frames, mapedit
from test_mapedit import TAIL, Env, edit_value, frame

# 16 slots as the robot stores them: [fid, type, room, w, h, 0, x, y, 0, angle, 0, 0, scale, editType, cur, inHide]
PLANT = [0, 22, 1, 300, 300, 0, 1000.5, 1000.25, 0.0, 90.0, 0.0, 0.0, 1.0, 1, 0, 0]
BED = [0, 2, 2, 2000, 1500, 0, 3000.0, -2000.0, 0.0, 270.0, 0.0, 0.0, 1.0, 1, 0, 0]  # 270: w and h swapped
ODD = [0, 27, 0, 100, 60, 0, 50.0, 50.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1, 0, 0]  # a type the app never shows: echoed
STAND = [2, 7, 3, 500, 400, 0, -500, 700, 0, 0, 0, 0, 1, 0, 1, 1]  # an editType-0 row (the app's "unchanged")
ROWS = [PLANT, BED, ODD, STAND]


def echo(row, edit=None, cur=None):
    return row[:13] + [row[13] if edit is None else edit, row[14] if cur is None else cur]


def doc(rows=ROWS):
    tail = {**TAIL, "funiture_info": rows} if rows is not None else TAIL
    return json.dumps({"curr_id": 7, "mapstr": [
        {"map": frames.encode(frame(7, tail)), "name": "Ground", "angle": 0, "mapobj": "o1"},
        {"map": frames.encode(frame(8, {"seg_inf": {"1": {"type": 1}}})), "name": "Upstairs", "angle": 90}]})


def env(tmp_path, rows=ROWS, **kw):
    e = Env(tmp_path, **kw)
    e.file.write_text(doc(rows))
    return e


def post(e, read=ROWS, **body):
    if read is not None:
        body["read"] = read
    return e.post("/api/mapedit/furniture", {"map_id": 7, **body})


def sent(e):
    return edit_value(e.ctx.robot_calls()[-1])["mapfurniture_v2"]


def reupload(e, rows):
    """The robot uploads /9 again with these rows (a new stat key) and the stale-/9 wait is over."""
    e.n += 1
    e.file.write_text(doc(rows) + " " * e.n)
    e.p._clock = (lambda t: lambda: t)(e.p._clock() + mapedit.STALE_AFTER + 1)


def undo(e):
    return e.post("/api/mapedit/undo", {})


def test_repeated_fids_are_editable_and_unchanged_rows_echo_slots_0_to_14(tmp_path):
    e = env(tmp_path)
    status, body, _ = post(e, read=None, add=[{"type": 22, "x": 500, "y": -600},
                                              {"type": 7, "x": 0, "y": 0, "angle": 90}])
    assert status == 200, body
    plant = [1, 22, 0, 300, 300, 0, 500, -600, 0, 0, 0, 0, 1]  # fid 1: the smallest no row uses (0 and 2 are)
    stand = [3, 7, 0, 400, 500, 0, 0, 0, 0, 90, 0, 0, 1]  # 90°: catalogue w and h swapped
    assert sent(e) == [echo(r) for r in ROWS] + [plant + [1, 1], stand + [1, 1]]
    assert [type(v) for v in sent(e)[0]] == [type(v) for v in PLANT[:15]]  # floats stay floats
    assert "mapid" not in edit_value(e.ctx.robot_calls()[-1])
    rec = e.edits()[-1]
    assert rec["kind"] == "furniture" and rec["map_id"] == 7
    assert rec["inverse"] == {"read": ROWS, "added": [plant, stand], "removed": [], "moved": []}


def test_move_of_an_edittype_1_row_changes_it_in_place(tmp_path):
    e = env(tmp_path)
    assert post(e, move=[{"id": 1, "x": 3100.0, "y": -2000.0}])[0] == 200  # no angle: the row's 270.0 stays
    moved = BED[:6] + [3100.0, -2000.0] + BED[8:13]
    assert sent(e) == [echo(PLANT), moved + [1, 1], echo(ODD), echo(STAND)]  # no delete copy
    assert type(sent(e)[1][9]) is float
    assert e.edits()[-1]["inverse"]["moved"] == [[BED, moved]]


def test_move_of_an_edittype_0_row_appends_a_delete_copy(tmp_path):
    e = env(tmp_path)
    assert post(e, move=[{"id": 3, "x": -400.5, "y": 700}])[0] == 200  # a fractional x, as the page drags it
    moved = STAND[:6] + [-400.5, 700] + STAND[8:13]
    assert sent(e) == [echo(PLANT), echo(BED), echo(ODD), moved + [1, 1], echo(STAND, 3)]


def test_rotate_swaps_w_and_h_and_resize_keeps_the_limits(tmp_path):
    e = env(tmp_path)
    assert post(e, move=[{"id": 1, "x": 3000.0, "y": -2000.0, "angle": 0}])[0] == 200
    assert sent(e)[1] == [0, 2, 2, 1500, 2000, 0, 3000.0, -2000.0, 0.0, 0, 0.0, 0.0, 1.0, 1, 1]
    reupload(e, ROWS)
    # double bed 1500×2000; at 270° the limits swap: w 1000..4000, h 750..3000
    assert post(e, move=[{"id": 1, "x": 0, "y": 0, "w": 4000, "h": 750}])[0] == 200
    assert sent(e)[1][3:5] == [4000, 750]
    reupload(e, ROWS)
    assert post(e, move=[{"id": 1, "x": 0, "y": 0, "w": 4000, "h": 750, "angle": 180}])[0] == 400
    assert post(e, move=[{"id": 0, "x": 0, "y": 0, "w": 149}])[0] == 400
    assert post(e, move=[{"id": 0, "x": 0, "y": 0, "w": 150, "h": 600}])[0] == 200


def test_remove_keeps_the_row_as_a_delete(tmp_path):
    e = env(tmp_path)
    assert post(e, remove=[3])[0] == 200
    assert sent(e) == [echo(PLANT), echo(BED), echo(ODD), echo(STAND, 3)]  # isCurrentEdit as read


def test_move_and_remove_need_the_list_they_index(tmp_path):
    e = env(tmp_path)
    assert post(e, read=None, remove=[0])[0] == 400
    stale = [BED, PLANT, ODD, STAND]  # same length, other order: index 0 is another row now
    assert post(e, read=stale, remove=[0])[0] == 409
    assert post(e, read=ROWS[:3], add=[{"type": 22, "x": 0, "y": 0}])[0] == 409  # checked whenever given
    assert e.ctx.robot_calls() == []


def test_undo_of_an_add_deletes_the_row_the_robot_kept(tmp_path):
    e = env(tmp_path)
    assert post(e, read=None, add=[{"type": 22, "x": 500, "y": 600}])[0] == 200
    calls = len(e.ctx.robot_calls())
    assert undo(e)[0] == 409 and len(e.ctx.robot_calls()) == calls  # /9 not uploaded again yet
    kept = [1, 22, 4, 300, 300, 0, 500.0, 600.4, 0.0, 0.0, 0.0, 0.0, 1.0, 1, 1, 0]  # room filled, within 1 mm
    reupload(e, [kept] + ROWS)  # the robot may reorder
    assert undo(e)[0] == 200
    assert sent(e) == [echo(kept, 3)] + [echo(r) for r in ROWS]


@pytest.mark.parametrize("kept", [
    [0, 22, 4, 300, 300, 0, 500, 600, 0, 0, 0, 0, 1, 1, 1, 0],  # the robot did not keep fid 1
    [1, 22, 4, 300, 300, 0, 500, 602, 0, 0, 0, 0, 1, 1, 1, 0],  # 2 mm off
    [1, 21, 4, 300, 300, 0, 500, 600, 0, 0, 0, 0, 1, 1, 1, 0],  # another type
])
def test_undo_refused_unless_the_robot_holds_what_the_edit_produced(tmp_path, kept):
    e = env(tmp_path)
    assert post(e, read=None, add=[{"type": 22, "x": 500, "y": 600}])[0] == 200
    calls = len(e.ctx.robot_calls())
    reupload(e, ROWS + [kept])
    assert undo(e)[0] == 409 and len(e.ctx.robot_calls()) == calls
    reupload(e, ROWS + [kept, kept])  # an extra row: refused too
    assert undo(e)[0] == 409 and len(e.ctx.robot_calls()) == calls


def test_undo_of_a_remove_brings_the_row_back(tmp_path):
    e = env(tmp_path)
    assert post(e, remove=[1])[0] == 200
    reupload(e, [PLANT, ODD, STAND])  # the robot dropped it
    assert undo(e)[0] == 200
    assert sent(e) == [echo(PLANT), echo(ODD), echo(STAND), BED[:13] + [1, 1]]
    e2 = env(tmp_path / "kept")
    assert post(e2, remove=[1])[0] == 200
    reupload(e2, [PLANT, echo(BED, 3), ODD, STAND])  # the robot kept it as a delete row: flipped in place
    assert undo(e2)[0] == 200
    assert sent(e2) == [echo(PLANT), BED[:13] + [1, 1], echo(ODD), echo(STAND)]


def test_undo_of_a_move_moves_back_by_the_move_rule(tmp_path):
    e = env(tmp_path)
    assert post(e, move=[{"id": 1, "x": 3100.0, "y": -2000.0}])[0] == 200
    now = BED[:6] + [3100.0, -2000.0] + BED[8:13] + [1, 1, 0]
    reupload(e, [PLANT, now, ODD, STAND])
    assert undo(e)[0] == 200
    assert sent(e) == [echo(PLANT), BED[:13] + [1, 1], echo(ODD), echo(STAND)]
    e2 = env(tmp_path / "zero")
    assert post(e2, move=[{"id": 1, "x": 3100.0, "y": -2000.0}])[0] == 200
    reupload(e2, [PLANT, ODD, STAND, now[:13] + [0, 0, 0]])  # stored as editType 0: back + a delete copy
    assert undo(e2)[0] == 200
    assert sent(e2) == [echo(PLANT), echo(ODD), echo(STAND), BED[:13] + [1, 1], now[:13] + [3, 0]]


def test_undo_of_add_move_and_remove_in_one_request(tmp_path):
    e = env(tmp_path)
    assert post(e, add=[{"type": 22, "x": 1000, "y": 1000}], move=[{"id": 3, "x": -400, "y": 700}],
                remove=[0])[0] == 200
    added = [1, 22, 0, 300, 300, 0, 1000, 1000, 0, 0, 0, 0, 1]
    moved = STAND[:6] + [-400, 700] + STAND[8:13]
    # the robot dropped the delete rows, kept the move as editType 1 and filled the room of the plant
    now = [BED, ODD, moved + [1, 0, 0], added[:2] + [5] + added[3:] + [1, 0, 0]]
    reupload(e, now)
    assert undo(e)[0] == 200
    assert sent(e) == [echo(BED), echo(ODD), STAND[:13] + [1, 1], echo(now[3], 3), PLANT[:13] + [1, 1]]


def test_stale_read_names_the_discard_button(tmp_path):
    e = env(tmp_path)
    status, body, _ = post(e, read=[BED, PLANT, ODD, STAND], remove=[0])
    assert status == 409 and '"Discard furniture changes"' in body["error"]


def test_undo_of_a_record_without_the_new_shape_is_409(tmp_path):
    e = env(tmp_path)
    assert post(e, remove=[1])[0] == 200
    rec = e.edits()[-1]
    lines = (e.p.store.root / mapedit.JOURNAL).read_text().splitlines()
    (e.p.store.root / mapedit.JOURNAL).write_text("\n".join(lines[:-1] + [json.dumps(
        {**rec, "inverse": {"mapfurniture_v2": rec["sent"]["mapfurniture_v2"]}})]) + "\n")
    reupload(e, [PLANT, ODD, STAND])
    calls = len(e.ctx.robot_calls())
    assert undo(e)[0] == 409 and len(e.ctx.robot_calls()) == calls


def test_no_funiture_info_is_409_and_v1_is_not_built(tmp_path):
    e = env(tmp_path, rows=None)
    status, body, _ = post(e, read=None, add=[{"type": 22, "x": 0, "y": 0}])
    assert status == 409 and "funiture_info" in body["error"] and e.ctx.robot_calls() == []


@pytest.mark.parametrize("rows", [[PLANT[:14]], [["0"] + PLANT[1:]], [PLANT[:6] + [float("nan")] + PLANT[7:]],
                                  [PLANT[:13] + [5, 0, 0]], "x"])
def test_unreadable_robot_list_is_409(tmp_path, rows):
    e = env(tmp_path, rows=rows)
    assert post(e, read=None, add=[{"type": 22, "x": 0, "y": 0}])[0] == 409 and e.ctx.robot_calls() == []


def test_not_while_a_task_is_open(tmp_path):
    e = env(tmp_path)
    e.ctx.cache[(4, 7)] = (1, 0)
    assert post(e, remove=[0])[0] == 409 and e.ctx.robot_calls() == []


@pytest.mark.parametrize("body", [
    {}, {"add": []}, {"add": [{"type": 26, "x": 0, "y": 0}]}, {"add": [{"type": 27, "x": 0, "y": 0}]},
    {"add": [{"type": True, "x": 0, "y": 0}]}, {"add": [{"type": 22, "x": "0", "y": 0}]},
    {"add": [{"type": 22, "x": True, "y": 0}]}, {"add": [{"type": 22, "x": 1e9, "y": 0}]},
    {"add": [{"type": 22, "x": 0, "y": 0, "angle": 45}]}, {"add": [{"type": 22, "x": 0}]},
    {"add": [{"type": 22, "x": 0, "y": 0, "angle": 90.0}]},
    {"add": [{"type": 22, "x": 0, "y": 0, "room": 1}]}, {"add": [{"type": 22, "x": 0, "y": 0, "w": 601}]},
    {"move": [{"id": 4, "x": 0, "y": 0}]}, {"move": [{"id": 2, "x": 0, "y": 0}]},
    {"move": [{"id": 0, "x": 0, "y": 0}, {"id": 0, "x": 1, "y": 1}]},
    {"move": [{"id": 0, "x": 0, "y": 0}], "remove": [0]}, {"remove": [0, 0]}, {"remove": [2]}, {"remove": ["0"]},
    {"remove": [-1]}, {"remove": [True]}, {"furniture": []}, {"add": [{"type": 22, "x": 0, "y": 0}] * 27},
])
def test_bad_bodies_send_nothing(tmp_path, body):
    e = env(tmp_path)
    assert e.post("/api/mapedit/furniture", {"map_id": 7, "read": ROWS, **body})[0] == 400
    assert e.ctx.robot_calls() == []


def test_a_deleted_row_cannot_be_edited(tmp_path):
    rows = [echo(PLANT, 3) + [0]]
    e = env(tmp_path, rows=rows)
    assert post(e, read=rows, remove=[0])[0] == 400 and e.ctx.robot_calls() == []


def test_thirty_rows_counting_delete_copies(tmp_path):
    rows = [[0, 22, 0, 300, 300, 0, i * 400.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0, 0, 0] for i in range(29)]
    assert post(env(tmp_path / "a", rows=rows), read=None, add=[{"type": 22, "x": 0, "y": 900}])[0] == 200
    assert post(env(tmp_path / "b", rows=rows), read=rows, move=[{"id": 0, "x": 0, "y": 900}])[0] == 200
    assert post(env(tmp_path / "c", rows=rows), read=rows, move=[{"id": 0, "x": 0, "y": 900}],
                add=[{"type": 22, "x": 0, "y": 900}])[0] == 400


def test_robot_refusal_voids_the_edit(tmp_path):
    e = env(tmp_path)
    e.ctx.out = [{"piid": 6, "value": 1}]
    assert post(e, remove=[0])[0] == 502
    assert e.get("/api/mapedit/edits")[1]["edits"] == []


def test_route_is_class_r_for_ha(tmp_path):
    e = env(tmp_path)
    assert e.p.routes[("POST", "/api/mapedit/furniture")][1] == "ha"
