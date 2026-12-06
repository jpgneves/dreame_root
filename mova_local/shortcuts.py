"""Shortcuts (PLAN3 §1 "Shortcuts", report tasks.md): list, read, create, edit, rename, pin and delete, all over
action 4/8 with in = [{"piid": 10, "value": '{"cmd": ..., "params": {...}}'}] (compact JSON). An edit succeeds only
when the reply's out[0].value is "0" [T dreame/device.py:6354-6360]; anything else answers 502 with the raw result.

Running a shortcut is `start_shortcut` in tasks.py (4/1 status 25, Tasshack-sourced; live 06/12: state 97, then
stopped and docked); POST /api/shortcuts/run calls that same path.

Routes (POST bodies are JSON objects, unknown keys refused with 400):
    GET  /api/shortcuts           ha       {"ok", "shortcuts": [{"id", "name", "running", "pinned"}], "max": 10,
                                            "map_id": selected map id or None}   (one fresh 4.48 read)
    POST /api/shortcuts/run       ha       {"id"} -> {"ok", "id", "sent": true}: start_shortcut (tasks.py), class M
    POST /api/shortcuts/tasks     ha       {"id"} -> {"ok", "id", "tasks"}   GET_COMMAND_BY_ID {id}; the reply value
                                            is the JSON tasks list [T dreame/device.py:5736-5745]
    POST /api/shortcuts/create    ha       {"name", "tasks"} -> EDIT_COMMAND {id, name: base64 UTF-8, tasks, type 1,
                                            mapId: selected map id, else -1}. id = lowest free id >= 32; at most
                                            MAX_SHORTCUTS in 4.48; a name another shortcut has: 409.
    POST /api/shortcuts/edit      ha       {"id", "tasks"} -> EDIT_COMMAND {id, tasks, type 2, mapId}
    POST /api/shortcuts/rename    ha       {"id", "name"} -> EDIT_COMMAND {id, name: base64, type 3}. Not id 25, no
                                            name another shortcut has (the app refuses both).
    POST /api/shortcuts/pin       ha       {"id", "pin": bool} -> EDIT_COMMAND {id, name (plain text), state, type 2,
                                            task: [], property: "pin" | ""}: the app's form (tasks.md @43849840).
                                            [unpinned: what the robot does with it; the tasks are journaled first in
                                            case this form drops them]
    POST /api/shortcuts/delete    ingress  {"id", "confirm": the shortcut's name, "ignore_schedules"?: bool}. Class X.
                                            An 8.2 schedule that runs it: 409 listing the schedule ids unless
                                            ignore_schedules is true (the app warns). The tasks are fetched and
                                            journaled first (nothing is deleted when they cannot be read), then a
                                            "shortcut" ticket (guard R17) and EDIT_COMMAND {id, type 4}. Not id 25.
    Answers: 200 {"ok": true, ...}; 400/404/409/502 {"ok": false, "error"}. Robot-call exceptions are mapped by the
    seam (403, 429, 503, 504, 502).

Tasks (tasks.md AddTaskNewPage): a list of 1..MAX_STEPS steps, each a list of 1..MAX_ITEMS items:
    room  [room (-1 whole house, else a room of the map), suction 0..3, water 1..32, times 1..3,
           clean type 0 vacuum | 1 mop | 2 both | 3 mop after vacuum, route | water << 4 | mop effect << 8, mop temp 0..1]
    zone  [-2, suction, water, times, clean type, x0, y0, x1, y1, index, packed, mop temp]
Room items need a map to check the room ids: the selected saved map (saved_model()), else the live map (ctx.map);
with neither they answer 409.

Rate: every EDIT_COMMAND shares the key EDIT_KEY, one per EDIT_PERIOD s (PLAN3 §2); reads use READ_KEY.
Journal: /data/shortcut_edits.jsonl, one line per edit ATTEMPTED, written just before the call (a call refused by the
rate limit, the guard or an offline robot still leaves its line): {"time", "op", "id", "name", "tasks", "map_id"}.
For edit, rename, pin and delete the values are the ones before the edit, so a deleted shortcut can be created
again with the same name and tasks (through /create; it may get another id).

Wiring (slice W): `shortcuts.Shortcuts(guard, store, functools.partial(rooms.selected_map_id,
forward.saved_map_file))` in the providers list.
"""
import asyncio
import base64
import binascii
import json
import time

from . import extras, tasks
from . import guard as guard_mod
from .store import _append_line

SHORTCUTS, ACTION, SCHEDULE = (4, 48), (4, 8), (8, 2)
CUSTOM_CLEAN = 25  # the app's fixed "custom clean" shortcut: never edited, renamed or deleted here
FIRST_ID, LAST_ID = 32, 128  # new ids: lowest free >= 32 (tasks.md); start_shortcut runs ids up to 128
IDS = range(25, LAST_ID + 1)  # as tasks.SHORTCUT_IDS
MAX_SHORTCUTS = 10
NAME_MAX = 32  # characters [inferred: the app's limit is not in the report]
MAX_STEPS, MAX_ITEMS = 10, 32  # [inferred]
COORD = 32767  # int16, as tasks.COORD
EDIT_KEY, EDIT_PERIOD, READ_KEY = "shortcut_edit", 2.0, "shortcut_read"
JOURNAL = "shortcut_edits.jsonl"
VALUE_MAX = 65536
UNPINNED = ("pin form: robot side", "tasks sent as a JSON list inside params", "name length limit")


class Refused(Exception):
    def __init__(self, status, error, **extra):
        super().__init__(error)
        self.status, self.error, self.extra = status, error, extra


def _need(ok, status, error, **extra):
    if not ok:
        raise Refused(status, error, **extra)


def _int(v, lo, hi):
    return type(v) is int and lo <= v <= hi


def _keys(body, required, optional=()):
    _need(set(required) <= set(body) <= set(required) | set(optional), 400,
          f"body keys: {sorted(required)} required, {sorted(optional)} optional")


def _raw(value):
    """4.48 as a list of dicts with an id in IDS, or None when it is not a JSON list."""
    if not isinstance(value, str) or len(value) > VALUE_MAX:
        return None
    try:
        items = json.loads(value) if value else []
    except (ValueError, RecursionError):
        return None
    if not isinstance(items, list):
        return None
    return [i for i in items if isinstance(i, dict) and type(i.get("id")) is int and i["id"] in IDS]


def _name(item):
    try:
        return base64.b64decode("".join(item["name"].split()), validate=True).decode("utf-8")
    except (KeyError, AttributeError, binascii.Error, ValueError):
        return None


def decode_list(value):
    """4.48 -> [{"id", "name", "running", "pinned"}]; None if unreadable. Bad items are skipped; never raises."""
    items = _raw(value)
    if items is None:
        return None
    return [{"id": i["id"], "name": n, "running": i.get("state") in ("0", "1"),  # as tasks.shortcuts
             "pinned": "pin" in str(i.get("property", "")).split(",")}
            for i in items if (n := _name(i)) is not None]


def free_id(used):
    return next((i for i in range(FIRST_ID, LAST_ID + 1) if i not in set(used)), None)


def _name_ok(name):
    return isinstance(name, str) and name.strip() != "" and len(name) <= NAME_MAX and \
        not any(ord(ch) < 32 or ord(ch) == 127 for ch in name)


def _item_ok(it):
    if not (isinstance(it, list) and all(type(v) is int for v in it)):
        return False
    common = _int(it[1], 0, 3) and _int(it[2], 1, 32) and _int(it[3], 1, 3) and _int(it[4], 0, 3) \
        if len(it) >= 5 else False
    if len(it) == 7:
        return common and (it[0] == -1 or _int(it[0], 1, 255)) and _int(it[5], 0, 4095) and _int(it[6], 0, 1)
    return len(it) == 12 and common and it[0] == -2 and all(_int(v, -COORD, COORD) for v in it[5:9]) and \
        it[5] < it[7] and it[6] < it[8] and _int(it[9], 0, MAX_ITEMS) and _int(it[10], 0, 4095) and _int(it[11], 0, 1)


def _tasks(ctx, tasks, saved_model=lambda: None):
    _need(isinstance(tasks, list) and 1 <= len(tasks) <= MAX_STEPS and all(
        isinstance(step, list) and 1 <= len(step) <= MAX_ITEMS and all(_item_ok(i) for i in step) for step in tasks),
        400, f"tasks: 1 to {MAX_STEPS} steps of 1 to {MAX_ITEMS} room or zone items (see the module docstring)")
    rooms = {i[0] for step in tasks for i in step if i[0] > 0}
    if rooms:
        m = saved_model()  # the saved map names the rooms; a docked live frame can list none, or only some
        if not (isinstance(m, dict) and m.get("raw") is not None):
            m = ctx.map
        _need(isinstance(m, dict) and m.get("raw") is not None, 409, "no map yet: room ids cannot be checked")
        missing = sorted(r for r in rooms if str(r) not in m["rooms"])
        _need(not missing, 400, f"rooms not on the current map: {missing}")
    return tasks


def _b64(name):
    return base64.b64encode(name.encode("utf-8")).decode()


def _call(cmd, params):
    value = json.dumps({"cmd": cmd, "params": params}, separators=(",", ":"))
    return {"siid": ACTION[0], "aiid": ACTION[1], "in": [{"piid": 10, "value": value}]}


def _value(result):
    """out[0].value of a 4/8 reply when the code is 0, else None."""
    if not isinstance(result, dict) or result.get("code", 0) != 0:
        return None
    out = result.get("out")
    return out[0].get("value") if isinstance(out, list) and out and isinstance(out[0], dict) else None


class Shortcuts:
    name = "shortcuts"
    poll = ()
    commands = {}
    send_commands = {}

    def __init__(self, guard, store, map_id=lambda: None, saved_model=lambda: None):
        self.guard, self.store, self.map_id, self.saved_model = guard, store, map_id, saved_model
        self._lock = asyncio.Lock()  # one read-check-edit at a time
        r = "/api/shortcuts"
        self.routes = {
            ("GET", r): (self._route(self._list), "ha"),
            ("POST", r + "/tasks"): (self._route(self._get_tasks), "ha"),
            ("POST", r + "/run"): (self._route(self._run), "ha"),
            ("POST", r + "/create"): (self._route(self._create), "ha"),
            ("POST", r + "/edit"): (self._route(self._edit), "ha"),
            ("POST", r + "/rename"): (self._route(self._rename), "ha"),
            ("POST", r + "/pin"): (self._route(self._pin), "ha"),
            ("POST", r + "/delete"): (self._route(self._delete), "ingress"),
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

    # ---- robot reads ----

    async def _read(self, ctx, pair):
        items = await ctx.call("get_properties", [{"siid": pair[0], "piid": pair[1]}])
        return next((i.get("value") for i in items if isinstance(i, dict) and i.get("code") == 0
                     and (i.get("siid"), i.get("piid")) == pair), None)

    async def _items(self, ctx):
        items = _raw(await self._read(ctx, SHORTCUTS))
        _need(items is not None, 409, "the shortcut list (4.48) is unreadable")
        return items

    @staticmethod
    def _find(items, sid):
        _need(type(sid) is int, 400, "id must be an int")
        found = next((i for i in items if i["id"] == sid), None)
        _need(found is not None, 404, f"no shortcut with id {sid}")
        return found

    async def _fetch(self, ctx, sid):
        result = await ctx.call("action", _call("GET_COMMAND_BY_ID", {"id": sid}), key=READ_KEY)
        try:
            tasks = json.loads(_value(result))
        except (TypeError, ValueError, RecursionError):
            tasks = None
        _need(isinstance(tasks, list), 502, f"the tasks of shortcut {sid} could not be read", result=result)
        return tasks

    # ---- edits ----

    async def _send(self, ctx, op, params, before):
        """Journal the old values, send one EDIT_COMMAND, check out[0].value == "0"."""
        line = {"time": int(time.time()), "op": op, "map_id": self.map_id(), **before}
        _append_line(self.store.root / JOURNAL, json.dumps(line, separators=(",", ":")).encode())
        call = _call("EDIT_COMMAND", params)
        ticket = ("shortcut", guard_mod.digest("action", call)) if params["type"] == guard_mod.SHORTCUT_DELETE else None
        if ticket:
            self.guard.issue_edit(*ticket)
        try:
            result = await ctx.call("action", call, key=EDIT_KEY, period=EDIT_PERIOD)
        finally:
            if ticket:
                self.guard.revoke(*ticket)  # used or not, it never outlives this one call
        value = _value(result)
        _need(value == "0", 502, "the robot did not confirm the edit" if value is None
              else "the robot refused the edit", result=result)
        return {"result": result}

    def _unique(self, items, name, sid=None):
        _need(not any(_name(i) == name and i["id"] != sid for i in items), 409, "another shortcut has this name")

    async def _list(self, ctx, body):
        lst = decode_list(await self._read(ctx, SHORTCUTS))
        _need(lst is not None, 409, "the shortcut list (4.48) is unreadable")
        return {"shortcuts": lst, "max": MAX_SHORTCUTS, "map_id": self.map_id()}

    async def _run(self, ctx, body):
        """Starts a shortcut with tasks.py's start_shortcut call (4/1 status 25), awaited: a refusal, the task rate
        limit (429) or a robot error reaches the caller. start_shortcut is not a CleanGenius task, so nothing waits
        for the task's end. Class M: the robot moves."""
        _keys(body, {"id"})
        sid = self._find(await self._items(ctx), body["id"])["id"]
        try:
            value = tasks.payload("start_shortcut", {"id": sid}, ctx.cache)
        except tasks.Refused as e:
            raise Refused(409, f"start refused: {e}") from None
        result = await ctx.call("action", {"siid": tasks.CLEAN[0], "aiid": tasks.CLEAN[1], "in": [
            {"piid": 1, "value": tasks.STATUS["start_shortcut"]}, {"piid": 10, "value": value}]},
            key=tasks.TASK_KEY, period=tasks.CLEAN_PERIOD)
        _need(isinstance(result, dict) and result.get("code") == 0, 502, "the robot refused the start")
        return {"id": sid, "sent": True}

    async def _get_tasks(self, ctx, body):
        _keys(body, {"id"})
        sid = self._find(await self._items(ctx), body["id"])["id"]
        return {"id": sid, "tasks": await self._fetch(ctx, sid)}

    def _map_id(self):
        map_id = self.map_id()
        return map_id if type(map_id) is int else -1  # -1: no saved map (tasks.md)

    async def _create(self, ctx, body):
        _keys(body, {"name", "tasks"})
        _need(_name_ok(body["name"]), 400, f"name: 1 to {NAME_MAX} characters, no control characters")
        tasks = _tasks(ctx, body["tasks"], self.saved_model)
        items = await self._items(ctx)
        _need(len(items) < MAX_SHORTCUTS, 409, f"the robot already has {MAX_SHORTCUTS} shortcuts")
        self._unique(items, body["name"])
        sid = free_id(i["id"] for i in items)
        _need(sid is not None, 409, "no free shortcut id")
        params = {"id": sid, "name": _b64(body["name"]), "tasks": tasks, "type": 1, "mapId": self._map_id()}
        return {"id": sid, **await self._send(ctx, "create", params, {"id": sid, "name": body["name"], "tasks": tasks})}

    async def _edit(self, ctx, body):
        _keys(body, {"id", "tasks"})
        tasks = _tasks(ctx, body["tasks"], self.saved_model)
        old = self._find(await self._items(ctx), body["id"])
        _need(old["id"] != CUSTOM_CLEAN, 409, "the custom clean shortcut is not edited here")
        before = {"id": old["id"], "name": _name(old), "tasks": await self._fetch(ctx, old["id"])}
        params = {"id": old["id"], "tasks": tasks, "type": 2, "mapId": self._map_id()}
        return await self._send(ctx, "edit", params, before)

    async def _rename(self, ctx, body):
        _keys(body, {"id", "name"})
        _need(_name_ok(body["name"]), 400, f"name: 1 to {NAME_MAX} characters, no control characters")
        items = await self._items(ctx)
        old = self._find(items, body["id"])
        _need(old["id"] != CUSTOM_CLEAN, 409, "the custom clean shortcut cannot be renamed")
        self._unique(items, body["name"], old["id"])
        params = {"id": old["id"], "name": _b64(body["name"]), "type": 3}
        return await self._send(ctx, "rename", params, {"id": old["id"], "name": _name(old)})

    async def _pin(self, ctx, body):
        _keys(body, {"id", "pin"})
        _need(type(body["pin"]) is bool, 400, "pin must be true or false")
        old = self._find(await self._items(ctx), body["id"])
        name = _name(old)
        _need(name is not None and _name_ok(name), 409, "the shortcut's name is not readable")
        tasks = None if old["id"] == CUSTOM_CLEAN else await self._fetch(ctx, old["id"])  # as Tasshack, 25 has none
        state = old.get("state")
        params = {"id": old["id"], "name": name, **({"state": state} if state in ("-1", "0", "1") else {}),
                  "type": 2, "task": [], "property": "pin" if body["pin"] else ""}
        return await self._send(ctx, "pin", params, {"id": old["id"], "name": name, "tasks": tasks})

    async def _delete(self, ctx, body):
        _keys(body, {"id", "confirm"}, {"ignore_schedules"})
        ignore = body.get("ignore_schedules", False)
        _need(type(ignore) is bool, 400, "ignore_schedules must be true or false")
        old = self._find(await self._items(ctx), body["id"])
        _need(old["id"] != CUSTOM_CLEAN, 409, "the custom clean shortcut is not deleted here")
        name = _name(old)
        _need(name is not None and body["confirm"] == name, 400, "confirm does not match the shortcut's name")
        schedules = await self._read(ctx, SCHEDULE)
        users = [d["id"] for d in map(extras.decode, extras.entries(schedules if isinstance(schedules, str) else ""))
                 if d["type"] == "quick" and d["settings"].get("command_id") == old["id"]]
        _need(not users or ignore, 409, "8.2 schedules run this shortcut; send ignore_schedules true to delete it",
              schedules=users)
        before = {"id": old["id"], "name": name, "tasks": await self._fetch(ctx, old["id"])}
        return {"schedules": users, **await self._send(ctx, "delete", {"id": old["id"], "type": 4}, before)}
