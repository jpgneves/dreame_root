"""Add-on packaging: config.yaml matches mova_local/config.py option for option (names, types, defaults); the Dockerfile,
build.yaml, repository.yaml and the release copy of mova_local/ under addon/ (PHASE2 §C1, §C2, §D7, slice H3)."""
import dataclasses
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from mova_local.config import Config

ROOT = Path(__file__).resolve().parent.parent
CONFIG_YAML = ROOT / "addon" / "config.yaml"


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
    assert blocks["ingress"] is True and blocks["ingress_port"] == d["web_port"] == 8099
    if "ports" in blocks:  # bridged network (before slice W); on the host network the map goes (C3), see test_w_no_port_map
        expected = {f"{d[n]}/tcp": d[n] for n in ("broker_port", "api_port", "upload_http_port")}
        assert blocks["ports"] == expected  # container port = host port (R11), 19974 included
        assert "8099/tcp" not in blocks["ports"] and 8099 not in blocks["ports"].values()


def test_addon_header():
    blocks = _blocks()
    pyproject = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    assert blocks["slug"] == "mova_local" and f'version = "{blocks["version"]}"' in pyproject  # one version for both
    assert blocks["boot"] == "manual" and blocks["startup"] == "application" and blocks["init"] is False


def _list_items(text, key):
    """Items of a top-level list block ("key:" then indented "- item" lines), quotes kept as written; None if no such key."""
    lines = text.splitlines()
    if f"{key}:" not in lines:
        return None
    items = []
    for line in lines[lines.index(f"{key}:") + 1:]:
        if line.strip() and not line.startswith(" "):
            break
        if line.strip().startswith("- "):
            items.append(line.strip()[2:].strip())
    return items


def _top_level(text):
    """Top-level "key: value" pairs as raw strings ("" for a block opener). Comments and indented lines skipped."""
    return {k: v.strip() for k, _, v in (ln.partition(":") for ln in text.splitlines()
                                         if ln.strip() and not ln.startswith((" ", "#")))}


def test_map_is_read_only_but_media():
    # EXTRAS §5.1; /media is written by photo_export, /homeassistant/www by card_install
    assert _list_items(CONFIG_YAML.read_text(), "map") == [
        '"ssl:ro"', '"share:ro"', '"media:rw"', '"homeassistant_config:rw"'
    ]


def test_home_assistant_api_for_say():
    assert _blocks()["homeassistant_api"] is True  # EXTRAS §2.6: SUPERVISOR_TOKEN for /api/say


def test_cmd_keeps_the_supervisor_environment():
    # observed live 05/12: without with-contenv, SUPERVISOR_TOKEN is missing and /api/say answers 500
    text = (CONFIG_YAML.parent / "Dockerfile").read_text()
    cmd = [l for l in text.splitlines() if l.startswith("CMD ")]
    assert cmd == ['CMD ["/usr/bin/with-contenv", "python3", "-m", "mova_local", "/data/options.json", "/data"]']


# --- Packaging keys owned by slice W (PHASE2 §C1, §C3, §D1). Written red in H3; green since W.

def _host_network(text):
    return _top_level(text).get("host_network") == "true"


def _no_port_map(text):
    return not {"ports", "ports_description"} & set(_top_level(text))  # both are meaningless on the host network


def _hassio_api(text):
    return _top_level(text).get("hassio_api") == "true"


def _wants_mqtt(text):
    return any(i.strip('"') == "mqtt:want" for i in _list_items(text, "services") or [])


W_CHECKS = (_host_network, _no_port_map, _hassio_api, _wants_mqtt)
BEFORE_W = 'name: "x"\nports:\n  "19974/tcp": 19974\nports_description:\n  "19974/tcp": "robot"\nhomeassistant_api: true\n'
AFTER_W = 'name: "x"\nhost_network: true\nhomeassistant_api: true\nhassio_api: true\nservices:\n  - "mqtt:want"\nmap:\n  - "ssl:ro"\n'


@pytest.mark.parametrize("check", W_CHECKS, ids=lambda c: c.__name__)
def test_w_checks_can_pass_and_fail(check):
    # positive control for the checks below: each check is false on a pre-W text and true on a W-shaped one
    assert not check(BEFORE_W) and check(AFTER_W)


def test_w_host_network():
    assert _host_network(CONFIG_YAML.read_text())  # C1: the hub needs the real network


def test_w_no_port_map():
    assert _no_port_map(CONFIG_YAML.read_text())  # C3: listeners bind themselves


def test_w_hassio_api():
    assert _hassio_api(CONFIG_YAML.read_text())  # D1: restart through the Supervisor


def test_w_services_mqtt_want():
    assert _wants_mqtt(CONFIG_YAML.read_text())  # D1: HA's MQTT broker from the Supervisor's service record


# --- Dockerfile and base image (C2)

DOCKERFILE = CONFIG_YAML.parent / "Dockerfile"


def _build_check():
    snippets = re.findall(r"python3 -c '([^']*)'", DOCKERFILE.read_text())
    assert len(snippets) == 1
    return snippets[0]


def test_dockerfile_asserts_python_313_and_psk():
    snippet = _build_check()
    assert "sys.version_info >= (3, 13)" in snippet and 'hasattr(ssl.SSLContext, "set_psk_server_callback")' in snippet
    if sys.version_info < (3, 13):
        pytest.skip("this interpreter is below 3.13: the build check cannot pass here")
    assert subprocess.run([sys.executable, "-c", snippet]).returncode == 0  # quoting and syntax as the build runs it
    # negative control: the same line with an impossible version fails
    assert subprocess.run([sys.executable, "-c", snippet.replace("(3, 13)", "(3, 99)")], capture_output=True).returncode != 0


def test_python_comes_from_base_image_only():
    apk = [ln for ln in DOCKERFILE.read_text().splitlines() if "apk add" in ln]
    assert apk and all("python" not in ln for ln in apk)  # one interpreter: the one the check and CMD run
    assert any("ffmpeg" in ln for ln in apk)


def test_build_from_is_one_pinned_tag():
    lines = (CONFIG_YAML.parent / "build.yaml").read_text().splitlines()
    images = dict(re.fullmatch(r'  (\w+): "([^"]+)"', ln).groups() for ln in lines if ln.startswith("  "))
    assert set(images) == {i.strip('"') for i in _list_items(CONFIG_YAML.read_text(), "arch")} == {"aarch64", "amd64"}
    tags = {image.rpartition(":")[2] for image in images.values()}
    assert len(tags) == 1 and "latest" not in tags  # image name left free: the live build may switch to the fallback


# --- Repository file (D7)

def test_repository_yaml():
    text = (ROOT / "repository.yaml").read_text()
    fields = {k: v.strip('"') for k, v in _top_level(text).items()}
    assert set(fields) == {"name", "url", "maintainer"} and all(fields.values())
    assert fields["url"].startswith("https://github.com/")
    assert "@" not in text  # no personal email


# --- Release copy (D7)

EXCLUDED_DIRS = {"__pycache__", "tests"}


def _tree(root):
    """relative path -> bytes for the files release.sh is meant to copy."""
    out = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if (p.is_file() and not EXCLUDED_DIRS & set(rel.parts[:-1]) and p.suffix != ".pyc"
                and not p.name.startswith("._") and p.name != ".DS_Store"):
            out[rel.as_posix()] = p.read_bytes()
    return out


def test_release_copy_equals_source():
    copy = CONFIG_YAML.parent / "mova_local"
    if not copy.exists():
        pytest.skip("no release copy in addon/ (made by tools/release.sh on the published branch)")
    assert _tree(copy) == _tree(ROOT / "mova_local")
    assert not [p for p in copy.rglob("*") if p.name in EXCLUDED_DIRS or p.suffix == ".pyc" or p.name.startswith("._")]


def test_release_script(tmp_path):
    for rel, data in {"repository.yaml": "name: x\n", "addon/config.yaml": "name: x\n",
                      "mova_local/__init__.py": "", "mova_local/hub/mqtt.py": "x = 1\n", "mova_local/ui/page.html": "<p>",
                      "mova_local/__pycache__/a.cpython-314.pyc": "", "mova_local/hub/b.pyc": "", "mova_local/._mqtt.py": "",
                      "mova_local/.DS_Store": "", "mova_local/tests/test_x.py": "", "addon/mova_local/stale.py": "old"}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(data)
    (tmp_path / "tools").mkdir()
    shutil.copy(ROOT / "tools" / "release.sh", tmp_path / "tools")
    script = str(tmp_path / "tools" / "release.sh")

    refused = subprocess.run(["bash", script], cwd=tmp_path / "addon", capture_output=True)
    assert refused.returncode != 0 and (tmp_path / "addon/mova_local/stale.py").exists()  # outside the root: nothing touched

    assert subprocess.run(["bash", script], cwd=tmp_path, capture_output=True).returncode == 0
    copied = {p.relative_to(tmp_path / "addon/mova_local").as_posix()
              for p in (tmp_path / "addon/mova_local").rglob("*") if p.is_file()}
    assert copied == {"__init__.py", "hub/mqtt.py", "ui/page.html"}  # stale file gone, caches, tests, metadata left out
    assert _tree(tmp_path / "addon/mova_local") == _tree(tmp_path / "mova_local")
