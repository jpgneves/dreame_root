"""addon/config.yaml must match mova_local/config.py option for option (names, types, defaults) and keep 8099 off the host."""
import dataclasses
import itertools
from pathlib import Path

from mova_local.config import Config

CONFIG_YAML = Path(__file__).resolve().parent.parent / "addon" / "config.yaml"


def _scalar(text):
    if text.startswith('"') and text.endswith('"'):
        return text[1:-1]
    if text in ("true", "false"):
        return text == "true"
    return int(text)


def _blocks():
    """Top-level "key:" blocks of two-space "key: value" lines. Enough for our flat config.yaml, not general YAML."""
    blocks, current = {}, None
    for line in CONFIG_YAML.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            key, _, value = line.partition(":")
            current = blocks.setdefault(key, {}) if not value.strip() else None
            if value.strip():
                blocks[key] = _scalar(value.strip())
        elif current is not None and not line.lstrip().startswith("- "):
            key, _, value = line.strip().partition(": ")
            current[_scalar(key) if key.startswith('"') else key] = _scalar(value)
    return blocks


def _schema_type(f):
    kind = f.metadata["kind"]
    if isinstance(kind, tuple):
        return f"list({'|'.join(kind)})"
    if kind == "str?" and not f.repr:  # secret=True sets repr=False
        return "password?"
    return kind


def _default(f):
    return "" if f.metadata["required"] else f.default


FIELDS = dataclasses.fields(Config)


def test_options_match_config_py():
    options = _blocks()["options"]
    assert set(options) == {f.name for f in FIELDS}
    for f in FIELDS:
        assert options[f.name] == _default(f), f.name
        assert type(options[f.name]) is type(_default(f)), f.name


def test_schema_matches_config_py():
    schema = _blocks()["schema"]
    assert set(schema) == {f.name for f in FIELDS}
    for f in FIELDS:
        assert schema[f.name] == _schema_type(f), f.name


def test_optional_strings_are_never_url():
    assert not any(t.startswith("url") for t in _blocks()["schema"].values())  # R11


def test_ports_robot_api_upload_only_and_web_is_ingress():
    blocks = _blocks()
    d = {f.name: f.default for f in FIELDS}
    expected = {f"{d[n]}/tcp": d[n] for n in ("broker_port", "api_port", "upload_http_port")}
    assert blocks["ports"] == expected  # container port = host port (R11), 19974 included
    assert "8099/tcp" not in blocks["ports"] and 8099 not in blocks["ports"].values()
    assert blocks["ingress"] is True and blocks["ingress_port"] == d["web_port"] == 8099


def test_addon_header():
    blocks = _blocks()
    pyproject = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    assert blocks["slug"] == "mova_local" and f'version = "{blocks["version"]}"' in pyproject  # one version for both
    assert blocks["boot"] == "manual" and blocks["startup"] == "application" and blocks["init"] is False
    assert "host_network" not in blocks


def test_map_is_read_only():
    lines = CONFIG_YAML.read_text().splitlines()
    block = itertools.takewhile(lambda ln: ln.startswith(" "), lines[lines.index("map:") + 1:])
    assert [ln.strip() for ln in block if ln.strip().startswith("- ")] == ['- "ssl:ro"', '- "share:ro"']  # EXTRAS §5.1


def test_home_assistant_api_for_say():
    assert _blocks()["homeassistant_api"] is True  # EXTRAS §2.6: SUPERVISOR_TOKEN for /api/say


def test_cmd_keeps_the_supervisor_environment():
    # observed live 05/12: without with-contenv, SUPERVISOR_TOKEN is missing and /api/say answers 500
    text = (CONFIG_YAML.parent / "Dockerfile").read_text()
    cmd = [l for l in text.splitlines() if l.startswith("CMD ")]
    assert cmd == ['CMD ["/usr/bin/with-contenv", "python3", "-m", "mova_local", "/data/options.json", "/data"]']
