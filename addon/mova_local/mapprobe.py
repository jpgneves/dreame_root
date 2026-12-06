"""Read-only map probe (ENTITIES §11 slice 6): `python -m mova_local.mapprobe <file> [--rooms <json>]`.

<file> is a saved-map upload `/9` (JSON with `mapstr`) or one encoded frame text. Prints header fields, tail key
names (never values), a pixel histogram and the room boxes each layout of §6.3 would give. With --rooms (the
integration's saved-map camera state, its attributes, or its `rooms` object), also how many boxes each layout
matches. Reads local files only.
"""
import argparse
import json
import sys
from collections import Counter

from . import frames, mapdata, mapimg


def _keys(d):
    return ", ".join(sorted(str(k) for k in d))


def _theirs(path):
    doc = json.loads(open(path, "rb").read())
    if isinstance(doc, dict) and isinstance(doc.get("attributes"), dict):
        doc = doc["attributes"]
    if isinstance(doc, dict) and isinstance(doc.get("rooms"), dict):
        doc = doc["rooms"]
    if not isinstance(doc, dict):
        raise ValueError("no rooms object")
    return {str(k): tuple(v.get(c) for c in ("x0", "y0", "x1", "y1")) for k, v in doc.items() if isinstance(v, dict)}


def _report(frame, theirs, out):
    tail = mapimg.tail_json(frame)
    ft = chr(frame.frame_type) if 32 < frame.frame_type < 127 else frame.frame_type
    out(f"  header: map_id={frame.map_id} frame_id={frame.frame_id} frame_type={ft} "
        f"robot=({frame.robot_x}, {frame.robot_y}, {frame.robot_angle}) "
        f"charger=({frame.charger_x}, {frame.charger_y}, {frame.charger_angle}) grid={frame.grid_size} "
        f"width={frame.width} height={frame.height} left={frame.left} top={frame.top}")
    out(f"  tail keys: {_keys(tail) or '(none or not JSON)'}")
    out(f"  origin in tail: {'yes (boxes use it, not the header)' if 'origin' in tail else 'no'}")
    seg = tail.get("seg_inf")
    if isinstance(seg, dict):
        sub = set()
        for v in seg.values():
            sub.update(v if isinstance(v, dict) else ())
        out(f"  seg_inf ids: {_keys(seg)}")
        out(f"  seg_inf subkeys: {_keys(sub)}")
    else:
        out("  seg_inf: absent")
    out(f"  layout by tail rules: {mapimg.layout_for(tail)}")
    hist = sorted(Counter(frame.pixels).items())
    out(f"  histogram ({len(hist)} distinct byte values, value=count):")
    for i in range(0, len(hist), 8):
        out("    " + " ".join(f"0x{v:02x}={n}" for v, n in hist[i:i + 8]))
    if frame.width * frame.height == 0 or frame.grid_size <= 0:
        out("  no cells: no boxes")
        return
    for lay in mapimg.LAYOUTS:
        rooms, grid, _ = mapimg.rooms(frame, lay)
        _, image = mapimg.decode_cells(frame.pixels, lay)
        outside, floor, wall = grid.count(0), grid.count(mapimg.FLOOR), grid.count(mapimg.WALL)
        border = image.count(mapimg.WALL) - wall
        room = len(grid) - outside - floor - wall - border
        out(f"  layout {lay}: {len(rooms)} rooms")
        out(f"    cells: outside={outside} room={room} border={border} floor={floor} wall={wall}")
        for k, r in rooms.items():
            out(f"    room {k}: x0={r['x0']} y0={r['y0']} x1={r['x1']} y1={r['y1']} cells={grid.count(r['room_id'])}")
        if theirs is not None:
            ours = {k: (r["x0"], r["y0"], r["x1"], r["y1"]) for k, r in rooms.items()}
            num = sorted(theirs, key=lambda k: (len(k), k))
            equal = [k for k in num if ours.get(k) == theirs[k]]
            differ = [k for k in num if k in ours and ours[k] != theirs[k]]
            missing = [k for k in num if k not in ours]
            extra = [k for k in ours if k not in theirs]
            out(f"  compare layout {lay}: {len(equal)}/{len(theirs)} equal; differ: [{', '.join(differ)}]; "
                f"missing here: [{', '.join(missing)}]; extra here: [{', '.join(extra)}]")


def _shape(tail, out):
    """Phase 2 live check (F4): key names and list lengths of the tail, never values."""
    if not isinstance(tail, dict):
        out("  tail: not an object")
        return
    out(f"  tail keys: {_keys(tail)}")
    for k in ("vw", "vws", "curtain", "diff", "rec_vw", "carpet_info", "carpet_polygon", "seg_inf", "cleanset"):
        v = tail.get(k)
        if isinstance(v, str) and k == "cleanset":
            try:
                v = json.loads(v)
            except ValueError:
                pass
        if isinstance(v, dict):
            subs = {}
            for sk, sv in v.items():
                name = "<id>" if str(sk).isdigit() else str(sk)
                if isinstance(sv, list):
                    desc = (f"items of len {sorted({len(x) for x in sv})}" if sv and all(isinstance(x, list) for x in sv)
                            else f"list len {len(sv)}")
                else:
                    desc = f"keys {sorted(sv)}" if isinstance(sv, dict) else type(sv).__name__
                subs.setdefault(name, set()).add(desc)
            out(f"  {k}: " + "; ".join(f"{n}: {sorted(d)}" for n, d in sorted(subs.items())))
        elif v is not None:
            out(f"  {k}: {type(v).__name__}")
    for k in ("ai_obstacle", "cleanareaorder", "cleanOrder", "delsr", "whmp", "wrp", "ct", "customeClean", "ris"):
        v = tail.get(k)
        if isinstance(v, list):
            out(f"  {k}: list of {len(v)}, item lengths {sorted({len(x) for x in v if isinstance(x, (list, dict))})}")
        elif v is not None:
            out(f"  {k}: {type(v).__name__}")
    m = mapdata.decode(tail)
    present = sorted(k for k in ("walls", "no_go", "no_mop", "thresholds", "curtains", "obstacles", "router")
                     if m[k] is not None)
    out(f"  model: rooms={len(m['rooms'])} sequence.form={m['sequence']['form']} features present={present}")


def _decode(text):
    try:
        return frames.decode(text), None
    except ValueError as e:
        return None, "not decodable (encrypted)" if str(e) == "encrypted frame" else "not decodable"


def main(argv=None, out=print):
    ap = argparse.ArgumentParser(prog="python -m mova_local.mapprobe", description=__doc__.splitlines()[0])
    ap.add_argument("file")
    ap.add_argument("--rooms", help="JSON of the integration's saved-map camera rooms, to compare boxes")
    args = ap.parse_args(argv)
    try:
        data = open(args.file, "rb").read()
        theirs = _theirs(args.rooms) if args.rooms else None
    except (OSError, ValueError) as e:
        out(f"cannot read input: {type(e).__name__}")
        return 2
    try:
        doc = json.loads(data)
    except ValueError:
        doc = None
    if isinstance(doc, dict) and "mapstr" in doc:
        out(f"file: upload /9 JSON; top-level keys: {_keys(doc)}")
        curr = doc.get("curr_id")
        out(f"curr_id: {'absent' if curr is None else type(curr).__name__}")
        maps = doc["mapstr"] if isinstance(doc["mapstr"], list) else []
        out(f"entries: {len(maps)}")
        for i, entry in enumerate(maps):
            if not isinstance(entry, dict):
                out(f"entry {i}: not an object")
                continue
            out(f"entry {i} keys: {_keys(entry)}")
            frame, err = _decode(entry["map"]) if isinstance(entry.get("map"), str) else (None, "not decodable")
            if curr is not None:
                by = ["index"] if str(curr) == str(i) else []
                by += [f"entry field {k}" for k, v in sorted(entry.items()) if k != "map" and str(v) == str(curr)]
                if frame is not None and str(frame.map_id) == str(curr):
                    by.append("header map_id")
                out(f"curr_id matches entry {i} by: {', '.join(by)}" if by else f"curr_id matches entry {i}: no")
            if frame is None:
                out(f"entry {i}: {err}")
                continue
            _report(frame, theirs, out)
            _shape(mapimg.tail_json(frame), out)
        return 0
    frame, err = _decode(data.decode("utf-8", "replace"))
    if frame is None:
        out(f"file: {err}")
        return 1
    out("file: one frame")
    _report(frame, theirs, out)
    _shape(mapimg.tail_json(frame), out)
    return 0


def probe(path):
    """The probe's text for one local file (the debug endpoint's GET /debug/mapprobe)."""
    lines = []
    main([str(path)], out=lines.append)
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
