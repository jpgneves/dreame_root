"""Readers of robot replies whose meaning sits in `out`, not in the top-level `code` (PLAN3 B1, B2).

Both shapes come from the vendor app's code, not from a live capture (reports camera.md, map.md); live test T0
pins them. Until then an unknown shape keeps the old behaviour: the camera logs and goes on, a map edit is accepted.

    pin_reply(result)       -> (code, fail) of a 10001/4 piid 1102 verify, or None (unknown shape)
                               code PIN_WRONG 1 (fail = failed tries, 5 lock), PIN_OK 2, PIN_LOCKED 3
    map_edit_reply(result)  -> (OK, 0) | (REFUSED, value) | (UNCONFIRMED, None), for a 6/2 reply
"""
import json
import logging
import re

log = logging.getLogger(__name__)

PIN_WRONG, PIN_OK, PIN_LOCKED = 1, 2, 3
OK, REFUSED, UNCONFIRMED = "ok", "refused", "unconfirmed"
PIN_VERIFY, EDIT_RESULT = 1102, 6
_INT = re.compile(r"-?[0-9]{1,9}")


def _int(v):
    """An int, or a decimal string read as one (the app compares loosely); None otherwise."""
    if type(v) is int:
        return v
    return int(v) if isinstance(v, str) and _INT.fullmatch(v) else None


def _out(result):
    out = result.get("out") if isinstance(result, dict) else None
    return out if isinstance(out, list) else []


def pin_reply(result):
    """The piid 1102 out item (else the first one): its value, a JSON string or object, holds {code, fail}."""
    out = _out(result)
    item = next((i for i in out if isinstance(i, dict) and i.get("piid") == PIN_VERIFY), out[0] if out else None)
    value = item.get("value") if isinstance(item, dict) else None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return None
    if not isinstance(value, dict):
        return None
    code = _int(value.get("code"))
    return None if code is None else (code, _int(value.get("fail")))


def map_edit_reply(result):
    """The app counts an edit done only on out piid 6 == 0 (map.md, EditMapView). Any other value there, of any
    type, is a refusal (audit 06/12); only a reply without a piid 6 item is unconfirmed."""
    items = [i.get("value") for i in _out(result) if isinstance(i, dict) and i.get("piid") == EDIT_RESULT]
    if not items:
        log.info("map edit reply unconfirmed")  # shortcut: accepted until T0 shows the shape, then refuse
        return UNCONFIRMED, None
    bad = [v for v in items if not ((type(v) is int and v == 0) or v == "0")]
    return (REFUSED, bad[0]) if bad else (OK, 0)
