"""Saved map -> rooms, calibration and an indexed PNG; live frame header/tail -> pose and segments (ENTITIES §6).

Pure: no I/O, no logging of map values. Layout tables follow Tasshack dreame-vacuum v2.0.3 dreame/map.py
(`decode_map_data_from_partial`, `get_segments`); room type names from dreame/types.py (MIT).
"""
import base64
import binascii
import json
import re
import struct
import zlib
from dataclasses import dataclass

LAYOUTS = ("A", "B", "C")
OUTSIDE, FLOOR, WALL = 0, 254, 255
NO_POSE = 32767
SCALE_MAX_PIXELS = 4_000_000
CARPET_RUNS_MAX = 600
PATH_POINTS_MAX = 1500
OBSTACLES_MAX = 60
_TR_TOKEN = re.compile(r"([MWSLl])(-?\d+),(-?\d+)")

# ObstacleType code -> (human label, icon category) [T dreame/types.py:1399-1435]
OBSTACLE_TYPES = {
    0: ("Obstacle", "alert"),
    128: ("Base", "dock"),
    129: ("Scale", "scale"),
    130: ("Thread", "cable"),
    131: ("Cable / Wire", "cable"),
    132: ("Toy", "toy"),
    133: ("Shoes", "shoe"),
    134: ("Sock", "shoe"),
    135: ("Pet Waste", "poop"),
    136: ("Trash Can", "trash"),
    137: ("Fabric", "fabric"),
    138: ("Power Strip", "cable"),
    139: ("Liquid Stain", "stain"),
    142: ("Obstacle", "alert"),
    158: ("Pet", "pet"),
    163: ("Cleaning Tool", "fabric"),
    169: ("Detected Stain", "stain"),
    200: ("Blocked Room", "alert"),
    201: ("Low Furniture", "furniture"),
    202: ("Tough Stain", "stain"),
    204: ("Furniture Leg", "furniture"),
    205: ("Large Debris", "debris"),
    206: ("Dried Stain", "stain"),
    209: ("Pet Bowl", "pet_bowl"),
    210: ("Pet Bed", "pet_bowl"),
    214: ("Cleaned Stain", "stain"),
    215: ("Skipped Stain", "stain"),
    216: ("Cleaned Stain", "stain"),
    217: ("Cleaned Debris", "debris"),
    225: ("Hair", "debris"),
    226: ("Paper", "fabric"),
    228: ("Cleaned Hair", "debris"),
    229: ("Clutter", "alert"),
}

ROOM_TYPE_NAMES = {
    0: "Room", 1: "Living Room", 2: "Primary Bedroom", 3: "Study", 4: "Kitchen", 5: "Dining Hall",
    6: "Bathroom", 7: "Balcony", 8: "Corridor", 9: "Utility Room", 10: "Closet", 11: "Meeting Room",
    12: "Office", 13: "Fitness Area", 14: "Recreation Area", 15: "Secondary Bedroom",
}

# Palette (§6.6): 0 outside (alpha 0), 1 wall, 2 floor without a room, 3..6 room colours for color_index 0..3.
PALETTE = [(0, 0, 0), (128, 128, 128), (212, 212, 212),
           (110, 165, 235), (240, 165, 100), (115, 200, 130), (200, 130, 215)]


def _cell(p, layout):
    """One pixel byte -> (room grid value with borders as their room, image value with borders as wall)."""
    if layout == "A":
        rid = p & 0x3F
        if p & 0x80:
            return (rid, WALL) if rid else (WALL, WALL)
        return (rid, rid)  # bit 6 = carpet, ignored
    if layout == "B":
        rid = p >> 2
        if rid == 63:
            return WALL, WALL
        if rid == 62:
            return FLOOR, FLOOR
        if rid == 61:
            return OUTSIDE, OUTSIDE  # unknown: not drawn (the spec gives it no grid value)
        if rid:
            return rid, rid
        return ((WALL, WALL) if p == 2 else (FLOOR, FLOOR)) if p else (OUTSIDE, OUTSIDE)
    rid, wall = p & 0x1F, (p >> 5) & 3  # C; bit 7 = carpet
    if rid == 0:
        return OUTSIDE, OUTSIDE
    if wall == 3:
        return WALL, WALL  # hidden: excluded from rooms, as get_segments does
    if rid == 31:
        return (WALL, WALL) if wall else (FLOOR, FLOOR)
    return (rid, WALL) if wall else (rid, rid)


_TABLES = {lay: tuple(bytes(_cell(p, lay)[i] for p in range(256)) for i in (0, 1)) for lay in LAYOUTS}


def _is_carpet_byte(p, layout):
    """True when pixel byte `p` carries the saved-map carpet flag on a floor/room cell (§6.3)."""
    if layout == "A":
        return bool((p & 0x80) == 0 and (p & 0x3F) and (p & 0x40))
    if layout == "B":
        rid = p >> 2
        return bool((p & 3) == 3 and (1 <= rid <= 60 or (rid == 0 and (p & 0x3F) in (1, 3))))
    rid, wall = p & 0x1F, (p >> 5) & 3
    return bool((p & 0x80) and 1 <= rid <= 30 and wall != 3)


_CARPET_TABLES = {lay: bytes(1 if _is_carpet_byte(p, lay) else 0 for p in range(256)) for lay in LAYOUTS}


def decode_cells(pixels, layout):
    """(room, image): bytes per cell, index width*y+x. room: 0 outside, 1..63 room (border included), 254 floor,
    255 wall. image: the same with a room's border as wall."""
    room_t, image_t = _TABLES[layout]
    return pixels.translate(room_t), pixels.translate(image_t)


def carpet_runs(pixels, width, height, layout, cap=CARPET_RUNS_MAX):
    """Horizontal RLE runs [x_start, y, count, ...] of carpet-flagged pixels; capped at `cap` runs."""
    flags = pixels.translate(_CARPET_TABLES[layout])
    if not any(flags):
        return []
    runs = []
    for y in range(height):
        row = flags[y * width:(y + 1) * width]
        if not any(row):
            continue
        x = 0
        while x < width:
            x0 = row.find(1, x)
            if x0 == -1:
                break
            x1 = row.find(0, x0 + 1)
            if x1 == -1:
                x1 = width
            runs.extend((x0, y, x1 - x0))
            if len(runs) >= cap * 3:
                return runs
            x = x1
    return runs


def tail_json(frame):
    try:
        tail = json.loads(frame.tail.decode("utf-8").strip(" \t\r\n\x00"))
    except (ValueError, UnicodeDecodeError):
        return {}
    return tail if isinstance(tail, dict) else {}


def layout_for(tail):
    """The layout the integration would pick for an I frame (§6.3)."""
    if tail.get("fsm") == 1:
        return "B"
    if any(k in tail for k in ("saveMapId", "cover", "diff", "curtain")):
        return "C"
    return "A"


def _int(v):
    return type(v) is int


def origin(frame, tail):
    """(left, top): the tail's `origin` overrides the header (§6.2)."""
    o = tail.get("origin")
    if isinstance(o, list) and len(o) > 1 and _int(o[0]) and _int(o[1]):
        return o[0], o[1]
    return frame.left, frame.top


def bounds(room, width, height):
    """{id: [minx, miny, maxx, maxy]} for every room id 1..63 with at least one cell."""
    out = {}
    for y in range(height):
        row = room[y * width:(y + 1) * width]
        for rid in set(row):
            if not 1 <= rid <= 63:
                continue
            x0, x1 = row.find(rid), row.rfind(rid)
            b = out.get(rid)
            if b is None:
                out[rid] = [x0, y, x1, y]
            else:
                b[0], b[2], b[3] = min(b[0], x0), max(b[2], x1), y
    return out


def _label(room, width, rid, b):
    """Cell of the middle of the longest run of the room on the box's middle row (§6.5)."""
    y = (b[1] + b[3]) // 2
    row = room[y * width:(y + 1) * width]
    best, x, start = (0, (b[0] + b[2]) // 2), b[0], None
    while x <= b[2] + 1:
        inside = x <= b[2] and row[x] == rid
        if inside and start is None:
            start = x
        elif not inside and start is not None:
            if x - start > best[0]:
                best = (x - start, start + (x - start - 1) // 2)
            start = None
        x += 1
    return best[1], y


def _pixel_neighbours(room, width, height):
    """Room pairs touching directly or across one cell (a thin wall), along rows and columns."""
    pairs = set()
    rows = [room[y * width:(y + 1) * width] for y in range(height)]
    for y, row in enumerate(rows):
        others = [row[1:], row[2:]] + [rows[y + d] for d in (1, 2) if y + d < height]
        for other in others:
            pairs.update((a, b) for a, b in zip(row, other) if a != b and 1 <= a <= 63 and 1 <= b <= 63)
    out = {}
    for a, b in pairs:
        out.setdefault(a, set()).add(b)
        out.setdefault(b, set()).add(a)
    return out


def _colours(ids, seg_inf, room, width, height):
    """Ascending id, lowest index no already-coloured neighbour has (§6.5). Neighbours from nei_id when the tail
    has it for a room, else from pixels; made symmetric."""
    nei = {rid: set() for rid in ids}
    pix = None
    for rid in ids:
        listed = (seg_inf.get(str(rid)) or {}).get("nei_id") if isinstance(seg_inf.get(str(rid)), dict) else None
        if isinstance(listed, list):
            found = {n for n in listed if _int(n)}
        else:
            if pix is None:
                pix = _pixel_neighbours(room, width, height)
            found = pix.get(rid, set())
        for n in found:
            if n in nei and n != rid:
                nei[rid].add(n)
                nei[n].add(rid)
    colour = {}
    for rid in sorted(ids):
        used = {colour[n] for n in nei[rid] if n in colour}
        # shortcut: a fifth colour is needed when four coloured neighbours surround a room; reuse id % 4 then
        colour[rid] = next((i for i in range(4) if i not in used), rid % 4)
    return colour


def _name(info, rid):
    """(name, custom name or None, type, index) as Tasshack `Segment.set_name`."""
    rtype = info.get("type") if _int(info.get("type")) else 0
    index = info.get("index") if _int(info.get("index")) else 0
    custom = None
    raw = info.get("name")
    if isinstance(raw, str) and raw:
        try:
            custom = base64.b64decode(raw, validate=True).decode("utf-8") or None
        except (binascii.Error, ValueError):
            custom = None
    if custom:
        name = custom
    elif rtype != 0 and rtype in ROOM_TYPE_NAMES:
        name = ROOM_TYPE_NAMES[rtype] + (f" {index + 1}" if index > 0 else "")
    else:
        name = f"Room {rid}"
    return name, custom, rtype, index


def rooms(frame, layout):
    """(rooms attribute keyed by str id, room grid, (left, top)) for a saved map frame (§6.5)."""
    tail = tail_json(frame)
    left, top = origin(frame, tail)
    g, w, h = frame.grid_size, frame.width, frame.height
    room, _ = decode_cells(frame.pixels, layout)
    boxes = bounds(room, w, h)
    seg_inf = tail.get("seg_inf") if isinstance(tail.get("seg_inf"), dict) else {}
    delsr = tail.get("delsr")
    hidden = {i for i in delsr if _int(i)} if isinstance(delsr, list) else set()
    colour = _colours(boxes, seg_inf, room, w, h)
    out = {}
    for rid in sorted(boxes):
        b = boxes[rid]
        info = seg_inf.get(str(rid)) if isinstance(seg_inf.get(str(rid)), dict) else {}
        name, custom, rtype, index = _name(info, rid)
        lx, ly = _label(room, w, rid, b)
        r = {"room_id": rid, "name": name, "type": rtype, "index": index, "color_index": colour[rid],
             "x0": left + b[0] * g, "y0": top + b[1] * g, "x1": left + b[2] * g + g, "y1": top + b[3] * g + g,
             "x": left + lx * g + g // 2, "y": top + ly * g + g // 2}
        if rid in hidden:
            r["hidden"] = True
        if custom:
            r["custom_name"] = custom
        mat, direction = info.get("material"), info.get("direction")
        if _int(mat):
            if mat == 3:  # v1 wood vertical [T dreame/map.py:4729-4738]
                mat, direction = 1, 90
            elif mat == 4:  # v1 wood horizontal
                mat, direction = 1, 0
            r["material"] = mat
        if _int(direction):
            r["direction"] = direction
        out[str(rid)] = r
    return out, room, (left, top)


def _num(v):
    return type(v) in (int, float) and not isinstance(v, bool)


def _sorted_box(item):
    if isinstance(item, list) and len(item) >= 4 and all(_num(v) for v in item[:4]):
        x0, x1 = sorted((int(round(item[0])), int(round(item[2]))))
        y0, y1 = sorted((int(round(item[1])), int(round(item[3]))))
        return [x0, y0, x1, y1]
    return None


def zones_from_tail(tail):
    """{"no_go": [...], "no_mop": [...], "virtual_walls": [...]} in robot mm from `vw`."""
    vw = tail.get("vw") if isinstance(tail.get("vw"), dict) else {}
    no_go = [b for i in (vw.get("rect") or ()) if isinstance(vw.get("rect"), list) and (b := _sorted_box(i))]
    no_mop = [b for i in (vw.get("mop") or ()) if isinstance(vw.get("mop"), list) and (b := _sorted_box(i))]
    walls = [[int(round(i[0])), int(round(i[1])), int(round(i[2])), int(round(i[3]))]
             for i in (vw.get("line") or ()) if isinstance(vw.get("line"), list)
             and isinstance(i, list) and len(i) >= 4 and all(_num(v) for v in i[:4])]
    return {"no_go": no_go, "no_mop": no_mop, "virtual_walls": walls}


def obstacles_from_tail(tail, cap=OBSTACLES_MAX):
    """Sanitized AI obstacle markers `[{"x", "y", "type", "label", "icon", "confidence"}, ...]` in robot mm.
    Never exposes file/key paths (R6); skips ignored/hidden entries (ignore 1, 2, 4)."""
    diff = tail.get("diff") if isinstance(tail.get("diff"), dict) else {}
    raw_list = diff.get("ai_obstacle") if "ai_obstacle" in diff else tail.get("ai_obstacle")
    if not isinstance(raw_list, list) or not raw_list:
        return []
    out = []
    for item in raw_list:
        if not isinstance(item, list) or len(item) < 4:
            continue
        try:
            x, y = float(item[0]), float(item[1])
            kind = int(item[2])
            prob = float(item[3])
        except (TypeError, ValueError, OverflowError):
            continue
        if not (x == x and y == y and prob == prob) or abs(x) > 1_000_000 or abs(y) > 1_000_000:
            continue
        last = str(item[-1])
        try:
            ignore = int(item[18]) if len(item) > 18 else (int(last) if len(last) == 1 and last in "01234" else 0)
        except (TypeError, ValueError):
            ignore = 0
        if ignore in (1, 2, 4):
            continue
        label, icon = OBSTACLE_TYPES.get(kind, ("Obstacle", "alert"))
        conf = max(0, min(100, int(round(prob * 100 if prob <= 1.0 else prob))))
        out.append({"x": round(x, 1), "y": round(y, 1), "type": kind, "label": label, "icon": icon, "confidence": conf})
        if len(out) >= cap:
            break
    return out


def carpets_from_tail(tail):
    """Normalized carpet shapes from `vw.addcpt` and `carpet_polygon` / `carpet_info` (excluding `vw.nocpt`)."""
    out = []
    vw = tail.get("vw") if isinstance(tail.get("vw"), dict) else {}
    deleted = [b for i in (vw.get("nocpt") or ()) if isinstance(vw.get("nocpt"), list) and (b := _sorted_box(i))]

    def _masked(box):
        cx, cy = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
        return any(d[0] <= cx <= d[2] and d[1] <= cy <= d[3] for d in deleted)

    addcpt = vw.get("addcpt")
    if isinstance(addcpt, list):
        for item in addcpt:
            if not (isinstance(item, list) and len(item) >= 4 and all(_num(v) for v in item[:4])):
                continue
            shape = item[5] if len(item) > 5 and _int(item[5]) else 0
            if shape == 1:
                cx, cy = int(round(item[0])), int(round(item[1]))
                rx, ry = abs(int(round(item[2]))), abs(int(round(item[3])))
                box = [cx - rx, cy - ry, cx + rx, cy + ry]
                if rx > 0 and ry > 0 and not _masked(box):
                    out.append({"kind": "ellipse", "cx": cx, "cy": cy, "rx": rx, "ry": ry, "box": box})
            else:
                box = _sorted_box(item)
                if box and not _masked(box):
                    out.append({"kind": "rect", "box": box})

    poly = tail.get("carpet_polygon")
    if isinstance(poly, dict) and poly:
        for v in poly.values():
            coords = v[0] if isinstance(v, list) and v and isinstance(v[0], list) else None
            hidden = len(v) > 2 and bool(v[2]) if isinstance(v, list) else False
            if hidden or not coords or len(coords) < 6 or len(coords) % 2 or not all(_num(c) for c in coords):
                continue
            pts = [int(round(c)) for c in coords[:120]]
            xs, ys = pts[0::2], pts[1::2]
            box = [min(xs), min(ys), max(xs), max(ys)]
            if not _masked(box):
                out.append({"kind": "poly", "points": pts, "box": box})
    elif isinstance(tail.get("carpet_info"), dict):
        for v in tail["carpet_info"].values():
            box = _sorted_box(v)
            if box and not _masked(box):
                out.append({"kind": "rect", "box": box})
    return out


def decode_path(tr, max_points=PATH_POINTS_MAX):
    """Decodes Dreame `tr` path text into compact polylines `[[mode, x0, y0, x1, y1, ...], ...]`.

    Operators [T dreame/map.py:4431-4458, 8367-8384]:
    - `S` (sweep), `W` (mop/wash), `M` (move/transit): absolute (x, y) in robot mm; starts a new polyline.
    - `l`: absolute (x, y) in robot mm (P-frame continuation); continues the active polyline.
    - `L`: relative delta (dx, dy) in robot mm from the previous point; ignored before the first absolute point.
    Collinear intermediate points are merged and output is capped to the newest `max_points` points.
    """
    if not isinstance(tr, str) or not tr:
        return []
    segments = []
    cur_mode = "S"
    pts = []  # [(x, y), ...]
    cx = cy = 0
    have_pos = False

    def _append_pt(nx, ny):
        if pts and pts[-1] == (nx, ny):
            return
        if len(pts) >= 2:
            (x0, y0), (x1, y1) = pts[-2], pts[-1]
            dx1, dy1 = x1 - x0, y1 - y0
            dx2, dy2 = nx - x1, ny - y1
            if dx1 * dy2 == dy1 * dx2 and dx1 * dx2 + dy1 * dy2 >= 0:
                pts[-1] = (nx, ny)
                return
        pts.append((nx, ny))

    def _flush():
        if len(pts) >= 2:
            flat = [cur_mode]
            for px, py in pts:
                flat.extend((px, py))
            segments.append(flat)

    for m in _TR_TOKEN.finditer(tr):
        op, x, y = m.group(1), int(m.group(2)), int(m.group(3))
        if op in ("S", "W", "M"):
            _flush()
            cur_mode = op
            cx, cy, have_pos = x, y, True
            pts = [(cx, cy)]
        elif op == "l":
            cx, cy, have_pos = x, y, True
            if not pts:
                cur_mode = "S"
                pts = [(cx, cy)]
            else:
                _append_pt(cx, cy)
        elif op == "L":
            if not have_pos:
                continue
            cx += x
            cy += y
            _append_pt(cx, cy)
    _flush()

    if max_points and max_points > 1:
        total = sum((len(s) - 1) // 2 for s in segments)
        if total > max_points:
            kept, rem = [], max_points
            for seg in reversed(segments):
                n = (len(seg) - 1) // 2
                if n <= rem:
                    kept.append(seg)
                    rem -= n
                else:
                    if rem >= 2:
                        kept.append([seg[0], *seg[1 + (n - rem) * 2:]])
                    break
                if rem <= 0:
                    break
            segments = list(reversed(kept))
    return segments


# ---------- image ----------

def scale_for(width, height):
    s = 4
    while s > 1 and width * height * s * s > SCALE_MAX_PIXELS:
        s //= 2
    return s


def _chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def png(index_rows, width, palette, opaque_from=1):
    """Indexed 8-bit PNG; entries below `opaque_from` are fully transparent."""
    raw = b"".join(b"\x00" + bytes(r) for r in index_rows)
    height = len(raw) // (width + 1)
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 3, 0, 0, 0))
            + _chunk(b"PLTE", b"".join(bytes(c) for c in palette))
            + _chunk(b"tRNS", bytes(opaque_from))
            + _chunk(b"IDAT", zlib.compress(raw, 9))
            + _chunk(b"IEND", b""))


def render(image_cells, width, height, colour, scale):
    """PNG of the image grid: rows flipped (row 0 = highest y), each cell `scale` x `scale` pixels (§6.6)."""
    lut = bytearray(256)
    lut[WALL], lut[FLOOR] = 1, 2
    for rid, ci in colour.items():
        lut[rid] = 3 + ci
    idx = image_cells.translate(bytes(lut))
    rows = []
    for y in range(height - 1, -1, -1):
        row = idx[y * width:(y + 1) * width]
        wide = bytearray(width * scale)
        for i in range(scale):
            wide[i::scale] = row
        rows.extend([wide] * scale)
    return png(rows, width * scale, PALETTE)


def calibration(left, top, grid, height, scale):
    """Three robot points -> image pixels, as the page's affine() reads them (§6.6)."""
    return [{"vacuum": {"x": vx, "y": vy},
             "map": {"x": int((vx - left) / grid * scale), "y": int((top + height * grid - vy) / grid * scale)}}
            for vx, vy in ((0, 0), (1000, 0), (0, 1000))]


# ---------- model ----------

@dataclass(frozen=True)
class SavedMap:
    map_id: int
    layout: str
    left: int
    top: int
    grid: int
    width: int
    height: int
    room: bytes  # room grid, borders as their room
    rooms: dict  # the camera's `rooms` attribute
    charger: object  # {"x","y","a"} or None
    png: bytes
    scale: int
    calibration: list
    updated_at: object  # ISO text given by the caller; only an image change sets it
    carpets: list = ()
    carpet_runs: list = ()
    zones: dict = None
    obstacles: list = ()


def build(frame, layout=None, updated_at=None):
    """SavedMap from a decoded saved-map frame, or None when it has no cells. `layout` defaults to `layout_for`."""
    if frame.width * frame.height == 0 or frame.grid_size <= 0:
        return None
    tail = tail_json(frame)
    layout = layout or layout_for(tail)
    attr, room, (left, top) = rooms(frame, layout)
    _, image = decode_cells(frame.pixels, layout)
    s = scale_for(frame.width, frame.height)
    colour = {int(k): r["color_index"] for k, r in attr.items()}
    charger = _pose(frame.charger_x, frame.charger_y, frame.charger_angle, tail.get("nc"))
    c_shapes = carpets_from_tail(tail)
    c_runs = carpet_runs(frame.pixels, frame.width, frame.height, layout)
    z_info = zones_from_tail(tail)
    obs = obstacles_from_tail(tail)
    return SavedMap(frame.map_id, layout, left, top, frame.grid_size, frame.width, frame.height, room, attr,
                    charger, render(image, frame.width, frame.height, colour, s), s,
                    calibration(left, top, frame.grid_size, frame.height, s), updated_at,
                    c_shapes, c_runs, z_info, obs)


def _pose(x, y, a, off=None):
    if off or a == NO_POSE or (x == NO_POSE and y == NO_POSE):
        return None
    return {"x": x, "y": y, "a": a}


def vacuum_position(saved, live, on_dock):
    """Charger position while on the dock, else the newest live frame's robot pose; None when unknown."""
    if on_dock:
        return saved.charger
    if live is None:
        return None
    return _pose(live.robot_x, live.robot_y, live.robot_angle, tail_json(live).get("nr"))


def segments(live, task_open):
    """(completed, pending) room ids from the newest live frame's tail; None when no task is open or a key is
    missing."""
    if not task_open or live is None:
        return None, None
    tail = tail_json(live)

    def ids(key):
        v = tail.get(key)
        if not isinstance(v, list):
            return None
        return [i[0] for i in v if isinstance(i, list) and len(i) == 1 and _int(i[0])]

    return ids("combinecleanedarea"), ids("combinenotcleanedarea")


def current_room(saved, pos):
    """Room id under the pose; else the smallest room box containing it; else None (§6.5)."""
    if not pos:
        return None
    x, y = pos["x"], pos["y"]
    cx, cy = (x - saved.left) // saved.grid, (y - saved.top) // saved.grid
    if 0 <= cx < saved.width and 0 <= cy < saved.height:
        rid = saved.room[cy * saved.width + cx]
        if 1 <= rid <= 63 and not saved.rooms.get(str(rid), {}).get("hidden"):
            return rid
    inside = [((r["x1"] - r["x0"]) * (r["y1"] - r["y0"]), r["room_id"]) for r in saved.rooms.values()
              if not r.get("hidden") and r["x0"] <= x < r["x1"] and r["y0"] <= y < r["y1"]]
    return min(inside)[1] if inside else None


def live_obstacles_for_map(live, map_id):
    """Obstacles from `live` frame tail when `live` belongs to `map_id` (or omits `curid`), else None."""
    if live is None:
        return None
    tail = tail_json(live)
    if not tail:
        return None
    curid = tail.get("curid")
    if curid is not None and str(curid) != str(map_id):
        return None
    diff = tail.get("diff") if isinstance(tail.get("diff"), dict) else {}
    if "ai_obstacle" not in diff and "ai_obstacle" not in tail:
        return None
    return obstacles_from_tail(tail)


def camera_attributes(saved, live, on_dock, task_open, path_text=None, saved_maps=None, obstacles=None):
    completed, pending = segments(live, task_open)
    raw_tr = path_text if isinstance(path_text, str) and path_text else (
        tail_json(live).get("tr") if live is not None else "")
    zones = saved.zones or {"no_go": [], "no_mop": [], "virtual_walls": []}
    c_grid = ({"left": saved.left, "top": saved.top, "grid": saved.grid, "runs": list(saved.carpet_runs)}
              if saved.carpet_runs else None)
    maps = (list(saved_maps) if isinstance(saved_maps, list) and saved_maps
            else [{"map_id": saved.map_id, "name": f"Floor 1", "selected": True}])
    obs = obstacles if isinstance(obstacles, list) else live_obstacles_for_map(live, saved.map_id)
    if obs is None:
        obs = list(saved.obstacles)
    return {"rooms": saved.rooms, "calibration_points": saved.calibration,
            "vacuum_position": vacuum_position(saved, live, on_dock), "charger_position": saved.charger,
            "completed_segments": completed, "pending_segments": pending,
            "path": decode_path(raw_tr), "carpets": list(saved.carpets), "carpet_grid": c_grid,
            "no_go": zones["no_go"], "no_mop": zones["no_mop"], "virtual_walls": zones["virtual_walls"],
            "obstacles": obs, "saved_maps": maps, "updated_at": saved.updated_at, "map_id": saved.map_id}


def vacuum_attributes(saved, live, on_dock, task_open):
    return {"completed_segments": segments(live, task_open)[0],
            "current_segment": current_room(saved, vacuum_position(saved, live, on_dock))}


def current_room_sensor(saved, live, on_dock):
    """(state, attributes) of sensor.<P>_current_room, or (None, None) when no room is known."""
    rid = current_room(saved, vacuum_position(saved, live, on_dock))
    if rid is None:
        return None, None
    name = saved.rooms[str(rid)]["name"]
    return name, {"room_id": rid, "room_name": name, "room_icon": "mdi:home-outline"}
