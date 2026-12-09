"""Add-on options (RULES §2, without upload_https_port / upload_scheme) as a frozen dataclass."""
import dataclasses
import json
import os
import re
from dataclasses import dataclass, field

_REQUIRED = object()
_TOPIC_UNSAFE = re.compile(r"[/+#\x00]")
_DID = re.compile(r"-?[0-9]+")  # a DID can be negative (issue #1)
_HOST_PORT = re.compile(r"[A-Za-z0-9.-]+:([0-9]{1,5})")  # hub_passthrough: host:port (PHASE2 C4)
_DOMAIN = re.compile(r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
_SHARDS = re.compile(r"[A-Za-z0-9_-]+(,[A-Za-z0-9_-]+)*")


class ConfigError(ValueError):
    pass


def _opt(kind, default=_REQUIRED, secret=False):
    # kind: "str" (non-empty), "str?" (may be empty), "port", "bool", or a tuple of choices.
    kw = {"metadata": {"kind": kind, "required": default is _REQUIRED}, "repr": not secret}
    return field(**kw) if default is _REQUIRED else field(default=default, **kw)


@dataclass(frozen=True)
class Config:
    # PHASE2 D1: optional; empty starts the add-on in setup mode (slice W)
    advertise_host: str = _opt("str?", "")
    tls_cert_file: str = _opt("str?", "")
    tls_key_file: str = _opt("str?", "")
    # robot and integration identity
    device_id: str = _opt("str?", "")
    device_uid: str = _opt("str?", "")
    device_model: str = _opt("str", "dreame.vacuum.x60")
    region: str = _opt("str", "eu")
    device_name: str = _opt("str", "Dreame X60 Ultra")
    iot_domain: str = _opt("str", "iot.dreame.tech")
    mqtt_shards: str = _opt("str", "1000,10000,90000")
    mac: str = _opt("str?", "")
    device_ip: str = _opt("str?", "")
    # network
    broker_port: int = _opt("port", 19973)
    api_port: int = _opt("port", 13267)
    upload_http_port: int = _opt("port", 19980)
    web_port: int = _opt("port", 8099)
    integration_api: bool = _opt("bool", False)  # PHASE2 C3: the Tasshack API and its broker clients
    # HA MQTT discovery
    mqtt_host: str = _opt("str?", "")
    mqtt_port: int = _opt("port", 1883)
    mqtt_username: str = _opt("str?", "")
    mqtt_password: str = _opt("str?", "", secret=True)
    discovery_prefix: str = _opt("str", "homeassistant")
    discovery_set: str = _opt(("extras", "all"), "all")
    discovery_shadow: bool = _opt("bool", False)  # ENTITIES E12
    # behaviour switches
    synthetic_iframe: bool = _opt("bool", False)  # off until the pixel transcode is checked on a real robot
    select_saved_map_before_room_clean: bool = _opt("bool", False)
    map_layout: str = _opt("str?", "")  # ENTITIES §6.3: A, B or C; empty = picked from the saved map's tail
    obstacle_photos: bool = _opt("bool", True)
    photo_export: bool = _opt("bool", False)  # photo_export.py: new photos to a folder and to HA entities
    photo_export_dir: str = _opt("str", "/media/mova/photos")
    album_export: bool = _opt("bool", False)  # album.py: the robot's album into photo_export_dir/album (R22)
    # R22: used until the robot reports its own version (it does so only now and then); the album proof is pinned to it
    robot_firmware: str = _opt("str?", "")
    album_iv: str = _opt("str?", "", secret=True)  # album.py: the firmware's album IV, hex; supplied by the user (R6)
    map_destructive: bool = _opt("bool", False)  # PHASE2 §B4: class X map edits; off until the restore test (Q1)
    # camera
    camera_pin: str = _opt("str?", "", secret=True)
    camera_pin_change: bool = _opt("bool", False)  # PLAN3 §2: the ingress PIN change route (slice D); off until T5
    camera_pin_remove: bool = _opt("bool", False)  # ingress PIN removal and first set; never run on a robot yet
    rt_url: str = _opt("str?", "")
    ledger_import_file: str = _opt("str?", "")
    # built-in Tencent hub
    tx_product_key: str = _opt("str?", "")
    tx_device_name: str = _opt("str?", "")
    tx_device_secret: str = _opt("str?", "", secret=True)
    hub: bool = _opt("bool", False)  # PHASE2 §C: the built-in hub
    hub_passthrough: str = _opt("str?", "")  # PHASE2 C4: host:port for non-robot peers on 8883
    dns: str = _opt(("off", "on"), "off")  # PHASE2 D3: built-in DNS
    # other
    install_card: bool = _opt("bool", True)  # auto-installs dreame-local-card.js into /homeassistant/www + Lovelace resources
    log_level: str = _opt(("debug", "info", "warning", "error"), "info")

    def shards(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(s for s in self.mqtt_shards.split(",") if s))


def _valid(kind, value):
    if kind == "port":
        return type(value) is int and 1 <= value <= 65535
    if kind == "bool":
        return type(value) is bool
    if isinstance(kind, tuple):
        return value in kind
    return isinstance(value, str) and (kind == "str?" or value != "")


def load(path="/data/options.json") -> Config:
    with open(path) as f:
        raw = json.load(f)
    if not isinstance(raw, dict):
        raise ConfigError("options file is not a JSON object")
    values, errors = {}, []
    for f in dataclasses.fields(Config):
        kind, value = f.metadata["kind"], raw.get(f.name)
        if value is None:
            if f.metadata["required"]:
                errors.append(f"{f.name}: required")
                continue
            if kind != "str?" and f.name in raw:
                errors.append(f"{f.name}: must not be null")
                continue
            value = f.default  # R11: an unset optional string reads as ""
        if not _valid(kind, value):
            errors.append(f"{f.name}: invalid value")  # never echo the value (R6)
            continue
        values[f.name] = value
    if values.get("device_id") and not _DID.fullmatch(values["device_id"]):
        errors.append("device_id: must be the decimal DID")  # R7: never a placeholder
    for name in ("device_uid", "device_model", "region"):
        if name in values and _TOPIC_UNSAFE.search(values[name]):
            errors.append(f"{name}: must not contain / + # or NUL (used in MQTT topics)")
    if "iot_domain" in values and not _DOMAIN.fullmatch(values["iot_domain"]):
        errors.append("iot_domain: must be a domain name like iot.dreame.tech")
    if "mqtt_shards" in values and not _SHARDS.fullmatch(values["mqtt_shards"]):
        errors.append("mqtt_shards: must be comma-separated shard names like 1000,10000,90000")
    passthrough = values.get("hub_passthrough")
    if passthrough and not ((m := _HOST_PORT.fullmatch(passthrough)) and 1 <= int(m.group(1)) <= 65535):
        errors.append("hub_passthrough: must be empty or host:port")
    if values.get("map_layout") not in (None, "", "A", "B", "C"):
        errors.append("map_layout: must be empty, A, B or C")
    export_dir = values.get("photo_export_dir")
    if export_dir is not None and (".." in export_dir.split("/") or not (
            os.path.normpath(export_dir) == "/media" or os.path.normpath(export_dir).startswith("/media/"))):
        errors.append("photo_export_dir: must be /media or a folder under it, without ..")
    if values.get("robot_firmware") and not re.fullmatch(r"[0-9A-Za-z._-]{1,64}", values["robot_firmware"]):
        errors.append("robot_firmware: must be empty or a version like 4.3.9_4676")
    if values.get("album_iv") and not re.fullmatch(r"[0-9a-fA-F]{32}", values["album_iv"]):
        errors.append("album_iv: must be empty or 32 hex characters")  # never echo the value (R6)
    if errors:
        raise ConfigError("; ".join(errors))
    return Config(**values)
