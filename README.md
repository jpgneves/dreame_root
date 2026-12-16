<div align="center">

# Dreame Local for Home Assistant

**Your Dreame or MOVA robot vacuum in Home Assistant, 100% local.**<br>
No vendor cloud, no internet access required for the robot, zero external servers at runtime. Stock firmware, no root.

[![App version](https://img.shields.io/badge/dynamic/yaml?url=https%3A%2F%2Fraw.githubusercontent.com%2Fjpgneves%2Fdreame_root%2Fmain%2Faddon%2Fconfig.yaml&query=%24.version&label=app&color=41BDF5)](CHANGELOG.md)
[![Home Assistant App](https://img.shields.io/badge/Home%20Assistant-App-41BDF5?logo=homeassistant&logoColor=white)](#install)
[![Python 3.12+, standard library only](https://img.shields.io/badge/python-3.12%2B%20%C2%B7%20stdlib%20only-3776AB?logo=python&logoColor=white)](#development)
[![MIT licence](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[Install](#install) · [Dashboard Card](#built-in-lovelace-card) · [Map Studio](#map-studio-ingress-ui) · [How it works](#how-it-works) · [Features](#features) · [Safety](#safety) · [Docs](#documentation)

</div>

---

Dreame and MOVA robots normally depend on vendor cloud servers for maps, room cleaning, base-station controls, and Home Assistant integrations. **Dreame Local** stands in for the vendor cloud directly on your LAN: the robot connects to your Home Assistant host over TLS as if it were the cloud, and the app publishes ~150 native entities over MQTT discovery—complete with an **auto-installed interactive Lovelace card** and a full **Ingress Map Studio**.

The robot stays on its stock firmware without opening the chassis or flashing root. Turning off your local DNS overrides and power-cycling the robot returns it to the vendor cloud at any time.

> [!IMPORTANT]
> You must supply a TLS certificate chain and private key that your robot trusts (chains leading to the vendor root CA; a self-signed CA of your own will be rejected by stock firmware). This repository does not include certificates or keys and does not explain how to extract them.

## Highlights

- **Built-in Lovelace Card (`custom:dreame-local-card`):** Automatically installed into Home Assistant (`/local/dreame-local-card.js`) and registered in Lovelace on startup—no manual file copying on HAOS. Features an architectural vector/canvas floorplan (wood plank & ceramic tile textures, carpets, room icons, hidden-room filtering, multi-floor switcher, live traversed cleaning path, AI obstacle detection icons), interactive room/zone/pin-&-go cleaning, docked mop washing & drying, Vacuum Strength, fine-grained **1–32 Mop Humidity** control, and live command confirmation indicators.
- **Interactive Map Studio (Ingress Web UI):** Split-screen floorplan editor for renaming/categorizing/hiding rooms, setting cleaning order, per-room suction & `1–32` mop humidity, floor surface materials, no-go / no-mop / virtual walls, thresholds, ramps, curtains, low-lying areas, carpets, furniture placement & rotation, wall adjustments, shortcuts, cruise schedules, and structural room split/merge backed by automatic byte-for-byte **Map Vault** backups.
- **Full Base Station Control:** Trigger, pause, or stop mop washing while docked; start/stop mop drying with live progress; trigger auto-empty; monitor clean water, dirty water, detergent, and dust-bag health.
- **Real-Time Camera & Local Photo Export:** Optional built-in pure-Python P2P hub for real-time video (864×480, 15 fps), near-live clips, remote driving, and automatic export of obstacle, pet, and album photos to Home Assistant `/media` or a NAS share.
- **Local Voice & TTS:** Speak Home Assistant text-to-speech (`POST /api/say`) and push-to-talk conversation replies (`POST /api/assistant`) through the robot's speaker, plus local voice-pack installation.
- **Strict Safety Guard:** Every command passes through [`mova_local/guard.py`](mova_local/guard.py) (`docs/RULES.md`), blocking factory resets, factory test service writes (`siid 99`), and duplicate destructive file pulls.

### Tested Hardware

- **Dreame X60 Ultra** (`dreame.vacuum.x60`, firmware `4.3.9_1853`) — Dreame IoT profile (`iot.dreame.tech`, broker port `19973`)
- **MOVA V50 Ultra** (`mova.vacuum.r2582a`, firmware `4.3.9`) — MOVA IoT profile (`iot.mova-tech.com`, broker port `19974`)

Other Dreame and MOVA models speaking the same MIoT/MQTT protocol can be configured via `iot_domain`, `broker_port`, `mqtt_shards`, `device_model`, and `device_name`.

---

## Built-in Lovelace Card

With `install_card: true` (enabled by default), starting the app automatically copies `dreame-local-card.js` to Home Assistant's `www/` folder and registers `/local/dreame-local-card.js` in Lovelace storage—ready to add from the dashboard UI picker (**Dreame / MOVA Local Card**) or YAML:

```yaml
type: custom:dreame-local-card
entity: vacuum.dreame_x60_ultra
```

What the card provides out of the box:

- **Architectural Floorplan Canvas:** Renders room floor materials (horizontal/vertical wood planks and ceramic tile), detected & added carpets, room category icons and labels, dock and robot heading markers, and automatically hides rooms marked hidden on the map.
- **Live Cleaning Path & Obstacle Pins:** Draws active sweep, wet-mop, and transit trajectories without disappearing across mid-clean mop-wash intervals, alongside color-coded AI obstacle detection pins with tap/hover details (cables, shoes, pets, stains, scales, etc.).
- **Multi-Floor Selector:** Consistent floor bar sorted by map ID for switching floors when docked.
- **Interactive Cleaning Modes:** Tap rooms in order (**Rooms**), drag up to 5 bounding boxes (**Zone**), or tap a destination (**Pin & Go**) with `1×`–`3×` pass selectors.
- **Docked Base Station Actions:** Trigger/pause/resume/stop **Wash Mops** while docked, toggle **Dry Mops**, trigger **Empty**, and inspect tank/bag status chips at a glance.
- **Fine-Grained Cleaning Settings:** Switch CleanGenius, Cleaning Mode, Vacuum Strength, fine-grained **1–32 Mop Humidity** (slider, `−`/`+` step buttons, and `Slightly Dry · 5` / `Moist · 16` / `Wet · 27` quick presets), Mop Temperature, and Route—with instant **Waiting for robot** confirmation spinners until the robot acknowledges each change.

---

## Map Studio (Ingress UI)

Open the app's **Web UI** in Home Assistant and switch to **Map Studio** for full local map management:

- **Rooms:** Rename rooms, assign room categories, hide/restore rooms, reorder cleaning sequence, configure per-room custom mode/suction/`1–32` mop humidity/passes, and assign floor materials (Default, Wood Horizontal, Wood Vertical, Ceramic Tile) with live map preview.
- **Zones & Barriers:** Draw, drag, resize, and delete No-Go zones, No-Mop zones, Virtual Walls, Passable/Impassable Thresholds, Ramps, Curtains, and Low-Lying areas.
- **Carpets & Structure:** Add rectangular or elliptical carpets, configure per-carpet avoidance/lifting behaviors, place/drag/rotate 25 furniture types, and nudge detected floor-plan walls.
- **Split, Merge & Vault Recovery:** Unlock structural edits directly in the UI (persisted to `setup.json`), draw a split line across a room or pick rooms to merge, and restore byte-identical snapshots from **Map Vault** backups taken automatically before every destructive edit.
- **Tasks & Schedules:** Build multi-room Shortcuts, place map Cruise waypoints, and manage Do Not Disturb quiet periods.

---

## How it works

```mermaid
flowchart LR
    R["Dreame / MOVA robot<br>stock firmware"] -- "MQTT over TLS (19973 / 19974)<br>HTTP map & photo uploads (19980)<br>optional P2P video" --> A["Dreame Local App"]
    A -- "MQTT discovery +<br>auto-installed Lovelace card" --> HA["Home Assistant"]
    HA -- "entity commands" --> A
    R -. "blocked at router" .-> C["Vendor Cloud"]
```

1. **Local DNS** (your router/DNS resolver, or the app's optional built-in DNS listener) resolves the robot's cloud MQTT/API hostnames to your Home Assistant IP.
2. **Router firewall rule** blocks the robot from reaching the internet so it cannot fall back to hardcoded public cloud/STUN IPs.
3. **Robot MQTT over TLS** connects to Dreame Local (`19973` for Dreame `*.iot.dreame.tech`, `19974` for MOVA `*.iot.mova-tech.com`), which handles cloud handshakes, map/photo HTTP uploads (`19980`), and optional real-time video (`8883` / `20002/udp`).
4. **Home Assistant** receives all entities automatically via MQTT discovery plus the bundled Lovelace card.

Protocol details are documented in [docs/PROTOCOL.md](docs/PROTOCOL.md).

---

## Features

| Area | Capabilities |
| --- | --- |
| **Lovelace Card** | Bundled & auto-registered `custom:dreame-local-card` (light & dark mode, mobile-friendly layout, live confirmation indicators) |
| **Cleaning** | All-floor clean, ordered room clean, multi-zone clean, pin & go, spot clean, skip current room, CleanGenius, `1–32` mop humidity, shortcuts |
| **Map Studio** | Room names/types/visibility/order, floor materials, no-go/no-mop/walls, thresholds, ramps, curtains, low-lying areas, carpets, furniture, wall nudging, undo |
| **Structural Map Edits** | Room merge, room split, map delete, temporary map, remapping, byte-for-byte Map Vault backup & restore |
| **Base Station** | Docked mop washing (start/pause/resume/stop), mop drying, auto-empty, dust-bag drying, detergent & water tank diagnostics |
| **Consumables** | Remaining life sensors and reset buttons for brushes, filter, sensors, mop pads, and scale inhibitor |
| **Video & Photos** | Optional built-in P2P video hub, near-live clips, fill light, obstacle/pet photo export and encrypted-copy album export to `/media` or NAS |
| **Voice** | Home Assistant TTS (`POST /api/say`), push-to-talk voice assistant (`POST /api/assistant`), local `.pack` voice installation |
| **Guided Onboarding** | Built-in Web UI preflight checks verifying TLS certificate chain, ports, DNS answers, Home Assistant MQTT broker, robot connection, and video |

---

## Install

[![Add repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fjpgneves%2Fdreame_root)

Or manually in Home Assistant OS / Supervised:

1. Open **Settings → Apps (Add-ons) → App Store**.
2. Open the top-right menu (**⋮**) → **Repositories**, and add:
   ```text
   https://github.com/jpgneves/dreame_root
   ```
3. Select **Dreame Local** and click **Install** (Home Assistant builds the container locally in a few minutes).
4. Open the app's **Configuration** tab (or start it in setup mode and open **Web UI**) to configure your TLS chain/key paths, robot profile (`iot.dreame.tech` on port `19973` for Dreame; `iot.mova-tech.com` on port `19974` for MOVA), and run the guided preflight checks.

### Prerequisites

1. **Vendor-trusted TLS certificate chain & private key** placed under `/ssl/mova_local/` (or uploaded via the onboarding UI).
2. **Local DNS overrides** pointing your robot's cloud MQTT shards (e.g. `<SHARD>.mt.<REGION>.iot.dreame.tech` for shards `1000,10000,90000`) to your Home Assistant host IP—or `dns: on` in the app options if pointing the robot's DNS at Home Assistant.
3. **Router firewall rule** blocking the robot's IP/MAC from outbound internet access.
4. **Home Assistant OS or Supervised** with an MQTT broker (leave `mqtt_host` empty to auto-discover the Mosquitto broker app via Supervisor).

Full setup options and DNS details: [addon/README.md](addon/README.md).

---

## Safety

Every command sent to the robot passes through a single enforcement layer ([`mova_local/guard.py`](mova_local/guard.py), specified in [docs/RULES.md](docs/RULES.md)):

- **No factory reset / unbind:** `miIO.restore` and `delete_file_data` are permanently denylisted.
- **No factory test mode:** Every write and action on `siid 99` is blocked across all origins.
- **Single-pull file ledger:** When stock firmware uploads an obstacle photo with an empty password, it deletes its local copy and crashes if asked twice. Every pull path is allowlisted and recorded to disk before publishing; album exports (`R22`) use non-empty passwords so the robot keeps its original files.
- **Vault-backed structural map edits:** Split, merge, delete, restore, and remapping require Ingress access, take an automatic Map Vault backup first, and require typing the exact target room or map name to issue a one-time cryptographic ticket.
- **Camera PIN lockout protection:** Stops verification immediately on a failed PIN check so the robot never hits its 5-attempt camera lockout.

---

## FAQ

<details>
<summary><b>Where do I get the TLS certificate chain?</b></summary>

This project does not include vendor TLS material or instructions for obtaining it. Once you provide your PEM chain and private key, the onboarding Web UI validates whether the chain matches what the robot expects.
</details>

<details>
<summary><b>How do I install or update the Lovelace dashboard card?</b></summary>

Nothing to copy manually on HAOS: with `install_card: true` (the default), Dreame Local writes `/config/www/dreame-local-card.js` and registers `/local/dreame-local-card.js?v=<version>` in Lovelace automatically whenever the app starts. You can also install the repository as a Frontend resource in HACS if you prefer HACS management.
</details>

<details>
<summary><b>Why not Valetudo?</b></summary>

Valetudo is an awesome project when your hardware is supported and you want a rooted firmware replacement. Dreame Local targets stock firmware without disassembling the robot or soldering UART/USB headers, and you can revert to the vendor cloud at any time by disabling your DNS overrides.
</details>

<details>
<summary><b>Do I need the Tasshack dreame-vacuum custom integration?</b></summary>

No—Dreame Local publishes ~150 native entities directly over Home Assistant MQTT discovery and includes its own Lovelace card and Map Studio. Legacy relay support for [Tasshack/dreame-vacuum](https://github.com/Tasshack/dreame-vacuum) remains available via `integration_api: true` (see [docs/HA-INTEGRATION.md](docs/HA-INTEGRATION.md)).
</details>

---

## Documentation

| Document | Contents |
| --- | --- |
| [addon/README.md](addon/README.md) | App installation, TLS file paths, Dreame & MOVA DNS names, configuration options |
| [docs/ENTITIES.md](docs/ENTITIES.md) | Full Home Assistant MQTT discovery entity reference |
| [docs/PROTOCOL.md](docs/PROTOCOL.md) | Clean-room MIoT / MQTT / map frame protocol specification |
| [docs/RULES.md](docs/RULES.md) | Hard safety rules (`R1`–`R22`) and persistent `/data` layout |
| [docs/VIDEO.md](docs/VIDEO.md) | Near-live clips and built-in real-time P2P video hub |
| [docs/PHOTOS.md](docs/PHOTOS.md) | Obstacle, pet, and album photo export & NAS setup |
| [docs/EXTRAS.md](docs/EXTRAS.md) | Shortcuts, schedules, voice packs, TTS, and push-to-talk assistant |
| [docs/TESTED.md](docs/TESTED.md) | Hardware verification notes and known firmware quirks |
| [CHANGELOG.md](CHANGELOG.md) | Release history |

## Development

Pure Python 3.12+ / 3.13+ (standard library only, zero runtime dependencies) and vanilla ES2022 JS/CSS/HTML.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install pytest
/bin/sh tools/release.sh
.venv/bin/python -m pytest -q
```

After editing files under `mova_local/` or `card/`, always run `/bin/sh tools/release.sh` so `dist/dreame-local-card.js`, `mova_local/ui/dreame-local-card.js`, and `addon/mova_local/` stay byte-identical (enforced by `tests/test_card.py` and `tests/test_addon_packaging.py`).

## Credits

- Upstream architecture & clean-room protocol implementation by [JustAnotherPU/mova-local-ha](https://github.com/JustAnotherPU/mova-local-ha) ([write-up](https://everythingpatched.com/posts/mova-local/)).
- [dwyschka/Dreame-local](https://github.com/dwyschka/Dreame-local) for demonstrating local TLS broker operation on stock Dreame firmware.
- [Tasshack/dreame-vacuum](https://github.com/Tasshack/dreame-vacuum) for MIoT property and action tables (MIT, see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).

## Licence

MIT. Not affiliated with Dreame or MOVA. Use at your own risk.
