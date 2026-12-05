"""Web port (RULES §4): read-only GET /api/state, the guarded debug command POST /api/command, the
camera endpoints under /api/live/ (VIDEO §4.3), the extras endpoints under /api/extras/ (EXTRAS §3) and
/api/say and /api/assistant (EXTRAS §6.4, §6.5).

The debug endpoint is handed one command(method, params) callable built on robot.call with the DEBUG
origin, so every call passes the one guard (R1-R4, R12). This module has no way to publish by itself.
"""
import json
import re

from . import httpd
from .broker import RobotOffline
from .guard import Denied
from .robot import RobotError

_INGRESS = re.compile(r"/api/hassio_ingress/[^/]+")
COMMAND_TIMEOUT = 10.0  # inferred: the reference's camera-call timeout; vendor_lic never answers (PROTOCOL §4.3)


def _path(target):
    path = target.split("?", 1)[0]
    m = _INGRESS.match(path)
    if m:  # RULES §4: strip the ingress prefix before routing
        path = path[m.end():] or "/"
    return path


def route(method, target, state):
    """(status, body dict, extra headers) for one request. state() is only called for a valid GET."""
    if _path(target) != "/api/state":
        return 404, {"error": "not found"}, {}
    if method != "GET":  # inferred: read-only, so every other method is 405
        return 405, {"error": "method not allowed"}, {"Allow": "GET"}
    return 200, state(), {}


def parse_command(body):
    """(method, params) from exactly one form, or None. Shapes are inferred; RULES §4 names only the forms:
    {"action": {siid, aiid, in}}, {"method": m, "params": p}, {"set": item or [items]}, {"get": item or [items]}.
    """
    # inferred: one form per request, no extra keys; a single property item may come without a list
    keys = set(body)
    if keys == {"method", "params"}:
        return body["method"], body["params"]
    if keys == {"action"} and isinstance(body["action"], dict):
        return "action", body["action"]
    for form, method in (("set", "set_properties"), ("get", "get_properties")):
        if keys == {form}:
            items = body[form]
            items = [items] if isinstance(items, dict) else items
            return (method, items) if isinstance(items, list) else None
    return None


def failed(result):
    """RULES §4: a non-zero robot code is a failure, in an action result or in any property item."""
    # inferred: a result without a code (wifi.info) counts as success; one failing item fails the whole call
    items = result if isinstance(result, list) else [result]
    return any(isinstance(i, dict) and "code" in i and i["code"] != 0 for i in items)


# The ingress proxy and loopback only: the endpoint has no auth, other add-ons and LAN hosts must not reach it.
COMMAND_PEERS = {"127.0.0.1", "::1", "172.30.32.2"}  # inferred: 172.30.32.2 = Supervisor ingress gateway
# EXTRAS §2.1: plus HA core, where rest_command calls come from (accepted risk: host-network add-ons share it)
EXTRAS_PEERS = COMMAND_PEERS | {"172.30.32.1"}
ROBOT_ERRORS = (Denied, RobotOffline, TimeoutError, RobotError)


def _peer(req):
    return req.peer[7:] if (req.peer or "").startswith("::ffff:") else req.peer


def _json_type(req):
    return req.headers.get("content-type", "").split(";")[0].strip().lower() == "application/json"


def robot_error(e):
    """HTTP answer for one of ROBOT_ERRORS. inferred: HTTP statuses; the body's ok flag is the answer."""
    if isinstance(e, Denied):
        return 403, {"ok": False, "error": str(e)}, {}
    if isinstance(e, RobotOffline):
        return 503, {"ok": False, "error": "robot offline"}, {}
    if isinstance(e, TimeoutError):
        return 504, {"ok": False, "error": "no reply from the robot"}, {}
    return 502, {"ok": False, "error": f"robot error: {e}"}, {}


async def run_command(req, command):
    if _peer(req) not in COMMAND_PEERS:
        return 403, {"ok": False, "error": "debug endpoint: ingress or loopback only"}, {}
    if not _json_type(req):
        return 415, {"ok": False, "error": "Content-Type must be application/json"}, {}  # blocks no-preflight CSRF posts
    parsed = parse_command(await req.json())
    if parsed is None:
        return 400, {"ok": False, "error": "send exactly one of: action, method+params, set, get"}, {}
    try:
        result = await command(*parsed)
    except ROBOT_ERRORS as e:
        return robot_error(e)
    if failed(result):
        return 502, {"ok": False, "error": "robot returned a non-zero code", "result": result}, {}
    return 200, {"ok": True, "result": result}, {}


async def json_object(req, peers):
    """EXTRAS §2.1 gate: (body dict, None), or (None, error answer). The peer is checked before the body is read;
    an oversize body raises httpd.BadRequest, which httpd answers with 413."""
    if req.method != "POST":
        return None, (405, {"ok": False, "error": "method not allowed"}, {"Allow": "POST"})
    if _peer(req) not in peers:
        return None, (403, {"ok": False, "error": "ingress, loopback or Home Assistant only"}, {})
    if not _json_type(req):
        return None, (415, {"ok": False, "error": "Content-Type must be application/json"}, {})
    try:
        body = json.loads(await req.body())  # not req.json(): it turns bad input into {}
    except (ValueError, RecursionError):  # UnicodeDecodeError is a ValueError
        return None, (400, {"ok": False, "error": "body is not valid JSON"}, {})
    if not isinstance(body, dict):
        return None, (400, {"ok": False, "error": "body must be a JSON object"}, {})
    return body, None


LIVE = "/api/live/"
EXTRAS = "/api/extras/"
SAY = "/api/say"
ASSISTANT = "/api/assistant"


async def _gated(req, handle):
    """EXTRAS §2.1 gate, then handle(body); robot-call errors get the /api/command mapping (EXTRAS §3.1)."""
    body, error = await json_object(req, EXTRAS_PEERS)
    if error:
        return error
    try:
        return await handle(body)
    except ROBOT_ERRORS as e:
        return robot_error(e)


async def serve(host, port, state, command=None, camera=None, extras=None, say=None):
    """Start the web listener. state() returns the snapshot; command(method, params) is the guarded robot call;
    camera answers /api/live/<name>; extras answers /api/extras/<name>, and say /api/say and /api/assistant, with the
    gated JSON object."""
    async def handler(req):
        path = _path(req.target)
        if camera is not None and path.startswith(LIVE):
            return await camera.handle(req.method, path[len(LIVE):])
        if extras is not None and path.startswith(EXTRAS):
            return await _gated(req, lambda body: extras.handle(path[len(EXTRAS):], body))
        if say is not None and path == SAY:
            return await _gated(req, say.handle)
        if say is not None and path == ASSISTANT:
            return await _gated(req, say.assistant)
        if command is not None and path == "/api/command":
            if req.method != "POST":
                return 405, {"error": "method not allowed"}, {"Allow": "POST"}
            return await run_command(req, command)
        return route(req.method, req.target, state)
    return await httpd.serve(host, port, handler)
