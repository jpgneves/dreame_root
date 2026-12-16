"""Static & functional checks for card/dreame-local-card.js:
- No external URLs, no hardcoded IPs/DIDs/secrets (RULES R6)
- Every select option, button suffix, sensor suffix and send_command matches mova_local's entities/commands/tasks
- Pure JS helpers (affine calibration, pixel segmentation, zone box mm, entity prefix derivation) tested in node when
  available, plus Python cross-check of the palette and entity contracts.
"""
import asyncio
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from mova_local import card_install, commands, discovery, entities, mapimg, settings, station, tasks

ROOT = Path(__file__).resolve().parent.parent
CARD_JS = ROOT / "card" / "dreame-local-card.js"
JS_TEXT = CARD_JS.read_text(encoding="utf-8")


def test_no_external_urls_or_private_ips():
    assert "http://" not in JS_TEXT and "https://" not in JS_TEXT
    assert not re.search(r"\b(?:192\.168|10\.\d+|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+\b", JS_TEXT)


def test_dark_mode_surface_vars_and_non_overlapping_map_bars():
    # --ha-card-background is unset in HA's default dark theme; never fall back directly to #fff without --card-background-color
    assert "var(--ha-card-background, #" not in JS_TEXT
    for selector in (".map-top", ".map-hud", ".map-bottom"):
        m = re.search(rf"{re.escape(selector)}\s*\{{([^}}]*)\}}", JS_TEXT)
        assert m is not None, selector
        assert "position: absolute" not in m.group(1), f"{selector} must stay in flex flow to avoid mobile overlap"


def test_palette_matches_mapimg():
    m = re.search(r"const MAP_PALETTE = \[([\s\S]*?)\];", JS_TEXT)
    assert m is not None
    rows = [tuple(int(x) for x in re.findall(r"\d+", line)) for line in m.group(1).splitlines() if "[" in line]
    assert rows == list(mapimg.PALETTE)


def test_entity_suffixes_exist_in_backend():
    known_sensors = set(entities.SENSORS) | set(discovery.SENSORS)
    known_selects = set(entities.SELECTS)
    known_numbers = set(settings.NUMBERS)
    known_buttons = set(entities.BUTTONS) | set(discovery.BUTTONS) | {"clear_warning"}

    for domain, suffix in re.findall(r'id\("(\w+)",\s*"(\w+)"\)', JS_TEXT):
        if domain == "sensor":
            assert suffix in known_sensors, f"unknown sensor suffix: {suffix}"
        elif domain == "select":
            assert suffix in known_selects, f"unknown select suffix: {suffix}"
        elif domain == "number":
            assert suffix in known_numbers, f"unknown number suffix: {suffix}"
        elif domain == "button":
            assert suffix in known_buttons, f"unknown button suffix: {suffix}"
        elif domain == "binary_sensor":
            assert suffix == "problem"
        elif domain == "camera":
            assert suffix == "map"
        else:
            pytest.fail(f"unexpected domain {domain}")


def test_select_options_match_entities_table():
    blocks = {
        "suction_level": "SUCTION_OPTS",
        "mop_pad_humidity": "HUMIDITY_OPTS",
        "cleaning_mode": "MODE_OPTS",
        "cleangenius": "GENIUS_OPTS",
        "mop_temperature": "TEMP_OPTS",
        "cleaning_route": "ROUTE_OPTS",
    }
    for suffix, const_name in blocks.items():
        m = re.search(rf"const {const_name} = \[([\s\S]*?)\];", JS_TEXT)
        assert m is not None, const_name
        keys = tuple(re.findall(r'key:\s*"([^"]+)"', m.group(1)))
        expected = tuple(entities.SELECTS[suffix][1])
        assert set(keys) == set(expected), f"{suffix}: {keys} != {expected}"


def test_send_commands_match_backend():
    sent = set(re.findall(r'_sendVacCommand\("([^"]+)"', JS_TEXT))
    allowed = set(commands.BUILT_IN_COMMANDS) | set(tasks.STATUS) | {"selected_map", "map_rotation"}
    assert sent == {"clean_segment", "clean_zone", "goto", "request_map", "selected_map"}
    assert sent <= allowed


def test_pure_js_helpers_runtime(tmp_path):
    node = shutil.which("node")
    jsc = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc")
    if node is None and not jsc.exists():
        pytest.skip("neither node nor macOS JavaScriptCore installed")
    cal = mapimg.calibration(left=-2500, top=-1800, grid=50, height=120, scale=4)
    harness = tmp_path / "run_card_test.js"
    harness.write_text(
        f"""
        globalThis.HTMLElement = class {{}};
        globalThis.customElements = {{ get: () => null, define: () => {{}} }};
        globalThis.window = {{ customCards: [] }};
        globalThis.document = {{ createElement: () => ({{}}) }};
        const logOut = typeof console !== "undefined" ? (...a) => console.log(...a) : (...a) => print(...a);
        {JS_TEXT}
        const p = DreameLocalCard._pure;

        // 1. Prefix & entity derivation
        const ids = p.entityIdsFor(p.derivePrefix({{ entity: "vacuum.dreame_x60_ultra" }}));
        if (ids.selfCleanBtn !== "button.dreame_x60_ultra_self_clean") throw new Error("bad selfCleanBtn");
        if (ids.suction !== "select.dreame_x60_ultra_suction_level") throw new Error("bad suction");
        if (ids.humidity !== "select.dreame_x60_ultra_mop_pad_humidity") throw new Error("bad humidity");
        if (ids.wetness !== "number.dreame_x60_ultra_wetness_level") throw new Error("bad wetness: " + ids.wetness);

        // Fine-grained 1..32 mop wetness classification
        if (p.describeWetnessLevel(1).band !== "slightly_dry" || p.describeWetnessLevel(5).band !== "slightly_dry") {{
          throw new Error("bad slightly_dry band");
        }}
        if (p.describeWetnessLevel(6).band !== "moist" || p.describeWetnessLevel(22).summary !== "22 / 32 · Moist") {{
          throw new Error("bad moist band");
        }}
        if (p.describeWetnessLevel(27).band !== "wet" || p.describeWetnessLevel(32).band !== "wet") {{
          throw new Error("bad wet band");
        }}
        if (p.describeWetnessLevel(NaN, "wet").level !== 27 || p.describeWetnessLevel(99).level !== 32) {{
          throw new Error("bad wetness fallback/clamp");
        }}

        // 2. Affine calibration round-trip
        const aff = p.buildAffine({json.dumps(cal)});
        const px = aff.toPx(1250, -450);
        const mm = aff.toMm(px.x, px.y);
        if (Math.abs(mm.x - 1250) > 1 || Math.abs(mm.y - (-450)) > 1) {{
          throw new Error("affine mismatch: " + JSON.stringify(mm));
        }}
        const box = p.zoneBoxMm(aff, aff.toPx(1500, 900), aff.toPx(-300, -200));
        if (box[0] >= box[2] || box[1] >= box[3]) throw new Error("bad zone box order");

        // 3. Pixel room segmentation
        const rgba = new Uint8ClampedArray(10 * 10 * 4);
        for (let y = 2; y <= 7; y++) {{
          for (let x = 2; x <= 8; x++) {{
            const o = (y * 10 + x) * 4;
            if (x === 5) {{ rgba[o] = 128; rgba[o+1] = 128; rgba[o+2] = 128; rgba[o+3] = 255; }}
            else if (x < 5) {{ rgba[o] = 110; rgba[o+1] = 165; rgba[o+2] = 235; rgba[o+3] = 255; }}
            else {{ rgba[o] = 240; rgba[o+1] = 165; rgba[o+2] = 100; rgba[o+3] = 255; }}
          }}
        }}
        const idAff = {{ toPx: (x, y) => ({{ x, y }}), toMm: (x, y) => ({{ x, y }}) }};
        const seg = p.segmentRoomsFromRgba(rgba, 10, 10, {{
          "1": {{ room_id: 1, name: "Kitchen", material: 2, color_index: 0, x0: 2, y0: 7, x1: 4, y1: 2, x: 3, y: 4 }},
          "2": {{ room_id: 2, name: "Hall", material: 1, direction: 90, color_index: 1, x0: 6, y0: 7, x1: 8, y1: 2, x: 7, y: 4 }},
        }}, idAff);
        if (seg.grid[4 * 10 + 3] !== 1 || seg.grid[4 * 10 + 5] !== 255 || seg.grid[4 * 10 + 7] !== 2) {{
          throw new Error("segmentation failed");
        }}
        if (seg.rooms[0].floorMaterial !== "tile" || seg.rooms[0].iconKind !== "kitchen") {{
          throw new Error("room 1 floor/icon failed: " + JSON.stringify(seg.rooms[0]));
        }}
        if (seg.rooms[1].floorMaterial !== "wood" || seg.rooms[1].floorDirection !== 90 || seg.rooms[1].iconKind !== "corridor") {{
          throw new Error("room 2 floor/icon failed: " + JSON.stringify(seg.rooms[1]));
        }}

        // 4. Floor override, carpet mask, path polylines & live robot status HUD
        const ov = p.resolveRoomFloor({{ room_id: 1, name: "Kitchen", material: 0 }}, {{ kitchen: "wood_vertical" }});
        if (ov.material !== "wood" || ov.direction !== 90) throw new Error("floor override failed");

        const cMask = p.buildCarpetMask(480, 480, {{ left: -2500, top: -1800, grid: 50, runs: [10, 15, 4] }}, aff);
        if (!cMask || !cMask.some((v) => v === 1)) throw new Error("carpet mask empty");

        const polys = p.normalizePathPolylines(
          [["S", -1000, -500, 0, -500, 0, 200], ["W", 0, 200, 400, 200]],
          [],
          aff,
          {{ x: 10, y: 20, w: 300, h: 300 }},
          {{ x: 450, y: 200, a: 0 }},
          true
        );
        if (polys.length !== 2 || polys[0].mode !== "S" || polys[1].mode !== "W") {{
          throw new Error("path polylines failed: " + JSON.stringify(polys));
        }}

        const stWash = p.describeRobotMapStatus({{ vacState: "docked", baseStatus: "washing", currentRoom: "Kitchen" }});
        if (stWash.kind !== "washing" || !stWash.active) throw new Error("wash status failed");
        const stClean = p.describeRobotMapStatus({{ vacState: "cleaning", rawState: "sweeping_and_mopping", currentRoom: "Living Room", area: "14", duration: "18" }});
        if (stClean.kind !== "cleaning" || !stClean.headline.includes("Living Room") || !stClean.sub.includes("14 m²")) {{
          throw new Error("clean status failed: " + JSON.stringify(stClean));
        }}

        const floors = p.normalizeSavedMaps({{
          map_id: 8,
          saved_maps: [
            {{ map_id: 8, name: "Upstairs", selected: true }},
            {{ map_id: 7, name: "Ground Floor", selected: false }},
          ],
        }}, 7);
        if (floors.maps.length !== 2 || floors.maps[0].map_id !== 7 || floors.maps[1].map_id !== 8 || floors.activeMapId !== 7 || !floors.switching) {{
          throw new Error("floor selector ordering failed: " + JSON.stringify(floors));
        }}

        // 5. Robot name resolution (config.title > entity rename > device name_by_user > custom device.name > default)
        const mockHass = {{
          states: {{
            "vacuum.dreame_x60_ultra": {{ state: "docked", attributes: {{ friendly_name: "Dreame X60 Ultra" }} }},
          }},
          entities: {{
            "vacuum.dreame_x60_ultra": {{ entity_id: "vacuum.dreame_x60_ultra", device_id: "dev_1", name: null }},
          }},
          devices: {{
            "dev_1": {{ id: "dev_1", name: "Dreame X60 Ultra", name_by_user: "Alfred" }},
          }},
        }};
        if (p.resolveRobotName({{}}, mockHass, ids) !== "Alfred") {{
          throw new Error("expected device name_by_user Alfred, got " + p.resolveRobotName({{}}, mockHass, ids));
        }}
        mockHass.devices.dev_1.name_by_user = null;
        mockHass.devices.dev_1.name = "Robbie";
        if (p.resolveRobotName({{}}, mockHass, ids) !== "Robbie") {{
          throw new Error("expected custom device name Robbie, got " + p.resolveRobotName({{}}, mockHass, ids));
        }}
        mockHass.entities["vacuum.dreame_x60_ultra"].name = "Entity Override";
        if (p.resolveRobotName({{}}, mockHass, ids) !== "Entity Override") {{
          throw new Error("expected entity override");
        }}
        if (p.resolveRobotName({{ title: "Card Title" }}, mockHass, ids) !== "Card Title") {{
          throw new Error("expected explicit card title");
        }}

        // 6. Hidden rooms (`hidden: true`) are masked out of pixels, orphan walls, crop, and room list
        const segHidden = p.segmentRoomsFromRgba(rgba, 10, 10, {{
          "1": {{ room_id: 1, name: "Kitchen", material: 2, color_index: 0, x0: 2, y0: 7, x1: 4, y1: 2, x: 3, y: 4 }},
          "2": {{ room_id: 2, name: "Ghost Room", hidden: true, color_index: 1, x0: 6, y0: 7, x1: 8, y1: 2, x: 7, y: 4 }},
        }}, idAff);
        if (segHidden.rooms.length !== 1 || segHidden.rooms[0].id !== 1) {{
          throw new Error("hidden room should be excluded from rooms: " + JSON.stringify(segHidden.rooms));
        }}
        if (segHidden.grid[4 * 10 + 7] !== 0) {{
          throw new Error("hidden room pixels should be masked to 0 (outside)");
        }}

        // 7. AI obstacle pins normalization
        const obsPins = p.normalizeObstacles(
          [
            {{ x: 100, y: -200, type: 131, label: "Cable / Wire", icon: "cable", confidence: 91 }},
            {{ x: 100, y: -200, type: 131, label: "Cable / Wire", icon: "cable", confidence: 91 }},
            {{ x: 400, y: 100, type: 158, label: "Pet", icon: "pet", confidence: 88 }},
          ],
          aff,
          {{ x: 0, y: 0, w: 500, h: 500 }}
        );
        if (obsPins.length !== 2 || obsPins[0].icon !== "cable" || obsPins[1].icon !== "pet") {{
          throw new Error("obstacle pins normalization failed: " + JSON.stringify(obsPins));
        }}
        logOut("OK");
        """,
        encoding="utf-8",
    )
    cmd = [node, str(harness)] if node else [str(jsc), str(harness)]
    r = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert r.returncode == 0 and r.stdout.strip() == "OK", r.stderr


def test_hacs_manifest_and_synced_bundles():
    hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
    assert hacs["filename"] == "dreame-local-card.js"
    assert hacs["name"]
    expected = CARD_JS.read_bytes()
    for copy_path in (
        ROOT / "dist" / "dreame-local-card.js",
        ROOT / "mova_local" / "ui" / "dreame-local-card.js",
        ROOT / "addon" / "mova_local" / "ui" / "dreame-local-card.js",
    ):
        assert copy_path.is_file(), f"missing synced bundle {copy_path} (run tools/release.sh)"
        assert copy_path.read_bytes() == expected


def test_card_auto_install_and_lovelace_resource_registration(tmp_path, monkeypatch):
    # 1. File install is a no-op when /homeassistant does not exist, and atomic when it does
    missing_dir = tmp_path / "absent"
    assert card_install.install_file(missing_dir) is None

    ha_cfg = tmp_path / "homeassistant"
    ha_cfg.mkdir()
    url = card_install.install_file(ha_cfg)
    ver = card_install.card_version(CARD_JS.read_bytes())
    assert url == f"/local/dreame-local-card.js?v={ver}"
    installed = ha_cfg / "www" / "dreame-local-card.js"
    assert installed.read_bytes() == CARD_JS.read_bytes()
    # Second run is idempotent
    assert card_install.install_file(ha_cfg) == url

    # 2. Lovelace WebSocket registration: create -> up_to_date -> update older version -> respect HACS
    resources = []
    calls = []

    async def fake_ws_call(ws_url, token, msg):
        calls.append(msg)
        t = msg["type"]
        if t == "lovelace/resources":
            return {"id": 1, "type": "result", "success": True, "result": list(resources)}
        if t == "lovelace/resources/create":
            item = {"id": "res_1", "res_type": msg["res_type"], "url": msg["url"]}
            resources.append(item)
            return {"id": 1, "type": "result", "success": True, "result": item}
        if t == "lovelace/resources/update":
            for it in resources:
                if it["id"] == msg["resource_id"]:
                    it["url"] = msg["url"]
                    it["res_type"] = msg["res_type"]
            return {"id": 1, "type": "result", "success": True, "result": None}
        raise AssertionError(f"unexpected ws message {msg}")

    monkeypatch.setattr(card_install.hass_ws, "call", fake_ws_call)
    tok = "a" * 32

    assert asyncio.run(card_install.register_lovelace_resource(url, token="")) == "no_token"
    assert asyncio.run(card_install.register_lovelace_resource(url, token=tok)) == "created"
    assert resources == [{"id": "res_1", "res_type": "module", "url": url}]
    assert asyncio.run(card_install.register_lovelace_resource(url, token=tok)) == "up_to_date"

    resources[0]["url"] = "/local/dreame-local-card.js?v=1.0.0"
    assert asyncio.run(card_install.register_lovelace_resource(url, token=tok)) == "updated"
    assert resources[0]["url"] == url

    resources[:] = [{"id": "hacs_1", "res_type": "module", "url": "/hacsfiles/dreame_root/dreame-local-card.js"}]
    assert asyncio.run(card_install.register_lovelace_resource(url, token=tok)) == "hacs_managed"
