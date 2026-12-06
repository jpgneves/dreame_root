"""Map probe (ENTITIES §11 slice 6): read-only, prints shapes and boxes, never tail values."""
import base64
import json

import pytest

from mova_local import frames, mapprobe
from test_mapimg import A_ID, B_ID, make_frame, seg_inf_default

SECRETS = ["SENTINELVALUE", "SENTINELNAME", "SENTINELPATH", "SENTINELMAPNAME"]


def secret_tail(layout):
    seg = seg_inf_default()
    seg[str(A_ID)]["name"] = base64.b64encode(b"SENTINELNAME").decode()
    tail = {"seg_inf": seg, "secret": "SENTINELVALUE", "tr": "SENTINELPATH", "timestamp_ms": 123456789}
    if layout == "B":
        tail["fsm"] = 1
    if layout == "C":
        tail["saveMapId"] = 77
    return tail


def run(capsys, *argv):
    rc = mapprobe.main(list(argv))
    out = capsys.readouterr()
    return rc, out.out + out.err


def assert_no_values(text):
    for s in SECRETS:
        assert s not in text and base64.b64encode(s.encode()).decode() not in text
    assert "123456789" not in text and "77" not in text


@pytest.mark.parametrize("layout", ["A", "B", "C"])
def test_probe_frame_file(tmp_path, capsys, layout):
    f = tmp_path / "frame.txt"
    f.write_text(frames.encode(make_frame(layout, tail=secret_tail(layout))))
    rc, out = run(capsys, str(f))
    assert rc == 0
    assert_no_values(out)
    assert "map_id=3" in out and "grid=50" in out and "width=9" in out and "height=6" in out
    assert "left=-1000" in out and "top=-500" in out and "frame_type=I" in out
    for key in ("secret", "seg_inf", "tr", "timestamp_ms"):
        assert key in out
    assert "seg_inf subkeys: index, name, nei_id, type" in out
    assert f"layout by tail rules: {layout}" in out
    for lay in "ABC":
        assert f"layout {lay}:" in out
    # the frame's own layout gives the two expected boxes
    section = out.split(f"layout {layout}:")[1].split("layout ")[0]
    assert f"room {A_ID}: x0=-950 y0=-450 x1=-800 y1=-250" in section
    assert f"room {B_ID}: x0=-750 y0=-450 x1=-600 y1=-350" in section
    assert "histogram" in out and "0x00=" in out


def test_probe_histogram_counts(tmp_path, capsys):
    px = bytes([0, 0, 0x80, 5, 5, 5])
    f = tmp_path / "frame.txt"
    f.write_text(frames.encode(make_frame("A", tail={}, width=3, height=2, px=px)))
    rc, out = run(capsys, str(f))
    assert rc == 0 and "0x00=2" in out and "0x80=1" in out and "0x05=3" in out


def test_probe_upload_9(tmp_path, capsys):
    good = frames.encode(make_frame("A", tail=secret_tail("A")))
    doc = {"curr_id": 3, "secretTop": "SENTINELVALUE", "mapstr": [
        {"map": "!!!not a frame", "name": "SENTINELMAPNAME"},
        {"map": good + ",SENTINELVALUE"},
        {"map": good, "name": "SENTINELMAPNAME", "angle": 0},
        "junk",
    ]}
    f = tmp_path / "9"
    f.write_text(json.dumps(doc))
    rc, out = run(capsys, str(f))
    assert rc == 0
    assert_no_values(out)
    assert "top-level keys: curr_id, mapstr, secretTop" in out
    assert "entries: 4" in out
    assert "entry 0: not decodable" in out and "entry 1: not decodable (encrypted)" in out
    assert "entry 3: not an object" in out
    assert "entry 2 keys: angle, map, name" in out
    assert "curr_id matches entry 2 by: header map_id" in out
    assert f"room {A_ID}: x0=-950" in out


def test_probe_curr_id_by_index(tmp_path, capsys):
    good = frames.encode(make_frame("A", tail={}))
    f = tmp_path / "9"
    f.write_text(json.dumps({"curr_id": 0, "mapstr": [{"map": good}]}))
    rc, out = run(capsys, str(f))
    assert rc == 0 and "curr_id matches entry 0 by: index" in out


def test_probe_compares_with_integration_rooms(tmp_path, capsys):
    f = tmp_path / "frame.txt"
    f.write_text(frames.encode(make_frame("A", tail=secret_tail("A"))))
    theirs = {"attributes": {"rooms": {
        str(A_ID): {"x0": -950, "y0": -450, "x1": -800, "y1": -250, "name": "SENTINELNAME"},
        str(B_ID): {"x0": -750, "y0": -450, "x1": -600, "y1": -300},
        "33": {"x0": 0, "y0": 0, "x1": 1, "y1": 1}}}}
    r = tmp_path / "rooms.json"
    r.write_text(json.dumps(theirs))
    rc, out = run(capsys, str(f), "--rooms", str(r))
    assert rc == 0
    assert_no_values(out)
    assert f"compare layout A: 1/3 equal; differ: [{B_ID}]; missing here: [33]; extra here: []" in out


def test_probe_bad_input_no_traceback(tmp_path, capsys):
    rc, out = run(capsys, str(tmp_path / "absent"))
    assert rc == 2 and "Traceback" not in out
    f = tmp_path / "bad"
    f.write_text("SENTINELVALUE")
    rc, out = run(capsys, str(f))
    assert rc == 1 and "not decodable" in out
    assert_no_values(out)


def test_probe_origin_values_never_printed(tmp_path, capsys):
    tail = secret_tail("A")
    tail["origin"] = [-31337, 4242]
    f = tmp_path / "frame.txt"
    f.write_text(frames.encode(make_frame("A", tail=tail)))
    rc, out = run(capsys, str(f))
    assert rc == 0 and "origin in tail: yes" in out
    for line in out.splitlines():
        if not line.startswith("    room "):  # a box edge may equal a derived origin value
            assert "31337" not in line and "4242" not in line, line


def test_probe_cell_classes_split_a_c_tie(tmp_path, capsys):
    """On A pixels with room ids below 32, layout C gives the same boxes; the cell line tells them apart."""
    f = tmp_path / "frame.txt"
    f.write_text(frames.encode(make_frame("A", tail={})))
    rc, out = run(capsys, str(f))
    sec = {lay: out.split(f"layout {lay}:")[1].split("  layout ")[0] for lay in "AC"}
    boxes = {lay: [l for l in sec[lay].splitlines() if l.startswith("    room ")] for lay in "AC"}
    assert rc == 0 and boxes["A"] == boxes["C"]
    assert "cells: outside=31 room=13 border=4 floor=0 wall=6" in sec["A"]
    assert "wall=0" in sec["C"]


def test_probe_curr_id_no_match(tmp_path, capsys):
    good = frames.encode(make_frame("A", tail={}))
    f = tmp_path / "9"
    f.write_text(json.dumps({"curr_id": 99, "mapstr": [{"map": good}]}))
    rc, out = run(capsys, str(f))
    assert rc == 0 and "curr_id matches entry 0: no" in out


def test_probe_tail_shapes_never_values(tmp_path, capsys):
    tail = secret_tail("A")
    tail.update({"vw": {"line": [[77, 77, 77, 77]], "rect": [[77, 77, 77, 77]], "mop": []},
                 "cleanset": json.dumps({str(A_ID): [77, 77, 77, 77, 77]}),
                 "ai_obstacle": [["SENTINELVALUE"] * 14], "delsr": [77]})
    f = tmp_path / "frame.txt"
    f.write_text(frames.encode(make_frame("A", tail=tail)))
    rc, out = run(capsys, str(f))
    assert rc == 0
    assert_no_values(out)
    assert "vw: line: ['items of len [4]']; mop: ['list len 0']; rect: ['items of len [4]']" in out
    assert "cleanset: <id>: ['list len 5']" in out
    assert "ai_obstacle: list of 1, item lengths [14]" in out
    assert "model: rooms=" in out
