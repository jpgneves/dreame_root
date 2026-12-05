"""Local Tencent hub for real-time video (VIDEO §5.3-§5.6), its own entry point: python -m mova_local.hub <hub.json>.

One process runs the TLS-PSK MQTT broker with its responder, the STUN agent and the FLV server.
Vendor material stays out of the repo (PLAN §6): the PSK comes from a user file (tmpfs or an encrypted
credential), and the Tencent client library and the `rt_pull` wrapper built against it are user-supplied paths.
"""
import base64
import binascii
import dataclasses
import ipaddress
import json
import os
from dataclasses import dataclass, field

from ..guard import TX_ID, TX_SECRET_MIN


class HubConfigError(ValueError):
    pass


# inferred: option names and the JSON options file; the spec names only the values the hub needs
@dataclass(frozen=True)
class HubConfig:
    product_key: str
    device_name: str
    device_secret_file: str  # base64 <SECRET>; never in the options file itself (VIDEO §5.4)
    rt_pull: str  # the user's build of our wrapper, linked against their copy of the Tencent library
    xp2p_lib: str  # the user's copy of the Tencent xp2p library; its folder is the wrapper's library path
    # inferred: the first is the agent IP given to rt_pull; robot DNS and rt_pull must use the same one (§5.5)
    stun_ips: list  # local IPv4 addresses to answer STUN on
    mqtt_port: int = 8883
    stun_port: int = 20002
    flv_port: int = 8080  # inferred: the port in RULES §2's rt_url example
    flv_allow: list = field(default_factory=lambda: ["127.0.0.1"])  # inferred: loopback only until set
    log_level: str = "info"


def _ipv4(v):
    try:
        return isinstance(v, str) and ipaddress.ip_address(v).version == 4
    except ValueError:
        return False


def _ip(v):
    try:
        ipaddress.ip_address(v)
        return isinstance(v, str)
    except ValueError:
        return False


def load(path):
    """Read and check the hub options. Errors name the option, never its value (R6)."""
    with open(path) as f:
        raw = json.load(f)
    if not isinstance(raw, dict):
        raise HubConfigError("hub options file is not a JSON object")
    known = {f.name for f in dataclasses.fields(HubConfig)}
    errors = [f"{k}: unknown option" for k in raw if k not in known]
    checks = {
        "product_key": lambda v: isinstance(v, str) and TX_ID.fullmatch(v),
        "device_name": lambda v: isinstance(v, str) and TX_ID.fullmatch(v),
        "device_secret_file": lambda v: isinstance(v, str) and os.path.isfile(v),
        "rt_pull": lambda v: isinstance(v, str) and os.path.isfile(v) and os.access(v, os.X_OK),
        "xp2p_lib": lambda v: isinstance(v, str) and os.path.isfile(v),
        "stun_ips": lambda v: isinstance(v, list) and v and all(_ipv4(i) for i in v),
        "flv_allow": lambda v: isinstance(v, list) and v and all(_ip(i) for i in v),
        "log_level": lambda v: v in ("debug", "info", "warning", "error"),
    }
    for name in ("mqtt_port", "stun_port", "flv_port"):
        checks[name] = lambda v: type(v) is int and 1 <= v <= 65535
    hints = {"rt_pull": "an executable file (your build of the wrapper)",
             "xp2p_lib": "your downloaded copy of the Tencent xp2p library",
             "device_secret_file": "a readable file holding the base64 device secret"}
    defaults = {f.name for f in dataclasses.fields(HubConfig) if f.default is not dataclasses.MISSING
                or f.default_factory is not dataclasses.MISSING}
    for name, ok in checks.items():
        if name not in raw:
            if name not in defaults:
                errors.append(f"{name}: required ({hints.get(name, 'see the docs')})")
        elif not ok(raw[name]):
            errors.append(f"{name}: invalid value" + (f" (needs {hints[name]})" if name in hints else ""))
    if errors:
        raise HubConfigError("; ".join(errors))
    return HubConfig(**{k: v for k, v in raw.items() if k in known})


def read_secret(path):
    """PSK bytes = base64-decode(<SECRET>) (VIDEO §5.4), same rule as the licence guard (R4)."""
    try:
        with open(path, "rb") as f:
            key = base64.b64decode(f.read().strip(), validate=True)
    except (OSError, binascii.Error, ValueError):
        raise HubConfigError("device_secret_file: not readable strict base64") from None
    if len(key) < TX_SECRET_MIN:
        raise HubConfigError(f"device_secret_file: secret shorter than {TX_SECRET_MIN} bytes")
    return key
