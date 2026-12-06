"""Offline tests for the map data model (PHASE2 §E F4). Every tail, list and frame is built here by code."""
import base64
import json

import pytest

from mova_local import frames, mapdata
from mova_local.frames import Frame


def b64(s):
    return base64.b64encode(s.encode("utf-8")).decode()


def frame(map_id=3, kind="I", tail=None, pixels=b"\x01\x02\x00\x80", width=2, height=2):
    t = json.dumps(tail if tail is not None else {}).encode()
    return Frame(map_id, 1, ord(kind), 0, 0, 0, 0, 0, 0, 50, width, height, -100, -100, pixels, t)


TAIL = {
    "ris": 2,
    "customeClean": 1,
    "seg_inf": {
        "1": {"name": b64("Atelier"), "type": 0, "index": 0, "roomID": 11, "nei_id": [2]},
        "2": {"type": 4, "index": 1, "material": 1, "direction": 90},
        "5": {"type": 1},
    },
    "cleanset": {"1": [2, 16, 1, 2, 1, 33], "2": [1, 5, 2, 1], "5": [0, 27, 1, 0]},
    "delsr": [5],
    "cleanareaorder": [{"2": 1}, {"1": 2}, {"5": 3}],
    "vw": {"line": [[0, 0, 100, 0]], "rect": [[200, 300, 100, 50]], "mop": [[1, 2, 3, 4]],
           "addcpt": [[10, 20, 30, 40, 7, 0, 1]], "nocpt": []},
    "vws": {"vwsl": [[0, 0, 0, 100]], "npthrsd": [[5, 5, 6, 6]], "ramp": [[9, 9, 1, 1]]},
    "curtain": {"line": [[1, 1, 2, 2]]},
    "carpet_info": {"4": [100, 200, 300, 400, [1], [], 0]},
    "carpetcleanset": [[1, 4, 2]],
    "ai_obstacle": [["120.5", "-80", "142", "0.87", "1001", "photo-file", "key-a",
                     "0.1", "0.2", "0.3", "0.4", "1", "6", "0"]],
    "whmp": [400, -500],
    "future_key": {"anything": True},
}


# ---------- decode ----------

@pytest.mark.parametrize("bad", [None, [], "x", 3, b"{}"])
def test_non_object_tail_gives_empty_model(bad):
    m = mapdata.decode(bad)
    assert m["raw"] is None and m["rooms"] == {}
    for k in ("hidden", "walls", "no_go", "no_mop", "thresholds", "curtains", "obstacles", "router",
              "saved_status", "custome_clean", "carpet_cleanset", "furniture", "floor_plan"):
        assert m[k] is None
    assert m["carpets"] == {"added": None, "deleted": None, "detected": None}
    assert m["sequence"] == {"form": None, "order": []}


def test_empty_tail_has_raw_dict_and_no_features():
    m = mapdata.decode({})
    assert m["raw"] == {} and m["walls"] is None and m["obstacles"] is None


def test_rooms():
    m = mapdata.decode(TAIL)
    assert list(m["rooms"]) == ["1", "2", "5"]
    r1, r2, r5 = m["rooms"]["1"], m["rooms"]["2"], m["rooms"]["5"]
    assert (r1["id"], r1["name"], r1["custom_name"], r1["type"], r1["unique_id"], r1["neighbours"]) == \
        (1, "Atelier", "Atelier", 0, 11, [2])
    assert (r2["name"], r2["custom_name"], r2["type"], r2["index"], r2["material"], r2["direction"]) == \
        ("Kitchen 2", None, 4, 1, 1, 90)
    assert r1["material"] is None and r1["direction"] is None
    assert r5["hidden"] is True and r1["hidden"] is False and r5["order"] is None
    assert (r2["order"], r1["order"]) == (1, 2)
    assert m["hidden"] == [5]
    assert (m["saved_status"], m["custome_clean"]) == (2, 1)


def test_room_ids_limit_rooms_to_the_map():
    m = mapdata.decode(TAIL, room_ids=[1, 2, 9])
    assert list(m["rooms"]) == ["1", "2", "5", "9"]  # 5: hidden, kept from seg_inf
    assert m["rooms"]["5"]["hidden"] is True
    assert list(mapdata.decode(TAIL, room_ids=["1", "2", "x"])["rooms"]) == ["1", "2", "5"]
    assert list(mapdata.decode({"seg_inf": {"3": {}}}, room_ids=[1])["rooms"]) == ["1"]
    assert m["rooms"]["9"]["name"] == "Room 9" and m["rooms"]["9"]["cleanset"] is None


def test_cleanset_values():
    cs = mapdata.decode(TAIL)["rooms"]["1"]["cleanset"]
    assert cs == {"suction": 2, "water": 16, "times": 1, "order": 2, "mode": 1, "mopping": 33,
                  "raw": [2, 16, 1, 2, 1, 33]}
    cs2 = mapdata.decode(TAIL)["rooms"]["2"]["cleanset"]
    assert (cs2["mode"], cs2["mopping"]) == (None, None)


def test_cleanset_as_json_string_and_bad_items():
    tail = {"cleanset": json.dumps({"3": [1, 2, 1, 0]}), "seg_inf": {"4": {}}}
    m = mapdata.decode(tail)
    assert m["rooms"]["3"]["cleanset"]["suction"] == 1
    bad = mapdata.decode({"cleanset": {"3": [1, "x"], "x": [1, 2, 3], "4": "no"}})
    assert bad["rooms"].get("3", {}).get("cleanset") is None


def test_sequence_v2_hidden_left_out():
    seq = mapdata.decode(TAIL)["sequence"]
    assert seq == {"form": "cleanareaorder", "order": [2, 1]}


def test_sequence_v1_from_cleanset():
    tail = {"cleanset": {"1": [1, 2, 1, 2], "2": [1, 2, 1, 1], "3": [1, 2, 1, 0]}}
    m = mapdata.decode(tail)
    assert m["sequence"] == {"form": "cleanset", "order": [2, 1]}
    assert m["rooms"]["3"]["order"] is None


def test_sequence_clean_order_key():
    assert mapdata.decode({"cleanOrder": [3, 1, "x"]})["sequence"] == {"form": "cleanOrder", "order": [3, 1]}


def test_sequence_absent():
    assert mapdata.decode({"seg_inf": {"1": {}}})["sequence"] == {"form": None, "order": []}


def test_zones_and_walls():
    m = mapdata.decode(TAIL)
    assert m["walls"] == [{"x0": 0, "y0": 0, "x1": 100, "y1": 0, "raw": [0, 0, 100, 0]}]
    assert m["no_go"] == [{"x0": 100, "y0": 50, "x1": 200, "y1": 300, "raw": [200, 300, 100, 50]}]
    assert m["no_mop"][0]["x1"] == 3


def test_vw_bad_items_skipped_and_empty_vs_absent():
    m = mapdata.decode({"vw": {"line": [[1, 2], "x", [0, 0, 1, 1]], "rect": "nope"}})
    assert [w["raw"] for w in m["walls"]] == [[0, 0, 1, 1]]
    assert m["no_go"] is None and m["no_mop"] is None
    assert mapdata.decode({"vw": {"line": []}})["walls"] == []


def test_carpets():
    c = mapdata.decode(TAIL)["carpets"]
    assert c["added"] == [{"id": 7, "x0": 10, "y0": 20, "x1": 30, "y1": 40, "raw": [10, 20, 30, 40, 7, 0, 1],
                           "shape": 0, "carpet_type": 1}]
    assert c["deleted"] == []
    assert c["detected"][0]["id"] == 4 and (c["detected"][0]["x0"], c["detected"][0]["y1"]) == (100, 400)
    poly = mapdata.decode({"carpet_polygon": {"6": [[0, 0, 50, 0, 50, 70, 0, 70], 2, 0]},
                           "carpet_info": {"9": [1, 2, 3, 4]}})["carpets"]["detected"]
    assert [(p["id"], p["x0"], p["y0"], p["x1"], p["y1"]) for p in poly] == [(6, 0, 0, 50, 70)]


def test_thresholds_curtains_router():
    m = mapdata.decode(TAIL)
    t = m["thresholds"]
    assert t["vwsl"][0]["y1"] == 100 and t["npthrsd"][0]["x0"] == 5 and t["cliff"] is None
    assert t["ramp"][0] == {"x0": 1, "y0": 1, "x1": 9, "y1": 9, "raw": [9, 9, 1, 1]}
    assert m["curtains"][0]["x1"] == 2
    assert m["router"] == {"x": 400, "y": -500, "raw": [400, -500]}
    assert mapdata.decode({"wrp": [1, 2]})["router"]["x"] == 1
    assert mapdata.decode({"ct": 120})["curtains"] is None  # `ct` is also the cleaning time
    assert mapdata.decode({"ct": {"line": [[0, 0, 1, 1]]}})["curtains"][0]["x1"] == 1


def test_obstacle_fourteen_strings():
    (o,) = mapdata.decode(TAIL)["obstacles"]
    assert (o["n"], o["x"], o["y"], o["type"], o["possibility"]) == (0, 120.5, -80.0, 142, 87)
    assert (o["object_id"], o["file"], o["key"]) == ("1001", "photo-file", "key-a")
    assert (o["pos_x"], o["pos_y"], o["width"], o["height"]) == (0.1, 0.2, 0.3, 0.4)
    assert (o["picture_status"], o["index"], o["ignore"]) == (1, 6, 0)
    assert o["raw"] == TAIL["ai_obstacle"][0]


def test_obstacles_short_bad_long_and_diff():
    long = ["1", "2", "3", "0.5", "", "", ""] + [""] * 11 + ["2"]
    tail = {"ai_obstacle": [["1", "2"], ["a", "2", "3", "0.5"], ["5", "6", "7", "0.5", "3"], long]}
    obs = mapdata.decode(tail)["obstacles"]
    assert [o["n"] for o in obs] == [2, 3]
    assert obs[0]["ignore"] == 3 and obs[0]["file"] is None and obs[0]["pos_x"] is None
    assert obs[1]["ignore"] == 2 and obs[1]["object_id"] is None and obs[1]["picture_status"] is None
    tail["diff"] = {"ai_obstacle": [["9", "9", "1", "1"]]}
    assert [o["x"] for o in mapdata.decode(tail)["obstacles"]] == [9.0]


def test_unknown_keys_ignored_and_model_is_json():
    m = mapdata.decode(TAIL)
    assert "future_key" not in m["raw"] and "vw" in m["raw"]
    json.dumps(m)


@pytest.mark.parametrize("key", list(TAIL) + ["cleanareaorder", "cleanOrder", "carpet_polygon", "diff", "ct", "wrp",
                                                "sneak_areas", "sneak_areas_end", "asa", "hide_sneak",
                                                "funiture_info"])
@pytest.mark.parametrize("junk", [None, 0, "s", [], {}, [None], [[None]], {"1": None}, {"line": 5}, [{"1": "x"}]])
def test_malformed_values_never_raise(key, junk):
    tail = dict(TAIL)
    tail[key] = junk
    m = mapdata.decode(tail)
    json.dumps(m)
    for kind in mapdata.TAIL_KINDS:
        mapdata.inverse(m, kind)


# ---------- frames ----------

def test_from_frame_full_frame_uses_pixel_rooms():
    tail = {"seg_inf": {"1": {"type": 1}, "2": {}, "7": {"type": 3}}}
    m = mapdata.from_frame(frame(map_id=12, tail=tail))  # layout A: 0x01 room 1, 0x02 room 2, 0x80 wall
    assert m["map_id"] == 12 and list(m["rooms"]) == ["1", "2"]


def test_from_frame_hidden_room_without_pixels():
    tail = {"seg_inf": {"1": {}, "2": {}, "6": {"type": 2}}, "delsr": [6]}
    m = mapdata.from_frame(frame(tail=tail))
    assert list(m["rooms"]) == ["1", "2", "6"] and m["rooms"]["6"]["hidden"] is True


def test_non_finite_numbers_never_raise():
    tail = {"ai_obstacle": [["nan", "1", "2", "inf"], ["1", "2", "3", "nan"], ["1", "2", "3", "0.5", "", "",
                                                                                    "", "inf", "1e999"]],
            "vw": {"addcpt": [[0, 0, 1, 1, float("inf")]]}, "cleanset": {"1e999": [1, 2, 3]},
            "seg_inf": {"1": {"type": float("nan")}}}
    m = mapdata.decode(tail)
    assert [o["n"] for o in m["obstacles"]] == [2] and m["obstacles"][0]["pos_x"] is None
    assert m["carpets"]["added"][0]["id"] is None
    doc = {"curr_id": 1, "mapstr": [{"map": frames.encode(frame()), "angle": float("inf")}]}
    assert mapdata.saved_maps(doc)["maps"][0]["rotation"] == 0
    assert mapdata.saved_maps(json.dumps(doc).replace("Infinity", "1e999"))["maps"][0]["rotation"] == 0


def test_from_frame_full_frame_without_room_pixels_uses_tail_rooms():
    tail = {"cleanset": json.dumps({"3": [1, 3, 1, 8, 2, 546, 0], "9": [1, 3, 1, 1, 2, 546, 0]})}  # live /1 form
    m = mapdata.from_frame(frame(tail=tail, pixels=b"\x00\x00\x80\x80"))
    assert list(m["rooms"]) == ["3", "9"] and m["rooms"]["3"]["cleanset"]["suction"] == 1
    assert mapdata.inverse(m, "customeClean") == {"customeClean": [[3, 1, 3, 1, 2, 546, 0], [9, 1, 3, 1, 2, 546, 0]]}


def test_from_frame_partial_frame_uses_tail_rooms():
    tail = {"seg_inf": {"1": {}, "7": {}}}
    m = mapdata.from_frame(frame(kind="P", tail=tail))
    assert list(m["rooms"]) == ["1", "7"]


def test_from_frame_bad_tail():
    f = Frame(1, 1, ord("I"), 0, 0, 0, 0, 0, 0, 50, 0, 0, 0, 0, b"", b"\xff\xfe")
    assert mapdata.from_frame(f)["raw"] is None


# ---------- saved-map list ----------

def saved_doc():
    return {"curr_id": 22, "mapstr": [
        {"map": frames.encode(frame(map_id=21)), "name": "Upstairs", "angle": 90, "mapobj": "obj-a"},
        {"map": frames.encode(frame(map_id=22)), "name": "Ground"},
        {"map": "abc,somekey", "name": "Locked"},
        {"name": "No map"},
        {"map": "!!!"},
        "not an object",
    ]}


def test_saved_maps():
    s = mapdata.saved_maps(saved_doc())
    assert s["current"] == 22
    a, b, enc, missing, bad = s["maps"]
    assert (a["map_id"], a["name"], a["rotation"], a["selected"], a["object"], a["error"]) == \
        (21, "Upstairs", 90, False, "obj-a", None)
    assert a["frame"].map_id == 21 and a["keys"] == ["angle", "map", "mapobj", "name"]
    assert (b["map_id"], b["rotation"], b["selected"], b["object"]) == (22, 0, True, None)
    assert (enc["error"], enc["frame"], enc["map_id"]) == ("encrypted", None, None)
    assert missing["error"] == "missing" and bad["error"] == "undecodable"


def test_saved_maps_bytes_and_str_and_junk():
    raw = json.dumps(saved_doc())
    assert mapdata.saved_maps(raw.encode())["current"] == 22
    assert len(mapdata.saved_maps(raw)["maps"]) == 5
    for junk in (None, b"\xff", "[]", "{}", {"mapstr": "x"}, 5):
        assert mapdata.saved_maps(junk)["maps"] == []


def test_saved_map_curr_id_as_string_selects():
    doc = saved_doc()
    doc["curr_id"] = "21"
    assert [m["selected"] for m in mapdata.saved_maps(doc)["maps"][:2]] == [True, False]


# ---------- recovery list ----------

def test_recovery_maps():
    doc = [{"id": 21, "info": [{"time": 1700000000, "thb": "t", "rismobj": "r", "objname": "o", "first": 2},
                               {"time": "x"}]},
           {"id": 22, "info": "bad"}, "bad", {"info": [{"objname": "p"}]}]
    out = mapdata.recovery_maps(doc)
    assert out[0] == {"map_id": 21, "time": 1700000000, "thb": "t", "rismobj": "r", "objname": "o", "first": 2}
    assert out[1] == {"map_id": 21, "time": None, "thb": None, "rismobj": None, "objname": None, "first": -1}
    assert out[2]["map_id"] is None and out[2]["objname"] == "p"
    assert len(out) == 3
    assert mapdata.recovery_maps(json.dumps(doc).encode()) == out
    for junk in (None, b"\xff", "{}", {"id": 1}, 3):
        assert mapdata.recovery_maps(junk) == []


# ---------- inverse ----------

def test_inverse_nsr():
    m = mapdata.decode(TAIL)
    assert mapdata.inverse(m, "nsr", [1]) == {"nsr": {"1": {"name": b64("Atelier"), "type": 0, "index": 0,
                                                            "roomID": 11}}}
    assert mapdata.inverse(m, "nsr") == {"nsr": {"1": {"name": b64("Atelier"), "type": 0, "index": 0, "roomID": 11},
                                                 "2": {"type": 4, "index": 1}, "5": {"type": 1}}}
    assert mapdata.inverse(m, "nsr", [42]) is None
    m2 = mapdata.decode({"cleanset": {"3": [1, 2, 1, 0]}})
    assert mapdata.inverse(m2, "nsr", [3]) == {"nsr": {"3": {"type": 0, "index": 0}}}


def test_inverse_order():
    m = mapdata.decode(TAIL)
    assert mapdata.inverse(m, "order") == {"cleanareaorder": TAIL["cleanareaorder"]}
    v1 = mapdata.decode({"cleanset": {"1": [1, 2, 1, 2], "2": [1, 2, 1, 1]}})
    assert mapdata.inverse(v1, "order") == {"cleanOrder": [2, 1]}
    assert mapdata.inverse(mapdata.decode({"cleanOrder": [4]}), "order") == {"cleanOrder": [4]}
    assert mapdata.inverse(mapdata.decode({}), "order") is None
    assert mapdata.inverse(mapdata.decode({"cleanareaorder": []}), "order") == {"cleanareaorder": []}


def test_inverse_custome_clean_drops_order_value():
    m = mapdata.decode(TAIL)
    assert mapdata.inverse(m, "customeClean") == {"customeClean": [[1, 2, 16, 1, 1, 33], [2, 1, 5, 2],
                                                                  [5, 0, 27, 1]]}
    assert mapdata.inverse(mapdata.decode({"seg_inf": {"1": {}}}), "customeClean") is None


def test_inverse_nsm():
    m = mapdata.decode(TAIL)
    assert mapdata.inverse(m, "nsm") == {"nsm": {"2": {"material": 1, "direction": 90}}}
    assert mapdata.inverse(m, "nsm", [2]) == {"nsm": {"2": {"material": 1, "direction": 90}}}
    assert mapdata.inverse(m, "nsm", [1]) is None
    m2 = mapdata.decode({"seg_inf": {"3": {"material": 2}}})
    assert mapdata.inverse(m2, "nsm") == {"nsm": {"3": {"material": 2}}}


def test_inverse_full_sets():
    m = mapdata.decode(TAIL)
    assert mapdata.inverse(m, "delsr") == {"delsr": [5]}
    assert mapdata.inverse(m, "vw") == {"vw": TAIL["vw"]}  # every vw key echoed (carpets too, PLAN3 A)
    assert mapdata.inverse(m, "cpt") == {"cpt": {"addcpt": TAIL["vw"]["addcpt"], "nocpt": []}}
    assert mapdata.inverse(m, "carpetcleanset") == {"carpetcleanset": [[1, 4, 2]]}
    assert mapdata.inverse(m, "vws") == {"vws": TAIL["vws"]}
    assert mapdata.inverse(m, "curtain") == {"curtain": {"line": [[1, 1, 2, 2]]}}
    assert mapdata.inverse(m, "wrp") == {"wrp": [400, -500]}


def test_inverse_absent_keys_give_empty_sets():
    m = mapdata.decode({"seg_inf": {"1": {}}})
    assert mapdata.inverse(m, "delsr") == {"delsr": []}
    assert mapdata.inverse(m, "vw") == {"vw": {"line": [], "rect": [], "mop": []}}
    assert mapdata.inverse(mapdata.decode({"vw": {"rect": [[0, 0, 1, 1]]}}), "vw") == \
        {"vw": {"line": [], "rect": [[0, 0, 1, 1]], "mop": []}}
    assert mapdata.inverse(m, "cpt") == {"cpt": {"addcpt": [], "nocpt": []}}
    assert mapdata.inverse(m, "vws") == {"vws": {"vwsl": [], "npthrsd": [], "ramp": []}}
    assert mapdata.inverse(m, "asa") == {"asa": [], "hide_sneak": []}
    assert mapdata.inverse(m, "curtain") == {"curtain": {"line": []}}
    assert mapdata.inverse(m, "carpetcleanset") is None
    assert mapdata.inverse(m, "wrp") is None


def test_inverse_without_tail_is_none_and_unknown_kind_raises():
    m = mapdata.decode(None)
    for kind in mapdata.TAIL_KINDS:
        assert mapdata.inverse(m, kind) is None
    with pytest.raises(ValueError):
        mapdata.inverse(mapdata.decode({}), "msr")


def test_inverse_map_list():
    s = mapdata.saved_maps(saved_doc())
    assert mapdata.inverse_map_list(s, "nrism", 21) == {"nrism": {"21": {"name": "Upstairs"}}}
    assert mapdata.inverse_map_list(s, "smra", 21) == {"smra": {"21": {"ra": 90}}}
    assert mapdata.inverse_map_list(s, "smra", 22) == {"smra": {"22": {"ra": 0}}}
    assert mapdata.inverse_map_list(s, "sm", 21) == {"sm": {}, "mapid": 22}
    assert mapdata.inverse_map_list(s, "nrism", 99) is None
    assert mapdata.inverse_map_list(mapdata.saved_maps({}), "sm", 1) is None
    with pytest.raises(ValueError):
        mapdata.inverse_map_list(s, "cm", 21)


def test_kinds_and_unpinned_declared():
    assert set(mapdata.TAIL_KINDS) == {"nsr", "order", "customeClean", "nsm", "delsr", "vw", "cpt",
                                       "carpetcleanset", "vws", "curtain", "wrp", "asa"}
    assert set(mapdata.LIST_KINDS) == {"nrism", "smra", "sm"}
    assert mapdata.UNPINNED and all(isinstance(p, str) for p in mapdata.UNPINNED)


# ---------- phase 3 (PLAN3 slice A) ----------

QUAD = [0, 0, 10, 0, 10, 10, 0, 10]


def test_vw_and_vws_inverse_echo_unknown_keys():
    tail = {"vw": {"rect": [[1, 1, 2, 2, 30]], "cliff": [[0, 0, 1, 1]], "future": {"a": 1}},
            "vws": {"vwsl": [[0, 0, 1, 1, 1]], "pthrsd": [[2, 2, 3, 3]]}}
    m = mapdata.decode(tail)
    assert mapdata.inverse(m, "vw") == {"vw": {"line": [], "rect": [[1, 1, 2, 2, 30]], "mop": [],
                                               "cliff": [[0, 0, 1, 1]], "future": {"a": 1}}}
    assert mapdata.inverse(m, "vws") == {"vws": {"vwsl": [[0, 0, 1, 1, 1]], "npthrsd": [], "ramp": [],
                                                 "pthrsd": [[2, 2, 3, 3]]}}


def test_curtain_inverse_none_when_ct_holds_no_line():
    assert mapdata.inverse(mapdata.decode({"ct": {"other": 1}}), "curtain") is None
    assert mapdata.inverse(mapdata.decode({"ct": {}}), "curtain") == {"curtain": {"line": []}}
    assert mapdata.inverse(mapdata.decode({"ct": 120}), "curtain") == {"curtain": {"line": []}}


def test_low_lying_areas_model():
    areas = [{"id": 1, "roi": QUAD, "type": 0, "hide": 2, "ms": 5}, {"id": 2, "roi": [5, 5, 9, 5, 9, 9], "type": 1},
             {"id": 3, "roi": [1, 2, 3]}, "junk"]
    ll = mapdata.decode({"sneak_areas": areas})["low_lying"]
    assert ll == [{"id": 1, "type": 0, "hide": 2, "roi": QUAD, "x0": 0, "y0": 0, "x1": 10, "y1": 10},
                  {"id": 2, "type": 1, "hide": None, "roi": [5, 5, 9, 5, 9, 9], "x0": 5, "y0": 5, "x1": 9, "y1": 9}]
    assert mapdata.decode({"sneak_areas": [], "sneak_areas_end": areas[:1]})["low_lying"][0]["id"] == 1
    assert mapdata.decode({})["low_lying"] is None


def test_asa_inverse_from_sneak_areas():
    areas = [{"id": 1, "roi": QUAD, "type": 0, "hide": 2}, {"id": 2, "roi": QUAD[::-1], "type": 1, "hide": 0},
             {"id": 3, "roi": QUAD, "type": 0, "hide": 1}, {"id": 4, "roi": QUAD, "type": 0}]
    assert mapdata.inverse(mapdata.decode({"sneak_areas": areas}), "asa") == {"asa": [QUAD[::-1]], "hide_sneak": [1]}
    tail = {"sneak_areas": areas, "asa": [QUAD], "hide_sneak": [3]}  # the robot's own keys win when present
    assert mapdata.inverse(mapdata.decode(tail), "asa") == {"asa": [QUAD], "hide_sneak": [3]}


@pytest.mark.parametrize("bad", [
    {"id": 2, "roi": QUAD, "type": 1, "hide": 2},     # a hidden manual area
    {"id": 2, "roi": QUAD, "type": 2},                # unknown type
    {"id": 2, "roi": QUAD[:6], "type": 1},            # a manual area that is not a quad
    {"id": "2", "roi": QUAD, "type": 0, "hide": 2},   # an id that is not an int
    {"id": 2, "roi": QUAD, "type": 0, "hide": 5},     # unknown hide value
    {"roi": "x"}])
def test_asa_inverse_none_when_an_area_cannot_be_classified(bad):
    assert mapdata.inverse(mapdata.decode({"sneak_areas": [bad]}), "asa") is None


def test_carpet_shape_and_type_and_ellipse_box():
    added = [[10, 20, 30, 40, 7, 0, 6], [100, 200, 30, 40, 8, 1, 5, 0, 1, 0, 0, 0, 2], [1, 2, 3, 4]]
    c = mapdata.decode({"vw": {"addcpt": added}})["carpets"]["added"]
    assert (c[0]["shape"], c[0]["carpet_type"], c[0]["x1"]) == (0, 6, 30)
    assert (c[1]["shape"], c[1]["carpet_type"]) == (1, 5)
    assert (c[1]["x0"], c[1]["y0"], c[1]["x1"], c[1]["y1"]) == (70, 160, 130, 240)  # cx, cy, rx, ry
    assert (c[2]["id"], c[2]["shape"], c[2]["carpet_type"]) == (None, None, None)


# ---------- furniture (mapfurniture_v2 branch, report furniture.md) ----------

ROWS = [[0, 22, 1, 300, 300, 0, 1000, 1000, 0, 0, 0, 0, 1, 0, 0, 0],
        [1, 2, 2, 2000, 1500, 0, 3000, -2000, 0, 90, 0, 0, 1, 1, 1, 1],
        [3, 27, 0, 100, 60, 0, 50, 50, 0, 0, 0, 0, 1, 0, 0],
        "junk", [4, 5], [5, "x", 0, 1, 1, 0, 0, 0, 0, 0, 0, 0, 1]]


def test_furniture_items_keep_unknown_types_and_skip_bad_rows():
    f = mapdata.decode({"funiture_info": ROWS})["furniture"]
    assert [i["id"] for i in f] == [0, 1, 2] and [i["fid"] for i in f] == [0, 1, 3]
    assert f[0] == {"id": 0, "fid": 0, "type": 22, "name": "Plants", "room": 1, "w": 300, "h": 300, "x": 1000, "y": 1000,
                    "angle": 0, "scale": 1, "edit_type": 0, "hidden": False,
                    "x0": 850, "y0": 850, "x1": 1150, "y1": 1150, "raw": ROWS[0]}
    assert f[1]["name"] == "Double bed" and f[1]["hidden"] is True and (f[1]["x0"], f[1]["y0"]) == (2000, -2750)
    assert f[2]["name"] is None and f[2]["hidden"] is None and f[2]["raw"] == ROWS[2]  # type 27: echoed, not named
    assert mapdata.decode({})["furniture"] is None and mapdata.decode({"funiture_info": []})["furniture"] == []
    assert mapdata.decode({"funiture_info": ROWS})["raw"]["funiture_info"] == ROWS


def test_furniture_id_is_the_row_index_and_fids_may_repeat():
    rows = [[0, 22, 1, 300, 300, 0, 10.5, 20.0, 0.0, 90.0, 0.0, 0.0, 1.0, 1, 0, 0], "junk",
            [0, 2, 2, 2000, 1500, 0, 30.0, 40.0, 0.0, 270.0, 0.0, 0.0, 1.0, 1, 0, 0]]
    f = mapdata.decode({"funiture_info": rows})["furniture"]
    assert [(i["id"], i["fid"], i["type"]) for i in f] == [(0, 0, 22), (2, 0, 2)]  # a skipped row keeps its index
    assert f[0]["x"] == 10.5 and f[0]["angle"] == 90.0 and f[1]["raw"] == rows[2]


def test_furniture_catalogue_is_the_apps_25_types():
    assert sorted(mapdata.FURNITURE) == list(range(1, 26))
    assert mapdata.FURNITURE[22] == ("Plants", 300, 300) and mapdata.FURNITURE[24] == ("L-shaped sofa", 2800, 1700)
