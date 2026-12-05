"""The single gate in front of every robot publish (RULES R1-R4).

check() validates and returns a canonical copy of the params. The caller must publish
that copy, never its own input: only keys the guard has read can reach the robot.
"""
import base64
import binascii
import json
import math
import re
import time

RELAY, DEBUG, INTERNAL = "relay", "debug", "internal"
ORIGINS = {RELAY, DEBUG, INTERNAL}

# PLAN §1: everything off this list is denied, miIO.restore included (R1).
METHODS = {"get_properties", "set_properties", "action", "wifi.info", "vendor_lic"}

# Exact key sets (PROTOCOL §4.3). Any other key, a case variant included, is denied: a firmware
# parser that matches keys loosely must never see a second spelling.
FACTORY_SIID = 99  # R12: factory/test service, read-only
ACTION_KEYS = ("did", "siid", "aiid", "in")
IN_KEYS = ("piid", "value")
GET_KEYS = ("did", "siid", "piid")
SET_KEYS = ("did", "siid", "piid", "value")
UPLOAD_KEYS = ("name", "object", "pwd")
TX_KEYS = ("vendor", "productKey", "deviceName", "deviceSecret")

# R2 names. ai_image ids follow HA-INTEGRATION §7, capped and never starting with a dot.
AI_IMAGE = re.compile(r"/data/record/ai_image/(?!\.)[A-Za-z0-9_.-]{1,128}\.jpg")
ISSUABLE = (re.compile(r"/data/log/ai_record/[A-Za-z0-9_-]{1,128}\.h264"),
            re.compile(r"/data/fileManage/[0-9]{1,32}\.jpg"))
OBJECT = re.compile(r"(?!\.)[A-Za-z0-9_.-]{1,128}")
ISSUE_TTL = 120.0  # seconds an issued clip/photo name stays valid
DID = re.compile(r"[0-9]{1,20}")
TX_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
TX_SECRET_MIN = 16  # decoded bytes


class Denied(Exception):
    def __init__(self, rule, reason):
        super().__init__(f"{rule}: {reason}")
        self.rule = rule


def _deny_unless(ok, rule, reason):
    if not ok:
        raise Denied(rule, reason)


def _strict_utf8(obj):
    """Every string, keys included, must encode as UTF-8 (no lone surrogates)."""
    if isinstance(obj, str):
        try:
            obj.encode("utf-8")
        except UnicodeEncodeError:
            return False
        return True
    if isinstance(obj, dict):
        return all(_strict_utf8(k) and _strict_utf8(v) for k, v in obj.items())
    if isinstance(obj, list):
        return all(_strict_utf8(v) for v in obj)
    return True


def _keys(obj, allowed, required):
    """obj is a dict with str keys, a subset of allowed that includes required."""
    return isinstance(obj, dict) and all(isinstance(k, str) for k in obj) \
        and set(obj) <= set(allowed) and set(required) <= set(obj)


def _id(v):
    return type(v) is int and 0 < v < 65536


def _scalar(v):
    return isinstance(v, (str, bool, int)) or (type(v) is float and math.isfinite(v))


def _did_ok(obj):
    return "did" not in obj or (isinstance(obj["did"], str) and DID.fullmatch(obj["did"]) is not None)


def _canon(obj, order):
    return {k: obj[k] for k in order if k in obj}


def _no_duplicates(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key")  # the firmware may read the other copy
    return dict(pairs)


class Guard:
    def __init__(self, store, clock=time.monotonic):
        self.store = store
        self._clock = clock
        self._issued = {}  # path -> deadline

    def issue(self, path):
        """Allow one 4/6 upload, from the INTERNAL origin within ISSUE_TTL, of a clip or photo the add-on just made."""
        if not isinstance(path, str) or not any(p.fullmatch(path) for p in ISSUABLE):
            raise ValueError("only fresh clip or photo paths can be issued")
        self._issued[path] = self._clock() + ISSUE_TTL

    def check(self, method, params, origin):
        """Return canonical params to publish, or raise Denied. A passing 4/6 is ledgered (no retry)."""
        _deny_unless(isinstance(origin, str) and origin in ORIGINS, "R1", "unknown origin")
        _deny_unless(isinstance(method, str) and method in METHODS, "R1", "method not allowed")
        _deny_unless(_strict_utf8(params), "R5", "string is not valid UTF-8")
        if method == "vendor_lic":
            return self._licence(params, origin)
        if method == "wifi.info":
            _deny_unless(params in ({}, []), "R1", "wifi.info takes no params")
            return {}
        if method == "action":
            return self._action(params, origin)
        keys = GET_KEYS if method == "get_properties" else SET_KEYS
        _deny_unless(isinstance(params, list) and params, "R1", "malformed property list")
        for item in params:
            _deny_unless(_keys(item, keys, keys[1:]) and _id(item["siid"]) and _id(item["piid"]) and _did_ok(item)
                         and (keys is GET_KEYS or _scalar(item["value"])), "R1", "malformed property item")
        if keys is SET_KEYS:
            _deny_unless(not any(i["siid"] == FACTORY_SIID for i in params), "R12", "factory service write")
        return [_canon(item, keys) for item in params]

    def _action(self, params, origin):
        _deny_unless(not (isinstance(params, dict) and params.get("siid") == FACTORY_SIID), "R12", "factory service action")
        _deny_unless(_keys(params, ACTION_KEYS, ("siid", "aiid")) and _id(params["siid"]) and _id(params["aiid"])
                     and _did_ok(params), "R2", "malformed action")
        items = params.get("in", [])
        _deny_unless(isinstance(items, list) and all(
            _keys(i, IN_KEYS, IN_KEYS) and _id(i["piid"]) and _scalar(i["value"]) for i in items),
            "R2", "malformed action input")
        out = _canon(params, ACTION_KEYS)
        if "in" in out:
            out["in"] = [_canon(i, IN_KEYS) for i in items]
        if (params["siid"], params["aiid"]) == (4, 6):
            out["in"] = [{"piid": 10, "value": self._upload(items, origin)}]
        return out

    def _upload(self, items, origin):
        _deny_unless(len(items) == 1 and items[0]["piid"] == 10 and isinstance(items[0]["value"], str),
                     "R2", "malformed upload request")
        try:
            body = json.loads(items[0]["value"], object_pairs_hook=_no_duplicates)
        except ValueError:
            raise Denied("R2", "upload value is not valid JSON") from None
        _deny_unless(_keys(body, UPLOAD_KEYS, UPLOAD_KEYS) and body["pwd"] == ""
                     and isinstance(body["object"], str) and OBJECT.fullmatch(body["object"])
                     and isinstance(body["name"], str), "R2", "upload value has the wrong shape")
        name = body["name"]
        issued = origin == INTERNAL and self._issued.get(name, 0) > self._clock()
        _deny_unless(AI_IMAGE.fullmatch(name) or issued, "R2", "file not on the upload allowlist")
        canonical = json.dumps(_canon(body, UPLOAD_KEYS), separators=(",", ":"))
        try:
            fresh = self.store.ledger_add(name)
        except (OSError, ValueError):
            raise Denied("R3", "ledger unavailable") from None
        _deny_unless(fresh, "R3", "file already requested once")
        self._issued.pop(name, None)
        return canonical

    @staticmethod
    def _licence(params, origin):
        _deny_unless(origin == DEBUG, "R4", "licence push only from the debug endpoint")
        # TODO: allow vendor "ali" (rollback) once its object shape is known (PLAN §8 item 5).
        _deny_unless(isinstance(params, dict) and params.get("vendor") == "tx", "R4", "licence vendor not allowed")
        _deny_unless(_keys(params, TX_KEYS, TX_KEYS), "R4", "licence must have exactly the tx fields")
        _deny_unless(isinstance(params["productKey"], str) and TX_ID.fullmatch(params["productKey"])
                     and isinstance(params["deviceName"], str) and TX_ID.fullmatch(params["deviceName"]),
                     "R4", "licence productKey/deviceName malformed")
        secret = params["deviceSecret"]
        try:
            ok = isinstance(secret, str) and len(base64.b64decode(secret, validate=True)) >= TX_SECRET_MIN
        except (binascii.Error, ValueError):
            ok = False
        _deny_unless(ok, "R4", "deviceSecret is not strict base64 of at least 16 bytes")
        return _canon(params, TX_KEYS)
