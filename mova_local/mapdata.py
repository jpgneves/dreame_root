"""Map data model: a map frame's JSON tail, the saved-map list (upload /9) and the recovery list (PHASE2 §A5, §A6).

Pure: no I/O, no logging, standard library only. Malformed input never raises: a part that cannot be read is None
(key absent or wrong type) or skipped (one bad item in a list). Unknown tail keys are ignored. Key shapes come from
Tasshack dreame-vacuum v2.0.3 (MIT) dreame/map.py and dreame/device.py, cited as [T file:line]; protocol facts only.

PUBLIC INTERFACE (stable: slices F5, F6, F7 build against it)
==============================================================

Every value is plain JSON data (dict, list, str, int, float, bool, None), except `SavedMap["frame"]`.
Coordinates are robot millimetres. Room ids are ints inside items, str keys in `rooms` (as `mapimg.rooms`).
"None" for a feature means its tail key is absent (feature not on this map, or not in this frame); "[]" means
present and empty.

decode(tail: dict, room_ids: iterable[int] | None = None) -> Model
    `tail` is the frame's parsed JSON tail (`mapimg.tail_json(frame)`). A non-dict gives a model with "raw": None
    and every feature None. `room_ids`: the rooms that exist on the map (pixel ids, e.g. the keys of
    `mapimg.build(frame).rooms`; str or int). Tasshack takes the room set from the pixels and skips `seg_inf` ids
    without pixels, except on a saved map [T map.py:4696-4711]; so hidden rooms (`delsr`) that have a `seg_inf`
    entry are added (their pixels are not rooms). Without room_ids, the ids of `seg_inf` and `cleanset` are used.

from_frame(frame: frames.Frame) -> Model
    decode(mapimg.tail_json(frame), room_ids) with "map_id" set to the header's map id. room_ids are the pixel room
    ids (mapimg's layout rules) for a full frame (type "I") with room pixels; otherwise room_ids is None.

Model = {
    "map_id": int | None,                # header map id (from_frame only; decode leaves None)
    "saved_status": int | None,          # tail `ris` [T map.py:4373]; 2 = saved; None = unknown (key absent).
                                         # F5: vw on an unsaved map needs "temp":{} [T device.py:6602-6604]; a frame
                                         # from saved_maps() is saved by definition, whatever this says
    "custome_clean": raw | None,         # tail `customeClean` (customised cleaning state) [T map.py:4367]
    "rooms": {str id: Room},             # ascending id; see room_ids above
    "hidden": [int] | None,              # tail `delsr` [T map.py:4471]
    "sequence": Sequence,
    "walls": [Line] | None,              # `vw.line`  [T map.py:5325-5336]
    "no_go": [Rect] | None,              # `vw.rect`
    "no_mop": [Rect] | None,             # `vw.mop`
    "carpets": {"added": [Carpet] | None,     # `vw.addcpt`  [unpinned]
                "deleted": [Carpet] | None,   # `vw.nocpt`   [unpinned]
                "detected": [Carpet] | None}, # `carpet_polygon`, else `carpet_info` [T map.py:5387-5443] [unpinned]
    "carpet_cleanset": raw | None,       # `carpetcleanset` [T map.py:4526] [unpinned]
    "thresholds": None | {               # `vws` [T map.py:5347-5360] [unpinned]; keys as the robot names them
        "vwsl": [Line] | None, "npthrsd": [Line] | None, "ramp": [Rect] | None, "cliff": [Line] | None},
    "curtains": [Line] | None,           # `curtain.line`, else `ct.line` when `ct` is an object [T map.py:5373] [unpinned]
    "low_lying": [LowLying] | None,      # `sneak_areas_end`, else `sneak_areas` [T map.py:5445-5482] [unpinned]
    "obstacles": [Obstacle] | None,      # `diff.ai_obstacle`, else `ai_obstacle` [T map.py:5147-5149]; not filtered
    "router": {"x", "y", "raw"} | None,  # `whmp` [T map.py:5007]; else `wrp` [unpinned]
    "furniture": [Furniture] | None,     # `funiture_info` (sic), saved maps on the mapfurniture_v2 branch (report
                                         # furniture.md §3; T map.py:5052-5080). None: absent (v1 or temporary map)
    "floor_plan": None | {               # `walls_info`: the room outlines and doors the app's wall editor moves
        "rooms": [{"id": int,            # (WallEditPage; the app reads it from the saved map only, live frames
                   "walls": [Segment]}], # have none). Rooms and walls in tail order; a room's walls are a closed
        "doors": [Segment]},             # chain. None: absent, or any part unreadable (an edit needs all of it)
    "raw": {tail key: value} | None,     # the tail value of every top-level key read above that is present
                                         # (inverse() reads it); None when the tail was not a JSON object
}

Room = {
    "id": int,
    "name": str,                         # display name, as mapimg (custom name, else type name + index, else "Room <id>")
    "custom_name": str | None,           # base64-decoded `seg_inf[id].name`
    "type": int, "index": int,           # `seg_inf[id].type`, `.index` (0 when absent)
    "unique_id": raw | None,             # `seg_inf[id].roomID` [T map.py:4722]
    "material": int | None,              # `seg_inf[id].material`, raw (3 and 4 = wood with a direction) [T map.py:4724-4741]
    "direction": int | None,             # `seg_inf[id].direction`, raw
    "neighbours": [int] | None,          # `seg_inf[id].nei_id`
    "hidden": bool,                      # id in `delsr`
    "order": int | None,                 # 1-based position in sequence["order"], None when not in it
    "cleanset": None | {                 # `cleanset[id]` [T map.py:4520-4524, 6452-6461]. A /9 tail may lack
                                         # `cleanset` (Tasshack copies it from the live map, map.py:1695-1699)
        "suction": int, "water": int, "times": int,   # values 0..2 of the tail list, raw (water 5/16/27 on wetness robots)
        "order": int,                    # value 3 (v1 order, 0 = none)
        "mode": int | None,              # value 4 [unpinned]
        "mopping": int | None,           # value 5 (packed mopping settings) [unpinned]
        "raw": [int]},                   # the whole tail list
}

Sequence = {
    "form": "cleanareaorder" | "cleanOrder" | "cleanset" | None,   # None: no order data in this tail
        # cleanareaorder: tail `cleanareaorder` [{"<id>": n}, ...], v2 [T map.py:4531-4542]
        # cleanOrder: tail `cleanOrder` list of ids [unpinned: Tasshack never reads it back]
        # cleanset: v1, value 3 of each `cleanset` list, 0 = not ordered [T map.py:6537-6556]
    "order": [int],                      # the explicitly ordered room ids in cleaning order, hidden rooms left out.
                                         # Unlisted visible rooms are NOT appended (Tasshack's v2 display appends
                                         # them in id order, map.py:6558-6565; do that in the UI if wanted)
}

Line     = {"x0", "y0", "x1", "y1", "raw": list}                 # first four values, as sent; raw = whole item
Rect     = {"x0", "y0", "x1", "y1", "raw": list}                 # x0 <= x1, y0 <= y1 (sorted as [T map.py:5266-5284])
Carpet   = {"id": int | None, "x0", "y0", "x1", "y1", "raw"}     # added/deleted: id = value 4 [T map.py:5298-5321];
                                                                 # detected: id = the object key; polygon: bounding box
    added/deleted also carry "shape" (value 5: 0 rect, 1 ellipse whose values 0-3 are cx, cy, rx, ry; x0..y1 are then
    its bounding box) and "carpet_type" (value 6: 5 long, 6 short, 7 other), None when absent (map.md)
Segment  = {"x0", "y0", "x1", "y1",                             # where it is now: the `_` coords when present (a
            "orig": [x0, y0, x1, y1], "raw"}                     # moved item), else the stored ones; orig = stored
    walls_info has the object form {"storeys": [{"rooms": [{"room_id", "walls": [{beg_pt_x, ..., (_beg_pt_x, ...)}]}],
    "doors": [{..., beg_pt_x, ...}]}]} or the `fixVersion: 1` lists (storeys[0].r = [{"i", "w": [[type, 4 coords,
    normal x, y(, 4 moved coords)]]}], d = [[type, id, status, 4 coords(, 4 moved)]]); both as the app reads them
LowLying = {"id": int, "type": int | None, "hide": int | None,   # type 0 detected, 1 drawn; hide 1 by the robot,
            "roi": [x, y, ...] raw, "x0", "y0", "x1", "y1"}       # 2 by the user [T types.py:4323-4340]; box of roi
Furniture = {                                                    # one funiture_info row (furniture.md §1, §3)
    "id": int,                           # index in funiture_info: what mapedit's furniture route takes (fids
                                         # repeat: every robot row read live had fid 0)
    "fid": int, "type": int,             # values 0, 1; type 27/28 (never shown by the app) kept
    "name": str | None,                  # FURNITURE catalogue name (types 1-25), None for any other type
    "room": raw, "w", "h", "x", "y", "angle", "scale": raw numbers,   # values 2, 3, 4, 6, 7, 9, 12; x, y = centre
    "edit_type": raw,                    # value 13
    "hidden": bool | None,               # value 15 (inHideArea), None when the row has no value 15
    "x0", "y0", "x1", "y1",              # box x ± w/2, y ± h/2 [inferred: w and h already follow the angle, the app
                                         # swaps them on rotate]
    "raw": list}                         # the whole row (mapedit echoes it). Rows that are not lists of at least 13
                                         # values with int fid and type and numbers in w, h, x, y are skipped
                                         # (their index is not reused)
Obstacle = {                                                     # one entry, all strings [T map.py:5150-5226]
    "n": int,                            # position in the list
    "x": float, "y": float, "type": int, # values 0, 1, 2
    "possibility": int,                  # value 3 x 100
    "object_id": str | None,             # value 4
    "file": str | None,                  # value 5: photo file name (F7)
    "key": str | None,                   # value 6 (map v2 obstacle ignore sends it [T device.py:6435-6447])
    "pos_x", "pos_y", "width", "height": float | None,   # values 7..10 as numbers (Tasshack shows them x 100)
    "picture_status": int | None,        # value 11, when the entry has 13 values or more
    "index": int | None,                 # value 12, same condition
    "ignore": int,                       # value 18 when longer than 18, else the last value when one digit 0..4, else 0
    "raw": list}                         # the whole entry. Entries with fewer than 4 values or a bad x, y, type or
                                         # possibility are skipped; nothing else is filtered (Tasshack hides some)

saved_maps(doc: dict | bytes | str) -> SavedList                  # upload /9 [T map.py:1631-1758]
SavedList = {
    "current": raw | None,               # `curr_id`
    "maps": [SavedMap]}                  # one per `mapstr` entry that is an object, in file order
SavedMap = {
    "map_id": int | None,                # header map id of `map` (None when not decodable)
    "name": str | None,                  # entry `name`, as is (Tasshack does not decode it) [T map.py:1679-1683]
    "rotation": int,                     # entry `angle`, 0 when absent [T map.py:1671]
    "selected": bool,                    # str(map_id) == str(curr_id) [T map.py:1750-1758]
    "object": str | None,                # entry `mapobj`
    "frame": frames.Frame | None,        # decoded `map`; from_frame(frame) gives its model
    "error": None | "encrypted" | "undecodable" | "missing",
    "keys": [str]}                       # entry key names, sorted (for the live probe; never values)

recovery_maps(doc: list | bytes | str) -> [Recovery]              # list object named by 6.9 (upload /8)
Recovery = {                                                     # [T map.py:1784-1800]
    "map_id": raw, "time": int | None, "thb": str | None, "rismobj": str | None, "objname": str | None,
    "first": int}                        # `first`, -1 when absent (0 edited, 1 original, 2 backup [T types.py:4626])
    # one item per `info` entry, flattened, in file order

Inverse data for undo (F5). Each returns the piid-4 payload object that would put the CURRENT value back, without
"mapid" or "temp" (F5 adds those). An absent tail key counts as "nothing set" where Tasshack treats it so (vw,
delsr, cpt, vws, curtain: the empty full set). None means the model lacks what the undo needs (raw is None, a
named room is unknown, ...): then do not edit.

inverse(model: Model, kind: str, ids: list[int] | None = None) -> dict | None
    kind (TAIL_KINDS), ids = room ids (None = every room the kind covers):
    "nsr"            {"nsr": {str id: {k: raw seg_inf value for k in name, type, index, roomID present}}}: the room's
                     own fields, echoed (name stays base64). ids None = every room with a seg_inf entry. A named room
                     without a seg_inf entry gives {"type": 0, "index": 0} [unpinned: Tasshack refuses to clear a
                     name, device.py:7730-7731]. Unknown room id: None
    "order"          {"cleanareaorder": raw tail list} | {"cleanOrder": [ids]} by sequence["form"]
                     [T device.py:7194-7198]; form None: None. An empty cleanareaorder is returned as [] [unpinned:
                     Tasshack never sends an empty one, device.py:7191-7192]
    "customeClean"   {"customeClean": [[id, v0, v1, v2, v4, v5, ...], ...]}: every room with a cleanset, value 3
                     (order) dropped, as the editor's `cleanset` writes it [T map.py:3143-3182] [unpinned beyond v2].
                     No cleanset: None
    "nsm"            {"nsm": {str id: {"material": m(, "direction": d)}}}: raw seg_inf values [T map.py:3184-3197].
                     ids None = every room with a material; a named room without one: None
    "delsr"          {"delsr": [hidden ids, sorted]} [T map.py:3003-3017]
    "vw"             {"vw": {every key of the tail `vw`, verbatim (addcpt, nocpt, cliff, unknown ones), with line, rect
                     and mop as [] when absent}} (PLAN3 A: the robot's reaction to a partial vw is unknown)
    "cpt"            {"cpt": {"addcpt": raw, "nocpt": raw}} [T device.py:6636] [unpinned]
    "carpetcleanset" {"carpetcleanset": raw}; absent: None [unpinned]
    "vws"            {"vws": {every key of the tail `vws` verbatim (pthrsd, cliff, ...), with vwsl, npthrsd and ramp
                     as [] when absent}} [T device.py:6777] [unpinned]
    "curtain"        {"curtain": {"line": raw}} [T device.py:6806] [unpinned]; None when the curtain object (`curtain`,
                     else `ct`) is non-empty and has no `line`
    "asa"            {"asa": [8-value quads], "hide_sneak": [ids]} (map.md EditSneakAreaPage): the tail's own `asa` /
                     `hide_sneak` when present, else from the low-lying items: asa = roi of each drawn item (type 1,
                     hide 0 or absent, 8 values), hide_sneak = ids of detected items the user hid (type 0, hide 2)
                     [inferred: hide 1 is the robot's own and is left out]. None when any item fits neither rule
    "wrp"            {"wrp": [x, y]} [T device.py:6460]; no router position: None
    Unknown kind: ValueError. Obstacle ignore has no inverse here: its value is the obstacle's own (x, y, type, key,
    ignore), all in Obstacle.

inverse_map_list(saved: SavedList, kind: str, map_id: int) -> dict | None
    kind (LIST_KINDS); None when map_id is not in the list (or, for "sm", no map is selected):
    "nrism"          {"nrism": {str map_id: {"name": current name}}} [T device.py:6567]
    "smra"           {"smra": {str map_id: {"ra": current rotation}}} [T device.py:6587]
    "sm"             {"sm": {}, "mapid": currently selected map id}: map_id is ignored [T device.py:6886-6894]
    Unknown kind: ValueError.

TAIL_KINDS, LIST_KINDS: tuples of the kinds above.
FURNITURE: {type: (name, default w, default h)}, the app's catalogue 1-25 (furniture.md §1, Common.FURNITURE_TYPE).
    Furniture and floor-plan edits build their own inverse (mapedit.set_furniture, mapedit.move_wall): it depends on
    the change, not only on the current value.
UNPINNED: tuple of model paths whose item shape is not pinned (see the marks above); fill from the live probe.
"""
import json
import math

from . import frames, mapimg

TAIL_KINDS = ("nsr", "order", "customeClean", "nsm", "delsr", "vw", "cpt", "carpetcleanset", "vws", "curtain", "wrp",
              "asa")
LIST_KINDS = ("nrism", "smra", "sm")
UNPINNED = ("rooms.*.cleanset.mode", "rooms.*.cleanset.mopping", "sequence[cleanOrder]", "carpets.added",
            "carpets.deleted", "carpets.detected", "carpet_cleanset", "thresholds", "curtains", "obstacles.*.raw[13:]",
            "router[wrp]", "inverse[nsr: room without seg_inf]", "inverse[order: empty cleanareaorder]",
            "inverse[customeClean: values after 2]", "low_lying", "inverse[asa]", "carpets.added.carpet_type",
            "furniture.*.x0", "FURNITURE[25].h")
# Top-level tail keys the model reads (kept in "raw"); anything else is ignored.
_READ = ("ris", "customeClean", "seg_inf", "cleanset", "delsr", "cleanareaorder", "cleanOrder", "vw", "vws",
         "curtain", "ct", "carpet_polygon", "carpet_info", "carpetcleanset", "ai_obstacle", "diff", "whmp", "wrp",
         "sneak_areas", "sneak_areas_end", "asa", "hide_sneak", "funiture_info", "walls_info")
SNEAK_AUTO, SNEAK_MANUAL = 0, 1  # sneak_areas item `type` [T types.py:4337]
SNEAK_HIDDEN_BY_USER = 2  # item `hide`: 1 = hidden by the robot, 2 = hidden by the user [T types.py:4338]
FURNITURE = {  # furniture.md §1 (app Common.FURNITURE_TYPE, names from furnite2d_N); default w × h in mm
    1: ("Single bed", 1000, 2000), 2: ("Double bed", 1500, 2000), 3: ("Armchair", 800, 700),
    4: ("Two-seat sofa", 1400, 600), 5: ("Three-seat sofa", 2300, 700), 6: ("Dining table and chairs", 1200, 800),
    7: ("Nightstand", 500, 400), 8: ("Coffee table (round)", 1000, 1000), 9: ("Toilet", 400, 600),
    10: ("Open litter box", 300, 500), 11: ("Pet bed", 500, 400), 12: ("Food bowl", 400, 200),
    13: ("Pee pad", 400, 600), 14: ("Refrigerator", 600, 600), 15: ("Washing machine", 600, 600),
    16: ("Enclosed litter box", 300, 500), 17: ("Air conditioner", 400, 400), 18: ("TV cabinet", 1600, 300),
    19: ("Bookshelf", 800, 300), 20: ("Shoe cabinet", 800, 400), 21: ("Wardrobe", 2000, 600), 22: ("Plants", 300, 300),
    23: ("Floor mirror", 800, 400), 24: ("L-shaped sofa", 2800, 1700),
    25: ("Coffee table (square)", 800, 800),  # height [inferred: square]; the report's extract cut it off
}


def _int(v):
    return type(v) is int


def _num(v):
    return type(v) in (int, float)


def live_carpet_cleanset(frame, map_id):
    """`carpetcleanset` of a live frame, when the frame belongs to saved map `map_id`; else None. A live frame names
    its saved map in tail `curid` (an int in task frames, a digit string in docked ones; observed 06/12); its
    header id is a session counter. Tasshack copies the list from the live map [T map.py:1695-1699]."""
    try:
        tail = json.loads(frame.tail.decode("utf-8").strip(" \t\r\n\x00"))
        same = isinstance(tail, dict) and type(map_id) is int and int(str(tail.get("curid"))) == map_id
    except (AttributeError, ValueError, UnicodeDecodeError):
        return None
    return decode(tail)["carpet_cleanset"] if same else None


def _id(k):
    """Room id from a str or int key, or None."""
    try:
        i = int(k)
    except (TypeError, ValueError, OverflowError):
        return None
    return i if 0 < i < 256 else None


def _list(v):
    return v if isinstance(v, list) else None


def _dict(v):
    return v if isinstance(v, dict) else None


def _items(raw, make):
    """[make(item)] for a list, skipping items make() rejects (None); None when raw is not a list."""
    if not isinstance(raw, list):
        return None
    return [x for x in map(make, raw) if x is not None]


def _line(item):
    if isinstance(item, list) and len(item) >= 4 and all(_num(v) for v in item[:4]):
        return {"x0": item[0], "y0": item[1], "x1": item[2], "y1": item[3], "raw": item}
    return None


def _rect(item):
    """[T map.py:5266-5284]: corners sorted."""
    r = _line(item)
    if r is not None:
        r["x0"], r["x1"] = sorted((item[0], item[2]))
        r["y0"], r["y1"] = sorted((item[1], item[3]))
    return r


def _carpet(item):
    """Added/deleted carpet: id at value 4 [T map.py:5298-5321], shape 5 (0 rect, 1 ellipse cx, cy, rx, ry) and
    type 6 (5 long, 6 short, 7 other pile) as the app writes them (report map.md, carpet_CarpetEditPage)."""
    r = _rect(item)
    if r is None:
        return None
    shape, kind = (v if len(item) > i and _int(v := item[i]) else None for i in (5, 6))
    if shape == 1:  # the box around the ellipse
        cx, cy, rx, ry = item[:4]
        r.update(x0=cx - abs(rx), y0=cy - abs(ry), x1=cx + abs(rx), y1=cy + abs(ry))
    return {"id": _id(item[4]) if len(item) > 4 else None, **r, "shape": shape, "carpet_type": kind}


def _detected(tail):
    """`carpet_polygon` (coords, type, hidden) else `carpet_info` (x0, y0, x1, y1, ...) [T map.py:5387-5443]."""
    out = []
    poly = _dict(tail.get("carpet_polygon"))
    if poly:
        for k, v in poly.items():
            coords = v[0] if isinstance(v, list) and v and isinstance(v[0], list) else None
            if _id(k) is None or not coords or len(coords) < 8 or len(coords) % 2 \
                    or not all(_num(c) for c in coords):
                continue
            xs, ys = coords[0::2], coords[1::2]
            out.append({"id": _id(k), "x0": min(xs), "y0": min(ys), "x1": max(xs), "y1": max(ys), "raw": v})
        return out
    info = _dict(tail.get("carpet_info"))
    if info is None:
        return None
    for k, v in info.items():
        r = _rect(v)
        if r is not None and _id(k) is not None:
            out.append({"id": _id(k), **r})
    return out


def _sneak(item):
    """One `sneak_areas` item {id, roi: [x, y, ...], type, hide} [T map.py:5445-5482]; None when id or roi is bad."""
    if not isinstance(item, dict) or not _int(item.get("id")):
        return None
    roi = item.get("roi")
    if not isinstance(roi, list) or len(roi) < 6 or len(roi) % 2 or not all(_num(v) for v in roi):
        return None
    xs, ys = roi[0::2], roi[1::2]
    kind, hide = item.get("type"), item.get("hide")
    return {"id": item["id"], "type": kind if _int(kind) else None, "hide": hide if _int(hide) else None,
            "roi": roi, "x0": min(xs), "y0": min(ys), "x1": max(xs), "y1": max(ys)}


def _sneak_raw(tail):
    return tail.get("sneak_areas_end") if "sneak_areas_end" in tail else tail.get("sneak_areas")


def _f(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _i(v):
    try:
        return int(v)
    except (TypeError, ValueError, OverflowError):
        return None


def _furniture(n, r):
    """One funiture_info row (see Furniture); n: its index in the list. None when unreadable."""
    if not (isinstance(r, list) and len(r) >= 13 and _int(r[0]) and _int(r[1])
            and all(_num(r[i]) for i in (3, 4, 6, 7))):
        return None
    w, h, x, y = r[3], r[4], r[6], r[7]
    return {"id": n, "fid": r[0], "type": r[1], "name": FURNITURE.get(r[1], (None,))[0], "room": r[2], "w": w, "h": h, "x": x,
            "y": y, "angle": r[9], "scale": r[12], "edit_type": r[13] if len(r) > 13 else None,
            "hidden": bool(r[15]) if len(r) > 15 else None,
            "x0": x - w / 2, "y0": y - h / 2, "x1": x + w / 2, "y1": y + h / 2, "raw": r}


def _obstacle(n, o):
    """One entry of strings [T map.py:5150-5226]; None when x, y, type or possibility do not parse."""
    if not isinstance(o, list) or len(o) < 4:
        return None
    x, y, kind, p = _f(o[0]), _f(o[1]), _i(o[2]), _f(o[3])
    if None in (x, y, kind, p):
        return None
    size = len(o)

    def text(i):
        return str(o[i]) if size > i and str(o[i]).strip() != "" else None

    last = str(o[-1])
    ignore = _i(o[18]) if size > 18 else (int(last) if len(last) == 1 and last in "01234" else 0)
    return {"n": n, "x": x, "y": y, "type": kind, "possibility": int(p * 100), "object_id": text(4),
            "file": text(5), "key": text(6), "pos_x": _f(text(7)), "pos_y": _f(text(8)), "width": _f(text(9)),
            "height": _f(text(10)), "picture_status": _i(text(11)) if size >= 13 else None,
            "index": _i(text(12)) if size >= 13 else None, "ignore": ignore if ignore is not None else 0, "raw": o}


_PT = ("beg_pt_x", "beg_pt_y", "end_pt_x", "end_pt_y")


def _segment(item, at):
    """at: index of the first coordinate in a list item (fixVersion 1); moved coords are then values 7-10."""
    if isinstance(item, dict):
        orig, now = [item.get(k) for k in _PT], [item.get("_" + k) for k in _PT]
        now = orig if now == [None] * 4 else now
    elif isinstance(item, list) and len(item) in (7, 11):
        orig = item[at:at + 4]
        now = item[7:] or orig
    else:
        return None
    if not all(_int(v) for v in orig + now):
        return None
    return {"x0": now[0], "y0": now[1], "x1": now[2], "y1": now[3], "orig": orig, "raw": item}


def _floor_plan(info):
    info = _dict(info) or {}
    storey = _dict((_list(info.get("storeys")) or [None])[0]) or {}
    compact = info.get("fixVersion") == 1
    rooms, doors = (storey.get("r"), storey.get("d")) if compact else (storey.get("rooms"), storey.get("doors"))
    if not (isinstance(rooms, list) and isinstance(doors, list)):
        return None
    out = {"rooms": [], "doors": [_segment(d, 3) for d in doors]}
    for r in rooms:
        r = _dict(r) or {}
        rid, walls = (r.get("i"), r.get("w")) if compact else (r.get("room_id"), r.get("walls"))
        if not (_int(rid) and isinstance(walls, list)):
            return None
        out["rooms"].append({"id": rid, "walls": [_segment(w, 1) for w in walls]})
    if None in out["doors"] or any(None in r["walls"] for r in out["rooms"]):
        return None
    return out


def _cleanset(tail):
    """{id: list} from `cleanset` (object or its JSON text) [T map.py:4520-4524]; None when absent or unreadable."""
    raw = tail.get("cleanset")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict):
        return None
    return {_id(k): v for k, v in raw.items()
            if _id(k) is not None and isinstance(v, list) and len(v) >= 3 and all(_int(x) for x in v)}


def _settings(v):
    if v is None:
        return None
    return {"suction": v[0], "water": v[1], "times": v[2], "order": v[3] if len(v) > 3 else 0,
            "mode": v[4] if len(v) > 4 else None, "mopping": v[5] if len(v) > 5 else None, "raw": v}


def _sequence(tail, cleanset, hidden):
    hid = set(hidden or ())
    area = _list(tail.get("cleanareaorder"))
    if area is not None:  # v2 [T map.py:4531-4542]
        pairs = []
        for item in area:
            if isinstance(item, dict) and item:
                k, v = next(iter(item.items()))
                if _id(k) is not None and _num(v):
                    pairs.append((v, _id(k)))
        return {"form": "cleanareaorder", "order": [i for _, i in sorted(pairs) if i not in hid]}
    order = _list(tail.get("cleanOrder"))
    if order is not None:  # unpinned: the write key, if the robot ever reports it back
        return {"form": "cleanOrder", "order": [i for i in order if _int(i) and i not in hid]}
    if cleanset is not None:  # v1: value 3 [T map.py:6537-6556]
        pairs = sorted((v[3], i) for i, v in cleanset.items() if len(v) > 3 and v[3] and i not in hid)
        return {"form": "cleanset", "order": [i for _, i in pairs]}
    return {"form": None, "order": []}


def _room(rid, info, cleanset, hidden, order):
    name, custom, rtype, index = mapimg._name(info, rid)
    material, direction, nei = info.get("material"), info.get("direction"), info.get("nei_id")
    return {"id": rid, "name": name, "custom_name": custom, "type": rtype, "index": index,
            "unique_id": info.get("roomID"), "material": material if _int(material) else None,
            "direction": direction if _int(direction) else None,
            "neighbours": [n for n in nei if _int(n)] if isinstance(nei, list) else None,
            "hidden": rid in hidden, "order": order.index(rid) + 1 if rid in order else None,
            "cleanset": _settings(cleanset.get(rid))}


def decode(tail, room_ids=None):
    """Model of one frame tail (see the module docstring)."""
    ok = isinstance(tail, dict)
    tail = tail if ok else {}
    seg_inf = {_id(k): v for k, v in (_dict(tail.get("seg_inf")) or {}).items() if _id(k) is not None}
    cleanset = _cleanset(tail)
    delsr = _list(tail.get("delsr"))
    hidden = sorted({i for i in delsr if _int(i)}) if delsr is not None else None
    sequence = _sequence(tail, cleanset, hidden)
    if room_ids is None:
        ids = set(seg_inf) | set(cleanset or ())
    else:  # hidden rooms have no pixels; Tasshack keeps their seg_inf entry on a saved map [T map.py:4705-4711]
        ids = {_id(i) for i in room_ids} - {None} | (set(hidden or ()) & set(seg_inf))
    rooms = {str(i): _room(i, _dict(seg_inf.get(i)) or {}, cleanset or {}, set(hidden or ()), sequence["order"])
             for i in sorted(ids)}
    vw = _dict(tail.get("vw")) or {}
    vws = _dict(tail.get("vws"))
    curtain = tail.get("curtain") if "curtain" in tail else tail.get("ct")
    curtain = _dict(curtain) or {}
    diff = _dict(tail.get("diff")) or {}
    obstacles = diff.get("ai_obstacle") if "ai_obstacle" in diff else tail.get("ai_obstacle")
    furniture = tail.get("funiture_info")
    router = _list(tail.get("whmp")) or _list(tail.get("wrp"))
    ris = tail.get("ris")
    return {
        "map_id": None,
        "saved_status": ris if _int(ris) else None,
        "custome_clean": tail.get("customeClean"),
        "rooms": rooms,
        "hidden": hidden,
        "sequence": sequence,
        "walls": _items(vw.get("line"), _line),
        "no_go": _items(vw.get("rect"), _rect),
        "no_mop": _items(vw.get("mop"), _rect),
        "carpets": {"added": _items(vw.get("addcpt"), _carpet), "deleted": _items(vw.get("nocpt"), _carpet),
                    "detected": _detected(tail)},
        "carpet_cleanset": tail.get("carpetcleanset"),
        "thresholds": None if vws is None else {
            "vwsl": _items(vws.get("vwsl"), _line), "npthrsd": _items(vws.get("npthrsd"), _line),
            "ramp": _items(vws.get("ramp"), _rect), "cliff": _items(vws.get("cliff"), _line)},
        "curtains": _items(curtain.get("line"), _line),
        "low_lying": _items(_sneak_raw(tail), _sneak),
        "obstacles": None if not isinstance(obstacles, list) else
        [o for o in (_obstacle(n, e) for n, e in enumerate(obstacles)) if o is not None],
        "router": {"x": router[0], "y": router[1], "raw": router}
        if router and len(router) > 1 and _num(router[0]) and _num(router[1]) else None,
        "furniture": None if not isinstance(furniture, list) else
        [f for f in (_furniture(n, r) for n, r in enumerate(furniture)) if f is not None],
        "floor_plan": _floor_plan(tail.get("walls_info")) if "walls_info" in tail else None,
        "raw": {k: tail[k] for k in _READ if k in tail} if ok else None,
    }


def from_frame(frame):
    try:
        tail = json.loads(frame.tail.decode("utf-8").strip(" \t\r\n\x00"))
    except (ValueError, UnicodeDecodeError):
        tail = None
    ids = None
    if frame.frame_type == ord("I") and frame.width * frame.height:
        room, _ = mapimg.decode_cells(frame.pixels, mapimg.layout_for(tail if isinstance(tail, dict) else {}))
        # a docked robot's frame after a map edit has no room pixels but a full cleanset: rooms come from the tail
        ids = {i for i in set(room) if 1 <= i <= 63} or None
    model = decode(tail, ids)
    model["map_id"] = frame.map_id
    return model


def _load(doc):
    if isinstance(doc, (bytes, str)):
        try:
            return json.loads(doc)
        except (ValueError, UnicodeDecodeError):
            return None
    return doc


def saved_maps(doc):
    doc = _load(doc)
    doc = doc if isinstance(doc, dict) else {}
    out = []
    for entry in doc.get("mapstr") if isinstance(doc.get("mapstr"), list) else []:
        if not isinstance(entry, dict):
            continue
        blob, frame, error = entry.get("map"), None, None
        if not isinstance(blob, str) or not blob:
            error = "missing"
        else:
            try:
                frame = frames.decode(blob)
            except ValueError as e:
                error = "encrypted" if str(e) == "encrypted frame" else "undecodable"
        angle, name, obj = _i(entry.get("angle")), entry.get("name"), entry.get("mapobj")
        map_id = frame.map_id if frame else None
        out.append({"map_id": map_id, "name": name if isinstance(name, str) else None,
                    "rotation": angle or 0,
                    "selected": map_id is not None and "curr_id" in doc and str(map_id) == str(doc["curr_id"]),
                    "object": obj if isinstance(obj, str) else None, "frame": frame, "error": error,
                    "keys": sorted(str(k) for k in entry)})
    return {"current": doc.get("curr_id"), "maps": out}


def recovery_maps(doc):
    doc = _load(doc)
    out = []
    for item in doc if isinstance(doc, list) else []:
        info = item.get("info") if isinstance(item, dict) else None
        for e in info if isinstance(info, list) else []:
            if not isinstance(e, dict):
                continue
            text = {k: e.get(k) if isinstance(e.get(k), str) else None for k in ("thb", "rismobj", "objname")}
            first = e.get("first")
            out.append({"map_id": item.get("id"), "time": e.get("time") if _int(e.get("time")) else None, **text,
                        "first": first if _int(first) else -1})
    return out


# ---------- inverse data for undo (F5) ----------

def _raw_list(d, key):
    v = d.get(key) if isinstance(d, dict) else None
    return v if isinstance(v, list) else []


def inverse(model, kind, ids=None):
    if kind not in TAIL_KINDS:
        raise ValueError(f"unknown map edit kind: {kind}")
    raw = model.get("raw")
    if raw is None:
        return None
    rooms = model["rooms"]
    if ids is not None and any(str(i) not in rooms for i in ids):
        return None
    pick = [str(i) for i in ids] if ids is not None else list(rooms)
    seg_inf = _dict(raw.get("seg_inf")) or {}
    if kind == "nsr":
        out = {}
        for k in pick:
            info = next((v for sk, v in seg_inf.items() if _id(sk) == int(k) and isinstance(v, dict)), None)
            if info is None:
                if ids is None:
                    continue
                out[k] = {"type": 0, "index": 0}  # unpinned
            else:
                out[k] = {f: info[f] for f in ("name", "type", "index", "roomID") if f in info}
        return {"nsr": out}
    if kind == "order":
        form = model["sequence"]["form"]
        if form == "cleanareaorder":
            return {"cleanareaorder": raw["cleanareaorder"]}
        return None if form is None else {"cleanOrder": model["sequence"]["order"]}
    if kind == "customeClean":
        sets = [(r["id"], r["cleanset"]["raw"]) for r in rooms.values() if r["cleanset"]]
        return {"customeClean": [[i] + v[:3] + v[4:] for i, v in sets]} if sets else None
    if kind == "nsm":
        out = {}
        for k in pick:
            r = rooms[k]
            if r["material"] is None:
                if ids is not None:
                    return None
                continue
            out[k] = {"material": r["material"], **({"direction": r["direction"]} if r["direction"] is not None else {})}
        return {"nsm": out}
    if kind == "delsr":
        return {"delsr": list(model["hidden"] or [])}
    if kind == "vw":
        vw = _dict(raw.get("vw")) or {}
        return {"vw": {**vw, **{k: _raw_list(vw, k) for k in ("line", "rect", "mop")}}}
    if kind == "cpt":
        return {"cpt": {k: _raw_list(raw.get("vw"), k) for k in ("addcpt", "nocpt")}}
    if kind == "carpetcleanset":
        return {"carpetcleanset": raw["carpetcleanset"]} if "carpetcleanset" in raw else None
    if kind == "vws":
        vws = _dict(raw.get("vws")) or {}
        return {"vws": {**vws, **{k: _raw_list(vws, k) for k in ("vwsl", "npthrsd", "ramp")}}}
    if kind == "curtain":
        ct = _dict(raw.get("curtain") if "curtain" in raw else raw.get("ct")) or {}
        return None if ct and "line" not in ct else {"curtain": {"line": _raw_list(ct, "line")}}
    if kind == "asa":
        return _asa(raw)
    router = model["router"]  # wrp
    return {"wrp": [router["x"], router["y"]]} if router else None


def _asa(raw):
    areas = _sneak_raw(raw)
    if areas is not None and not isinstance(areas, list):
        return None
    asa, hide = [], []
    for a in areas or () if not ("asa" in raw and "hide_sneak" in raw) else ():
        if not (isinstance(a, dict) and _int(a.get("id")) and isinstance(a.get("roi"), list)):
            return None
        if a.get("type") == SNEAK_MANUAL and a.get("hide") in (None, 0) and len(a["roi"]) == 8:
            asa.append(a["roi"])
        elif a.get("type") == SNEAK_AUTO and a.get("hide") in (None, 0, 1, SNEAK_HIDDEN_BY_USER):
            hide += [a["id"]] if a.get("hide") == SNEAK_HIDDEN_BY_USER else []
        else:
            return None
    if "asa" in raw:
        asa = raw["asa"]
    if "hide_sneak" in raw:
        hide = raw["hide_sneak"]
    return {"asa": asa, "hide_sneak": hide} if isinstance(asa, list) and isinstance(hide, list) else None


def inverse_map_list(saved, kind, map_id):
    if kind not in LIST_KINDS:
        raise ValueError(f"unknown map list edit kind: {kind}")
    maps = saved.get("maps") or []
    if kind == "sm":
        sel = next((m["map_id"] for m in maps if m["selected"]), None)
        return None if sel is None else {"sm": {}, "mapid": sel}
    m = next((m for m in maps if m["map_id"] is not None and m["map_id"] == map_id), None)
    if m is None:
        return None
    if kind == "nrism":
        return {"nrism": {str(map_id): {"name": m["name"]}}}
    return {"smra": {str(map_id): {"ra": m["rotation"]}}}
