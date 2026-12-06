"""Extras endpoints (EXTRAS §3): extra zone, obstacle ignore, and schedules in property 8.2 (whole-house, rooms,
zones, shortcut and CleanGenius; PHASE2 §A9, PLAN3 §1). Cruise schedules (8.5) live in cruise.py.

Room, shortcut and CleanGenius entries carry the selected map id as the app writes them (tasks.md @41450225,
@41450700, @41447614); without a known selected map they answer 409. Whole-house and zone entries keep map id 0, as
before (PLAN3 skips the app's zone format). Shortcut entry: mop = shortcut id << 8, area 0. CleanGenius entry:
mop = smart clean mode | (8 + turbidity) << 4 (turbidity 1 -> 9, 2 -> 10), area 0 or the room ids.

web.py gates each request (EXTRAS §2.1) and maps robot errors; this module gets the endpoint name and a JSON
object. Every robot command goes through robot.call, so the guard sees it. Schedule strings are robot data:
they are never logged (EXTRAS §2.5).

Room schedules check their room ids against the current map through `Extras.rooms`, a callable that returns the
room ids (int or str) or None while no map is known. Wiring (slice W, __main__.py, after Discovery is built):
    app.extras.rooms = app.discovery._room_ids
Without it (or without discovery) room schedules answer 409 "no map yet"; zones and whole-house need no map.
`Extras.map_id` returns the selected map id or None. Wiring (slice W, any time after Extras is built):
    app.extras.map_id = functools.partial(rooms.selected_map_id, forward.saved_map_file)
A shortcut schedule's id must be in the robot's 4.48 list (one fresh read, tasks.shortcuts).
CleanGenius smart_clean_mode 2 or 3 [inferred: Tasshack types.py:807-812 CleanGeniusMode; no schedule observed].
A CleanGenius entry with area 0 also carries the selected map id [inferred: tasks.md ties it to the room form].
"""
import asyncio
import json
import logging
import re
import time

from . import frames, replies, tasks
from .forward import _tail
from .tables import ACTIONS, PROPERTIES, State
from .web import ROBOT_ERRORS, failed

log = logging.getLogger(__name__)

SCHEDULE = PROPERTIES["schedule"]  # 8.2
STATE = PROPERTIES["state"]  # 2.1
MAP_EDIT = ACTIONS["update_map_data"]  # 6/2 "ME"
DELETE = ACTIONS["delete_scheduled_task"]  # 8/1
RUNNING = {State.SWEEPING, State.MOPPING, State.SWEEPING_AND_MOPPING}
DOCKED = {State.CHARGING, State.DRYING, State.CHARGING_COMPLETED, State.SMART_CHARGING, State.DUST_BAG_DRYING,
          State.DUST_BAG_DRYING_PAUSED}  # EXTRAS §1.1
REQUEST_MAP = ACTIONS["request_map"]  # 6/1
CLEAN = ACTIONS["start_custom"]  # 4/1 "CLEAN"
# multime of the last mop again sent (§4.3 step 4). Its own file in the data root, not the integration key-value
# store: that one has a key cap and is visible to the integration through getDeviceData
LAST_MOP_AGAIN = "mop_again_multime.txt"
UPLOAD_WAIT = 15.0  # EXTRAS §4.3 step 3: seconds to wait for the I-frame file
UPLOAD_POLL = 1.0
# EXTRAS §3.5 rule 3: 8.2 as read before a schedule write, one file per write named by unix epoch ms; the newest
# KEEP_BACKUPS are kept. Only names that match exactly are ever deleted.
BACKUP = re.compile(r"schedules_before_write\.([0-9]{1,20})\.txt")
KEEP_BACKUPS = 5
WRITE_FORM = "single"  # EXTRAS §3.5/§11: outcome A observed live 05/12 (the robot merges one entry by id)
MAX_SCHEDULES = 10

# EXTRAS §3.4 bit layouts, least significant field first: (name, width)
MOP = (("route", 4), ("custom", 4), ("quick", 14), ("mop_effect", 2), ("suction", 4), ("times", 3), ("mop_temp", 1))
ROOM = (("room", 8), ("times", 3), ("mop_temp", 1), ("route", 4), ("suction", 4), ("clean_type", 4),
        ("mop_effect", 2), ("water", 6))
SUCTION = {0: "Quiet", 1: "Standard", 2: "Turbo", 3: "Max"}
ROUTE = {1: "Standard", 2: "Intensive", 3: "Deep", 4: "Quick"}
HOUSE_TYPE = {1: "vacuum", 2: "vacuum_and_mop", 3: "mop", 4: "mop_after_vacuum"}
ROOM_TYPE = {0: "vacuum", 1: "mop", 2: "vacuum_and_mop", 3: "mop_after_vacuum"}
KEYS = ("id", "enabled", "enable", "time", "days", "once", "map_id", "type", "settings")

_NUM = re.compile(r"[0-9]{1,10}")
_TIME = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
_WEEK = re.compile(r"[01]{7}")


def pack(values, layout):
    n = shift = 0
    for name, width in layout:
        n |= values.get(name, 0) << shift
        shift += width
    return n


def unpack(n, layout):
    out, shift = {}, 0
    for name, width in layout:
        out[name] = n >> shift & ((1 << width) - 1)
        shift += width
    return out


def entries(value):
    """The entries of an 8.2 string, trimmed, empty ones dropped."""
    return [e.strip() for e in value.split(";") if e.strip()]


def entry_id(entry):
    head = entry.split("-", 1)[0]
    return int(head) if _NUM.fullmatch(head) else None


def ids(value):
    return [i for i in map(entry_id, entries(value)) if i is not None]


def _int(text):
    if not _NUM.fullmatch(text) or int(text) >= 1 << 32:
        raise ValueError
    return int(text)


def _codes(area):
    return [_int(c.strip()) for c in area.split(",")]


def _room(code):
    r = unpack(code, ROOM)
    return {"room": r["room"], "times": r["times"], "route": ROUTE.get(r["route"], r["route"]),
            "suction": SUCTION.get(r["suction"], r["suction"]), "clean_type": ROOM_TYPE.get(r["clean_type"], r["clean_type"]),
            "mop_effect": r["mop_effect"], "water": r["water"], "mop_temp": r["mop_temp"]}


def decode(entry):
    """One 8.2 entry as the JSON of EXTRAS §3.4. Never raises: robot data that does not parse is type unknown."""
    try:
        return _decode(entry)
    except (ValueError, RecursionError):
        # inferred: an unparsed entry has no trustworthy fields, so they are null
        return {**dict.fromkeys(KEYS), "type": "unknown", "settings": {}, "raw": entry}


def _decode(entry):
    fields = entry.split("-", 8)  # area may hold negative zone coordinates
    if len(fields) != 9 or not _TIME.fullmatch(fields[2]) or not _WEEK.fullmatch(fields[3]):
        raise ValueError
    id_, enable, loop, map_id, mode, mop = (_int(fields[i]) for i in (0, 1, 4, 5, 6, 7))
    area, m = fields[8], unpack(mop, MOP)
    if area.startswith("D:"):
        zones = json.loads(area[2:])
        if not isinstance(zones, list):
            raise ValueError
        kind, settings = "zones", {"zones": zones}
    elif m["custom"] in (9, 10):
        rooms = [] if area in ("", "0") else [c & 255 for c in _codes(area)]
        kind, settings = "cleangenius", {"turbidity": m["custom"] - 8, "smart_clean_mode": m["route"], "rooms": rooms}
    elif m["quick"]:
        kind, settings = "quick", {"command_id": m["quick"]}
    elif area not in ("", "0"):
        kind, settings = "rooms", {"rooms": [_room(c) for c in _codes(area)]}
    else:
        kind, settings = "whole-house", {
            "suction": SUCTION.get(m["suction"], m["suction"]), "route": ROUTE.get(m["route"], m["route"]),
            "clean_type": HOUSE_TYPE.get(m["custom"], m["custom"]), "times": m["times"], "water": mode & 63,
            "mop_effect": m["mop_effect"], "mop_temp": m["mop_temp"]}
    return {"id": id_, "enabled": enable in (1, 2), "enable": enable, "time": fields[2],
            "days": [d for d in range(7) if fields[3][d] == "1"], "once": loop == 0, "map_id": map_id,
            "type": kind, "settings": settings}


def _head(id, time, days, enabled, map_id=0):
    """The first six fields of an entry (EXTRAS §3.4)."""
    week = "".join("1" if d in days else "0" for d in range(7))
    return f"{id}-{int(enabled)}-{time}-{week}-{int(bool(days))}-{map_id}"


def encode(id, time, days, enabled, suction, route, water, clean_type, times):
    """A whole-house entry (EXTRAS §3.4); mop effect is always 3 on this model."""
    mop = pack({"route": route, "custom": clean_type, "mop_effect": 3, "suction": suction, "times": times}, MOP)
    return f"{_head(id, time, days, enabled)}-{water}-{mop}-0"


# inferred: room and zone entries carry mode 0 and mop 0, as the §3.4 decode vectors do; the robot's own form for
# these two fields is unpinned until the F9 live test reads back a written entry

def encode_rooms(id, time, days, enabled, rooms, map_id=0):
    """A rooms entry: one room code per room (ROOM layout), mop effect 3 and mop temperature 0 as whole-house."""
    codes = ",".join(str(pack({**r, "mop_effect": 3}, ROOM)) for r in rooms)
    return f"{_head(id, time, days, enabled, map_id)}-0-0-{codes}"


def encode_shortcut(id, time, days, enabled, shortcut, map_id):
    """A shortcut entry (tasks.md @41450700): mode 0, mop = shortcut id << 8, area 0."""
    return f"{_head(id, time, days, enabled, map_id)}-0-{pack({'quick': shortcut}, MOP)}-0"


def encode_cleangenius(id, time, days, enabled, smart_clean_mode, turbidity, room_ids, map_id):
    """A CleanGenius entry (tasks.md @41447614): mop = mode | (8 + turbidity) << 4; area 0 or the room ids."""
    mop = pack({"route": smart_clean_mode, "custom": 8 + turbidity}, MOP)
    return f"{_head(id, time, days, enabled, map_id)}-0-{mop}-{','.join(map(str, room_ids)) or 0}"


def encode_zones(id, time, days, enabled, zones):
    """A zones entry: `D:` and the rectangles as compact JSON (decode splits at most 8 times, so `-` is safe)."""
    return f"{_head(id, time, days, enabled)}-0-0-D:{json.dumps(zones, separators=(',', ':'))}"


def docked(cache):
    """EXTRAS §1.1, from the cached 2.1; unknown is not docked."""
    value = cache.get(STATE, (None,))[0]
    return type(value) is int and value in DOCKED


async def docked_now(robot):
    """EXTRAS §1.1 from one fresh 2.1 read (the reply, not the cache). A failed read or no valid 2.1 is not docked."""
    try:
        items = await robot.get_properties([STATE])
    except ROBOT_ERRORS as e:
        log.info("fresh state read failed: %s", type(e).__name__)
        return False
    value = next((it.get("value") for it in items if isinstance(it, dict)
                  and (it.get("siid"), it.get("piid")) == STATE and it.get("code") == 0), None)
    return type(value) is int and value in DOCKED


def _clean_area_ok(areas):
    """CleanArea as sent back in 4/1 (R5): 1..64 lists of 1..16 plain ints. inferred: EXTRAS §4.3 only says a list."""
    return isinstance(areas, list) and 1 <= len(areas) <= 64 and all(
        isinstance(a, list) and 1 <= len(a) <= 16 and all(type(v) is int for v in a) for a in areas)


def _in(v, lo, hi):
    return type(v) is int and lo <= v <= hi  # type(): a bool is never an integer here (EXTRAS §3.1)


def _zone_error(zones):
    """EXTRAS §3.2 rectangle rules (add_zone and zone schedules): the error text, or None."""
    if not (isinstance(zones, list) and 1 <= len(zones) <= 5):
        return "zones: 1 to 5 rectangles"
    for z in zones:
        if not (isinstance(z, list) and len(z) == 4 and all(_in(v, -99999, 99999) for v in z)):
            return "each zone is 4 integers of absolute value at most 99999"
        if not (z[0] < z[2] and z[1] < z[3]):
            return "each zone needs x1 < x2 and y1 < y2"
    return None


# one room of a rooms schedule: key -> (min, max). clean_type uses the room numbering of §3.4 (0 vacuum .. 3)
ROOM_RULES = {"room": (1, 255), "times": (1, 3), "route": (1, 4), "suction": (0, 3), "clean_type": (0, 3),
              "water": (1, 32)}
MAX_ROOMS = 32  # as clean_segment (commands.MAX_ROOMS)


def _rooms_ok(rooms):
    return isinstance(rooms, list) and 1 <= len(rooms) <= MAX_ROOMS and all(
        isinstance(r, dict) and set(r) == set(ROOM_RULES) and all(_in(r[k], *b) for k, b in ROOM_RULES.items())
        for r in rooms) and len({r["room"] for r in rooms}) == len(rooms)


def _bad(text):
    return 400, {"ok": False, "error": text}, {}


def _conflict(text):
    return 409, {"ok": False, "error": text}, {}


def _answer(result, **extra):
    if failed(result):
        return 502, {"ok": False, "error": "robot returned a non-zero code", "result": result}, {}
    return 200, {"ok": True, "result": result, **extra}, {}


SCHEDULE_RULES = (  # EXTRAS §3.6: key, check, error text
    ("id", lambda v: _in(v, 1, 9999), "id: integer 1..9999"),
    ("time", lambda v: isinstance(v, str) and _TIME.fullmatch(v), "time: HH:MM, 00:00 to 23:59"),
    ("days", lambda v: isinstance(v, list) and all(_in(d, 0, 6) for d in v) and len(set(v)) == len(v),
     "days: distinct integers 0..6"),
    ("enabled", lambda v: type(v) is bool, "enabled: boolean"),
    ("kind", lambda v: v in KIND_KEYS, 'kind: "house", "rooms", "zones", "shortcut" or "cleangenius"'),
    ("suction", lambda v: _in(v, 0, 3), "suction: integer 0..3"),
    ("route", lambda v: _in(v, 1, 4), "route: integer 1..4"),
    ("water", lambda v: _in(v, 1, 32), "water: integer 1..32"),
    ("clean_type", lambda v: _in(v, 1, 4), "clean_type: integer 1..4"),
    ("times", lambda v: _in(v, 1, 3), "times: integer 1..3"),
    ("rooms", _rooms_ok, f"rooms: 1 to {MAX_ROOMS} objects with distinct room 1..255 and exactly times 1..3, "
                         "route 1..4, suction 0..3, clean_type 0..3, water 1..32"),
    ("shortcut", lambda v: _in(v, 1, 9999), "shortcut: integer 1..9999, a shortcut id of the robot"),
    ("smart_clean_mode", lambda v: v in (2, 3) and type(v) is int, "smart_clean_mode: 2 or 3"),  # T types.py:807-812
    ("turbidity", lambda v: v in (1, 2) and type(v) is int, "turbidity: 1 or 2"),
    ("room_ids", lambda v: isinstance(v, list) and len(v) <= MAX_ROOMS and all(_in(r, 1, 255) for r in v)
     and len(set(v)) == len(v), f"room_ids: up to {MAX_ROOMS} distinct integers 1..255"),
    ("zones", lambda v: _zone_error(v) is None,
     "zones: 1 to 5 rectangles [x1, y1, x2, y2], integers of absolute value at most 99999, x1 < x2, y1 < y2"),
)
SCHEDULE_KEYS = {"time", "days", "enabled", "kind"}
KIND_KEYS = {"house": {"suction", "route", "water", "clean_type", "times"}, "rooms": {"rooms"}, "zones": {"zones"},
             "shortcut": {"shortcut"}, "cleangenius": {"smart_clean_mode", "turbidity", "room_ids"}}
# the decoded type a replace may overwrite
KIND_TYPE = {"house": "whole-house", "rooms": "rooms", "zones": "zones", "shortcut": "quick",
             "cleangenius": "cleangenius"}
ON_MAP = ("rooms", "shortcut", "cleangenius")  # kinds written with the selected map id


class Extras:
    def __init__(self, robot, store, rooms=lambda: None, map_id=lambda: None):
        self.robot, self.store = robot, store
        self.rooms = rooms  # room ids of the current map, or None (module docstring)
        self.map_id = map_id  # the selected map id, or None (module docstring)
        self._lock = asyncio.Lock()  # EXTRAS §3.5 rule 1: one schedule read-backup-write-read at a time
        self._mopping = False  # EXTRAS §4.3 step 1: one mop-again press at a time
        self.live = lambda: None  # the newest live map frame the robot sent (set by __main__), or None

    async def handle(self, name, body):
        """(status, body, headers) for POST /api/extras/<name>. Robot errors propagate to web.robot_error."""
        endpoint = {"add_zone": self.add_zone, "obstacle_ignore": self.obstacle_ignore, "schedule": self.schedule,
                    "schedule_enable": self.schedule_enable, "schedule_delete": self.schedule_delete}.get(name)
        if endpoint is None:
            return 404, {"ok": False, "error": "not found"}, {}
        return await endpoint(body)

    async def _map_edit(self, obj):
        value = json.dumps(obj, separators=(",", ":"))
        result = await self.robot.call("action", {"siid": MAP_EDIT[0], "aiid": MAP_EDIT[1],
                                                  "in": [{"piid": 4, "value": value}]})
        status, refused = (None, None) if failed(result) else replies.map_edit_reply(result)  # PLAN3 B2
        if status == replies.REFUSED:
            return 502, {"ok": False, "error": f"the robot refused the edit (value {refused})", "result": result}, {}
        return _answer(result)

    async def add_zone(self, body):
        zones = body.get("zones")
        if set(body) != {"zones"} or not (isinstance(zones, list) and 1 <= len(zones) <= 5):
            return _bad('body must be exactly {"zones": [...]} with 1 to 5 rectangles')
        if why := _zone_error(zones):
            return _bad(why)
        value = self.robot.cache.get(STATE, (None,))[0]
        try:
            state = State(value) if type(value) is int else None
        except ValueError:
            state = None  # a robot value the table does not know: named "unknown", never echoed
        if state not in RUNNING:
            return _conflict(f"robot is not cleaning (state {state.name if state else 'unknown'})")
        return await self._map_edit({"addclean": zones})

    async def obstacle_ignore(self, body):
        if set(body) != {"x", "y", "type", "ignore"}:
            return _bad("body must have exactly x, y, type, ignore")
        if not (_in(body["x"], -99999, 99999) and _in(body["y"], -99999, 99999)):
            return _bad("x, y: integers -99999..99999")
        if not _in(body["type"], 0, 99999):
            return _bad("type: integer 0..99999")
        if type(body["ignore"]) is not bool:
            return _bad("ignore: boolean")
        return await self._map_edit({"obstacleignore": [body["x"], body["y"], body["type"], int(body["ignore"])]})

    async def _read(self):
        """8.2 fresh from the robot (the reply, not the cache), or None when the reply holds no valid string."""
        for it in await self.robot.get_properties([SCHEDULE]):
            if isinstance(it, dict) and (it.get("siid"), it.get("piid")) == SCHEDULE and it.get("code") == 0 \
                    and isinstance(it.get("value"), str):
                return it["value"]
        return None

    def _backup(self, before):
        """EXTRAS §3.5 rule 3: a new timestamped file, then all but the newest KEEP_BACKUPS removed."""
        found = sorted((int(m[1]), f) for f in self.store.root.glob("schedules_before_write.*.txt")
                       if (m := BACKUP.fullmatch(f.name)))
        ms = max(int(time.time() * 1000), found[-1][0] + 1 if found else 0)  # never reuse a name
        self.store.write_atomic(f"schedules_before_write.{ms}.txt", before.encode("utf-8"))
        for _, f in found[:max(len(found) + 1 - KEEP_BACKUPS, 0)]:
            f.unlink(missing_ok=True)

    async def _write(self, before, target, entry=None):
        """EXTRAS §3.5 rules 3-6 for one entry (entry None = delete target). Holds the caller's lock."""
        self._backup(before)
        if entry is None:
            result = await self.robot.call("action", {"siid": DELETE[0], "aiid": DELETE[1],
                                                      "in": [{"piid": 3, "value": str(target)}]})
            extra = {}
        else:
            value = entry
            if WRITE_FORM == "list":
                fresh = entries(before)
                value = ";".join([entry if entry_id(e) == target else e for e in fresh]
                                 + ([] if target in ids(before) else [entry]))
            result = await self.robot.call("set_properties", [{"siid": SCHEDULE[0], "piid": SCHEDULE[1], "value": value}])
            extra = {"entry": entry}
        if failed(result):
            return _answer(result)
        try:
            after = await self._read()
        except ROBOT_ERRORS as e:
            log.warning("schedule read-back failed: %s", type(e).__name__)
            after = None
        if after is None:
            if entry is None:  # rule 5 for a delete: no ids, same status
                return _answer(result)
            # a write that cannot be read back is not known to be kept: the saved string lets the user restore
            return 502, {"ok": False, "error": "schedule read-back failed", "before": before}, {}
        now = ids(after)
        lost = sorted(set(ids(before)) - set(now) - {target})
        if lost:
            log.warning("schedules lost after a write: ids %s", lost)
            return 502, {"ok": False, "error": "schedules lost", "lost": lost, "before": before, "ids": now}, {}
        if entry is not None and target not in now:  # the robot said yes but kept nothing
            log.warning("written schedule %s missing on read-back", target)
            return 502, {"ok": False, "error": "written schedule missing", "before": before, "ids": now}, {}
        return _answer(result, **extra, ids=now)

    async def _fresh(self, target):
        """(8.2 string, entry with id target or None), or an error answer for an unreadable list."""
        before = await self._read()
        if before is None:
            return None, _conflict("schedule list unreadable")
        found = next((e for e in entries(before) if entry_id(e) == target), None)
        return (before, found), None

    async def schedule(self, body):
        kind = body.get("kind") if isinstance(body.get("kind"), str) else None  # a list or object is not hashable
        need = SCHEDULE_KEYS | KIND_KEYS.get(kind, set())
        if kind not in KIND_KEYS or not need <= set(body) <= need | {"id"}:
            return _bad(f"body keys: {', '.join(sorted(SCHEDULE_KEYS))}, optional id, and by kind: house "
                        f"{', '.join(sorted(KIND_KEYS['house']))}; rooms rooms; zones zones; shortcut shortcut; "
                        f"cleangenius {', '.join(sorted(KIND_KEYS['cleangenius']))}")
        for key, ok, text in SCHEDULE_RULES:
            if key in body and not ok(body[key]):
                return _bad(text)
        # checked before the read: a refused request sends nothing
        wanted = {r["room"] for r in body["rooms"]} if kind == "rooms" else set(body.get("room_ids", ()))
        if wanted:
            on_map = self.rooms()
            if on_map is None:
                return _conflict("no map yet: room ids cannot be checked")
            missing = sorted(wanted - {int(i) for i in on_map})
            if missing:
                return _bad(f"rooms not on the current map: {missing}")
        map_id = self.map_id()
        if kind in ON_MAP and not _in(map_id, 0, 1 << 31):
            return _conflict("no selected map known yet: the schedule needs its map id")
        if kind == "shortcut":  # a fresh 4.48 read: a 4/8 edit writes no property, so the cache can lag
            items = await self.robot.get_properties([tasks.SHORTCUTS])
            known = tasks.shortcuts(next((it.get("value") for it in items if isinstance(it, dict) and it.get("code") == 0
                                          and (it.get("siid"), it.get("piid")) == tasks.SHORTCUTS), None))
            if known is None:
                return _conflict("no shortcut list (4.48) from the robot yet")
            if body["shortcut"] not in {s["id"] for s in known}:
                return _bad(f"shortcut {body['shortcut']} is not in the robot's shortcut list")
        target = body.get("id")
        async with self._lock:
            fresh, error = await self._fresh(target)
            if error:
                return error
            before, old = fresh
            if target is not None:
                if old is None:
                    return _bad(f"no schedule with id {target}")
                d = decode(old)
                if d["type"] != KIND_TYPE[kind] or d["enable"] == 3:  # a replace never changes the kind
                    return _conflict(f"schedule {target} is not an editable {KIND_TYPE[kind]} entry")
            elif len(entries(before)) >= MAX_SCHEDULES:
                return _conflict(f"the robot already has {MAX_SCHEDULES} schedules")
            else:
                target = max(ids(before), default=0) + 1
                if target > 9999:
                    return _conflict("no free schedule id")
            common = {k: body[k] for k in ("time", "days", "enabled")}
            if kind == "house":
                entry = encode(target, **common, **{k: body[k] for k in KIND_KEYS["house"]})
            elif kind == "rooms":
                entry = encode_rooms(target, **common, rooms=body["rooms"], map_id=map_id)
            elif kind == "shortcut":
                entry = encode_shortcut(target, **common, shortcut=body["shortcut"], map_id=map_id)
            elif kind == "cleangenius":
                entry = encode_cleangenius(target, **common, map_id=map_id,
                                           **{k: body[k] for k in KIND_KEYS["cleangenius"]})
            else:
                entry = encode_zones(target, **common, zones=body["zones"])
            return await self._write(before, target, entry)

    async def schedule_enable(self, body):
        if set(body) != {"id", "enabled"} or not _in(body["id"], 1, 9999) or type(body["enabled"]) is not bool:
            return _bad('body must be exactly {"id": 1..9999, "enabled": boolean}')
        async with self._lock:
            fresh, error = await self._fresh(body["id"])
            if error:
                return error
            before, old = fresh
            if old is None:
                return _bad(f"no schedule with id {body['id']}")
            fields = old.split("-", 8)
            if len(fields) != 9 or fields[1] == "3":
                return _conflict(f"schedule {body['id']} cannot be edited")
            fields[1] = "1" if body["enabled"] else "0"  # the rest of the entry stays byte for byte
            return await self._write(before, body["id"], "-".join(fields))

    async def schedule_delete(self, body):
        if set(body) != {"id"} or not _in(body["id"], 1, 9999):
            return _bad('body must be exactly {"id": 1..9999}')
        async with self._lock:
            fresh, error = await self._fresh(body["id"])
            if error:
                return error
            before, old = fresh
            if old is None:
                return _bad(f"no schedule with id {body['id']}")
            return await self._write(before, body["id"])

    # EXTRAS §4.3: mop again (dirty areas), pressed from discovery. Logs the branch only, never values (§2.5).

    async def mop_again(self):
        if self._mopping:
            log.info("mop again: a press is already running; ignored")
            return
        self._mopping = True
        try:
            await self._mop_again()
        except (*ROBOT_ERRORS, OSError, ValueError) as e:  # a press never raises (§4.2)
            log.warning("mop again failed: %s", type(e).__name__)
        finally:
            self._mopping = False

    async def _mop_again(self):
        if not docked(self.robot.cache):
            log.info("mop again: robot not docked; nothing sent")
            return
        started = time.time()
        try:
            result = await self.robot.call("action", {"siid": REQUEST_MAP[0], "aiid": REQUEST_MAP[1], "in": [
                {"piid": 2, "value": '{"req_type":1,"frame_type":"I","force_type":1}'}]})
        except TimeoutError:  # inferred: a docked robot may not answer 6/1 at all (HA-INTEGRATION §5.2)
            result = None
        frame = await self._iframe(result, started)
        if frame is None:  # a docked robot names an upload it never sends (observed 06/12): the frame it sent last
            live = self.live()
            frame = live if getattr(live, "frame_type", None) == ord("I") else None
        if frame is None:
            log.info("mop again: no I-frame in the map reply; nothing sent")
            return
        tail = _tail(frame)
        multime, dos, decmap = tail.get("multime"), tail.get("dos", 1), tail.get("decmap")
        # robot data goes back into a robot command: plain ints only (R5)
        if type(multime) is not int or type(dos) is not int or not isinstance(decmap, str):
            log.info("mop again: I-frame tail not usable; nothing sent")
            return
        last = self.store.root / LAST_MOP_AGAIN
        if last.exists() and last.read_text() == str(multime):
            log.info("mop again: these dirty areas were already sent; nothing sent")
            return
        try:
            areas = _tail(frames.decode(decmap)).get("CleanArea")
        except ValueError:
            areas = None
        if not (isinstance(areas, list) and areas):
            log.info("mop again: no dirty area; nothing sent")
            return
        if not _clean_area_ok(areas):
            log.info("mop again: CleanArea not usable; nothing sent")
            return
        # inferred: up to ~23 s passed since the press, so check again with a fresh 2.1 read (the cache may lag);
        # no await between this check and the send
        if not await docked_now(self.robot):
            log.info("mop again: robot not docked now; nothing sent")
            return
        value = json.dumps({"MopAgain": dos, "timestamp": multime, "CleanArea": areas}, separators=(",", ":"))
        # stored before the send: a call that fails after the publish (no reply, robot dropped) still counts as
        # sent, so the same areas are never sent twice
        self.store.write_atomic(LAST_MOP_AGAIN, str(multime).encode())
        result = await self.robot.call("action", {"siid": CLEAN[0], "aiid": CLEAN[1], "in": [
            {"piid": 1, "value": 2}, {"piid": 10, "value": value}]})
        log.info("mop again sent, robot answered code %.16r",
                 result.get("code") if isinstance(result, dict) else type(result).__name__)

    async def _iframe(self, result, started):
        """The I-frame of a 6/1 reply (out piid 1 inline, or piid 3 an object name), or None. Never from elsewhere."""
        out = result.get("out") if isinstance(result, dict) and result.get("code", 0) == 0 else None
        values = {i["piid"]: i.get("value") for i in out if isinstance(i, dict) and type(i.get("piid")) is int} \
            if isinstance(out, list) else {}
        text = values.get(1)
        if not isinstance(text, str) and isinstance(values.get(3), str):
            text = await self._upload_text(values[3], started)
        try:
            frame = frames.decode(text) if isinstance(text, str) else None
        except ValueError:
            return None
        return frame if frame is not None and frame.frame_type == ord("I") else None

    async def _upload_text(self, name, started):
        """The upload with exactly this name (R9), written after the press started, within UPLOAD_WAIT s."""
        try:
            path = self.store.resolve_upload(name.lstrip("/"))
        except ValueError:
            return None
        deadline = time.monotonic() + UPLOAD_WAIT
        while True:
            # an older file with the same name is not this reply's frame (object names can repeat)
            if path.is_file() and path.stat().st_mtime >= started:
                try:
                    return path.read_text()
                except (OSError, UnicodeDecodeError):
                    return None
            if time.monotonic() >= deadline:
                return None
            await asyncio.sleep(UPLOAD_POLL)
