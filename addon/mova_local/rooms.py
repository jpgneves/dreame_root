"""Per-room cleaning settings, cleaning order and floor material (PHASE2 §A5, §E F6). Class R: "ha" routes only,
no MQTT entity and no send_command (PHASE2 §B4: class R has no entity).

Source of truth: the map model in `ctx.map` (mapdata.Model of the live frame, set by slice W; None until then).
The saved map /9 carries no `cleanset` on this firmware, so settings come only from the live model.
Every write is action 6/2, piid 4 = compact JSON (guard R13 free keys `customeClean`, `cleanareaorder`,
`cleanOrder`, `nsm`), through `ctx.call`.

Routes (peer class "ha"; bodies are JSON objects, unknown keys refused with 400):
    GET  /api/rooms                {"map": bool, "pending": [kinds not yet confirmed by the map, see below],
                                    "customized_cleaning": bool | None, "order_form": str | None,
                                    "order": [ids], "rooms": [{"id", "name", "hidden", "order", "suction", "water",
                                    "water_level", "times", "extra", "material", "direction"}], "unpinned": [...]}
                                    `water` is raw (wetness 5/16/27 = level 1/2/3; other raw values: level None).
                                    `extra` = payload values after the first four (mode, mopping...), raw [unpinned].
    POST /api/rooms/settings       {"room": id, at least one of: "suction" 0..3, "water" 1..3 (level) or "wetness"
                                    1..32 (raw, not both), "times" 1..3, "mode" 0 vacuum | 1 mop | 2 both,
                                    "route" 0..15, "mop_water" 0..15, "mop_effect" 0..3, "mop_temp" 0..1}.
                                    Sends {"customeClean": [[id, suction, water, times, mode, packed, mop_temp], ...]}
                                    with EVERY room that has settings, as the app (map.md CustomCleanPage); the other
                                    rooms keep their values. packed = route | mop_water << 4 | mop_effect << 8; a part
                                    not given keeps its bits [field names inferred from map.md]. A row the robot
                                    keeps shorter than the field asked for: 409 (no value is invented).
                                    409 when 4.26 customised cleaning is not on, or a visible room has no settings.
    POST /api/rooms/order          {"order": [ids]}: distinct visible rooms, first in that order, then every other
                                    visible room in its current order [inferred: the app sends a full list]. Hidden
                                    rooms: 400 in the request, left out of the payload. Form by the model:
                                    cleanareaorder [{"<id>": n}, ...] (n from 1), else {"cleanOrder": [ids]}
                                    [T dreame/device.py:7194-7198]. No order data in the model: 409.
    POST /api/rooms/order/clear    {}: cleanOrder form -> {"cleanOrder": []}; cleanareaorder form -> every visible
                                    room in id order [unpinned: Tasshack never clears a v2 order, device.py:7174]
    POST /api/rooms/floor          {"room": id, "material": 0 none | 1 wood | 2 tile, "direction"?: 0 | 90 (wood
                                    only; default the room's own, else 0)}, or {"rooms": [such objects]} for several
                                    rooms in one call (the app, map.md EditMapView) -> {"nsm": {"<id>": {...}, ...},
                                    "mapid": selected map id}. Without a known selected map, no "mapid" (Tasshack's
                                    form without a selected map, device.py:7881-7883). Carpet materials 5-7 (whole-room
                                    carpet) belong to the carpet edits: not here.
    Answers: 200 {"ok": true, "sent": payload}; 400/404/409 {"ok": false, "error"}; robot code != 0: 502, nothing
    recorded. Robot-call exceptions are mapped by the seam (403, 429, 503, 504, 502).

Undo journal: every write with code 0 appends one line to /data/room_edits.jsonl (store root; F5 keeps its own
map_edits.jsonl, whose undo reads every "kind" line as one of its own edits):
    {"time": unix seconds int, "kind": "customeClean" | "order" | "nsm", "payload": object sent,
     "inverse": object that puts the previous value back}
    kinds are mapdata.TAIL_KINDS names; payload and inverse are piid-4 objects, ready to send as they are.
    Not F5's journal: F5's lines carry an "id" and its undo takes the newest "kind" line as its own (slice W).

Stale model: after an edit the robot uploads the map again, seconds later. Until the model shows the change, a
second edit would be built from the old values (and undo the first). So per kind (per room for nsm) the model's
value at the last send and the payload sent are kept: while the model still shows that value, the payload is the
current value, for OVERLAY_TTL at most. GET lists in "pending" the kinds served that way ("customeClean",
"order", "nsm:<id>"): a change is confirmed by the robot only once it shows with "pending" empty.

Visibility (`delsr`) is read only here (`hidden`); no write route [left out: no A5 row was assigned to F6].
Not checked [inferred]: running task and temporary map (Tasshack refuses both).

Wiring (slice W): `rooms.Rooms(store, functools.partial(rooms.selected_map_id, forward.saved_map_file))` in the
providers list (store = the add-on's store.Store). The second argument returns the selected map id or None.
"""
import asyncio
import json
import time

from . import mapdata, replies
from .store import _append_line

JOURNAL = "room_edits.jsonl"
_now = time.monotonic
CUSTOMISED_CLEANING = (4, 26)
MAP_EDIT = (6, 2)
WATER = {1: 5, 2: 16, 3: 27}  # level -> raw wetness [T dreame/device.py:7756-7767, low/mid/high 5/16/27]
LEVEL = {v: k for k, v in WATER.items()}
# body key -> (allowed, row index, bit shift, bit width or None for the whole value). [T dreame/device.py:7238-7251]
# for the first three; mode, packed value 5 and mop temperature from map.md CustomCleanPage (the app's own form)
SETTINGS = {"suction": (range(0, 4), 1, 0, None), "water": (WATER, 2, 0, None), "wetness": (range(1, 33), 2, 0, None),
            "times": (range(1, 4), 3, 0, None), "mode": (range(0, 3), 4, 0, None),
            "route": (range(0, 16), 5, 0, 4), "mop_water": (range(0, 16), 5, 4, 4),
            "mop_effect": (range(0, 4), 5, 8, 2), "mop_temp": (range(0, 2), 6, 0, None)}
MATERIALS = (0, 1, 2)  # none, wood, tile [T dreame/types.py:824-833]
DIRECTIONS = (0, 90)  # horizontal, vertical [T dreame/types.py:836-841]
OVERLAY_TTL = 60.0  # s; the robot re-uploads the map seconds after an edit [inferred]
UNPINNED = ("names of the customeClean packed value parts", "order clear in cleanareaorder form")


def selected_map_id(saved_file):
    """The selected map's id from upload /9 (saved_file() -> its path or None), or None. Never raises."""
    try:
        data = saved_file().read_bytes()
    except (AttributeError, OSError):
        return None
    return next((m["map_id"] for m in mapdata.saved_maps(data)["maps"] if m["selected"]), None)


def selected_model(saved_file):
    """mapdata model of the selected map in upload /9, or None. Never raises."""
    try:
        data = saved_file().read_bytes()
    except (AttributeError, OSError):
        return None
    entry = next((m for m in mapdata.saved_maps(data)["maps"] if m["selected"] and m["frame"] is not None), None)
    return mapdata.from_frame(entry["frame"]) if entry else None


class Refused(Exception):
    def __init__(self, status, error):
        super().__init__(error)
        self.status, self.error = status, error


def _int(v, allowed):
    return type(v) is int and v in allowed


def _keys(body, required, optional=()):
    if not set(required) <= set(body) or not set(body) <= set(required) | set(optional):
        raise Refused(400, f"body keys: {sorted(required)} required, {sorted(optional)} optional")


def _room(m, body):
    room = body["room"]
    if type(room) is not int:
        raise Refused(400, "room must be an int")
    if str(room) not in m["rooms"]:
        raise Refused(404, "unknown room")
    return m["rooms"][str(room)]


def _one(key, kind, payload, before):
    """A builder's answer for one overlay key covering the whole kind: (overlays, kind, payload, inverse)."""
    return [(key, None, payload)], kind, payload, before


def _model(ctx):
    m = ctx.map
    if not isinstance(m, dict) or m.get("raw") is None:
        raise Refused(409, "no map yet")
    return m


class Rooms:
    name = "rooms"
    poll = (CUSTOMISED_CLEANING,)
    commands = {}
    send_commands = {}

    def __init__(self, store, map_id=lambda: None, saved_model=lambda: None):
        self.store, self.map_id, self.saved_model = store, map_id, saved_model
        self._last = {}  # kind key -> (model value when sent, payload sent, _now() when sent), code-0 writes only
        self._lock = asyncio.Lock()
        self.routes = {
            ("GET", "/api/rooms"): (self.on_get, "ha"),
            ("POST", "/api/rooms/settings"): (self._route(self._settings), "ha"),
            ("POST", "/api/rooms/order"): (self._route(self._order), "ha"),
            ("POST", "/api/rooms/order/clear"): (self._route(self._clear), "ha"),
            ("POST", "/api/rooms/floor"): (self._route(self._floor), "ha"),
        }

    def configs(self, ctx):
        return ()

    def states(self, ctx):
        return {}

    # ---- current values (model, or the last write while the model has not caught up) ----

    def _floor_model(self, m):
        """Floor material lives in the saved map's seg_inf; live frames carry none (observed 06/12 on 4.3.9).
        The selected saved map when it has a material for any room, else m."""
        s = self.saved_model()
        ok = isinstance(s, dict) and s.get("raw") is not None and any(
            r.get("material") is not None for r in (s.get("rooms") or {}).values())
        return s if ok else m

    def _current(self, m, key, kind, ids=None):
        cur = mapdata.inverse(m, kind, ids)
        last = self._last.get(key)
        if last and cur == last[0] and _now() - last[2] < OVERLAY_TTL:
            return last[1]
        self._last.pop(key, None)  # the model moved on (or the window passed): the model wins from now on
        return cur

    def _rows(self, m):
        cur = self._current(m, "customeClean", "customeClean")
        return {row[0]: row for row in (cur or {}).get("customeClean", [])}

    def _order_ids(self, m):
        cur = self._current(m, "order", "order")
        if cur is None:
            return []
        hidden = set(m["hidden"] or [])
        if "cleanOrder" in cur:
            ids = cur["cleanOrder"]
        else:  # [{"<id>": n}, ...]
            pairs = [(n, int(k)) for item in cur["cleanareaorder"] if isinstance(item, dict)
                     for k, n in item.items() if type(n) is int and k.isdigit()]
            ids = [i for _, i in sorted(pairs)]
        return [i for i in ids if type(i) is int and i not in hidden and str(i) in m["rooms"]]

    # ---- builders: (key, kind, payload, inverse) or Refused ----

    def _settings(self, ctx, m, body):
        _keys(body, {"room"}, SETTINGS)
        if len(body) < 2 or not all(_int(body[k], SETTINGS[k][0]) for k in SETTINGS if k in body) or \
                {"water", "wetness"} <= set(body):
            raise Refused(400, "at least one of suction 0..3, water 1..3 or wetness 1..32, times 1..3, mode 0..2, "
                               "route 0..15, mop_water 0..15, mop_effect 0..3, mop_temp 0..1")
        room = _room(m, body)
        if ctx.value(*CUSTOMISED_CLEANING) not in (1, True):
            raise Refused(409, "customised cleaning (4.26) is off")
        before = self._current(m, "customeClean", "customeClean")
        rows = {row[0]: row for row in (before or {}).get("customeClean", [])}
        if any(not r["hidden"] and r["id"] not in rows for r in m["rooms"].values()) or room["id"] not in rows:
            raise Refused(409, "a room has no settings in the map yet")
        if any(len(row) < 4 or not all(type(v) is int for v in row[:4]) for row in rows.values()):
            raise Refused(409, "room settings not readable")
        new = list(rows[room["id"]])
        for k in SETTINGS.keys() & body.keys():
            _, i, shift, width = SETTINGS[k]
            if len(new) <= i or type(new[i]) is not int:
                raise Refused(409, f"the robot keeps no settings value {i} for this room")
            v = WATER[body[k]] if k == "water" else body[k]
            new[i] = v if width is None else new[i] & ~(((1 << width) - 1) << shift) | v << shift
        payload = {"customeClean": [new if row[0] == room["id"] else row for row in before["customeClean"]]}
        return _one("customeClean", "customeClean", payload, before)

    def _send_order(self, m, ids):
        before = self._current(m, "order", "order")
        if before is None:
            raise Refused(409, "the map has no cleaning order data")
        if "cleanareaorder" in before:
            return _one("order", "order", {"cleanareaorder": [{str(i): n} for n, i in enumerate(ids, 1)]}, before)
        return _one("order", "order", {"cleanOrder": ids}, before)

    def _order(self, ctx, m, body):
        _keys(body, {"order"})
        ids = body["order"]
        if not isinstance(ids, list) or not ids or any(type(i) is not int for i in ids) or len(set(ids)) != len(ids):
            raise Refused(400, "order must be a non-empty list of distinct room ids")
        if any(str(i) not in m["rooms"] for i in ids):
            raise Refused(404, "unknown room")
        if any(m["rooms"][str(i)]["hidden"] for i in ids):
            raise Refused(400, "a hidden room cannot be ordered")
        visible = [r["id"] for r in m["rooms"].values() if not r["hidden"]]
        current = self._order_ids(m)
        rest = [i for i in current if i not in ids] + [i for i in visible if i not in ids and i not in current]
        return self._send_order(m, ids + rest)

    def _clear(self, ctx, m, body):
        _keys(body, set())
        visible = sorted(r["id"] for r in m["rooms"].values() if not r["hidden"])
        _, kind, payload, before = self._send_order(m, visible)
        return _one("order", kind, {"cleanOrder": []} if "cleanOrder" in payload else payload, before)

    def _floor(self, ctx, m, body):
        many = body.get("rooms")
        if "rooms" in body:
            _keys(body, {"rooms"})
            if not isinstance(many, list) or not many or not all(
                    isinstance(r, dict) and type(r.get("room")) is int for r in many) or \
                    len({r["room"] for r in many}) != len(many):
                raise Refused(400, "rooms must be a non-empty list of objects with distinct rooms")
        overlays, payload, before = [], {}, {}
        m = self._floor_model(m)
        for item in many or [body]:
            _keys(item, {"room", "material"}, {"direction"})
            material, direction = item["material"], item.get("direction")
            bad_direction = direction is not None and (material != 1 or not _int(direction, DIRECTIONS))
            if not _int(material, MATERIALS) or bad_direction:
                raise Refused(400, "material 0 none, 1 wood, 2 tile; direction 0 or 90, wood only")
            room = _room(m, item)
            old = self._current(m, ("nsm", room["id"]), "nsm", [room["id"]])
            if old is None:
                if not any(r.get("material") is not None for r in m["rooms"].values()):
                    raise Refused(409, "floor material unknown: no saved map with materials yet")
                # the robot drops a room's material when its type changes (observed 06/12): undo to none
                old = {"nsm": {str(room["id"]): {"material": 0}}}
            value = {"material": material}
            if material == 1:
                value["direction"] = direction if direction is not None else (
                    room["direction"] if room["direction"] in DIRECTIONS else 0)
            key = str(room["id"])
            payload[key], before[key] = value, old["nsm"][key]
            overlays.append((("nsm", room["id"]), [room["id"]], {"nsm": {key: value}}))
        map_id = self.map_id()
        tail = {"mapid": map_id} if type(map_id) is int else {}
        return overlays, "nsm", {"nsm": payload, **tail}, {"nsm": before, **tail}

    # ---- routes ----

    def _route(self, build):
        async def handler(ctx, req, body):
            async with self._lock:
                try:
                    m = _model(ctx)
                    overlays, kind, payload, before = build(ctx, m, body)
                except Refused as e:
                    return e.status, {"ok": False, "error": e.error}, {}
                seen_in = self._floor_model(m) if kind == "nsm" else m
                seen = [(key, mapdata.inverse(seen_in, kind, ids), shown) for key, ids, shown in overlays]
                value = json.dumps(payload, separators=(",", ":"))
                result = await ctx.call("action", {"siid": MAP_EDIT[0], "aiid": MAP_EDIT[1],
                                                   "in": [{"piid": 4, "value": value}]})
                code = result.get("code") if isinstance(result, dict) else None
                if code != 0:
                    return 502, {"ok": False, "error": "robot refused the edit", "code": code}, {}
                status, refused = replies.map_edit_reply(result)  # PLAN3 B2: out piid 6 > 0 with code 0
                if status == replies.REFUSED:
                    return 502, {"ok": False, "error": "robot refused the edit", "code": code, "value": refused}, {}
                for key, value_seen, shown in seen:
                    self._last[key] = (value_seen, shown, _now())
                line = {"time": int(time.time()), "kind": kind, "payload": payload, "inverse": before}
                _append_line(self.store.root / JOURNAL, json.dumps(line, separators=(",", ":")).encode())
                return 200, {"ok": True, "sent": payload}, {}
        return handler

    async def on_get(self, ctx, req, body):
        custom = ctx.value(*CUSTOMISED_CLEANING)
        out = {"map": False, "pending": [], "customized_cleaning": None if custom is None else bool(custom),
               "order_form": None,
               "order": [], "rooms": [], "unpinned": list(UNPINNED)}
        m = ctx.map
        if not isinstance(m, dict) or m.get("raw") is None:
            return 200, out, {}
        self._last = {k: v for k, v in self._last.items() if _now() - v[2] < OVERLAY_TTL}
        rows, order = self._rows(m), self._order_ids(m)
        fm = self._floor_model(m)
        nsm = {r["id"]: self._current(fm, ("nsm", r["id"]), "nsm", [r["id"]]) if str(r["id"]) in fm["rooms"] else None
               for r in m["rooms"].values()}
        pending = sorted(f"nsm:{k[1]}" if isinstance(k, tuple) else k for k in self._last)
        out.update(map=True, order_form=m["sequence"]["form"], order=order, pending=pending)
        for r in m["rooms"].values():
            row = rows.get(r["id"]) or [None] * 4
            row = row + [None] * (7 - len(row))
            packed = row[5] if type(row[5]) is int else None
            floor = ((nsm[r["id"]] or {}).get("nsm") or {}).get(str(r["id"])) or {}
            out["rooms"].append({
                "id": r["id"], "name": r["name"], "hidden": r["hidden"],
                "order": order.index(r["id"]) + 1 if r["id"] in order else None,
                "suction": row[1], "water": row[2], "water_level": LEVEL.get(row[2]), "times": row[3],
                "extra": rows[r["id"]][4:] if rows.get(r["id"]) else None, "mode": row[4],
                "route": None if packed is None else packed & 15,
                "mop_water": None if packed is None else packed >> 4 & 15,
                "mop_effect": None if packed is None else packed >> 8 & 3, "mop_temp": row[6],
                "material": floor.get("material"), "direction": floor.get("direction")})
        return 200, out, {}
