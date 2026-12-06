"""PLAN3 B1, B2: readers of the reply shapes the vendor app checks (reports camera.md, map.md). Code-built replies."""
import json

import pytest

from mova_local import replies


def pin(value, piid=1102, **top):
    return {"code": 0, "out": [{"piid": piid, "value": value}], **top}


@pytest.mark.parametrize("result, expected", [
    (pin('{"code":2,"fail":0}'), (2, 0)),
    (pin('{"code":1,"fail":3}'), (1, 3)),
    (pin('{"code":3,"fail":5}'), (3, 5)),
    (pin('{"code":1}'), (1, None)),
    (pin({"code": 3, "fail": 5}), (3, 5)),  # already decoded
    (pin('{"code":"1","fail":"2"}'), (1, 2)),  # numbers as text still read
    (pin('{"code":2,"fail":0}', piid=7), (2, 0)),  # no 1102 echo: the first out item
    ({"code": 0, "out": [{"piid": 7, "value": "x"}, {"piid": 1102, "value": '{"code":3,"fail":5}'}]}, (3, 5)),
])
def test_pin_reply_known_shapes(result, expected):
    assert replies.pin_reply(result) == expected


@pytest.mark.parametrize("result", [
    None, [], {}, {"code": 2}, {"code": 2, "out": []}, {"code": 0, "out": "x"}, {"code": 0, "out": [5]},
    pin("not json"), pin("[1]"), pin('{"fail":1}'), pin('{"code":true}'), pin('{"code":1.5}'), pin('{"code":"x"}'),
    pin(None), pin(2),
])
def test_pin_reply_unknown_shapes_are_none(result):
    assert replies.pin_reply(result) is None


@pytest.mark.parametrize("out, expected", [
    ([{"piid": 6, "value": 0}], (replies.OK, 0)),
    ([{"piid": 6, "value": 3}], (replies.REFUSED, 3)),
    ([{"piid": 6, "value": "2"}], (replies.REFUSED, "2")),  # the app compares loosely
    ([{"piid": 1, "value": 9}, {"piid": 6, "value": 0}], (replies.OK, 0)),
    ([{"piid": 1, "value": 9}, {"piid": 6, "value": 1}], (replies.REFUSED, 1)),
    # audit 06/12: a piid 6 item that is not exactly 0 is a refusal, whatever its type
    ([{"piid": 6, "value": -1}], (replies.REFUSED, -1)), ([{"piid": 6, "value": True}], (replies.REFUSED, True)),
    ([{"piid": 6, "value": "x"}], (replies.REFUSED, "x")), ([{"piid": 6}], (replies.REFUSED, None)),
    ([{"piid": 6, "value": 1.0}], (replies.REFUSED, 1.0)), ([{"piid": 6, "value": " 1"}], (replies.REFUSED, " 1")),
    ([{"piid": 6, "value": False}], (replies.REFUSED, False)), ([{"piid": 6, "value": 0.0}], (replies.REFUSED, 0.0)),
    ([{"piid": 6, "value": 0}, {"piid": 6, "value": 1}], (replies.REFUSED, 1)),
    ([{"piid": 6, "value": "0"}], (replies.OK, 0)),
])
def test_map_edit_reply(out, expected):
    assert replies.map_edit_reply({"code": 0, "out": out}) == expected


@pytest.mark.parametrize("result", [
    {"code": 0}, {"code": 0, "out": []}, {"code": 0, "out": [{"piid": 4, "value": 1}]}, None, [], {"out": "x"},
])
def test_map_edit_reply_unconfirmed(result, caplog):
    caplog.set_level("INFO", logger="mova_local.replies")
    assert replies.map_edit_reply(result)[0] == replies.UNCONFIRMED
    assert [r.getMessage() for r in caplog.records] == ["map edit reply unconfirmed"]


def test_replies_never_raise_on_odd_json():
    assert replies.pin_reply(pin(json.dumps({"code": 2}) * 2)) is None
