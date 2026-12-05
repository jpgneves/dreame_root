import base64
import dataclasses
import json

import pytest

from mova_local.config import ConfigError, load

REQUIRED = {"advertise_host": "203.0.113.10", "tls_cert_file": "/ssl/placeholder/chain.pem",
            "tls_key_file": "/ssl/placeholder/key.pem"}
OPTIONAL_STRINGS = ["device_id", "device_uid", "mac", "device_ip", "mqtt_host", "mqtt_username",
                    "mqtt_password", "camera_pin", "rt_url", "tx_product_key", "tx_device_name",
                    "tx_device_secret"]


def write(tmp_path, options):
    p = tmp_path / "options.json"
    p.write_text(json.dumps(options))
    return p


def test_defaults_with_only_required(tmp_path):
    cfg = load(write(tmp_path, REQUIRED))
    assert cfg.advertise_host == "203.0.113.10"
    assert cfg.device_model == "mova.vacuum.r2582a"
    assert cfg.region == "eu"
    assert cfg.broker_port == 19974
    assert cfg.api_port == 13267
    assert cfg.upload_http_port == 19980
    assert cfg.web_port == 8099
    assert cfg.mqtt_port == 1883
    assert cfg.discovery_prefix == "homeassistant"
    assert cfg.discovery_set == "extras"
    assert cfg.synthetic_iframe is False
    assert cfg.select_saved_map_before_room_clean is False
    assert cfg.obstacle_photos is True
    assert cfg.log_level == "info"
    assert cfg.device_id == ""
    with pytest.raises(dataclasses.FrozenInstanceError):
        cfg.region = "us"


def test_r11_all_optional_strings_empty_still_loads(tmp_path):
    cfg = load(write(tmp_path, {**REQUIRED, **{k: "" for k in OPTIONAL_STRINGS}}))
    assert all(getattr(cfg, k) == "" for k in OPTIONAL_STRINGS)


def test_dropped_options_absent(tmp_path):
    cfg = load(write(tmp_path, REQUIRED))
    assert not hasattr(cfg, "upload_https_port")
    assert not hasattr(cfg, "upload_scheme")


@pytest.mark.parametrize("missing", sorted(REQUIRED))
def test_required_missing(tmp_path, missing):
    opts = dict(REQUIRED)
    del opts[missing]
    with pytest.raises(ConfigError):
        load(write(tmp_path, opts))


@pytest.mark.parametrize("missing", sorted(REQUIRED))
def test_required_empty(tmp_path, missing):
    with pytest.raises(ConfigError):
        load(write(tmp_path, {**REQUIRED, missing: ""}))


@pytest.mark.parametrize("bad", [
    {"broker_port": True}, {"broker_port": "19974"}, {"broker_port": 0}, {"api_port": 70000},
    {"synthetic_iframe": "true"}, {"obstacle_photos": 1},
    {"discovery_set": "everything"}, {"log_level": "trace"},
    {"device_id": "unknown"}, {"device_id": 1000000001}, {"device_id": "10/1"},
    {"region": "e/u"}, {"device_model": "a+b"}, {"device_uid": "#"},
    {"camera_pin": 1234}, {"device_name": ""}, {"advertise_host": None},
])
def test_bad_types(tmp_path, bad):
    with pytest.raises(ConfigError):
        load(write(tmp_path, {**REQUIRED, **bad}))


def test_not_an_object(tmp_path):
    p = tmp_path / "options.json"
    p.write_text("[]")
    with pytest.raises(ConfigError):
        load(p)


def test_r6_secrets_not_in_repr_or_errors(tmp_path):
    b64_value = base64.b64encode(b"placeholder").decode()
    cfg = load(write(tmp_path, {**REQUIRED, "camera_pin": "PIN-PLACEHOLDER-7391",
                                "mqtt_password": "MQTT-PW-PLACEHOLDER", "tx_device_secret": b64_value}))
    assert cfg.camera_pin == "PIN-PLACEHOLDER-7391"
    text = repr(cfg)
    assert "PIN-PLACEHOLDER-7391" not in text and "MQTT-PW-PLACEHOLDER" not in text and b64_value not in text
    with pytest.raises(ConfigError) as e:
        load(write(tmp_path, {**REQUIRED, "camera_pin": ["PIN-PLACEHOLDER-7391"]}))
    assert "PIN-PLACEHOLDER-7391" not in str(e.value)


def test_r11_null_optional_reads_as_empty(tmp_path):
    cfg = load(write(tmp_path, {**REQUIRED, "mqtt_host": None, "camera_pin": None}))
    assert cfg.mqtt_host == "" and cfg.camera_pin == ""


def test_unknown_keys_ignored(tmp_path):
    assert load(write(tmp_path, {**REQUIRED, "future_option": 1})).region == "eu"
