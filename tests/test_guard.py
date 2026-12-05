import base64
import json

import pytest

from mova_local.guard import DEBUG, INTERNAL, RELAY, Denied, Guard
from mova_local.store import Store

DID = "1000000001"  # placeholder
ORIGINS = [RELAY, DEBUG, INTERNAL]
PHOTO = "/data/record/ai_image/123_ab-c.jpg"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def guard(tmp_path, clock):
    return Guard(Store(tmp_path), clock=clock)


def upload(name, obj="x.jpg", pwd=""):
    value = json.dumps({"name": name, "object": obj, "pwd": pwd})
    return {"did": DID, "siid": 4, "aiid": 6, "in": [{"piid": 10, "value": value}]}


def raw_upload(value):
    return {"did": DID, "siid": 4, "aiid": 6, "in": [{"piid": 10, "value": value}]}


def tx_licence(**over):
    lic = {"vendor": "tx", "productKey": "PKPLACEHOLDER", "deviceName": "dn_placeholder",
           "deviceSecret": base64.b64encode(b"not-a-real-secret").decode()}
    lic.update(over)
    return lic


def ledger_text(tmp_path):
    p = tmp_path / "ai_image_requests.txt"
    return p.read_text() if p.exists() else ""


# allowed calls: a guard that denies everything must fail these


@pytest.mark.parametrize("origin", ORIGINS)
def test_allowed_basic_calls(guard, origin):
    guard.check("action", {"did": DID, "siid": 7, "aiid": 1, "in": []}, origin)
    guard.check("action", {"did": DID, "siid": 4, "aiid": 1, "in": [{"piid": 1, "value": 18}, {"piid": 10, "value": "2,1"}]}, origin)
    guard.check("get_properties", [{"did": DID, "siid": 3, "piid": 1}], origin)
    guard.check("set_properties", [{"did": DID, "siid": 4, "piid": 4, "value": 1}], origin)
    guard.check("wifi.info", {}, origin)


# R1


@pytest.mark.parametrize("origin", ORIGINS)
@pytest.mark.parametrize("method", ["miIO.restore", "miIO.reboot", "", "ACTION", "action "])
def test_r1_off_list_methods_denied(guard, origin, method):
    with pytest.raises(Denied):
        guard.check(method, {}, origin)


@pytest.mark.parametrize("method, origin", [(["action"], RELAY), (None, RELAY), ("action", ["relay"]), ("action", None)])
def test_non_string_method_or_origin_denied(guard, method, origin):
    with pytest.raises(Denied):
        guard.check(method, {"did": DID, "siid": 7, "aiid": 1, "in": []}, origin)


def test_unknown_origin_denied(guard):
    with pytest.raises(Denied):
        guard.check("action", {"did": DID, "siid": 7, "aiid": 1, "in": []}, "web")


# R2


def test_r2_ai_image_allowed_once(guard):
    guard.check("action", upload(PHOTO), RELAY)


@pytest.mark.parametrize("name", [
    "/data/config/region",
    "/data/config/x",
    "/tmp/x",
    "/data/log/ai_record/lv1.h264",          # not issued
    "/data/fileManage/1700000000.jpg",       # not issued
    "/data/record/ai_image/../config/region.jpg",
    "/data/record/ai_image/a/b.jpg",
    "/data/record/ai_image/1.jpg\n",
    "/data/record/ai_image/1.png",
    "data/record/ai_image/1.jpg",
    "",
])
def test_r2_names_denied(guard, name):
    with pytest.raises(Denied):
        guard.check("action", upload(name), RELAY)


@pytest.mark.parametrize("params", [
    raw_upload("{not json"),
    raw_upload("[]"),
    {"did": DID, "siid": 4, "aiid": 6, "in": [{"piid": 10, "value": {"name": PHOTO}}]},
    {"did": DID, "siid": 4, "aiid": 6, "in": []},
    {"did": DID, "siid": 4, "aiid": 6},
    {"did": DID, "siid": 4, "aiid": 6, "in": [{"piid": 10, "value": json.dumps({"name": PHOTO, "object": "o", "pwd": ""})},
                                             {"piid": 10, "value": json.dumps({"name": "/data/config/region", "object": "o", "pwd": ""})}]},
    {"did": DID, "siid": "4", "aiid": 6, "in": []},
    {"did": DID, "siid": 4.0, "aiid": 6, "in": []},
    {"did": DID, "siid": 4, "aiid": True, "in": []},
    [{"did": DID, "siid": 4, "aiid": 6, "in": []}],
    upload(PHOTO, pwd="x"),
    upload(PHOTO, obj=""),
    raw_upload(json.dumps({"name": PHOTO, "object": "x.jpg", "pwd": "", "extra": 1})),   # extra body key
    raw_upload(json.dumps({"name": PHOTO, "object": "x.jpg"})),                          # pwd missing
    {"did": DID, "siid": 4, "aiid": 6, "in": [{"piid": 11, "value": json.dumps({"name": PHOTO, "object": "x.jpg", "pwd": ""})}]},
])
def test_r2_malformed_upload_denied(guard, params):
    with pytest.raises(Denied):
        guard.check("action", params, RELAY)


def test_r2_duplicate_body_key_denied(guard, tmp_path):
    # Forbidden name first, allowed name last: Python's json keeps the last, a firmware parser may keep the first.
    value = '{"name": "/data/config/region", "name": "%s", "object": "x.jpg", "pwd": ""}' % PHOTO
    with pytest.raises(Denied):
        guard.check("action", raw_upload(value), RELAY)
    assert ledger_text(tmp_path) == ""


def test_r2_issued_clip_allowed_once(guard):
    guard.issue("/data/log/ai_record/lv1700000000000.h264")
    guard.check("action", upload("/data/log/ai_record/lv1700000000000.h264"), INTERNAL)
    with pytest.raises(Denied):
        guard.check("action", upload("/data/log/ai_record/lv1700000000000.h264"), INTERNAL)


def test_r2_issued_photo_allowed(guard):
    guard.issue("/data/fileManage/1700000000.jpg")
    guard.check("action", upload("/data/fileManage/1700000000.jpg"), INTERNAL)


@pytest.mark.parametrize("path", ["/data/config/region", "/tmp/x.h264", "/data/log/ai_record/../x.h264",
                                  "/data/record/ai_image/1.jpg"])
def test_r2_issue_refuses_other_paths(guard, path):
    with pytest.raises(ValueError):
        guard.issue(path)


@pytest.mark.parametrize("origin", [RELAY, DEBUG])
def test_low_issued_name_only_from_internal(guard, tmp_path, origin):
    guard.issue("/data/log/ai_record/lv1.h264")
    with pytest.raises(Denied):
        guard.check("action", upload("/data/log/ai_record/lv1.h264"), origin)
    assert ledger_text(tmp_path) == ""
    guard.check("action", upload("/data/log/ai_record/lv1.h264"), INTERNAL)  # still issued


def test_low_issued_name_expires(guard, clock):
    guard.issue("/data/log/ai_record/lv2.h264")
    clock.now += 121
    with pytest.raises(Denied):
        guard.check("action", upload("/data/log/ai_record/lv2.h264"), INTERNAL)


def test_low_issued_name_valid_before_expiry(guard, clock):
    guard.issue("/data/log/ai_record/lv3.h264")
    clock.now += 119
    guard.check("action", upload("/data/log/ai_record/lv3.h264"), INTERNAL)


# H1: exact key sets, case variants denied


@pytest.mark.parametrize("method, params", [
    ("action", {"SIID": 4, "AIID": 6, "siid": 7, "aiid": 1, "in": []}),
    ("action", {"did": DID, "siid": 7, "aiid": 1, "in": [], "extra": 1}),
    ("action", {"did": DID, "Did": DID, "siid": 7, "aiid": 1, "in": []}),
    ("action", {"did": DID, "siid": 7, "aiid": 1, "in": [{"piid": 1, "value": 1, "x": 2}]}),
    ("action", {"did": DID, "siid": 7, "aiid": 1, "in": [{"PIID": 10, "piid": 1, "value": "v"}]}),
    ("action", {"did": DID, "siid": 7, "aiid": 1, "in": [{"piid": 1}]}),
    ("action", {"did": DID, "siid": 4, "aiid": 6, "in": [{"piid": 10, "Value": "x",
                                                         "value": json.dumps({"name": PHOTO, "object": "x.jpg", "pwd": ""})}]}),
    ("get_properties", [{"did": DID, "siid": 3, "piid": 1, "x": 1}]),
    ("get_properties", [{"did": DID, "SIID": 3, "siid": 3, "piid": 1}]),
    ("set_properties", [{"did": DID, "siid": 3, "piid": 1, "value": 1, "x": 1}]),
    ("set_properties", [{"did": DID, "siid": 3, "piid": 1}]),
    ("vendor_lic", tx_licence(extra="1")),
    ("vendor_lic", tx_licence(VENDOR="tx")),
    ("vendor_lic", tx_licence(productkey="PKPLACEHOLDER")),
    ("wifi.info", {"x": 1}),
])
def test_h1_unknown_or_case_variant_keys_denied(guard, method, params):
    with pytest.raises(Denied):
        guard.check(method, params, DEBUG)


def test_h1_upload_body_case_variant_denied(guard):
    value = json.dumps({"name": PHOTO, "NAME": "/data/config/region", "object": "x.jpg", "pwd": ""})
    with pytest.raises(Denied):
        guard.check("action", raw_upload(value), RELAY)


# H2: object and id shape


@pytest.mark.parametrize("obj", ["a/b.jpg", 'a"b.jpg', "a\x01b", "x" * 129, ".hidden", "..", "a b.jpg", "a\\b"])
def test_h2_object_name_denied(guard, obj):
    with pytest.raises(Denied):
        guard.check("action", upload(PHOTO, obj=obj), RELAY)


def test_h2_object_name_at_cap_allowed(guard):
    guard.check("action", upload(PHOTO, obj="o" * 128), RELAY)


@pytest.mark.parametrize("name", ["/data/record/ai_image/..jpg", "/data/record/ai_image/...jpg",
                                  "/data/record/ai_image/.x.jpg", "/data/record/ai_image/" + "1" * 129 + ".jpg"])
def test_h2_ai_image_id_denied(guard, name):
    with pytest.raises(Denied):
        guard.check("action", upload(name), RELAY)


def test_h2_ai_image_id_at_cap_allowed(guard):
    guard.check("action", upload("/data/record/ai_image/" + "1" * 128 + ".jpg"), RELAY)


# H3: canonical output, strict UTF-8 before the ledger


def test_h3_upload_returns_canonical_value(guard):
    messy = '{ "pwd" : "",\n "object": "x.jpg", "name": "%s" }' % PHOTO
    out = guard.check("action", raw_upload(messy), RELAY)
    assert out == {"did": DID, "siid": 4, "aiid": 6, "in": [{"piid": 10, "value":
                   '{"name":"%s","object":"x.jpg","pwd":""}' % PHOTO}]}


@pytest.mark.parametrize("method, params", [
    ("action", {"did": DID, "siid": 7, "aiid": 1, "in": []}),
    ("action", {"siid": 2, "aiid": 1}),
    ("action", {"did": DID, "siid": 4, "aiid": 1, "in": [{"piid": 1, "value": 18}]}),
    ("get_properties", [{"did": DID, "siid": 3, "piid": 1}, {"did": DID, "siid": 2, "piid": 1}]),
    ("set_properties", [{"did": DID, "siid": 4, "piid": 4, "value": "x"}]),
    ("wifi.info", {}),
])
def test_h3_returns_canonical_params(guard, method, params):
    out = guard.check(method, params, RELAY)
    assert out == params
    assert out is not params


def test_h3_licence_returns_canonical(guard):
    lic = tx_licence()
    out = guard.check("vendor_lic", dict(reversed(lic.items())), DEBUG)
    assert out == lic and list(out) == ["vendor", "productKey", "deviceName", "deviceSecret"]


@pytest.mark.parametrize("method, params", [
    ("action", {"did": DID, "siid": 7, "aiid": 1, "in": [{"piid": 1, "value": "a\ud800b"}]}),
    ("set_properties", [{"did": DID, "siid": 4, "piid": 4, "value": "\udfff"}]),
    ("action", {"did": DID, "siid": 4, "aiid": 6, "in": [{"piid": 10, "value":
                '{"name": "%s", "object": "x\ud800.jpg", "pwd": ""}' % PHOTO}]}),
])
def test_h3_lone_surrogate_denied_before_ledger(guard, tmp_path, method, params):
    with pytest.raises(Denied):
        guard.check(method, params, RELAY)
    assert ledger_text(tmp_path) == ""


@pytest.mark.parametrize("value", [None, [1], {"a": 1}, float("nan")])
def test_h3_non_scalar_values_denied(guard, value):
    with pytest.raises(Denied):
        guard.check("action", {"did": DID, "siid": 7, "aiid": 1, "in": [{"piid": 1, "value": value}]}, RELAY)


@pytest.mark.parametrize("did", [1000000001, "unknown", "", "10/1"])
def test_h3_did_must_be_decimal_string(guard, did):
    with pytest.raises(Denied):
        guard.check("action", {"did": did, "siid": 7, "aiid": 1, "in": []}, RELAY)


# M4: id ranges


@pytest.mark.parametrize("method, params", [
    ("action", {"did": DID, "siid": 0, "aiid": 1, "in": []}),
    ("action", {"did": DID, "siid": 65536, "aiid": 1, "in": []}),
    ("action", {"did": DID, "siid": 7, "aiid": -1, "in": []}),
    ("action", {"did": DID, "siid": 7, "aiid": 1, "in": [{"piid": 0, "value": 1}]}),
    ("action", {"did": DID, "siid": 7, "aiid": 1, "in": [{"piid": True, "value": 1}]}),
    ("action", {"did": DID, "siid": 7, "aiid": 1, "in": [{"piid": "1", "value": 1}]}),
    ("get_properties", [{"did": DID, "siid": True, "piid": 1}]),
    ("get_properties", [{"did": DID, "siid": 3, "piid": "1"}]),
    ("set_properties", [{"did": DID, "siid": 3, "piid": 65536, "value": 1}]),
])
def test_m4_id_range_denied(guard, method, params):
    with pytest.raises(Denied):
        guard.check(method, params, RELAY)


def test_m4_id_upper_bound_allowed(guard):
    guard.check("action", {"did": DID, "siid": 65535, "aiid": 1, "in": [{"piid": 65535, "value": 1}]}, RELAY)


# R3


def test_r3_same_path_twice_denied(guard):
    guard.check("action", upload("/data/record/ai_image/9.jpg"), RELAY)
    with pytest.raises(Denied):
        guard.check("action", upload("/data/record/ai_image/9.jpg", obj="other.jpg"), DEBUG)


def test_r3_ledger_written_by_check(guard, tmp_path):
    guard.check("action", upload("/data/record/ai_image/10.jpg"), RELAY)
    assert Store(tmp_path).ledger_add("/data/record/ai_image/10.jpg") is False


def test_r3_denied_name_not_ledgered(guard, tmp_path):
    with pytest.raises(Denied):
        guard.check("action", upload("/data/config/region"), RELAY)
    assert "/data/config/region" not in ledger_text(tmp_path)


def test_r3_unreadable_ledger_denies(tmp_path):
    g = Guard(Store(tmp_path))
    (tmp_path / "ai_image_requests.txt").write_bytes(b"\xff\xfe\n")
    with pytest.raises(Denied):
        g.check("action", upload(PHOTO), RELAY)


# R4


def test_r4_valid_tx_from_debug_allowed(guard):
    guard.check("vendor_lic", tx_licence(), DEBUG)


@pytest.mark.parametrize("lic", [{"vendor": "ali"}, {"vendor": "ali", "licence": "placeholder"},
                                 tx_licence(vendor="ali")])
def test_m1_ali_denied(guard, lic):
    with pytest.raises(Denied):
        guard.check("vendor_lic", lic, DEBUG)


@pytest.mark.parametrize("over", [
    {"productKey": ""}, {"deviceName": ""}, {"deviceSecret": ""},
    {"productKey": "   "}, {"productKey": None}, {"deviceName": 5},
    {"deviceSecret": "not base64!"}, {"deviceSecret": "abc"},
    {"vendor": "xx"}, {"vendor": ""}, {"vendor": None},
])
def test_r4_bad_licence_denied(guard, over):
    with pytest.raises(Denied):
        guard.check("vendor_lic", tx_licence(**over), DEBUG)


B64_VALUE = base64.b64encode(b"not-a-real-secret").decode()


@pytest.mark.parametrize("over", [
    {"productKey": "PK PLACEHOLDER"}, {"productKey": " PKPLACEHOLDER"}, {"productKey": "PKPLACEHOLDER\n"},
    {"productKey": "P" * 65}, {"productKey": "pk!"}, {"deviceName": "dn.placeholder"}, {"deviceName": "d" * 65},
    {"deviceSecret": base64.b64encode(b"x" * 15).decode()},                  # decodes to under 16 bytes
    {"deviceSecret": " " + B64_VALUE}, {"deviceSecret": B64_VALUE + "\n"},
    {"deviceSecret": B64_VALUE[:8] + "!" + B64_VALUE[8:]},                         # valid only under lenient decoding
    {"deviceSecret": base64.urlsafe_b64encode(b"\xfb\xff" * 9).decode()},  # URL-safe alphabet
])
def test_m2_tx_field_shapes_denied(guard, over):
    lenient_ok = "deviceSecret" in over and "!" in over["deviceSecret"]
    if lenient_ok:
        assert len(base64.b64decode(over["deviceSecret"])) >= 16  # the fixture really is lenient-valid
    with pytest.raises(Denied):
        guard.check("vendor_lic", tx_licence(**over), DEBUG)


def test_m2_tx_field_caps_allowed(guard):
    guard.check("vendor_lic", tx_licence(productKey="P" * 64, deviceName="d-_" * 21,
                                         deviceSecret=base64.b64encode(b"x" * 16).decode()), DEBUG)


@pytest.mark.parametrize("field", ["productKey", "deviceName", "deviceSecret", "vendor"])
def test_r4_missing_field_denied(guard, field):
    lic = tx_licence()
    del lic[field]
    with pytest.raises(Denied):
        guard.check("vendor_lic", lic, DEBUG)


@pytest.mark.parametrize("origin", [RELAY, INTERNAL])
def test_r4_not_from_relay_or_internal(guard, origin):
    with pytest.raises(Denied):
        guard.check("vendor_lic", tx_licence(), origin)


def test_r4_params_not_dict_denied(guard):
    with pytest.raises(Denied):
        guard.check("vendor_lic", [tx_licence()], DEBUG)


def test_denied_names_rule(guard):
    with pytest.raises(Denied) as e:
        guard.check("miIO.restore", {}, RELAY)
    assert e.value.rule == "R1"


@pytest.mark.parametrize("origin", [RELAY, DEBUG, INTERNAL])
def test_r12_factory_self_test_write_denied(guard, origin):
    with pytest.raises(Denied) as e:
        guard.check("set_properties", [{"did": DID, "siid": 99, "piid": 8, "value": '{"bittest":[19,0]}'}], origin)
    assert e.value.rule == "R12"


def test_r12_reading_self_test_result_allowed(guard):
    assert guard.check("get_properties", [{"did": DID, "siid": 99, "piid": 8}], RELAY)


@pytest.mark.parametrize("piid", [1, 9, 11, 25, 28, 35, 51, 90])
def test_r12_whole_factory_service_is_read_only(guard, piid):
    with pytest.raises(Denied) as e:
        guard.check("set_properties", [{"did": DID, "siid": 99, "piid": piid, "value": 1}], RELAY)
    assert e.value.rule == "R12"
    assert guard.check("get_properties", [{"did": DID, "siid": 99, "piid": piid}], RELAY)


def test_r12_factory_service_actions_denied(guard):
    with pytest.raises(Denied) as e:
        guard.check("action", {"did": DID, "siid": 99, "aiid": 2, "in": []}, DEBUG)
    assert e.value.rule == "R12"
    assert guard.check("action", {"did": DID, "siid": 7, "aiid": 1, "in": []}, DEBUG)  # positive control
