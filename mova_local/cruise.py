"""Cruise schedules in property 8.5 (PLAN3 §1 "Cruise schedules 8.5", report tasks.md video_CruiseTaskPage).

8.5 read: base64url -> zlib -> JSON list of items (LIVE_FACTS3: an empty list reads this way). A write is
base64url of ONE uncompressed item, compact JSON (the app's form; whether the robot merges it by id is checked by
the read-back below, PLAN3 §5). Item:
    {"id": "<n>", "enable": 0 | 1, "mapId": selected map id, "hour": "HH:MM", "week": 7 chars "0"/"1",
     "loop": 0 when the week is all "0" else 1, "spoint": [], "tpoint": [[x, y, 0, 1], ...]}
The week starts on Sunday [inferred from tasks.md: the 8.2 week string starts on Sunday]; `days` 0 = Sunday, as
the 8.2 schedules (extras.py). At most MAX_TASKS items and MAX_POINTS points; a new id is the highest + 1.
Delete: action 8/2 in [{"piid": 3, "value": "<id>"}].

Routes (peer class "ha", class R; POST bodies are JSON objects, unknown keys refused with 400):
    GET  /api/cruise          -> {"ok", "tasks": [items as read], "max_tasks", "max_points", "map_id"}
    POST /api/cruise/create   {"time": "HH:MM", "days": [0..6 distinct], "enabled": bool, "points": [[x, y], ...]}
                              -> {"ok", "id", "ids", "result"}. 409 without a selected map or with MAX_TASKS items.
    POST /api/cruise/enable   {"id": int, "enabled": bool}: the item as read, `enable` changed. An item with a key or
                              value this module does not know is not echoed back (409). Any item whose id is not
                              a digit string makes every write answer 409 (ids could not be allocated safely).
    POST /api/cruise/delete   {"id": int}
Each write reads 8.5 first and again afterwards: an id lost, a written id missing or a deleted id still listed
answers 502 with "before" (8.5 as read before the write, ready to restore by hand). Writes and deletes share
WRITE_KEY, one per WRITE_PERIOD s (PLAN3 §2).

Wiring (slice W): `cruise.Cruise(functools.partial(rooms.selected_map_id, forward.saved_map_file))` in the
providers list.
"""
import asyncio
import base64
import binascii
import json
import re
import zlib

CRUISE, DELETE = (8, 5), (8, 2)
MAX_TASKS, MAX_POINTS = 10, 20
WRITE_KEY, WRITE_PERIOD = "cruise_write", 2.0
PAD = False  # [unpinned: whether the robot wants "=" padding on a write; the read side accepts both]
VALUE_MAX = 1 << 16
COORD = 32767  # int16, as tasks.COORD
ITEM_KEYS = ("id", "enable", "mapId", "hour", "week", "loop", "spoint", "tpoint")
UNPINNED = ("write padding", "week start day", "merge of a one-item write by id")
_ID = re.compile(r"[0-9]{1,4}")
_TIME = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
_WEEK = re.compile(r"[01]{7}")


class Refused(Exception):
    def __init__(self, status, error, **extra):
        super().__init__(error)
        self.status, self.error, self.extra = status, error, extra


def _need(ok, status, error, **extra):
    if not ok:
        raise Refused(status, error, **extra)


def _int(v, lo, hi):
    return type(v) is int and lo <= v <= hi


def decode(value):
    """8.5 as read -> list of dict items, or None when it is not base64url(zlib(JSON list)). Never raises."""
    if not isinstance(value, str) or not value or len(value) > VALUE_MAX:
        return None
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        inflate = zlib.decompressobj()
        items = json.loads(inflate.decompress(raw, VALUE_MAX * 4))
    except (binascii.Error, ValueError, zlib.error, RecursionError):
        return None
    return items if isinstance(items, list) and all(isinstance(i, dict) for i in items) else None


def encode(item):
    text = base64.urlsafe_b64encode(json.dumps(item, separators=(",", ":")).encode()).decode()
    return text if PAD else text.rstrip("=")


def _points(v, size):
    return isinstance(v, list) and len(v) <= MAX_POINTS and all(
        isinstance(p, list) and len(p) == size and all(_int(c, -COORD, COORD) for c in p) for p in v)


def _item_ok(it):
    """An item as read that this module may send back: exactly ITEM_KEYS, each of the known shape."""
    return set(it) == set(ITEM_KEYS) and isinstance(it["id"], str) and _ID.fullmatch(it["id"]) is not None \
        and it["enable"] in (0, 1) and type(it["enable"]) is int and _int(it["mapId"], -1, 1 << 31) \
        and isinstance(it["hour"], str) and _TIME.fullmatch(it["hour"]) is not None \
        and isinstance(it["week"], str) and _WEEK.fullmatch(it["week"]) is not None \
        and it["loop"] in (0, 1) and type(it["loop"]) is int and _points(it["spoint"], 4) and _points(it["tpoint"], 4)


def _ids(items):
    return sorted(int(i["id"]) for i in items if isinstance(i.get("id"), str) and _ID.fullmatch(i["id"]))


class Cruise:
    name = "cruise"
    poll = ()
    commands = {}
    send_commands = {}

    def __init__(self, map_id=lambda: None):
        self.map_id = map_id
        self._lock = asyncio.Lock()  # one read-write-read at a time
        self.routes = {
            ("GET", "/api/cruise"): (self._route(self._list), "ha"),
            ("POST", "/api/cruise/create"): (self._route(self._create), "ha"),
            ("POST", "/api/cruise/enable"): (self._route(self._enable), "ha"),
            ("POST", "/api/cruise/delete"): (self._route(self._delete), "ha"),
        }

    def configs(self, ctx):
        return ()

    def states(self, ctx):
        return {}

    def _route(self, fn):
        async def handler(ctx, req, body):
            async with self._lock:
                try:
                    return 200, {"ok": True, **await fn(ctx, body or {})}, {}
                except Refused as e:
                    return e.status, {"ok": False, "error": e.error, **e.extra}, {}
        return handler

    async def _read(self, ctx):
        """(raw 8.5, decoded list or None)."""
        items = await ctx.call("get_properties", [{"siid": CRUISE[0], "piid": CRUISE[1]}])
        raw = next((i.get("value") for i in items if isinstance(i, dict) and i.get("code") == 0
                    and (i.get("siid"), i.get("piid")) == CRUISE), None)
        return raw, decode(raw)

    async def _fresh(self, ctx):
        """8.5 for a write: readable, and every id a digit string, else ids cannot be allocated or compared."""
        raw, items = await self._read(ctx)
        _need(items is not None, 409, "the cruise list (8.5) is unreadable")
        _need(len(_ids(items)) == len(items), 409, "a cruise task id is not a digit string: nothing is written")
        return raw, items

    async def _write(self, ctx, raw, items, target, item=None):
        """One write (item) or delete (item None) of id target, then the read-back checks."""
        if item is None:
            result = await ctx.call("action", {"siid": DELETE[0], "aiid": DELETE[1],
                                               "in": [{"piid": 3, "value": str(target)}]},
                                    key=WRITE_KEY, period=WRITE_PERIOD)
        else:
            result = await ctx.call("set_properties", [{"siid": CRUISE[0], "piid": CRUISE[1], "value": encode(item)}],
                                    key=WRITE_KEY, period=WRITE_PERIOD)
        # as web.failed: an item without a code counts as success, one non-zero code fails the call
        codes = [i["code"] for i in (result if isinstance(result, list) else [result]) if isinstance(i, dict)
                 and "code" in i]
        _need(all(c == 0 for c in codes), 502, "the robot returned a non-zero code", result=result)
        _, after = await self._read(ctx)
        _need(after is not None, 502, "cruise list read-back failed", before=raw)
        now = _ids(after)
        lost = sorted(set(_ids(items)) - set(now) - {target})
        _need(not lost, 502, "cruise tasks lost", lost=lost, before=raw, ids=now)
        _need(item is None or target in now, 502, "written cruise task missing", before=raw, ids=now)
        _need(item is not None or target not in now, 502, "deleted cruise task still listed", before=raw, ids=now)
        return {"ids": now, "result": result}

    async def _list(self, ctx, body):
        _, items = await self._read(ctx)
        _need(items is not None, 409, "the cruise list (8.5) is unreadable")
        return {"tasks": items, "max_tasks": MAX_TASKS, "max_points": MAX_POINTS, "map_id": self.map_id()}

    async def _create(self, ctx, body):
        _need(set(body) == {"time", "days", "enabled", "points"}, 400,
              "body keys: time, days, enabled, points (exactly)")
        days, points = body["days"], body["points"]
        _need(isinstance(body["time"], str) and _TIME.fullmatch(body["time"]) is not None, 400, "time: HH:MM")
        _need(isinstance(days, list) and all(_int(d, 0, 6) for d in days) and len(set(days)) == len(days), 400,
              "days: distinct integers 0..6, 0 = Sunday")
        _need(type(body["enabled"]) is bool, 400, "enabled: boolean")
        _need(_points(points, 2) and points, 400, f"points: 1 to {MAX_POINTS} [x, y] integers within +-{COORD}")
        map_id = self.map_id()
        _need(type(map_id) is int, 409, "no selected map known yet: the task needs its map id")
        raw, items = await self._fresh(ctx)
        _need(len(items) < MAX_TASKS, 409, f"the robot already has {MAX_TASKS} cruise tasks")
        target = max(_ids(items), default=0) + 1
        week = "".join("1" if d in days else "0" for d in range(7))
        item = {"id": str(target), "enable": int(body["enabled"]), "mapId": map_id, "hour": body["time"],
                "week": week, "loop": int(bool(days)), "spoint": [], "tpoint": [[x, y, 0, 1] for x, y in points]}
        return {"id": target, **await self._write(ctx, raw, items, target, item)}

    async def _find(self, ctx, body, keys):
        """(raw 8.5, items, the item with body's id); the body is checked before anything is read."""
        _need(set(body) == keys and _int(body["id"], 1, 9999), 400,
              f"body keys: {', '.join(sorted(keys))} (exactly); id 1..9999")
        _need(type(body.get("enabled", False)) is bool, 400, "enabled: boolean")
        raw, items = await self._fresh(ctx)
        found = next((i for i in items if i.get("id") == str(body["id"])), None)
        _need(found is not None, 404, f"no cruise task with id {body['id']}")
        return raw, items, found

    async def _enable(self, ctx, body):
        raw, items, old = await self._find(ctx, body, {"id", "enabled"})
        _need(_item_ok(old), 409, f"cruise task {body['id']} has a form this add-on does not write back")
        return await self._write(ctx, raw, items, body["id"], {**old, "enable": int(body["enabled"])})

    async def _delete(self, ctx, body):
        raw, items, _ = await self._find(ctx, body, {"id"})
        return await self._write(ctx, raw, items, body["id"])
