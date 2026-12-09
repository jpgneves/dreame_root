# Dreame / MOVA Local Card for Home Assistant

A zero-dependency custom Lovelace dashboard card built specifically for the entities published by this add-on.

## Features

- **Architectural Floorplan Map (zero room coordinate YAML):**
  - Automatically segments room shapes directly from `camera.<prefix>_map` and its `calibration_points` / `rooms` attributes.
  - **Floor Material & Rug Rendering:** Automatically reflects each room's detected/saved floor material — **hardwood planks** (oriented horizontally or vertically per room `direction`), **ceramic/stone tile grids**, and **carpets/rugs** (ultrasonic pixel carpets, polygon carpets, rectangular & oval rugs) — plus saved no-go zones, no-mop zones, and virtual walls.
  - **Traversed Cleaning Path:** Renders the robot's traversed path (`tr` sweep, wet-mop, and transit polylines, with automatic live `vacuum_position` breadcrumb bridging and a one-tap path toggle button).
  - **Elevated Room Labels:** Floating room badges with room-type vector icons (kitchen, bedroom, living room, bathroom, office, dining, balcony, corridor, etc.), floor-material sub-tags, numbered selection order (`1, 2, 3…`), and completed room checkmarks (`✓`).
  - **Live Robot Marker, Dock & Status HUD:** Directional top-down robot marker (chassis, bumper, LiDAR turret, heading beam, active pulse aura, and floating status tag), base station dock marker, and a live status HUD pill with real-time `m²`, `min`, `%`, and floor legend.
  - **Interactive Modes:**
    - **Rooms mode:** Tap rooms on the map in cleaning order + `1×/2×/3×` passes.
    - **Zone mode:** Drag on the map to draw 1–5 rectangular cleaning zones (shows live meter dimensions) + `1×–3×` passes.
    - **Pin & Go mode:** Tap any spot on the floorplan to drive the robot there.
- **Docked Base Station Controls:**
  - **Wash Mops** (`button.<prefix>_self_clean`) directly while docked — automatically switches to **Pause Wash** / **Resume Wash** + **Stop Wash** (`vacuum.stop`) while a mop wash is running.
  - **Dry Mops / Stop Dry** (`button.<prefix>_manual_drying`) with live drying `%` / remaining minutes.
  - **Empty** (`button.<prefix>_start_auto_empty`) and live health indicators for **Clean Water**, **Dirty Water**, **Dust Bag**, and **Detergent**.
- **Cleaning Parameters:**
  - **CleanGenius** (`Custom` / `Routine` / `Deep`) with one-tap unlock when CleanGenius is managing settings.
  - **Mode** (`Vacuum`, `Mop`, `Vac & Mop`, `Mop after Vac`).
  - **Vacuum Strength** (`Quiet`, `Standard`, `Strong`, `Turbo`).
  - **Mop Humidity** (`Slightly Dry`, `Moist`, `Wet`).
  - **Mop Temp** (`Normal`, `Warm`) and **Route** (`Standard`, `Quick`).
- **Responsive Layout:** Side-by-side on desktop/tablet cards, stacked single-column on mobile; adapts automatically to Home Assistant Light and Dark themes.

## Install on Home Assistant OS (No Manual File Copying)

You have **two** zero-copy ways to install and update this card directly from your custom Git repository:

### Option A — Automatic Zero-Touch Install via the Add-on (Recommended on HAOS)
Nothing extra to configure! When the **Dreame Local** add-on starts (with `install_card: true`, enabled by default):
1. It automatically installs and updates `/homeassistant/www/dreame-local-card.js`.
2. It automatically registers `/local/dreame-local-card.js?v=1.1.0` in Home Assistant's **Dashboard Resources** via the Supervisor WebSocket API (and bumps `?v=...` on future updates so browsers never serve a stale cached script).
3. Reload your browser tab once, edit any dashboard → **Add Card** → pick **Dreame / MOVA Local Card**.

### Option B — Install via HACS Custom Repository
This repository also includes a root [`hacs.json`](../hacs.json) and synced `dist/dreame-local-card.js`, so you can add the same GitHub repository URL in HACS:
1. Open **HACS → ⋮ (top-right menu) → Custom repositories**.
2. Paste your GitHub repository URL, choose Type **Dashboard**, and click **Add**.
3. Find **Dreame / MOVA Local Card** in HACS and click **Download**. *(If HACS manages the card, the add-on automatically detects `/hacsfiles/...` and avoids creating a duplicate Lovelace resource.)*

---

## Dashboard Card YAML

The card includes a visual config editor in the Home Assistant UI, or you can configure it in YAML:

```yaml
type: custom:dreame-local-card
entity: vacuum.dreame_x60_ultra
```

### Optional YAML Overrides

If you haven't assigned floor materials to rooms on the robot yet (or via the add-on's Map page), you can optionally override any room's floor texture by room name or room ID:

```yaml
type: custom:dreame-local-card
entity: vacuum.dreame_x60_ultra
show_path: true
floor_overrides:
  Kitchen: tile
  Bathroom: tile
  Living Room: wood_horizontal
  Bedroom: wood_vertical
```
*(Supported values: `wood` / `wood_horizontal`, `wood_vertical`, `tile`, `carpet`, `none`.)*
