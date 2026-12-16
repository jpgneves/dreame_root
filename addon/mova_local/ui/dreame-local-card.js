/**
 * Dreame / MOVA Local Card for Home Assistant
 * Zero-dependency custom Lovelace card built for mova-local / dreame-local add-on entities.
 *
 * Features:
 * - Architectural built-in floorplan map with room labels, room-type icons, floor materials (hardwood planks, tile grid, carpets),
 *   traversed cleaning path (robot `tr` trajectory + live breadcrumb trail), dock & directional robot marker, and live status HUD
 * - Tap rooms to clean (multi-room cleaning order + 1x/2x/3x repeats), Drag-to-draw Zone Clean, Tap Pin & Go
 * - Docked Base Station controls: Start/Pause/Resume/Stop Mop Washing, Mop Drying (with live %/time), Auto-Empty, Tank/Bag health
 * - Cleaning parameters: CleanGenius, Cleaning Mode, Vacuum Strength, Mop Humidity, Mop Temperature, Cleaning Route
 * - Responsive layout: side-by-side on wide screens, stacked on mobile; full Light/Dark Home Assistant theme support
 */

const CARD_VERSION = "1.2.3";

// Palette from mova_local/mapimg.py (§6.6): 0 outside, 1 wall, 2 floor, 3..6 room color_index 0..3
const MAP_PALETTE = [
  [0, 0, 0],
  [128, 128, 128],
  [212, 212, 212],
  [110, 165, 235],
  [240, 165, 100],
  [115, 200, 130],
  [200, 130, 215],
];

// Harmonized architectural palettes for rooms (color_index 0..3) in Light & Dark modes
const ROOM_THEMES = [
  { light: [132, 182, 240], dark: [76, 126, 186], selected: [45, 122, 232] }, // Sky Slate
  { light: [242, 186, 132], dark: [182, 124, 74], selected: [228, 118, 32] }, // Warm Oak / Apricot
  { light: [142, 208, 158], dark: [80, 148, 102], selected: [38, 158, 76] },  // Sage Mint
  { light: [204, 156, 224], dark: [142, 96, 168], selected: [154, 68, 188] }, // Soft Orchid
];

const COORD_LIMIT = 32767;
const ZONE_MIN_MM = 150; // backend requires > 100 mm per side
const MAX_ZONES = 5;
const LIVE_TRAIL_MAX = 800;

// ---------------------------------------------------------------------------
// Pure helpers (also exposed on DreameLocalCard._pure for automated testing)
// ---------------------------------------------------------------------------

function derivePrefix(config, hass) {
  if (config && typeof config.prefix === "string" && config.prefix.trim()) {
    return config.prefix.trim().replace(/^[a-z_]+\./, "");
  }
  if (config && typeof config.entity === "string" && config.entity.startsWith("vacuum.")) {
    if (!hass || !hass.states || hass.states[config.entity]) {
      return config.entity.slice("vacuum.".length);
    }
  }
  if (hass && hass.states) {
    for (const eid of Object.keys(hass.states)) {
      if (eid.startsWith("vacuum.")) {
        const p = eid.slice("vacuum.".length);
        if (hass.states[`sensor.${p}_self_wash_base_status`] || hass.states[`camera.${p}_map`]) {
          return p;
        }
      }
    }
    const anyVac = Object.keys(hass.states).find((k) => k.startsWith("vacuum."));
    if (anyVac) return anyVac.slice("vacuum.".length);
  }
  return "dreame_x60_ultra";
}

const GENERIC_ROBOT_NAMES = new Set(["dreame x60 ultra", "mqtt vacuum", "vacuum"]);

/**
 * Resolves the robot display name:
 * 1. Explicit card `config.title`
 * 2. User-assigned entity name (`hass.entities[vacuum].name`)
 * 3. User-assigned device name (`hass.devices[device_id].name_by_user`)
 * 4. Custom non-default device name (`hass.devices[device_id].name`) or entity `friendly_name`
 * 5. Non-default humanized entity prefix, else available `friendly_name` / `device.name` fallback
 */
function resolveRobotName(config, hass, ids) {
  if (config && typeof config.title === "string" && config.title.trim()) {
    return config.title.trim();
  }
  const vacId = ids?.vacuum;
  const entities = hass?.entities;
  const devices = hass?.devices;

  const vacReg = vacId && entities ? entities[vacId] : null;
  if (vacReg && typeof vacReg.name === "string" && vacReg.name.trim()) {
    return vacReg.name.trim();
  }

  let deviceId = vacReg?.device_id || null;
  if (!deviceId && entities && ids) {
    for (const key of ["map", "state", "baseStatus", "battery"]) {
      const eid = ids[key];
      if (eid && entities[eid]?.device_id) {
        deviceId = entities[eid].device_id;
        break;
      }
    }
  }
  const devReg = deviceId && devices ? devices[deviceId] : null;
  if (devReg && typeof devReg.name_by_user === "string" && devReg.name_by_user.trim()) {
    return devReg.name_by_user.trim();
  }

  const rawFriendly = vacId ? hass?.states?.[vacId]?.attributes?.friendly_name : null;
  const friendly = typeof rawFriendly === "string" ? rawFriendly.trim() : "";
  const devName = devReg && typeof devReg.name === "string" ? devReg.name.trim() : "";

  if (devName && !GENERIC_ROBOT_NAMES.has(devName.toLowerCase())) {
    return devName;
  }
  if (friendly && !GENERIC_ROBOT_NAMES.has(friendly.toLowerCase())) {
    return friendly;
  }

  const cleanPrefix = ids?.prefix ? ids.prefix.replace(/_shadow$/, "") : "";
  const prefixName = cleanPrefix ? prettyKey(cleanPrefix) : "";
  if (prefixName && prefixName !== "—" && !GENERIC_ROBOT_NAMES.has(prefixName.toLowerCase())) {
    return prefixName;
  }

  return (
    (friendly && friendly.toLowerCase() !== "mqtt vacuum" ? friendly : "") ||
    devName ||
    prefixName ||
    "Robot Vacuum"
  );
}

function entityIdsFor(prefix) {
  const isShadow = prefix.endsWith("_shadow");
  const base = isShadow ? `${prefix.slice(0, -7)}_shadow` : prefix;
  const id = (domain, suffix) => `${domain}.${base}_${suffix}`;
  return {
    prefix: base,
    vacuum: `vacuum.${prefix}`,
    map: id("camera", "map"),
    state: id("sensor", "state"),
    taskStatus: id("sensor", "task_status"),
    battery: id("sensor", "battery_level"),
    charging: id("sensor", "charging_status"),
    progress: id("sensor", "cleaning_progress"),
    cleanTime: id("sensor", "cleaning_time"),
    cleanArea: id("sensor", "cleaned_area"),
    currentRoom: id("sensor", "current_room"),
    error: id("sensor", "error"),
    problem: id("binary_sensor", "problem"),
    baseStatus: id("sensor", "self_wash_base_status"),
    autoEmptyStatus: id("sensor", "auto_empty_status"),
    dryingProgress: id("sensor", "drying_progress"),
    dryingLeft: id("sensor", "drying_left"),
    cleanTank: id("sensor", "clean_water_tank_status"),
    dirtyTank: id("sensor", "dirty_water_tank_status"),
    dustBag: id("sensor", "dust_bag_status"),
    detergent: id("sensor", "detergent_status"),
    lowWater: id("sensor", "low_water_warning"),
    mopPad: id("sensor", "mop_pad"),
    cleangenius: id("select", "cleangenius"),
    cleaningMode: id("select", "cleaning_mode"),
    suction: id("select", "suction_level"),
    humidity: id("select", "mop_pad_humidity"),
    wetness: id("number", "wetness_level"),
    mopTemp: id("select", "mop_temperature"),
    route: id("select", "cleaning_route"),
    selfCleanBtn: id("button", "self_clean"),
    manualDryingBtn: id("button", "manual_drying"),
    autoEmptyBtn: id("button", "start_auto_empty"),
    clearWarningBtn: `button.${isShadow ? prefix.slice(0, -7) : prefix}_clear_warning`,
    skipAreaBtn: `button.${isShadow ? prefix.slice(0, -7) : prefix}_skip_current_area`,
  };
}

/**
 * Builds forward (mm -> image px) and inverse (image px -> mm) affine transforms
 * from camera.<P>_map's 3 calibration_points: [{vacuum:{x,y}, map:{x,y}}, ...].
 */
function buildAffine(points) {
  if (!Array.isArray(points) || points.length < 3) return null;
  const [p0, p1, p2] = points;
  if (!p0?.vacuum || !p0?.map || !p1?.vacuum || !p1?.map || !p2?.vacuum || !p2?.map) return null;

  const dvx1 = p1.vacuum.x - p0.vacuum.x;
  const dvy1 = p1.vacuum.y - p0.vacuum.y;
  const dvx2 = p2.vacuum.x - p0.vacuum.x;
  const dvy2 = p2.vacuum.y - p0.vacuum.y;
  const vDet = dvx1 * dvy2 - dvx2 * dvy1;
  if (Math.abs(vDet) < 1e-6) return null;

  const dmx1 = p1.map.x - p0.map.x;
  const dmy1 = p1.map.y - p0.map.y;
  const dmx2 = p2.map.x - p0.map.x;
  const dmy2 = p2.map.y - p0.map.y;

  const a = (dmx1 * dvy2 - dmx2 * dvy1) / vDet;
  const b = (dvx1 * dmx2 - dvx2 * dmx1) / vDet;
  const c = (dmy1 * dvy2 - dmy2 * dvy1) / vDet;
  const d = (dvx1 * dmy2 - dvx2 * dmy1) / vDet;

  const mDet = a * d - b * c;
  if (Math.abs(mDet) < 1e-9) return null;

  const ia = d / mDet;
  const ib = -b / mDet;
  const ic = -c / mDet;
  const id = a / mDet;

  const pxPerMeter = Math.hypot(a * 1000, c * 1000) || 40;

  return {
    pxPerMeter,
    toPx(vx, vy) {
      const dx = vx - p0.vacuum.x;
      const dy = vy - p0.vacuum.y;
      return {
        x: p0.map.x + a * dx + b * dy,
        y: p0.map.y + c * dx + d * dy,
      };
    },
    toMm(mx, my) {
      const dx = mx - p0.map.x;
      const dy = my - p0.map.y;
      const vx = Math.round(p0.vacuum.x + ia * dx + ib * dy);
      const vy = Math.round(p0.vacuum.y + ic * dx + id * dy);
      return {
        x: Math.max(-COORD_LIMIT, Math.min(COORD_LIMIT, vx)),
        y: Math.max(-COORD_LIMIT, Math.min(COORD_LIMIT, vy)),
      };
    },
  };
}

function zoneBoxMm(affine, pxA, pxB) {
  const a = affine.toMm(pxA.x, pxA.y);
  const b = affine.toMm(pxB.x, pxB.y);
  return [
    Math.min(a.x, b.x),
    Math.min(a.y, b.y),
    Math.max(a.x, b.x),
    Math.max(a.y, b.y),
  ];
}

function classifyMapPixel(r, g, b, alpha) {
  if (alpha < 180) return { kind: "outside", colorIndex: -1 };
  const hi = Math.max(r, g, b);
  const lo = Math.min(r, g, b);
  if (hi - lo < 25) {
    return { kind: (r + g + b) / 3 < 172 ? "wall" : "floor", colorIndex: -1 };
  }
  let bestIdx = 0;
  let bestDist = Infinity;
  for (let i = 0; i < 4; i++) {
    const [pr, pg, pb] = MAP_PALETTE[3 + i];
    const dist = (r - pr) * (r - pr) + (g - pg) * (g - pg) + (b - pb) * (b - pb);
    if (dist < bestDist) {
      bestDist = dist;
      bestIdx = i;
    }
  }
  return { kind: "room", colorIndex: bestIdx };
}

/**
 * Resolves a room's floor material ("wood" | "tile" | "carpet" | null) and plank direction (0 | 90).
 * Supports Dreame seg_inf material codes (1=wood, 2=tile, 3=wood_v, 4=wood_h, 5..7=carpet)
 * plus optional user overrides in card YAML (`floor_overrides: { "Kitchen": "tile", "2": "wood_vertical" }`).
 */
function resolveRoomFloor(roomAttr, overrides) {
  if (overrides && typeof overrides === "object" && roomAttr) {
    const idKey = String(roomAttr.room_id ?? roomAttr.id ?? "");
    const nameKey = String(roomAttr.name ?? "").trim();
    const matchKey = Object.keys(overrides).find(
      (k) => k === idKey || (nameKey && k.toLowerCase() === nameKey.toLowerCase())
    );
    if (matchKey) {
      const v = String(overrides[matchKey]).toLowerCase().trim();
      if (v === "wood" || v === "wood_h" || v === "wood_horizontal") return { material: "wood", direction: 0 };
      if (v === "wood_v" || v === "wood_vertical") return { material: "wood", direction: 90 };
      if (v === "tile" || v === "tiles" || v === "stone" || v === "ceramic") return { material: "tile", direction: 0 };
      if (v === "carpet" || v === "rug") return { material: "carpet", direction: 0 };
      if (v === "none") return { material: null, direction: 0 };
    }
  }
  const mat = roomAttr?.material;
  const dir = roomAttr?.direction === 90 ? 90 : 0;
  if (mat === 1) return { material: "wood", direction: dir };
  if (mat === 3) return { material: "wood", direction: 90 };
  if (mat === 4) return { material: "wood", direction: 0 };
  if (mat === 2) return { material: "tile", direction: 0 };
  if (mat === 5 || mat === 6 || mat === 7) return { material: "carpet", direction: 0 };
  return { material: null, direction: 0 };
}

/**
 * Maps Dreame room `type` (1..15) or custom room `name` keywords to a compact icon kind.
 */
function roomIconKind(roomType, roomName) {
  switch (roomType) {
    case 1: return "sofa";
    case 2:
    case 15: return "bed";
    case 3:
    case 11:
    case 12: return "desk";
    case 4: return "kitchen";
    case 5: return "dining";
    case 6: return "bath";
    case 7: return "sun";
    case 8: return "corridor";
    case 9: return "washer";
    case 10: return "closet";
    case 13:
    case 14: return "star";
  }
  const n = String(roomName || "").toLowerCase();
  if (/kitchen|cozinha|küche|cuisine|cocina/.test(n)) return "kitchen";
  if (/bath|shower|toilet|wc|banho|bad|restroom|ensuite/.test(n)) return "bath";
  if (/bed|quarto|schlaf|chambre|nursery|kids|guest/.test(n)) return "bed";
  if (/living|lounge|sala|family|tv|wohn/.test(n)) return "sofa";
  if (/dining|jantar|breakfast|eat/.test(n)) return "dining";
  if (/office|study|desk|escrit[oó]rio|work|library/.test(n)) return "desk";
  if (/balcon|terrace|patio|varanda|deck/.test(n)) return "sun";
  if (/laundry|utility|wash|garage|storage|pantry/.test(n)) return "washer";
  if (/closet|wardrobe|walk-in|dress/.test(n)) return "closet";
  if (/hall|corridor|entry|foyer|lobby|passage/.test(n)) return "corridor";
  return "home";
}

/**
 * Converts `carpet_grid` RLE runs `{ left, top, grid, runs: [x0, y, len, ...] }` into
 * an image-space `Uint8Array(width * height)` mask (1 = carpet pixel).
 */
function buildCarpetMask(width, height, carpetGrid, affine) {
  if (!carpetGrid || !affine || !Array.isArray(carpetGrid.runs) || carpetGrid.runs.length < 3) {
    return null;
  }
  const { left, top, grid, runs } = carpetGrid;
  if (typeof left !== "number" || typeof top !== "number" || typeof grid !== "number" || grid <= 0) {
    return null;
  }
  const mask = new Uint8Array(width * height);
  let any = false;
  for (let i = 0; i + 2 < runs.length; i += 3) {
    const gx = runs[i];
    const gy = runs[i + 1];
    const len = runs[i + 2];
    if (len <= 0) continue;
    const tl = affine.toPx(left + gx * grid, top + (gy + 1) * grid);
    const br = affine.toPx(left + (gx + len) * grid, top + gy * grid);
    const x0 = Math.max(0, Math.floor(Math.min(tl.x, br.x)));
    const x1 = Math.min(width - 1, Math.ceil(Math.max(tl.x, br.x)) - 1);
    const y0 = Math.max(0, Math.floor(Math.min(tl.y, br.y)));
    const y1 = Math.min(height - 1, Math.ceil(Math.max(tl.y, br.y)) - 1);
    for (let py = y0; py <= y1; py++) {
      const row = py * width;
      for (let px = x0; px <= x1; px++) {
        mask[row + px] = 1;
        any = true;
      }
    }
  }
  return any ? mask : null;
}

/**
 * Converts backend `path` polylines `[["S"|"W"|"M", x0, y0, x1, y1, ...], ...]`
 * (or client-side `liveTrail` `[{x, y}, ...]` fallback) into cropped SVG polyline descriptors.
 */
function normalizePathPolylines(rawPath, liveTrail, affine, crop, vacPos, isMoving) {
  if (!affine || !crop) return [];
  const out = [];
  let lastMm = null;

  if (Array.isArray(rawPath) && rawPath.length > 0) {
    for (const seg of rawPath) {
      if (!Array.isArray(seg) || seg.length < 5) continue;
      const mode = seg[0] === "W" || seg[0] === "M" ? seg[0] : "S";
      const pts = [];
      let startPx = null;
      let endPx = null;
      for (let i = 1; i + 1 < seg.length; i += 2) {
        const vx = seg[i];
        const vy = seg[i + 1];
        if (typeof vx !== "number" || typeof vy !== "number") continue;
        const p = affine.toPx(vx, vy);
        const cx = p.x - crop.x;
        const cy = p.y - crop.y;
        pts.push(`${cx.toFixed(1)},${cy.toFixed(1)}`);
        if (!startPx) startPx = { x: cx, y: cy };
        endPx = { x: cx, y: cy };
        lastMm = { x: vx, y: vy };
      }
      if (pts.length >= 2) {
        out.push({ mode, points: pts.join(" "), start: startPx, end: endPx, count: pts.length });
      }
    }
  } else if (Array.isArray(liveTrail) && liveTrail.length >= 2) {
    const pts = [];
    let startPx = null;
    let endPx = null;
    for (const pt of liveTrail) {
      if (!pt || typeof pt.x !== "number" || typeof pt.y !== "number") continue;
      const p = affine.toPx(pt.x, pt.y);
      const cx = p.x - crop.x;
      const cy = p.y - crop.y;
      pts.push(`${cx.toFixed(1)},${cy.toFixed(1)}`);
      if (!startPx) startPx = { x: cx, y: cy };
      endPx = { x: cx, y: cy };
      lastMm = pt;
    }
    if (pts.length >= 2) {
      out.push({ mode: "S", points: pts.join(" "), start: startPx, end: endPx, count: pts.length });
    }
  }

  // Smoothly connect the end of the latest polyline to the live robot position while moving
  if (
    isMoving &&
    out.length > 0 &&
    lastMm &&
    vacPos &&
    typeof vacPos.x === "number" &&
    typeof vacPos.y === "number"
  ) {
    const distMm = Math.hypot(vacPos.x - lastMm.x, vacPos.y - lastMm.y);
    if (distMm > 20 && distMm < 2500) {
      const rp = affine.toPx(vacPos.x, vacPos.y);
      const rx = rp.x - crop.x;
      const ry = rp.y - crop.y;
      const lastSeg = out[out.length - 1];
      lastSeg.points += ` ${rx.toFixed(1)},${ry.toFixed(1)}`;
      lastSeg.end = { x: rx, y: ry };
    }
  }
  return out;
}

/**
 * Summarizes the robot's current operational state for the map HUD and robot callout tag.
 */
function describeRobotMapStatus(info) {
  const {
    vacState = "unavailable",
    rawState = "",
    baseStatus = "idle",
    emptyStatus = "idle",
    currentRoom = null,
    battery = null,
    area = null,
    duration = null,
    progress = null,
    dryProg = null,
    dryLeft = null,
    errorDesc = null,
  } = info || {};

  const isWashing = baseStatus === "washing" || baseStatus === "clean_add_water" || rawState === "washing";
  const isWashPaused = baseStatus === "paused" || rawState === "washing_paused";
  const isDrying = baseStatus === "drying" || rawState === "drying";
  const isEmptying = emptyStatus === "active" || rawState === "emptying";
  const isError = vacState === "error" || rawState === "error" || Boolean(errorDesc);
  const isReturning = vacState === "returning" || rawState === "returning";
  const isCleaning = vacState === "cleaning" && !isWashing;
  const isPaused = vacState === "paused" && !isWashPaused;

  const statsParts = [];
  if (area !== null && area !== undefined) statsParts.push(`${area} m²`);
  if (duration !== null && duration !== undefined) statsParts.push(`${duration} min`);
  if (progress !== null && progress !== undefined) statsParts.push(`${progress}%`);
  const cleanMetrics = statsParts.join(" · ");

  if (isError) {
    return {
      kind: "error",
      tag: "Attention",
      headline: errorDesc || "Attention Needed",
      sub: currentRoom || "Check robot",
      color: "#ef4444",
      active: true,
    };
  }
  if (isEmptying) {
    return {
      kind: "emptying",
      tag: "Emptying",
      headline: "Auto-Emptying Dustbin",
      sub: "Base Station",
      color: "#8b5cf6",
      active: true,
    };
  }
  if (isWashing) {
    return {
      kind: "washing",
      tag: "Washing Mops",
      headline: baseStatus === "clean_add_water" ? "Refilling & Washing Mops" : "Washing Mop Pads",
      sub: currentRoom ? `Paused in ${currentRoom}` : "Base Station",
      color: "#0ea5e9",
      active: true,
    };
  }
  if (isWashPaused) {
    return {
      kind: "paused",
      tag: "Wash Paused",
      headline: "Mop Wash Paused",
      sub: "Base Station",
      color: "#f59e0b",
      active: true,
    };
  }
  if (isDrying) {
    const dryMeta = [
      dryProg !== null && dryProg !== undefined ? `${dryProg}%` : null,
      dryLeft !== null && dryLeft !== undefined ? `${dryLeft}m left` : null,
    ].filter(Boolean).join(" · ");
    return {
      kind: "drying",
      tag: dryProg !== null && dryProg !== undefined ? `Drying ${dryProg}%` : "Drying Mops",
      headline: "Drying Mop Pads",
      sub: dryMeta || "Warm air drying",
      color: "#f59e0b",
      active: true,
    };
  }
  if (isReturning) {
    return {
      kind: "returning",
      tag: "Docking",
      headline: "Returning to Dock",
      sub: cleanMetrics || currentRoom || "",
      color: "#3b82f6",
      active: true,
    };
  }
  if (isCleaning) {
    const actionName =
      rawState && rawState !== "cleaning" ? prettyKey(rawState) : "Cleaning";
    return {
      kind: "cleaning",
      tag: currentRoom ? `${actionName} · ${currentRoom}` : actionName,
      headline: currentRoom ? `${actionName} · ${currentRoom}` : actionName,
      sub: cleanMetrics,
      color: "#2d7ae8",
      active: true,
    };
  }
  if (isPaused) {
    return {
      kind: "paused",
      tag: "Paused",
      headline: currentRoom ? `Paused · ${currentRoom}` : "Cleaning Paused",
      sub: cleanMetrics,
      color: "#f59e0b",
      active: true,
    };
  }
  if (vacState === "docked" || rawState === "charging" || rawState === "charging_completed") {
    const batTxt = battery !== null && battery !== undefined ? `${battery}%` : "";
    const charged = rawState === "charging_completed" || Number(battery) >= 100;
    return {
      kind: "docked",
      tag: "Docked",
      headline: charged ? "Docked · Ready" : "Docked · Charging",
      sub: batTxt ? `Battery ${batTxt}` : "",
      color: "#22c55e",
      active: false,
    };
  }
  return {
    kind: "idle",
    tag: prettyKey(rawState || vacState),
    headline: prettyKey(rawState || vacState),
    sub: currentRoom || "",
    color: "#64748b",
    active: false,
  };
}

/**
 * Segments every pixel of the saved-map PNG into:
 *   0 = outside, 254 = unassigned floor, 255 = wall, 1..63 = room_id
 * Also computes tight non-transparent crop bounds and attaches floor material metadata.
 */
function segmentRoomsFromRgba(rgba, width, height, roomsObj, affine, floorOverrides) {
  const n = width * height;
  const grid = new Uint8Array(n);
  const colorIdxBuf = new Int8Array(n);
  colorIdxBuf.fill(-1);

  let minX = width, minY = height, maxX = -1, maxY = -1;

  for (let y = 0; y < height; y++) {
    const rowOff = y * width;
    for (let x = 0; x < width; x++) {
      const idx = rowOff + x;
      const o = idx * 4;
      const cls = classifyMapPixel(rgba[o], rgba[o + 1], rgba[o + 2], rgba[o + 3]);
      if (cls.kind === "outside") {
        grid[idx] = 0;
      } else {
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
        if (cls.kind === "wall") {
          grid[idx] = 255;
        } else if (cls.kind === "floor") {
          grid[idx] = 254;
        } else {
          grid[idx] = 253; // pending room assignment
          colorIdxBuf[idx] = cls.colorIndex;
        }
      }
    }
  }

  if (maxX < minX) {
    minX = 0; minY = 0; maxX = Math.max(0, width - 1); maxY = Math.max(0, height - 1);
  }

  const roomList = [];
  const hiddenIds = new Set();
  if (roomsObj && typeof roomsObj === "object" && affine) {
    for (const key of Object.keys(roomsObj)) {
      const r = roomsObj[key];
      if (!r || typeof r.room_id !== "number" || r.room_id < 1 || r.room_id > 63) continue;
      const isHidden = Boolean(r.hidden);
      if (isHidden) hiddenIds.add(r.room_id);
      const tl = affine.toPx(r.x0, r.y1);
      const br = affine.toPx(r.x1, r.y0);
      const seed = affine.toPx(r.x, r.y);
      const floor = resolveRoomFloor(r, floorOverrides);
      roomList.push({
        id: r.room_id,
        name: r.name || `Room ${r.room_id}`,
        hidden: isHidden,
        type: typeof r.type === "number" ? r.type : 0,
        iconKind: roomIconKind(r.type, r.name),
        floorMaterial: floor.material,
        floorDirection: floor.direction,
        colorIndex: typeof r.color_index === "number" ? r.color_index : r.room_id % 4,
        bx0: Math.floor(Math.min(tl.x, br.x)) - 3,
        by0: Math.floor(Math.min(tl.y, br.y)) - 3,
        bx1: Math.ceil(Math.max(tl.x, br.x)) + 3,
        by1: Math.ceil(Math.max(tl.y, br.y)) + 3,
        sx: Math.round(seed.x),
        sy: Math.round(seed.y),
      });
    }
  }

  // Pass 1: connected-component flood-fill from each room's label seed constrained to its color_index & padded box
  const queue = new Int32Array(n);
  for (const rm of roomList) {
    let startIdx = -1;
    for (let rad = 0; rad <= 6 && startIdx === -1; rad++) {
      for (let dy = -rad; dy <= rad && startIdx === -1; dy++) {
        for (let dx = -rad; dx <= rad && startIdx === -1; dx++) {
          const px = rm.sx + dx;
          const py = rm.sy + dy;
          if (px >= 0 && px < width && py >= 0 && py < height) {
            const k = py * width + px;
            if (grid[k] === 253 && colorIdxBuf[k] === rm.colorIndex) {
              startIdx = k;
            }
          }
        }
      }
    }
    if (startIdx === -1) continue;
    let head = 0, tail = 0;
    queue[tail++] = startIdx;
    grid[startIdx] = rm.id;
    while (head < tail) {
      const cur = queue[head++];
      const cy = Math.floor(cur / width);
      const cx = cur - cy * width;
      const neighbors = [
        cx > rm.bx0 && cx > 0 ? cur - 1 : -1,
        cx < rm.bx1 && cx + 1 < width ? cur + 1 : -1,
        cy > rm.by0 && cy > 0 ? cur - width : -1,
        cy < rm.by1 && cy + 1 < height ? cur + width : -1,
      ];
      for (let i = 0; i < 4; i++) {
        const nb = neighbors[i];
        if (nb >= 0 && grid[nb] === 253 && colorIdxBuf[nb] === rm.colorIndex) {
          grid[nb] = rm.id;
          queue[tail++] = nb;
        }
      }
    }
  }

  // Pass 2: assign any disconnected island pixels (e.g. split around furniture) matching color_index inside room box
  if (roomList.length > 0) {
    for (let y = minY; y <= maxY; y++) {
      const rowOff = y * width;
      for (let x = minX; x <= maxX; x++) {
        const idx = rowOff + x;
        if (grid[idx] !== 253) continue;
        const ci = colorIdxBuf[idx];
        let bestId = 254;
        let bestDist = Infinity;
        for (const rm of roomList) {
          if (rm.colorIndex !== ci) continue;
          if (x >= rm.bx0 && x <= rm.bx1 && y >= rm.by0 && y <= rm.by1) {
            const dist = (x - rm.sx) * (x - rm.sx) + (y - rm.sy) * (y - rm.sy);
            if (dist < bestDist) {
              bestDist = dist;
              bestId = rm.id;
            }
          }
        }
        grid[idx] = bestId;
      }
    }
  }

  // Pass 3: mask out hidden rooms (`delsr`) and orphan ghost walls, then tighten crop bounds
  let visibleRooms = roomList;
  if (hiddenIds.size > 0) {
    for (let i = 0; i < n; i++) {
      if (hiddenIds.has(grid[i])) grid[i] = 0;
    }
    const orphanWalls = [];
    for (let y = 0; y < height; y++) {
      const rowOff = y * width;
      for (let x = 0; x < width; x++) {
        const idx = rowOff + x;
        if (grid[idx] !== 255) continue;
        let touchesVisible = false;
        for (let dy = -1; dy <= 1 && !touchesVisible; dy++) {
          const ny = y + dy;
          if (ny < 0 || ny >= height) continue;
          const nRow = ny * width;
          for (let dx = -1; dx <= 1; dx++) {
            const nx = x + dx;
            if (nx < 0 || nx >= width) continue;
            const v = grid[nRow + nx];
            if (v >= 1 && v <= 254) {
              touchesVisible = true;
              break;
            }
          }
        }
        if (!touchesVisible) orphanWalls.push(idx);
      }
    }
    for (let i = 0; i < orphanWalls.length; i++) grid[orphanWalls[i]] = 0;

    minX = width; minY = height; maxX = -1; maxY = -1;
    for (let y = 0; y < height; y++) {
      const rowOff = y * width;
      for (let x = 0; x < width; x++) {
        if (grid[rowOff + x] !== 0) {
          if (x < minX) minX = x;
          if (x > maxX) maxX = x;
          if (y < minY) minY = y;
          if (y > maxY) maxY = y;
        }
      }
    }
    if (maxX < minX) {
      minX = 0; minY = 0; maxX = Math.max(0, width - 1); maxY = Math.max(0, height - 1);
    }
    visibleRooms = roomList.filter((rm) => !rm.hidden);
  }

  const pad = 12;
  const crop = {
    x: Math.max(0, minX - pad),
    y: Math.max(0, minY - pad),
    w: Math.min(width, maxX + pad + 1) - Math.max(0, minX - pad),
    h: Math.min(height, maxY + pad + 1) - Math.max(0, minY - pad),
  };

  return { grid, width, height, crop, rooms: visibleRooms };
}

function prettyKey(val) {
  if (val === null || val === undefined || val === "") return "—";
  return String(val)
    .replace(/_/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

/**
 * Normalizes `camera.<P>_map.attributes.saved_maps` for the floor selector UI.
 * Returns `{ maps: [{map_id, name, selected}], activeMapId, switching }`.
 */
function normalizeSavedMaps(camAttrs, pendingMapId = null) {
  const rawList = Array.isArray(camAttrs?.saved_maps) ? camAttrs.saved_maps : [];
  const parsed = [];
  for (let i = 0; i < rawList.length; i++) {
    const item = rawList[i];
    if (!item || typeof item.map_id !== "number") continue;
    const customName = typeof item.name === "string" && item.name.trim() ? item.name.trim() : "";
    parsed.push({ map_id: item.map_id, customName, selected: Boolean(item.selected) });
  }
  parsed.sort((a, b) => a.map_id - b.map_id);
  const maps = parsed.map((m, idx) => ({
    map_id: m.map_id,
    name: m.customName || `Floor ${idx + 1}`,
    selected: m.selected,
  }));
  if (maps.length === 0 && typeof camAttrs?.map_id === "number") {
    maps.push({ map_id: camAttrs.map_id, name: "Floor 1", selected: true });
  }
  const reportedId =
    typeof camAttrs?.map_id === "number"
      ? camAttrs.map_id
      : maps.find((m) => m.selected)?.map_id ?? (maps[0]?.map_id ?? null);

  let switching = false;
  let activeMapId = reportedId;
  if (typeof pendingMapId === "number" && maps.some((m) => m.map_id === pendingMapId)) {
    if (reportedId !== pendingMapId) {
      activeMapId = pendingMapId;
      switching = true;
    }
  }
  return { maps, activeMapId, switching };
}

function obstacleColor(iconKind) {
  switch (iconKind) {
    case "poop":
      return "#dc2626";
    case "pet":
    case "pet_bowl":
      return "#8b5cf6";
    case "stain":
      return "#0284c7";
    case "cable":
      return "#ea580c";
    default:
      return "#d97706";
  }
}

/**
 * Normalizes `camera.<P>_map.attributes.obstacles` into cropped SVG pin descriptors.
 */
function normalizeObstacles(rawObstacles, affine, crop) {
  if (!Array.isArray(rawObstacles) || !rawObstacles.length || !affine || !crop) return [];
  const out = [];
  for (const ob of rawObstacles) {
    if (!ob || typeof ob.x !== "number" || typeof ob.y !== "number" || !Number.isFinite(ob.x) || !Number.isFinite(ob.y)) {
      continue;
    }
    const p = affine.toPx(ob.x, ob.y);
    const cx = p.x - crop.x;
    const cy = p.y - crop.y;
    if (cx < -16 || cy < -16 || cx > crop.w + 16 || cy > crop.h + 16) continue;
    if (out.some((e) => Math.hypot(e.cx - cx, e.cy - cy) < 3.2 && e.type === ob.type)) continue;
    const icon = typeof ob.icon === "string" && ob.icon ? ob.icon : "alert";
    const label = typeof ob.label === "string" && ob.label.trim() ? ob.label.trim() : "Obstacle";
    const confidence = typeof ob.confidence === "number" && ob.confidence > 0 ? Math.round(ob.confidence) : null;
    out.push({
      cx,
      cy,
      type: ob.type ?? 0,
      icon,
      label,
      confidence,
      color: obstacleColor(icon),
    });
  }
  return out;
}

// Compact vector obstacle icons drawn inside a [-5..5, -5..5] coordinate box
function obstacleIconSvgPath(kind) {
  switch (kind) {
    case "cable":
      return `<path d="M-1.2,-4.2 L-3,0.4 H0.4 L-1,4.2 L3,-0.6 H-0.4 Z" fill="currentColor"/>`;
    case "pet":
      return `<circle cx="-2.6" cy="-1.6" r="1.05" fill="currentColor"/><circle cx="-0.9" cy="-3.1" r="1.05" fill="currentColor"/><circle cx="1.1" cy="-3.1" r="1.05" fill="currentColor"/><circle cx="2.7" cy="-1.6" r="1.05" fill="currentColor"/><path d="M0,-0.4 C-2.2,-0.4 -3.2,1.4 -2.3,2.8 C-1.6,3.8 -0.6,3.4 0,3.4 C0.6,3.4 1.6,3.8 2.3,2.8 C3.2,1.4 2.2,-0.4 0,-0.4 Z" fill="currentColor"/>`;
    case "pet_bowl":
      return `<path d="M-3.4,-1.2 H3.4 L4.4,2.8 H-4.4 Z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/><ellipse cx="0" cy="-1.2" rx="3.4" ry="1" fill="currentColor"/>`;
    case "stain":
      return `<path d="M0,-4.1 C0,-4.1 3.3,-0.3 3.3,1.6 A3.3,3.3 0 1,1 -3.3,1.6 C-3.3,-0.3 0,-4.1 0,-4.1 Z" fill="currentColor"/>`;
    case "shoe":
      return `<path d="M-3.8,-1.8 V2.4 H4.1 V0.7 C2.2,0.6 0.8,-0.2 -0.3,-1.8 Z" fill="currentColor"/>`;
    case "poop":
      return `<path d="M0,-4 L4.2,3.4 H-4.2 Z" fill="none" stroke="currentColor" stroke-width="1.35" stroke-linejoin="round"/><line x1="0" y1="-1.3" x2="0" y2="1.1" stroke="currentColor" stroke-width="1.35" stroke-linecap="round"/><circle cx="0" cy="2.4" r="0.7" fill="currentColor"/>`;
    case "scale":
      return `<rect x="-3.5" y="-3.5" width="7" height="7" rx="1.3" fill="none" stroke="currentColor" stroke-width="1.3"/><path d="M-1.8,-1.3 A2.2,2.2 0 0,1 1.8,-1.3 M0,-0.5 L1.1,-1.8" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>`;
    case "trash":
      return `<path d="M-3,-2 H3 L2.4,3.6 H-2.4 Z M-3.6,-2 H3.6 M-1.3,-3.3 H1.3" fill="none" stroke="currentColor" stroke-width="1.25" stroke-linecap="round" stroke-linejoin="round"/>`;
    default:
      return `<line x1="0" y1="-3.1" x2="0" y2="0.8" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/><circle cx="0" cy="2.9" r="0.95" fill="currentColor"/>`;
  }
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// Compact vector room icons drawn inside a [-5..5, -5..5] coordinate box
function roomIconSvgPath(kind) {
  switch (kind) {
    case "sofa":
      return `<path d="M-4,1 V-1.5 C-4,-2.6 -3.1,-3.3 -2,-3.3 H2 C3.1,-3.3 4,-2.6 4,-1.5 V1 M-4.8,-0.3 H-3.3 V2.6 H3.3 V-0.3 H4.8 V3.3 H-4.8 Z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/>`;
    case "bed":
      return `<path d="M-4.6,3.2 V-2.6 M-4.6,1.2 H4.6 V3.2 M-4.6,-0.3 H4.6 V1.2 M-3.6,-0.3 V-1.8 H-0.6 V-0.3" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/>`;
    case "kitchen":
      return `<path d="M-2.6,-3.8 V-0.4 M-3.7,-3.8 V-1.4 C-3.7,-0.7 -1.5,-0.7 -1.5,-1.4 V-3.8 M-2.6,-0.4 V3.8 M2.2,-3.8 C3.4,-2.2 3.4,0.3 2.2,1.2 V3.8 M2.2,-3.8 V1.2" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/>`;
    case "dining":
      return `<path d="M-4.5,-0.6 H4.5 M0,-0.6 V3.5 M-2.6,3.5 H2.6 M-3.8,0.8 V3.5 M3.8,0.8 V3.5" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>`;
    case "bath":
      return `<path d="M-4.6,0.2 H4.6 V1.4 C4.6,2.7 3.5,3.5 2.1,3.5 H-2.1 C-3.5,3.5 -4.6,2.7 -4.6,1.4 Z M-3.2,0.2 V-2.6 C-3.2,-3.4 -2.5,-3.9 -1.7,-3.9 C-1,-3.9 -0.5,-3.4 -0.4,-2.8" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/>`;
    case "desk":
      return `<rect x="-4" y="-3.3" width="8" height="5" rx="0.9" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M0,1.7 V3.6 M-2.3,3.6 H2.3" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>`;
    case "sun":
      return `<circle cx="0" cy="0" r="2.1" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M0,-4.2 V-3 M0,3 V4.2 M-4.2,0 H-3 M3,0 H4.2 M-3,-3 L-2.1,-2.1 M2.1,2.1 L3,3 M3,-3 L2.1,-2.1 M-2.1,2.1 L-3,3" stroke="currentColor" stroke-width="1.15" stroke-linecap="round"/>`;
    case "washer":
      return `<rect x="-3.6" y="-4" width="7.2" height="8" rx="1" fill="none" stroke="currentColor" stroke-width="1.2"/><circle cx="0" cy="0.7" r="2.1" fill="none" stroke="currentColor" stroke-width="1.15"/>`;
    case "closet":
      return `<path d="M0,-2.1 C0,-3 0.9,-3.5 1.5,-2.9 C2,-2.3 1.4,-1.5 0,-1.1 L-4.4,2.1 C-4.9,2.5 -4.6,3.3 -3.9,3.3 H3.9 C4.6,3.3 4.9,2.5 4.4,2.1 L0,-1.1" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/>`;
    case "corridor":
      return `<path d="M-3,-3.8 H3 V3.8 H-3 Z M1.3,0 H1.8" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>`;
    case "star":
      return `<path d="M0,-4 L1.2,-1.3 L4.1,-1 L1.9,1 L2.5,3.9 L0,2.4 L-2.5,3.9 L-1.9,1 L-4.1,-1 L-1.2,-1.3 Z" fill="none" stroke="currentColor" stroke-width="1.15" stroke-linejoin="round"/>`;
    default:
      return `<path d="M-4.3,0.3 L0,-3.6 L4.3,0.3 M-3,-0.6 V3.6 H3 V-0.6" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/>`;
  }
}

// ---------------------------------------------------------------------------
// Labels & Option Tables
// ---------------------------------------------------------------------------

const SUCTION_OPTS = [
  { key: "quiet", label: "Quiet", icon: "mdi:fan-speed-1" },
  { key: "standard", label: "Standard", icon: "mdi:fan-speed-2" },
  { key: "strong", label: "Strong", icon: "mdi:fan-speed-3" },
  { key: "turbo", label: "Turbo", icon: "mdi:weather-windy" },
];

const HUMIDITY_OPTS = [
  { key: "slightly_dry", label: "Slightly Dry", icon: "mdi:water-outline" },
  { key: "moist", label: "Moist", icon: "mdi:water" },
  { key: "wet", label: "Wet", icon: "mdi:water-plus" },
];

const WETNESS_PRESETS = [
  { level: 5, band: "slightly_dry", label: "Slightly Dry · 5", icon: "mdi:water-outline" },
  { level: 16, band: "moist", label: "Moist · 16", icon: "mdi:water" },
  { level: 27, band: "wet", label: "Wet · 27", icon: "mdi:water-plus" },
];

/**
 * Classifies Dreame's fine-grained 1..32 mop wetness level into its band
 * (1..5 -> slightly_dry, 6..26 -> moist, 27..32 -> wet; matching entities.py:460).
 */
function describeWetnessLevel(level, fallbackKey = null) {
  let n = Number(level);
  if (!Number.isFinite(n) || n < 1) {
    n = fallbackKey === "slightly_dry" ? 5 : fallbackKey === "wet" ? 27 : 16;
  }
  n = Math.max(1, Math.min(32, Math.round(n)));
  const band = n <= 5 ? "slightly_dry" : n <= 26 ? "moist" : "wet";
  const bandLabel = band === "slightly_dry" ? "Slightly Dry" : band === "wet" ? "Wet" : "Moist";
  return {
    level: n,
    band,
    bandLabel,
    summary: `${n} / 32 · ${bandLabel}`,
  };
}

const MODE_OPTS = [
  { key: "sweeping", label: "Vacuum", icon: "mdi:fan" },
  { key: "mopping", label: "Mop", icon: "mdi:water" },
  { key: "sweeping_and_mopping", label: "Vac & Mop", icon: "mdi:robot-vacuum" },
  { key: "mopping_after_sweeping", label: "Mop after Vac", icon: "mdi:auto-fix" },
];

const GENIUS_OPTS = [
  { key: "off", label: "Custom" },
  { key: "routine_cleaning", label: "Routine" },
  { key: "deep_cleaning", label: "Deep" },
];

const TEMP_OPTS = [
  { key: "normal", label: "Normal" },
  { key: "warm", label: "Warm" },
];

const ROUTE_OPTS = [
  { key: "standard", label: "Standard" },
  { key: "quick", label: "Quick" },
];

// ---------------------------------------------------------------------------
// Card Styles
// ---------------------------------------------------------------------------

const STYLES = `
  :host {
    display: block;
    container-type: inline-size;
    --dlc-accent: var(--primary-color, #2d7ae8);
    --dlc-accent-soft: color-mix(in srgb, var(--dlc-accent) 16%, transparent);
    --dlc-surface: var(--ha-card-background, var(--card-background-color, #ffffff));
    --dlc-pill-bg: color-mix(in srgb, var(--dlc-surface) 93%, var(--primary-text-color, #1a1a1a) 7%);
    --dlc-bg-subtle: var(--secondary-background-color, rgba(127, 127, 127, 0.08));
    --dlc-border: var(--divider-color, rgba(127, 127, 127, 0.22));
    --dlc-text: var(--primary-text-color, #1a1a1a);
    --dlc-muted: var(--secondary-text-color, #6b7280);
    --dlc-ok: var(--success-color, #22c55e);
    --dlc-warn: var(--warning-color, #f59e0b);
    --dlc-err: var(--error-color, #ef4444);
    --dlc-radius: 14px;
  }
  ha-card {
    overflow: hidden;
    color: var(--dlc-text);
  }
  .shell {
    display: grid;
    grid-template-columns: 1fr;
    gap: 16px;
    padding: 16px;
  }
  @container (min-width: 680px) {
    .shell {
      grid-template-columns: minmax(300px, 370px) minmax(340px, 1fr);
      align-items: stretch;
    }
  }
  .left-col {
    display: flex;
    flex-direction: column;
    gap: 12px;
    min-width: 0;
  }
  .right-col {
    display: flex;
    flex-direction: column;
    min-height: 400px;
    min-width: 0;
  }

  /* Header */
  .header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .title-wrap {
    min-width: 0;
  }
  .title {
    font-size: 1.08rem;
    font-weight: 650;
    line-height: 1.25;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .subtitle {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-top: 3px;
    font-size: 0.8rem;
    color: var(--dlc-muted);
    flex-wrap: wrap;
  }
  .status-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--dlc-ok);
    flex-shrink: 0;
  }
  .status-dot.busy {
    background: var(--dlc-accent);
    box-shadow: 0 0 0 3px var(--dlc-accent-soft);
  }
  .status-dot.warn { background: var(--dlc-warn); }
  .status-dot.err { background: var(--dlc-err); }

  .bat-pill {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 4px 10px;
    border-radius: 999px;
    background: var(--dlc-bg-subtle);
    border: 1px solid var(--dlc-border);
    font-size: 0.82rem;
    font-weight: 600;
    flex-shrink: 0;
  }
  .bat-pill ha-icon {
    --mdc-icon-size: 17px;
    color: var(--dlc-ok);
  }

  /* Alert banner */
  .alert {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 8px 11px;
    border-radius: 10px;
    background: color-mix(in srgb, var(--dlc-err) 13%, transparent);
    border: 1px solid color-mix(in srgb, var(--dlc-err) 35%, transparent);
    font-size: 0.8rem;
  }
  .alert.warn {
    background: color-mix(in srgb, var(--dlc-warn) 14%, transparent);
    border-color: color-mix(in srgb, var(--dlc-warn) 38%, transparent);
  }
  .alert-msg {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
  }
  .alert ha-icon {
    --mdc-icon-size: 17px;
    flex-shrink: 0;
  }

  /* Active task telemetry */
  .telemetry {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 9px 11px;
    border-radius: 11px;
    background: var(--dlc-bg-subtle);
    border: 1px solid var(--dlc-border);
  }
  .tele-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 0.79rem;
    gap: 8px;
    flex-wrap: wrap;
  }
  .tele-stats {
    display: flex;
    gap: 12px;
    font-weight: 600;
  }
  .tele-stats span {
    color: var(--dlc-muted);
    font-weight: 400;
  }
  .prog-track {
    height: 5px;
    border-radius: 999px;
    background: var(--dlc-border);
    overflow: hidden;
  }
  .prog-fill {
    height: 100%;
    background: var(--dlc-accent);
    border-radius: 999px;
    transition: width 0.3s ease;
  }

  /* Transport buttons */
  .transport {
    display: grid;
    grid-template-columns: repeat(5, 1fr);
    gap: 6px;
  }
  button {
    font: inherit;
    color: inherit;
    cursor: pointer;
    border: none;
    background: none;
    padding: 0;
  }
  button:disabled {
    opacity: 0.42;
    cursor: not-allowed;
  }
  .t-btn {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 3px;
    padding: 8px 4px;
    border-radius: 11px;
    background: var(--dlc-bg-subtle);
    border: 1px solid var(--dlc-border);
    font-size: 0.71rem;
    font-weight: 550;
    transition: background 0.15s ease, border-color 0.15s ease, transform 0.08s ease;
  }
  .t-btn:not(:disabled):hover {
    border-color: var(--dlc-accent);
  }
  .t-btn:not(:disabled):active {
    transform: scale(0.97);
  }
  .t-btn.primary {
    background: var(--dlc-accent);
    border-color: var(--dlc-accent);
    color: #fff;
  }
  .t-btn ha-icon {
    --mdc-icon-size: 19px;
  }

  /* Panels */
  .panel {
    display: flex;
    flex-direction: column;
    gap: 9px;
    padding: 11px 12px;
    border-radius: var(--dlc-radius);
    background: var(--dlc-bg-subtle);
    border: 1px solid var(--dlc-border);
  }
  .panel-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .panel-title {
    font-size: 0.76rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--dlc-muted);
  }
  .badge {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 0.73rem;
    font-weight: 600;
    padding: 2px 8px;
    border-radius: 999px;
    background: rgba(127, 127, 127, 0.12);
    color: var(--dlc-text);
  }
  .badge.active {
    background: var(--dlc-accent-soft);
    color: var(--dlc-accent);
  }

  /* Station controls */
  .station-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .s-btn {
    flex: 1 1 auto;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 5px;
    padding: 8px 10px;
    border-radius: 10px;
    background: var(--dlc-surface);
    border: 1px solid var(--dlc-border);
    font-size: 0.78rem;
    font-weight: 600;
    transition: border-color 0.15s ease, background 0.15s ease;
  }
  .s-btn:not(:disabled):hover {
    border-color: var(--dlc-accent);
  }
  .s-btn.highlight {
    background: var(--dlc-accent);
    border-color: var(--dlc-accent);
    color: #fff;
  }
  .s-btn.stop-wash {
    border-color: color-mix(in srgb, var(--dlc-err) 50%, var(--dlc-border));
    color: var(--dlc-err);
  }
  .s-btn ha-icon {
    --mdc-icon-size: 17px;
  }

  .tanks {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 5px;
  }
  .tank-chip {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 4px;
    padding: 4px 5px;
    border-radius: 8px;
    font-size: 0.69rem;
    background: rgba(127, 127, 127, 0.07);
    color: var(--dlc-muted);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .tank-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--dlc-ok);
    flex-shrink: 0;
  }
  .tank-chip.bad {
    color: var(--dlc-warn);
    background: color-mix(in srgb, var(--dlc-warn) 13%, transparent);
    font-weight: 600;
  }
  .tank-chip.bad .tank-dot {
    background: var(--dlc-warn);
  }

  /* Segmented controls */
  .ctrl-group {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .ctrl-group.dimmed {
    opacity: 0.48;
  }
  .ctrl-label {
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 0.74rem;
    font-weight: 600;
    color: var(--dlc-muted);
  }
  .seg-row {
    display: grid;
    grid-auto-flow: column;
    grid-auto-columns: 1fr;
    gap: 4px;
    padding: 3px;
    border-radius: 10px;
    background: rgba(127, 127, 127, 0.1);
  }
  .seg-row.wrap-2 {
    grid-auto-flow: row;
    grid-template-columns: repeat(2, 1fr);
  }
  .seg-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 4px;
    padding: 6px 5px;
    border-radius: 7px;
    font-size: 0.74rem;
    font-weight: 550;
    color: var(--dlc-muted);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    transition: background 0.14s ease, color 0.14s ease;
  }
  .seg-btn ha-icon {
    --mdc-icon-size: 15px;
    flex-shrink: 0;
  }
  .seg-btn.active {
    background: var(--dlc-surface);
    color: var(--dlc-accent);
    font-weight: 650;
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.14);
  }
  .split-2 {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
  }
  .genius-note {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    font-size: 0.73rem;
    color: var(--dlc-muted);
    padding: 5px 8px;
    border-radius: 8px;
    background: var(--dlc-accent-soft);
  }
  .link-btn {
    color: var(--dlc-accent);
    font-weight: 650;
    font-size: 0.73rem;
    text-decoration: underline;
    flex-shrink: 0;
  }

  /* Fine-grained 1..32 Mop Humidity slider + quick presets */
  .wet-control {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .wet-slider-row {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 4px 6px;
    border-radius: 10px;
    background: rgba(127, 127, 127, 0.1);
  }
  .wet-step-btn {
    width: 26px;
    height: 26px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    border-radius: 7px;
    background: var(--dlc-surface);
    border: 1px solid var(--dlc-border);
    color: var(--dlc-text);
    font-size: 0.95rem;
    font-weight: 700;
    line-height: 1;
    flex-shrink: 0;
    transition: border-color 0.14s ease, color 0.14s ease;
  }
  .wet-step-btn:not(:disabled):hover {
    border-color: var(--dlc-accent);
    color: var(--dlc-accent);
  }
  .wet-slider {
    -webkit-appearance: none;
    appearance: none;
    flex: 1 1 auto;
    min-width: 0;
    height: 6px;
    margin: 0 2px;
    border-radius: 999px;
    background: linear-gradient(
      to right,
      var(--dlc-accent) 0%,
      var(--dlc-accent) var(--wet-pct, 48%),
      rgba(127, 127, 127, 0.25) var(--wet-pct, 48%),
      rgba(127, 127, 127, 0.25) 100%
    );
    outline: none;
    cursor: pointer;
  }
  .wet-slider:disabled {
    cursor: not-allowed;
  }
  .wet-slider::-webkit-slider-thumb {
    -webkit-appearance: none;
    appearance: none;
    width: 18px;
    height: 18px;
    border-radius: 50%;
    background: var(--dlc-surface);
    border: 2.5px solid var(--dlc-accent);
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.24);
    cursor: pointer;
    transition: transform 0.12s ease;
  }
  .wet-slider:not(:disabled)::-webkit-slider-thumb:hover {
    transform: scale(1.08);
  }
  .wet-slider::-moz-range-thumb {
    width: 15px;
    height: 15px;
    border-radius: 50%;
    background: var(--dlc-surface);
    border: 2.5px solid var(--dlc-accent);
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.24);
    cursor: pointer;
  }
  .wet-presets .seg-btn.exact {
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.14), inset 0 0 0 1px color-mix(in srgb, var(--dlc-accent) 42%, transparent);
  }

  /* Pending robot confirmation banner & inline button spinners */
  @keyframes dlc-spin {
    to { transform: rotate(360deg); }
  }
  .spin-ring {
    display: inline-block;
    width: 12px;
    height: 12px;
    border-radius: 50%;
    border: 2px solid color-mix(in srgb, currentColor 26%, transparent);
    border-top-color: currentColor;
    animation: dlc-spin 0.72s linear infinite;
    flex-shrink: 0;
  }
  .spin-ring.sm {
    width: 10px;
    height: 10px;
    border-width: 1.7px;
  }
  .pending-bar {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 7px 11px;
    border-radius: 10px;
    background: var(--dlc-accent-soft);
    border: 1px solid color-mix(in srgb, var(--dlc-accent) 36%, var(--dlc-border));
    color: var(--dlc-accent);
    font-size: 0.76rem;
    font-weight: 600;
    line-height: 1.25;
  }
  .ctrl-pending {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    color: var(--dlc-accent);
    font-weight: 650;
  }
  .t-btn.is-pending,
  .s-btn.is-pending,
  .floor-btn.switching {
    border-color: var(--dlc-accent);
  }
  .seg-btn.is-pending {
    background: var(--dlc-surface);
    color: var(--dlc-accent);
    font-weight: 650;
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.14), inset 0 0 0 1.5px var(--dlc-accent);
  }
  .action-pill.is-pending {
    opacity: 0.92;
  }

  /* Map container (normal flex column flow: controls never overlap each other or the floorplan) */
  .map-box {
    position: relative;
    flex: 1 1 auto;
    min-height: 420px;
    border-radius: var(--dlc-radius);
    background:
      radial-gradient(circle at 1px 1px, rgba(127, 127, 127, 0.13) 1px, transparent 0) 0 0 / 18px 18px,
      var(--dlc-bg-subtle);
    border: 1px solid var(--dlc-border);
    overflow: hidden;
    display: flex;
    flex-direction: column;
    user-select: none;
    -webkit-user-select: none;
  }
  .map-header {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 10px 10px 4px 10px;
    z-index: 2;
    flex-shrink: 0;
  }
  .map-top {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
  }
  .map-modes, .map-tools {
    display: inline-flex;
    align-items: center;
    gap: 3px;
    padding: 3px;
    border-radius: 10px;
    background: var(--dlc-pill-bg);
    border: 1px solid var(--dlc-border);
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.12);
    max-width: 100%;
  }
  .map-modes {
    overflow-x: auto;
    scrollbar-width: none;
  }
  .map-modes::-webkit-scrollbar {
    display: none;
  }
  .m-tab {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 5px 8px;
    border-radius: 7px;
    font-size: 0.74rem;
    font-weight: 600;
    color: var(--dlc-muted);
    white-space: nowrap;
    flex-shrink: 0;
  }
  .m-tab ha-icon { --mdc-icon-size: 15px; color: currentColor; }
  .m-tab.active {
    background: var(--dlc-accent);
    color: #fff;
  }
  .icon-btn {
    width: 28px;
    height: 28px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    border-radius: 7px;
    color: var(--dlc-text);
    flex-shrink: 0;
  }
  .icon-btn:hover {
    background: rgba(127, 127, 127, 0.18);
  }
  .icon-btn.on {
    color: var(--dlc-accent);
    background: var(--dlc-accent-soft);
  }
  .icon-btn ha-icon {
    --mdc-icon-size: 16px;
    color: currentColor;
  }

  /* Live Status, Floor Selector & Floor Legend HUD */
  .map-hud {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    flex-wrap: wrap;
  }
  .hud-status {
    display: inline-flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 5px 7px;
    padding: 5px 10px;
    border-radius: 999px;
    background: var(--dlc-pill-bg);
    border: 1px solid var(--dlc-border);
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.1);
    font-size: 0.74rem;
    line-height: 1.25;
    max-width: 100%;
    min-width: 0;
  }
  .hud-pulse {
    position: relative;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    flex-shrink: 0;
  }
  .hud-pulse.active::after {
    content: "";
    position: absolute;
    inset: -3px;
    border-radius: 50%;
    border: 1.5px solid currentColor;
    animation: dlc-ring 1.8s ease-out infinite;
  }
  .hud-headline {
    font-weight: 650;
    color: var(--dlc-text);
  }
  .hud-sub {
    color: var(--dlc-muted);
    font-weight: 500;
  }
  .hud-legend {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    flex-wrap: wrap;
  }
  .hud-right {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }
  .floor-bar {
    display: inline-flex;
    align-items: center;
    gap: 3px;
    padding: 3px;
    border-radius: 999px;
    background: var(--dlc-pill-bg);
    border: 1px solid var(--dlc-border);
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.1);
  }
  .floor-bar.single {
    padding: 4px 10px 4px 8px;
    gap: 5px;
    font-size: 0.72rem;
    font-weight: 600;
    color: var(--dlc-muted);
  }
  .floor-bar ha-icon {
    --mdc-icon-size: 14px;
    color: var(--dlc-muted);
    margin-left: 4px;
    flex-shrink: 0;
  }
  .floor-bar.single ha-icon {
    margin-left: 0;
  }
  .floor-btn {
    padding: 4px 9px;
    border-radius: 999px;
    font-size: 0.72rem;
    font-weight: 600;
    color: var(--dlc-muted);
    white-space: nowrap;
    transition: background 0.15s ease, color 0.15s ease;
  }
  .floor-btn:not(:disabled):hover {
    color: var(--dlc-text);
    background: rgba(127, 127, 127, 0.16);
  }
  .floor-btn.active {
    background: var(--dlc-accent);
    color: #fff;
  }
  .floor-btn.switching {
    opacity: 0.78;
  }
  .floor-select {
    font: inherit;
    font-size: 0.73rem;
    font-weight: 600;
    color: var(--dlc-text);
    background: transparent;
    border: none;
    padding: 3px 8px 3px 4px;
    border-radius: 999px;
    outline: none;
    cursor: pointer;
  }
  .floor-select option {
    background: var(--dlc-surface);
    color: var(--dlc-text);
  }
  .legend-chip {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 3px 8px;
    border-radius: 999px;
    background: var(--dlc-pill-bg);
    border: 1px solid var(--dlc-border);
    font-size: 0.68rem;
    font-weight: 600;
    color: var(--dlc-text);
  }
  .swatch {
    width: 10px;
    height: 10px;
    border-radius: 3px;
    flex-shrink: 0;
    border: 1px solid rgba(127, 127, 127, 0.4);
  }
  .swatch.wood {
    background: repeating-linear-gradient(0deg, #d7a676 0px, #d7a676 3px, #b5804f 3px, #b5804f 4px);
  }
  .swatch.tile {
    background:
      linear-gradient(90deg, rgba(80,95,115,0.45) 1px, transparent 1px) 0 0 / 5px 5px,
      linear-gradient(0deg, rgba(80,95,115,0.45) 1px, #cbd5e1 1px) 0 0 / 5px 5px;
  }
  .swatch.carpet {
    background: radial-gradient(circle, #64748b 1px, #cbd5e1 1px) 0 0 / 4px 4px;
  }
  .swatch.path {
    height: 3px;
    border-radius: 999px;
    border: none;
    background: #0ea5e9;
  }
  .swatch.obstacle {
    border-radius: 999px;
    border: 1.5px solid #fff;
    background: #d97706;
  }

  @keyframes dlc-ring {
    0% { transform: scale(0.8); opacity: 0.9; }
    100% { transform: scale(1.9); opacity: 0; }
  }
  @keyframes dlc-svg-pulse {
    0% { transform: scale(0.85); opacity: 0.72; }
    100% { transform: scale(1.85); opacity: 0; }
  }

  .map-stage {
    position: relative;
    flex: 1 1 auto;
    width: 100%;
    min-height: 290px;
    padding: 10px 14px;
    box-sizing: border-box;
    display: flex;
    align-items: center;
    justify-content: center;
    touch-action: none;
    overflow: hidden;
  }
  .map-viewport {
    position: relative;
    transform-origin: center center;
    flex-shrink: 0;
  }
  canvas.floor-canvas {
    display: block;
    width: 100%;
    height: 100%;
    image-rendering: auto;
  }
  svg.map-overlay {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    overflow: visible;
    pointer-events: none;
  }
  svg.map-overlay .robot-pulse {
    animation: dlc-svg-pulse 1.9s ease-out infinite;
  }
  .map-empty {
    padding: 24px;
    text-align: center;
    font-size: 0.84rem;
    color: var(--dlc-muted);
  }

  .map-bottom {
    margin: 4px 10px 10px 10px;
    z-index: 2;
    flex-shrink: 0;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 7px 10px;
    border-radius: 11px;
    background: var(--dlc-pill-bg);
    border: 1px solid var(--dlc-border);
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.12);
    flex-wrap: wrap;
  }
  .map-hint {
    font-size: 0.77rem;
    color: var(--dlc-muted);
    font-weight: 550;
  }
  .map-bar-actions {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    margin-left: auto;
    flex-wrap: wrap;
  }
  .rep-group {
    display: inline-flex;
    border-radius: 8px;
    background: rgba(127, 127, 127, 0.14);
    padding: 2px;
    gap: 2px;
  }
  .rep-btn {
    padding: 4px 7px;
    border-radius: 6px;
    font-size: 0.72rem;
    font-weight: 650;
    color: var(--dlc-muted);
  }
  .rep-btn.active {
    background: var(--dlc-surface);
    color: var(--dlc-accent);
    box-shadow: 0 1px 2px rgba(0, 0, 0, 0.14);
  }
  .action-pill {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 6px 12px;
    border-radius: 8px;
    font-size: 0.77rem;
    font-weight: 650;
    background: var(--dlc-accent);
    color: #fff;
  }
  .action-pill.ghost {
    background: rgba(127, 127, 127, 0.16);
    color: var(--dlc-text);
  }
  .action-pill ha-icon { --mdc-icon-size: 15px; color: currentColor; }

  .toast {
    position: absolute;
    top: 10px;
    left: 50%;
    transform: translateX(-50%);
    z-index: 4;
    padding: 5px 12px;
    border-radius: 999px;
    background: rgba(15, 23, 42, 0.9);
    border: 1px solid rgba(255, 255, 255, 0.18);
    color: #fff;
    font-size: 0.75rem;
    font-weight: 550;
    white-space: nowrap;
    pointer-events: none;
    opacity: 0;
    transition: opacity 0.2s ease;
  }
  .toast.show { opacity: 1; }
`;

// ---------------------------------------------------------------------------
// Custom Card Component
// ---------------------------------------------------------------------------

class DreameLocalCard extends HTMLElement {
  static getConfigElement() {
    return document.createElement("dreame-local-card-editor");
  }

  static getStubConfig(hass) {
    const prefix = derivePrefix({}, hass);
    return {
      entity: `vacuum.${prefix}`,
    };
  }

  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this._hass = null;
    this._ids = null;
    this._lastSig = "";

    // Interactive map UI state
    this._mapMode = "rooms"; // "rooms" | "zone" | "goto"
    this._selectedRooms = []; // ordered room_ids
    this._zones = []; // [{px:[x0,y0,x1,y1], mm:[x0,y0,x1,y1]}]
    this._dragZone = null; // {start:{x,y}, cur:{x,y}}
    this._pinTarget = null; // {px:{x,y}, mm:{x,y}}
    this._repeats = 1;
    this._hoverRoom = 0;
    this._showPath = true;
    this._pendingMapId = null;

    // Live position breadcrumb trail & cached path (prevents path flicker across partial updates)
    this._liveTrail = []; // [{x, y}] in robot mm
    this._cachedPath = [];
    this._cachedPathMapId = null;
    this._renderedObstacles = [];
    this._wasActiveTask = false;

    // Zoom & pan
    this._zoom = 1;
    this._panX = 0;
    this._panY = 0;
    this._panDrag = null;

    // Decoded map cache
    this._mapKey = "";
    this._mapLoadingKey = "";
    this._mapData = null; // {rgba, width, height, grid, crop, rooms, carpetMask}
    this._affine = null;
    this._toastTimer = null;

    // Fine-grained 1..32 wetness slider interaction guard & optimistic hold
    this._draggingWetness = false;
    this._pendingLeftRender = false;
    this._optimisticWetness = null;

    // In-flight user commands waiting for robot confirmation over MQTT
    this._pendingOps = new Map();
  }

  setConfig(config) {
    if (!config) throw new Error("Invalid configuration");
    this._config = config;
    if (typeof config.show_path === "boolean") {
      this._showPath = config.show_path;
    }
    this._lastSig = "";
    this._mapKey = ""; // re-apply floor_overrides if changed
    this._ensureDom();
    if (this._hass) {
      this._ids = entityIdsFor(derivePrefix(this._config, this._hass));
      this._renderLeftPanel();
      this._syncMapEntity();
    }
  }

  getCardSize() {
    return 7;
  }

  set hass(hass) {
    this._hass = hass;
    this._ensureDom();
    this._ids = entityIdsFor(derivePrefix(this._config, hass));

    const clearedPending = this._prunePending();
    const sig = this._computeStateSignature(hass);
    if (sig !== this._lastSig || clearedPending) {
      this._lastSig = sig;
      this._updateLiveTrail();
      this._renderLeftPanel();
      this._syncMapEntity();
    }
  }

  _setPending(key, spec) {
    const prev = this._pendingOps.get(key);
    if (prev?.timer) clearTimeout(prev.timer);
    const timeoutMs = spec.timeoutMs || 10000;
    const timer = setTimeout(() => {
      this._pendingOps.delete(key);
      this._refreshPendingUi();
    }, timeoutMs);
    this._pendingOps.set(key, {
      ...spec,
      startedAt: Date.now(),
      timer,
    });
    this._refreshPendingUi();
  }

  _clearPending(key) {
    const prev = this._pendingOps.get(key);
    if (!prev) return;
    if (prev.timer) clearTimeout(prev.timer);
    this._pendingOps.delete(key);
  }

  _prunePending() {
    if (!this._pendingOps.size || !this._hass || !this._ids) return false;
    let changed = false;
    for (const [key, entry] of this._pendingOps.entries()) {
      let done = false;
      try {
        done = Boolean(entry.check && entry.check());
      } catch (_err) {
        done = false;
      }
      if (done) {
        if (entry.timer) clearTimeout(entry.timer);
        this._pendingOps.delete(key);
        changed = true;
      }
    }
    return changed;
  }

  _latestPending() {
    let latest = null;
    for (const entry of this._pendingOps.values()) {
      if (!latest || entry.startedAt >= latest.startedAt) latest = entry;
    }
    return latest;
  }

  _refreshPendingUi() {
    this._renderLeftPanel();
    this._renderMapHud();
    this._renderMapBars();
  }

  _st(eid) {
    return this._hass?.states?.[eid] || null;
  }

  _val(eid) {
    const s = this._st(eid);
    if (!s || s.state === "unavailable" || s.state === "unknown") return null;
    return s.state;
  }

  _isAvail(eid) {
    const s = this._st(eid);
    return Boolean(s && s.state !== "unavailable");
  }

  _computeStateSignature(hass) {
    if (!hass || !this._ids) return "";
    const parts = [`title:${resolveRobotName(this._config, hass, this._ids)}`];
    for (const key of Object.keys(this._ids)) {
      if (key === "prefix") continue;
      const eid = this._ids[key];
      const st = hass.states[eid];
      if (!st) {
        parts.push(`${key}:-`);
      } else if (key === "map" || key === "vacuum" || key === "error" || key === "problem") {
        parts.push(`${key}:${st.state}:${st.last_updated}:${JSON.stringify(st.attributes)}`);
      } else if (key === "humidity") {
        parts.push(`${key}:${st.state}:${st.attributes?.value ?? ""}`);
      } else {
        parts.push(`${key}:${st.state}`);
      }
    }
    return parts.join("|");
  }

  _isTaskSessionActive() {
    if (!this._hass || !this._ids) return false;
    const vacState = this._st(this._ids.vacuum)?.state || "unavailable";
    const baseSt = this._val(this._ids.baseStatus) || "idle";
    return (
      vacState === "cleaning" ||
      vacState === "returning" ||
      vacState === "paused" ||
      baseSt === "washing" ||
      baseSt === "clean_add_water" ||
      baseSt === "paused"
    );
  }

  _effectivePath(camAttrs) {
    if (Array.isArray(camAttrs?.path) && camAttrs.path.length > 0) {
      return camAttrs.path;
    }
    if (
      this._isTaskSessionActive() &&
      this._cachedPath.length > 0 &&
      (this._cachedPathMapId === null || camAttrs?.map_id === this._cachedPathMapId)
    ) {
      return this._cachedPath;
    }
    return [];
  }

  _updateLiveTrail() {
    if (!this._hass || !this._ids) return;
    const camAttrs = this._st(this._ids.map)?.attributes;
    const mapId = camAttrs?.map_id ?? null;
    if (mapId !== null && this._cachedPathMapId !== null && mapId !== this._cachedPathMapId) {
      this._cachedPath = [];
      this._liveTrail = [];
    }
    const active = this._isTaskSessionActive();
    if (active && !this._wasActiveTask) {
      this._liveTrail = [];
      if (!Array.isArray(camAttrs?.path) || camAttrs.path.length === 0) {
        this._cachedPath = [];
      }
    }
    this._wasActiveTask = active;
    if (Array.isArray(camAttrs?.path) && camAttrs.path.length > 0) {
      this._cachedPath = camAttrs.path;
      this._cachedPathMapId = mapId;
    }
    if (!active) return;

    const vp = camAttrs?.vacuum_position;
    if (vp && typeof vp.x === "number" && typeof vp.y === "number") {
      const last = this._liveTrail[this._liveTrail.length - 1];
      if (!last || Math.hypot(vp.x - last.x, vp.y - last.y) >= 40) {
        this._liveTrail.push({ x: vp.x, y: vp.y });
        if (this._liveTrail.length > LIVE_TRAIL_MAX) {
          this._liveTrail.splice(0, this._liveTrail.length - LIVE_TRAIL_MAX);
        }
      }
    }
  }

  _getStatusSnapshot() {
    const ids = this._ids;
    if (!ids || !this._hass) return describeRobotMapStatus({});
    const vac = this._st(ids.vacuum);
    const vacState = vac?.state || "unavailable";
    const vacAttrs = vac?.attributes || {};
    const rawState = this._val(ids.state) || vacAttrs.vacuum_state || vacState;
    const baseStatus = this._val(ids.baseStatus) || "idle";
    const emptyStatus = this._val(ids.autoEmptyStatus) || "idle";
    const currentRoom = this._val(ids.currentRoom);
    const battery = this._val(ids.battery);
    const area = this._val(ids.cleanArea);
    const duration = this._val(ids.cleanTime);
    const progress = this._val(ids.progress);
    const dryProg = this._val(ids.dryingProgress);
    const dryLeft = this._val(ids.dryingLeft);
    const errSt = this._st(ids.error);
    const hasErr =
      errSt &&
      errSt.state &&
      errSt.state !== "no_error" &&
      errSt.state !== "unavailable" &&
      errSt.state !== "unknown";
    const errorDesc = hasErr ? errSt.attributes?.description || prettyKey(errSt.state) : null;

    return describeRobotMapStatus({
      vacState,
      rawState,
      baseStatus,
      emptyStatus,
      currentRoom,
      battery,
      area,
      duration,
      progress,
      dryProg,
      dryLeft,
      errorDesc,
    });
  }

  _ensureDom() {
    if (this._domReady) return;
    this._domReady = true;
    this.shadowRoot.innerHTML = `
      <style>${STYLES}</style>
      <ha-card>
        <div class="shell">
          <div class="left-col" id="left-col"></div>
          <div class="right-col">
            <div class="map-box" id="map-box">
              <div class="map-header">
                <div class="map-top" id="map-top"></div>
                <div class="map-hud" id="map-hud"></div>
              </div>
              <div class="map-stage" id="map-stage">
                <div class="toast" id="toast"></div>
                <div class="map-empty" id="map-empty">Waiting for saved map…</div>
                <div class="map-viewport" id="map-viewport" style="display:none;">
                  <canvas class="floor-canvas" id="floor-canvas"></canvas>
                  <svg class="map-overlay" id="map-overlay"></svg>
                </div>
              </div>
              <div class="map-bottom" id="map-bottom"></div>
            </div>
          </div>
        </div>
      </ha-card>
    `;

    this._leftEl = this.shadowRoot.getElementById("left-col");
    this._mapTopEl = this.shadowRoot.getElementById("map-top");
    this._mapHudEl = this.shadowRoot.getElementById("map-hud");
    this._mapBottomEl = this.shadowRoot.getElementById("map-bottom");
    this._mapStageEl = this.shadowRoot.getElementById("map-stage");
    this._mapViewportEl = this.shadowRoot.getElementById("map-viewport");
    this._mapEmptyEl = this.shadowRoot.getElementById("map-empty");
    this._canvasEl = this.shadowRoot.getElementById("floor-canvas");
    this._svgEl = this.shadowRoot.getElementById("map-overlay");
    this._toastEl = this.shadowRoot.getElementById("toast");

    this._leftEl.addEventListener("click", (e) => this._onLeftClick(e));
    this._leftEl.addEventListener("pointerdown", (e) => {
      if (e.target?.id === "dlc-wet-slider") this._draggingWetness = true;
    });
    this._leftEl.addEventListener("input", (e) => {
      if (e.target?.id === "dlc-wet-slider") {
        this._draggingWetness = true;
        this._previewWetnessUi(Number(e.target.value));
      }
    });
    this._leftEl.addEventListener("change", (e) => {
      if (e.target?.id === "dlc-wet-slider") {
        const next = Number(e.target.value);
        this._draggingWetness = false;
        this._commitWetness(next);
        if (this._pendingLeftRender) {
          this._pendingLeftRender = false;
          this._renderLeftPanel();
        }
      }
    });
    this._leftEl.addEventListener("pointercancel", () => {
      if (this._draggingWetness) {
        this._draggingWetness = false;
        if (this._pendingLeftRender) {
          this._pendingLeftRender = false;
          this._renderLeftPanel();
        }
      }
    });
    this._mapTopEl.addEventListener("click", (e) => this._onMapBarClick(e));
    this._mapHudEl.addEventListener("click", (e) => this._onMapBarClick(e));
    this._mapHudEl.addEventListener("change", (e) => this._onFloorSelectChange(e));
    this._mapBottomEl.addEventListener("click", (e) => this._onMapBarClick(e));
    this._bindMapPointerEvents();
    if (typeof ResizeObserver !== "undefined") {
      this._resizeObs = new ResizeObserver(() => this._fitViewport());
      this._resizeObs.observe(this._mapStageEl);
    }
    this._renderMapBars();
  }

  _fitViewport() {
    if (!this._mapData || !this._mapStageEl || !this._mapViewportEl) return;
    const { w, h } = this._mapData.crop;
    if (!w || !h) return;
    const cs = getComputedStyle(this._mapStageEl);
    const availW = Math.max(120, this._mapStageEl.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight));
    const availH = Math.max(120, this._mapStageEl.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom));
    const scale = Math.min(availW / w, availH / h);
    this._mapViewportEl.style.width = `${Math.round(w * scale)}px`;
    this._mapViewportEl.style.height = `${Math.round(h * scale)}px`;
  }

  _toast(msg) {
    if (!this._toastEl) return;
    this._toastEl.textContent = msg;
    this._toastEl.classList.add("show");
    clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => this._toastEl.classList.remove("show"), 2200);
  }

  // -------------------------------------------------------------------------
  // Service calls
  // -------------------------------------------------------------------------

  _call(domain, service, data) {
    if (!this._hass) return;
    this._hass.callService(domain, service, data);
  }

  _press(eid, label) {
    if (!this._isAvail(eid)) return;
    this._call("button", "press", { entity_id: eid });
    if (label) this._toast(label);
  }

  _selectLabelFor(eid) {
    if (!this._ids) return "Setting";
    const ids = this._ids;
    if (eid === ids.suction) return "Vacuum Strength";
    if (eid === ids.cleaningMode) return "Mode";
    if (eid === ids.cleangenius) return "CleanGenius";
    if (eid === ids.humidity) return "Mop Humidity";
    if (eid === ids.mopTemp) return "Mop Temp";
    if (eid === ids.route) return "Route";
    return "Setting";
  }

  _selectOption(eid, option) {
    if (!this._isAvail(eid)) return;
    const rawCur = this._val(eid);
    const normCur = rawCur === "silent" ? "quiet" : rawCur;
    this._call("select", "select_option", { entity_id: eid, option });
    if (normCur !== option) {
      this._setPending(`select:${eid}`, {
        label: `${this._selectLabelFor(eid)} → ${prettyKey(option)}`,
        targetVal: option,
        check: () => {
          const v = this._val(eid);
          return (v === "silent" ? "quiet" : v) === option;
        },
      });
    }
  }

  _setNumber(eid, value) {
    if (!this._isAvail(eid)) return;
    this._call("number", "set_value", { entity_id: eid, value });
  }

  _currentWetnessLevel(ids, humidityVal) {
    const rawEntityVal = Number(this._val(ids.wetness));
    const attrVal = Number(this._st(ids.humidity)?.attributes?.value);
    const live = Number.isFinite(rawEntityVal) && rawEntityVal >= 1
      ? rawEntityVal
      : Number.isFinite(attrVal) && attrVal >= 1
      ? attrVal
      : NaN;

    if (this._optimisticWetness) {
      if (live === this._optimisticWetness.value || Date.now() >= this._optimisticWetness.until) {
        this._optimisticWetness = null;
      } else {
        return this._optimisticWetness.value;
      }
    }
    return describeWetnessLevel(live, humidityVal).level;
  }

  _previewWetnessUi(rawLevel) {
    if (!this._leftEl) return;
    const info = describeWetnessLevel(rawLevel);
    const pct = `${(((info.level - 1) / 31) * 100).toFixed(1)}%`;
    const slider = this._leftEl.querySelector("#dlc-wet-slider");
    if (slider) {
      slider.value = String(info.level);
      slider.style.setProperty("--wet-pct", pct);
    }
    const readout = this._leftEl.querySelector("#dlc-wet-readout");
    if (readout) readout.textContent = info.summary;
    const decBtn = this._leftEl.querySelector('button[data-wet-step="-1"]');
    const incBtn = this._leftEl.querySelector('button[data-wet-step="1"]');
    if (decBtn) decBtn.disabled = info.level <= 1;
    if (incBtn) incBtn.disabled = info.level >= 32;
    this._leftEl.querySelectorAll("button[data-wet-val]").forEach((b) => {
      const presetLv = Number(b.dataset.wetVal);
      const presetBand = describeWetnessLevel(presetLv).band;
      b.classList.toggle("active", presetBand === info.band);
      b.classList.toggle("exact", presetLv === info.level);
    });
  }

  _commitWetness(rawLevel) {
    if (!this._ids) return;
    const ids = this._ids;
    if (!this._isAvail(ids.wetness)) return;
    const info = describeWetnessLevel(rawLevel);
    const curEntity = Number(this._val(ids.wetness));
    const curAttr = Number(this._st(ids.humidity)?.attributes?.value);
    const live = Number.isFinite(curEntity) && curEntity >= 1 ? curEntity : curAttr;
    this._optimisticWetness = { value: info.level, until: Date.now() + 10000 };
    this._previewWetnessUi(info.level);
    this._setNumber(ids.wetness, info.level);
    if (live !== info.level) {
      this._setPending("wetness", {
        label: `Mop Humidity → ${info.summary}`,
        targetVal: info.level,
        check: () => {
          const eVal = Number(this._val(ids.wetness));
          const aVal = Number(this._st(ids.humidity)?.attributes?.value);
          return eVal === info.level || aVal === info.level;
        },
      });
    }
  }

  _sendVacCommand(command, params) {
    const payload = { entity_id: this._ids.vacuum, command };
    if (params !== undefined) payload.params = params;
    this._call("vacuum", "send_command", payload);
  }

  // -------------------------------------------------------------------------
  // Left Panel Rendering (Status, Transport, Base Station, Cleaning Settings)
  // -------------------------------------------------------------------------

  _renderLeftPanel() {
    if (!this._leftEl || !this._hass || !this._ids) return;
    if (this._draggingWetness) {
      this._pendingLeftRender = true;
      return;
    }
    const ids = this._ids;
    const vac = this._st(ids.vacuum);
    const vacState = vac?.state || "unavailable";
    const vacAttrs = vac?.attributes || {};
    const rawState = this._val(ids.state) || vacAttrs.vacuum_state || vacState;
    const baseStatus = this._val(ids.baseStatus) || "idle";
    const battery = this._val(ids.battery);
    const charging = this._val(ids.charging);
    const currentRoom = this._val(ids.currentRoom);

    const title = resolveRobotName(this._config, this._hass, ids);

    const isWashing = baseStatus === "washing" || baseStatus === "clean_add_water" || rawState === "washing";
    const isWashPaused = baseStatus === "paused" || rawState === "washing_paused";
    const isDrying = baseStatus === "drying" || rawState === "drying";
    const isCleaning = vacState === "cleaning" && !isWashing;
    const isPaused = vacState === "paused" && !isWashPaused;
    const isReturning = vacState === "returning";
    const isError = vacState === "error" || rawState === "error";

    let statusDotClass = "";
    if (isError) statusDotClass = "err";
    else if (isCleaning || isWashing || isReturning) statusDotClass = "busy";
    else if (isPaused || isWashPaused) statusDotClass = "warn";

    let batIcon = "mdi:battery";
    const batNum = Number(battery);
    if (charging === "charging") batIcon = "mdi:battery-charging";
    else if (!Number.isNaN(batNum)) {
      if (batNum >= 95) batIcon = "mdi:battery";
      else if (batNum >= 15) batIcon = `mdi:battery-${Math.floor(batNum / 10) * 10}`;
      else batIcon = "mdi:battery-alert";
    }

    // Problem / Error banner
    const errSt = this._st(ids.error);
    const probSt = this._st(ids.problem);
    let alertHtml = "";
    const hasErr = errSt && errSt.state && errSt.state !== "no_error" && errSt.state !== "unavailable" && errSt.state !== "unknown";
    const hasProb = probSt && probSt.state === "on";
    if (hasErr || hasProb) {
      const desc =
        (hasErr && (errSt.attributes?.description || prettyKey(errSt.state))) ||
        prettyKey(probSt?.attributes?.code || probSt?.attributes?.type || "Check station");
      const warnOnly = !hasErr && probSt?.attributes?.type !== "error";
      const canClear = this._isAvail(ids.clearWarningBtn);
      alertHtml = `
        <div class="alert ${warnOnly ? "warn" : ""}">
          <div class="alert-msg">
            <ha-icon icon="mdi:alert-circle-outline"></ha-icon>
            <span>${escapeHtml(desc)}</span>
          </div>
          ${canClear ? `<button class="link-btn" data-act="clear-warning">Dismiss</button>` : ""}
        </div>
      `;
    }

    // Active cleaning telemetry
    const area = this._val(ids.cleanArea);
    const duration = this._val(ids.cleanTime);
    const prog = this._val(ids.progress);
    const showTele = isCleaning || isPaused || isReturning || prog !== null;
    const skipAvail = Boolean(vacAttrs.skip_area_available) && this._isAvail(ids.skipAreaBtn);
    const teleHtml = showTele
      ? `
        <div class="telemetry">
          <div class="tele-row">
            <div class="tele-stats">
              ${area !== null ? `<div>${escapeHtml(area)} <span>m²</span></div>` : ""}
              ${duration !== null ? `<div>${escapeHtml(duration)} <span>min</span></div>` : ""}
              ${prog !== null ? `<div>${escapeHtml(prog)}<span>%</span></div>` : ""}
            </div>
            ${skipAvail ? `<button class="link-btn" data-act="skip-room">Skip Room →</button>` : ""}
          </div>
          ${prog !== null ? `<div class="prog-track"><div class="prog-fill" style="width:${Math.max(0, Math.min(100, Number(prog) || 0))}%"></div></div>` : ""}
        </div>
      `
      : "";

    // Transport bar
    const vacOnline = vac && vacState !== "unavailable";
    const startLabel = isPaused || isWashPaused ? "Resume" : "Clean All";
    const hasPend = (k) => this._pendingOps.has(k);
    const tIcon = (act, icon) =>
      hasPend(`act:${act}`) ? `<span class="spin-ring sm"></span>` : `<ha-icon icon="${icon}"></ha-icon>`;
    const transportHtml = `
      <div class="transport">
        <button class="t-btn ${!isCleaning ? "primary" : ""} ${hasPend("act:vac-start") ? "is-pending" : ""}" data-act="vac-start" ${!vacOnline || isCleaning ? "disabled" : ""}>
          ${tIcon("vac-start", "mdi:play")}
          <span>${startLabel}</span>
        </button>
        <button class="t-btn ${hasPend("act:vac-pause") ? "is-pending" : ""}" data-act="vac-pause" ${!vacOnline || (!isCleaning && !isWashing && !isReturning) ? "disabled" : ""}>
          ${tIcon("vac-pause", "mdi:pause")}
          <span>Pause</span>
        </button>
        <button class="t-btn ${hasPend("act:vac-stop") ? "is-pending" : ""}" data-act="vac-stop" ${!vacOnline || (vacState === "docked" && !isWashing && !isWashPaused && !isDrying) ? "disabled" : ""}>
          ${tIcon("vac-stop", "mdi:stop")}
          <span>Stop</span>
        </button>
        <button class="t-btn ${hasPend("act:vac-dock") ? "is-pending" : ""}" data-act="vac-dock" ${!vacOnline || vacState === "docked" || isReturning ? "disabled" : ""}>
          ${tIcon("vac-dock", "mdi:home-import-outline")}
          <span>Dock</span>
        </button>
        <button class="t-btn ${hasPend("act:vac-locate") ? "is-pending" : ""}" data-act="vac-locate" ${!vacOnline ? "disabled" : ""}>
          ${tIcon("vac-locate", "mdi:map-marker-radius")}
          <span>Locate</span>
        </button>
      </div>
    `;

    // Base station section (Docked Mop Washing, Drying, Auto-Empty, Tank Health)
    const selfCleanAvail = this._isAvail(ids.selfCleanBtn);
    const dryingAvail = this._isAvail(ids.manualDryingBtn);
    const emptyAvail = this._isAvail(ids.autoEmptyBtn);
    const dryProg = this._val(ids.dryingProgress);
    const dryLeft = this._val(ids.dryingLeft);
    const emptyStatus = this._val(ids.autoEmptyStatus);

    let washControlsHtml = "";
    if (isWashing) {
      washControlsHtml = `
        <button class="s-btn highlight ${hasPend("act:self-clean") ? "is-pending" : ""}" data-act="self-clean" ${!selfCleanAvail ? "disabled" : ""}>
          ${tIcon("self-clean", "mdi:pause-circle-outline")}
          <span>Pause Wash</span>
        </button>
        <button class="s-btn stop-wash ${hasPend("act:vac-stop") ? "is-pending" : ""}" data-act="vac-stop" ${!vacOnline ? "disabled" : ""}>
          ${tIcon("vac-stop", "mdi:stop-circle-outline")}
          <span>Stop Wash</span>
        </button>
      `;
    } else if (isWashPaused) {
      washControlsHtml = `
        <button class="s-btn highlight ${hasPend("act:self-clean") ? "is-pending" : ""}" data-act="self-clean" ${!selfCleanAvail ? "disabled" : ""}>
          ${tIcon("self-clean", "mdi:play-circle-outline")}
          <span>Resume Wash</span>
        </button>
        <button class="s-btn stop-wash ${hasPend("act:vac-stop") ? "is-pending" : ""}" data-act="vac-stop" ${!vacOnline ? "disabled" : ""}>
          ${tIcon("vac-stop", "mdi:stop-circle-outline")}
          <span>Stop Wash</span>
        </button>
      `;
    } else {
      washControlsHtml = `
        <button class="s-btn ${hasPend("act:self-clean") ? "is-pending" : ""}" data-act="self-clean" ${!selfCleanAvail ? "disabled" : ""}>
          ${tIcon("self-clean", "mdi:water-sync")}
          <span>Wash Mops</span>
        </button>
      `;
    }

    const dryLabel = isDrying
      ? `Stop Dry${dryLeft !== null ? ` (${dryLeft}m)` : dryProg !== null ? ` (${dryProg}%)` : ""}`
      : "Dry Mops";

    const tankChip = (label, val, okValues) => {
      if (val === null) return "";
      const ok = okValues.includes(val);
      return `<div class="tank-chip ${ok ? "" : "bad"}" title="${escapeHtml(label)}: ${escapeHtml(prettyKey(val))}">
        <span class="tank-dot"></span><span>${escapeHtml(label)}</span>
      </div>`;
    };
    const tanksHtml = [
      tankChip("Clean", this._val(ids.cleanTank), ["installed"]),
      tankChip("Dirty", this._val(ids.dirtyTank), ["installed"]),
      tankChip("Bag", this._val(ids.dustBag), ["installed"]),
      tankChip("Soap", this._val(ids.detergent), ["installed", "disabled"]),
    ].filter(Boolean).join("");

    let stationBadge = prettyKey(baseStatus);
    if (emptyStatus === "active") stationBadge = "Auto-Emptying";
    else if (isDrying && dryProg !== null) stationBadge = `Drying ${dryProg}%`;

    const stationHtml = `
      <div class="panel">
        <div class="panel-head">
          <span class="panel-title">Base Station</span>
          <span class="badge ${isWashing || isDrying || emptyStatus === "active" ? "active" : ""}">${escapeHtml(stationBadge)}</span>
        </div>
        <div class="station-actions">
          ${washControlsHtml}
          <button class="s-btn ${isDrying ? "highlight" : ""} ${hasPend("act:manual-drying") ? "is-pending" : ""}" data-act="manual-drying" ${!dryingAvail ? "disabled" : ""}>
            ${tIcon("manual-drying", isDrying ? "mdi:fan-off" : "mdi:hair-dryer-outline")}
            <span>${escapeHtml(dryLabel)}</span>
          </button>
          <button class="s-btn ${hasPend("act:auto-empty") ? "is-pending" : ""}" data-act="auto-empty" ${!emptyAvail ? "disabled" : ""}>
            ${tIcon("auto-empty", "mdi:delete-empty-outline")}
            <span>Empty</span>
          </button>
        </div>
        ${tanksHtml ? `<div class="tanks">${tanksHtml}</div>` : ""}
      </div>
    `;

    // Cleaning settings section (CleanGenius, Mode, Vacuum Strength, Mop Humidity, Temp & Route)
    const geniusVal = this._val(ids.cleangenius) || (vacAttrs.cleangenius ? vacAttrs.cleangenius.toLowerCase().replace(/\s+/g, "_") : null);
    const geniusAvail = this._isAvail(ids.cleangenius);
    const geniusActive = geniusVal && geniusVal !== "off";

    const readSelectOrAttr = (eid, attrKey) => {
      const v = this._val(eid);
      if (v) return v === "silent" ? "quiet" : v;
      const fallback = vacAttrs[attrKey];
      const norm = typeof fallback === "string" ? fallback.toLowerCase().replace(/\s+/g, "_") : null;
      return norm === "silent" ? "quiet" : norm;
    };

    const modeVal = readSelectOrAttr(ids.cleaningMode, "cleaning_mode");
    const suctionVal = readSelectOrAttr(ids.suction, "suction_level");
    const humidityVal = readSelectOrAttr(ids.humidity, "mop_pad_humidity");
    const tempVal = readSelectOrAttr(ids.mopTemp, "mop_temperature");
    const routeVal = readSelectOrAttr(ids.route, "cleaning_route");

    const modeAvail = this._isAvail(ids.cleaningMode);
    const suctionAvail = this._isAvail(ids.suction);
    const humidityAvail = this._isAvail(ids.humidity);
    const wetnessExists = Boolean(this._st(ids.wetness));
    const wetnessAvail = this._isAvail(ids.wetness);
    const wetInfo = describeWetnessLevel(this._currentWetnessLevel(ids, humidityVal), humidityVal);
    const wetPct = (((wetInfo.level - 1) / 31) * 100).toFixed(1);
    const wetPending = this._pendingOps.get("wetness");
    const tempExists = Boolean(this._st(ids.mopTemp));
    const routeExists = Boolean(this._st(ids.route));
    const tempAvail = this._isAvail(ids.mopTemp);
    const routeAvail = this._isAvail(ids.route);

    const renderCtrlStatus = (eid, current) => {
      const pend = this._pendingOps.get(`select:${eid}`);
      if (pend) {
        return `<span class="ctrl-pending"><span class="spin-ring sm"></span>${escapeHtml(prettyKey(pend.targetVal))}…</span>`;
      }
      return `<span>${escapeHtml(prettyKey(current))}</span>`;
    };

    const renderSeg = (eid, opts, current, avail, wrap2 = false) => {
      const pend = this._pendingOps.get(`select:${eid}`);
      const effKey = pend ? pend.targetVal : current;
      return `
      <div class="seg-row ${wrap2 ? "wrap-2" : ""}">
        ${opts
          .map((o) => {
            const isTargetPend = Boolean(pend && pend.targetVal === o.key);
            return `
          <button class="seg-btn ${effKey === o.key ? "active" : ""} ${isTargetPend ? "is-pending" : ""}"
                  data-select="${escapeHtml(eid)}"
                  data-opt="${escapeHtml(o.key)}"
                  ${!avail ? "disabled" : ""}>
            ${isTargetPend ? `<span class="spin-ring sm"></span>` : o.icon ? `<ha-icon icon="${o.icon}"></ha-icon>` : ""}
            <span>${escapeHtml(o.label)}</span>
          </button>`;
          })
          .join("")}
      </div>
    `;
    };

    const settingsHtml = `
      <div class="panel">
        <div class="panel-head">
          <span class="panel-title">Cleaning Settings</span>
          ${geniusActive ? `<span class="badge active">CleanGenius</span>` : ""}
        </div>

        ${
          this._st(ids.cleangenius)
            ? `<div class="ctrl-group">
                <div class="ctrl-label"><span>CleanGenius</span>${this._pendingOps.has(`select:${ids.cleangenius}`) ? renderCtrlStatus(ids.cleangenius, geniusVal) : ""}</div>
                ${renderSeg(ids.cleangenius, GENIUS_OPTS, geniusVal, geniusAvail)}
              </div>`
            : ""
        }

        ${
          geniusActive
            ? `<div class="genius-note">
                <span>Suction & mop levels are managed by CleanGenius</span>
                ${geniusAvail ? `<button class="link-btn" data-select="${escapeHtml(ids.cleangenius)}" data-opt="off">Customize</button>` : ""}
              </div>`
            : ""
        }

        <div class="ctrl-group ${!modeAvail ? "dimmed" : ""}">
          <div class="ctrl-label"><span>Mode</span>${renderCtrlStatus(ids.cleaningMode, modeVal)}</div>
          ${renderSeg(ids.cleaningMode, MODE_OPTS, modeVal, modeAvail, true)}
        </div>

        <div class="ctrl-group ${!suctionAvail ? "dimmed" : ""}">
          <div class="ctrl-label"><span>Vacuum Strength</span>${renderCtrlStatus(ids.suction, suctionVal)}</div>
          ${renderSeg(ids.suction, SUCTION_OPTS, suctionVal, suctionAvail)}
        </div>

        ${
          wetnessExists
            ? `<div class="ctrl-group ${!wetnessAvail ? "dimmed" : ""}">
                <div class="ctrl-label">
                  <span>Mop Humidity</span>
                  <span id="dlc-wet-readout" class="${wetPending ? "ctrl-pending" : ""}">${
                    wetPending ? `<span class="spin-ring sm"></span>${escapeHtml(wetInfo.summary)}…` : escapeHtml(wetInfo.summary)
                  }</span>
                </div>
                <div class="wet-control">
                  <div class="wet-slider-row">
                    <button class="wet-step-btn" data-wet-step="-1" title="Decrease mop humidity" aria-label="Decrease mop humidity" ${!wetnessAvail || wetInfo.level <= 1 ? "disabled" : ""}>−</button>
                    <input
                      id="dlc-wet-slider"
                      class="wet-slider"
                      type="range"
                      min="1"
                      max="32"
                      step="1"
                      value="${wetInfo.level}"
                      style="--wet-pct: ${wetPct}%;"
                      aria-label="Mop humidity level 1 to 32"
                      ${!wetnessAvail ? "disabled" : ""}
                    />
                    <button class="wet-step-btn" data-wet-step="1" title="Increase mop humidity" aria-label="Increase mop humidity" ${!wetnessAvail || wetInfo.level >= 32 ? "disabled" : ""}>+</button>
                  </div>
                  <div class="seg-row wet-presets">
                    ${WETNESS_PRESETS.map(
                      (p) => `
                      <button class="seg-btn ${wetInfo.band === p.band ? "active" : ""} ${wetInfo.level === p.level ? "exact" : ""} ${wetPending && wetPending.targetVal === p.level ? "is-pending" : ""}"
                              data-wet-val="${p.level}"
                              ${!wetnessAvail ? "disabled" : ""}>
                        ${wetPending && wetPending.targetVal === p.level ? `<span class="spin-ring sm"></span>` : `<ha-icon icon="${p.icon}"></ha-icon>`}
                        <span>${escapeHtml(p.label)}</span>
                      </button>`
                    ).join("")}
                  </div>
                </div>
              </div>`
            : `<div class="ctrl-group ${!humidityAvail ? "dimmed" : ""}">
                <div class="ctrl-label"><span>Mop Humidity</span>${renderCtrlStatus(ids.humidity, humidityVal)}</div>
                ${renderSeg(ids.humidity, HUMIDITY_OPTS, humidityVal, humidityAvail)}
              </div>`
        }

        ${
          tempExists || routeExists
            ? `<div class="${tempExists && routeExists ? "split-2" : ""}">
                ${
                  tempExists
                    ? `<div class="ctrl-group ${!tempAvail ? "dimmed" : ""}">
                        <div class="ctrl-label"><span>Mop Temp</span>${this._pendingOps.has(`select:${ids.mopTemp}`) ? renderCtrlStatus(ids.mopTemp, tempVal) : ""}</div>
                        ${renderSeg(ids.mopTemp, TEMP_OPTS, tempVal, tempAvail)}
                      </div>`
                    : ""
                }
                ${
                  routeExists
                    ? `<div class="ctrl-group ${!routeAvail ? "dimmed" : ""}">
                        <div class="ctrl-label"><span>Route</span>${this._pendingOps.has(`select:${ids.route}`) ? renderCtrlStatus(ids.route, routeVal) : ""}</div>
                        ${renderSeg(ids.route, ROUTE_OPTS, routeVal, routeAvail)}
                      </div>`
                    : ""
                }
              </div>`
            : ""
        }
      </div>
    `;

    const latestPending = this._latestPending();
    const pendingHtml = latestPending
      ? `<div class="pending-bar" role="status" aria-live="polite">
          <span class="spin-ring"></span>
          <span>Waiting for robot: ${escapeHtml(latestPending.label)}</span>
        </div>`
      : "";

    this._leftEl.innerHTML = `
      <div class="header">
        <div class="title-wrap">
          <div class="title">${escapeHtml(title)}</div>
          <div class="subtitle">
            <span class="status-dot ${statusDotClass}"></span>
            <span>${escapeHtml(prettyKey(rawState))}</span>
            ${currentRoom ? `<span>· ${escapeHtml(currentRoom)}</span>` : ""}
          </div>
        </div>
        ${
          battery !== null
            ? `<div class="bat-pill"><ha-icon icon="${batIcon}"></ha-icon><span>${escapeHtml(battery)}%</span></div>`
            : ""
        }
      </div>
      ${pendingHtml}
      ${alertHtml}
      ${teleHtml}
      ${transportHtml}
      ${stationHtml}
      ${settingsHtml}
    `;
  }

  _onLeftClick(e) {
    const btn = e.target.closest("button");
    if (!btn || btn.disabled || !this._ids) return;
    const ids = this._ids;

    if (btn.dataset.select) {
      this._selectOption(btn.dataset.select, btn.dataset.opt);
      return;
    }

    if (btn.dataset.wetVal) {
      this._commitWetness(Number(btn.dataset.wetVal));
      return;
    }

    if (btn.dataset.wetStep) {
      const slider = this._leftEl?.querySelector("#dlc-wet-slider");
      const cur = slider ? Number(slider.value) : this._currentWetnessLevel(ids, null);
      this._commitWetness(cur + Number(btn.dataset.wetStep));
      return;
    }

    switch (btn.dataset.act) {
      case "vac-start": {
        const wasPaused = this._st(ids.vacuum)?.state === "paused" || this._val(ids.baseStatus) === "paused";
        if (!wasPaused) {
          this._liveTrail = [];
          this._cachedPath = [];
        }
        this._call("vacuum", "start", { entity_id: ids.vacuum });
        this._setPending("act:vac-start", {
          label: wasPaused ? "Resuming cleaning…" : "Starting cleaning…",
          check: () => this._st(ids.vacuum)?.state === "cleaning" || this._val(ids.baseStatus) === "washing",
        });
        break;
      }
      case "vac-pause":
        this._call("vacuum", "pause", { entity_id: ids.vacuum });
        this._setPending("act:vac-pause", {
          label: "Pausing…",
          check: () => this._st(ids.vacuum)?.state === "paused" || this._val(ids.baseStatus) === "paused",
        });
        break;
      case "vac-stop":
        this._call("vacuum", "stop", { entity_id: ids.vacuum });
        this._setPending("act:vac-stop", {
          label: "Stopping task…",
          check: () => {
            const s = this._st(ids.vacuum)?.state;
            const b = this._val(ids.baseStatus) || "idle";
            return (s === "idle" || s === "docked" || s === "paused") && b !== "washing" && b !== "clean_add_water" && b !== "drying";
          },
        });
        break;
      case "vac-dock":
        this._call("vacuum", "return_to_base", { entity_id: ids.vacuum });
        this._setPending("act:vac-dock", {
          label: "Returning to dock…",
          check: () => {
            const s = this._st(ids.vacuum)?.state;
            return s === "returning" || s === "docked";
          },
        });
        break;
      case "vac-locate":
        this._call("vacuum", "locate", { entity_id: ids.vacuum });
        this._setPending("act:vac-locate", {
          label: "Playing locate chime…",
          timeoutMs: 2500,
          check: () => false,
        });
        break;
      case "self-clean": {
        const prevBase = this._val(ids.baseStatus) || "idle";
        const prevRaw = this._val(ids.state) || "";
        this._press(ids.selfCleanBtn);
        this._setPending("act:self-clean", {
          label: prevBase === "washing" ? "Pausing mop wash…" : prevBase === "paused" ? "Resuming mop wash…" : "Starting mop wash…",
          check: () => (this._val(ids.baseStatus) || "idle") !== prevBase || (this._val(ids.state) || "") !== prevRaw,
        });
        break;
      }
      case "manual-drying": {
        const prevBase = this._val(ids.baseStatus) || "idle";
        const wasDrying = prevBase === "drying" || this._val(ids.state) === "drying";
        this._press(ids.manualDryingBtn);
        this._setPending("act:manual-drying", {
          label: wasDrying ? "Stopping mop drying…" : "Starting mop drying…",
          check: () => {
            const nowDrying = (this._val(ids.baseStatus) || "idle") === "drying" || this._val(ids.state) === "drying";
            return nowDrying !== wasDrying;
          },
        });
        break;
      }
      case "auto-empty":
        this._press(ids.autoEmptyBtn);
        this._setPending("act:auto-empty", {
          label: "Starting auto-empty…",
          timeoutMs: 7000,
          check: () => this._val(ids.autoEmptyStatus) === "active",
        });
        break;
      case "clear-warning":
        this._press(ids.clearWarningBtn, "Warning cleared");
        this._setPending("act:clear-warning", {
          label: "Clearing warning…",
          timeoutMs: 5000,
          check: () => this._st(ids.problem)?.state !== "on",
        });
        break;
      case "skip-room": {
        const prevRoom = this._val(ids.currentRoom);
        this._press(ids.skipAreaBtn);
        this._setPending("act:skip-room", {
          label: "Skipping current room…",
          timeoutMs: 6000,
          check: () => this._val(ids.currentRoom) !== prevRoom,
        });
        break;
      }
    }
  }

  // -------------------------------------------------------------------------
  // Map Loading, Architectural Floor Shader & Vector Overlay Rendering
  // -------------------------------------------------------------------------

  async _syncMapEntity() {
    if (!this._hass || !this._ids) return;
    const cam = this._st(this._ids.map);
    if (!cam || cam.state === "unavailable" || !cam.attributes?.entity_picture) {
      this._mapViewportEl.style.display = "none";
      this._mapEmptyEl.style.display = "block";
      this._mapEmptyEl.textContent = "Saved map not available yet — start a quick clean or request map.";
      this._renderMapHud();
      this._renderMapBars();
      return;
    }

    const attrs = cam.attributes;
    if (this._pendingMapId !== null && attrs.map_id === this._pendingMapId) {
      this._pendingMapId = null;
    }
    this._affine = buildAffine(attrs.calibration_points);
    const roomsMetaSig = attrs.rooms
      ? Object.keys(attrs.rooms)
          .sort()
          .map((k) => {
            const r = attrs.rooms[k];
            return `${k}:${r?.name ?? ""}:${r?.type ?? ""}:${r?.material ?? ""}:${r?.direction ?? ""}:${r?.hidden ? 1 : 0}`;
          })
          .join(",")
      : "";
    const overridesSig = this._config.floor_overrides ? JSON.stringify(this._config.floor_overrides) : "";
    const key = `${attrs.map_id ?? ""}|${attrs.updated_at ?? ""}|${attrs.entity_picture}|${roomsMetaSig}|${overridesSig}`;

    if (key !== this._mapKey && key !== this._mapLoadingKey) {
      this._mapLoadingKey = key;
      try {
        const bitmap = await this._loadCameraBitmap(attrs.entity_picture);
        const off = document.createElement("canvas");
        off.width = bitmap.width;
        off.height = bitmap.height;
        const octx = off.getContext("2d", { willReadFrequently: true });
        octx.drawImage(bitmap, 0, 0);
        const imgData = octx.getImageData(0, 0, bitmap.width, bitmap.height);
        const seg = segmentRoomsFromRgba(
          imgData.data,
          bitmap.width,
          bitmap.height,
          attrs.rooms,
          this._affine,
          this._config.floor_overrides
        );
        const carpetMask = buildCarpetMask(bitmap.width, bitmap.height, attrs.carpet_grid, this._affine);
        this._mapData = {
          rgba: imgData.data,
          width: bitmap.width,
          height: bitmap.height,
          grid: seg.grid,
          crop: seg.crop,
          rooms: seg.rooms,
          carpetMask,
        };
        this._mapKey = key;
        const validIds = new Set(seg.rooms.map((r) => r.id));
        this._selectedRooms = this._selectedRooms.filter((id) => validIds.has(id));
      } catch (_err) {
        this._mapEmptyEl.style.display = "block";
        this._mapEmptyEl.textContent = "Could not load map image from Home Assistant.";
      } finally {
        this._mapLoadingKey = "";
      }
    } else if (this._mapData && attrs.carpet_grid && !this._mapData.carpetMask) {
      this._mapData.carpetMask = buildCarpetMask(
        this._mapData.width,
        this._mapData.height,
        attrs.carpet_grid,
        this._affine
      );
    }

    if (this._mapData) {
      this._mapEmptyEl.style.display = "none";
      this._mapViewportEl.style.display = "block";
      this._paintFloorCanvas();
      this._renderMapOverlay();
      this._renderMapHud();
      this._renderMapBars();
    }
  }

  async _loadCameraBitmap(url) {
    if (this._hass && typeof this._hass.fetchWithAuth === "function") {
      const resp = await this._hass.fetchWithAuth(url);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const blob = await resp.blob();
      return await createImageBitmap(blob);
    }
    return await new Promise((resolve, reject) => {
      const img = new Image();
      img.crossOrigin = "use-credentials";
      img.onload = () => resolve(img);
      img.onerror = reject;
      img.src = url;
    });
  }

  _isDarkTheme() {
    const cardEl = this.shadowRoot?.querySelector("ha-card") || this;
    if (typeof getComputedStyle === "function") {
      const rgbStr = getComputedStyle(cardEl).backgroundColor || "";
      const m = rgbStr.match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([\d.]+))?\s*\)/i);
      if (m && (m[4] === undefined || parseFloat(m[4]) > 0.2)) {
        const lum = 0.2126 * Number(m[1]) + 0.7152 * Number(m[2]) + 0.0722 * Number(m[3]);
        return lum < 128;
      }
      const bg = getComputedStyle(this).getPropertyValue("--card-background-color").trim();
      if (bg.startsWith("#") && (bg.length === 7 || bg.length === 4)) {
        const hex = bg.length === 4 ? `#${bg[1]}${bg[1]}${bg[2]}${bg[2]}${bg[3]}${bg[3]}` : bg;
        const r = parseInt(hex.slice(1, 3), 16);
        const g = parseInt(hex.slice(3, 5), 16);
        const b = parseInt(hex.slice(5, 7), 16);
        return 0.2126 * r + 0.7152 * g + 0.0722 * b < 128;
      }
    }
    if (this._hass?.themes && typeof this._hass.themes.darkMode === "boolean") {
      return this._hass.themes.darkMode;
    }
    if (typeof window !== "undefined" && typeof window.matchMedia === "function") {
      return window.matchMedia("(prefers-color-scheme: dark)").matches;
    }
    return false;
  }

  _paintFloorCanvas() {
    const md = this._mapData;
    if (!md || !this._canvasEl) return;
    const { crop, grid, width, height, carpetMask } = md;
    const camAttrs = this._st(this._ids.map)?.attributes || {};
    const vacAttrs = this._st(this._ids.vacuum)?.attributes || {};

    const selected = new Set(this._selectedRooms);
    const completed = new Set(camAttrs.completed_segments || vacAttrs.completed_segments || []);
    const activeRoom = vacAttrs.current_segment || 0;
    const dark = this._isDarkTheme();

    const roomById = new Map();
    for (const r of md.rooms) roomById.set(r.id, r);

    if (this._canvasEl.width !== crop.w || this._canvasEl.height !== crop.h) {
      this._canvasEl.width = crop.w;
      this._canvasEl.height = crop.h;
      this._svgEl.setAttribute("viewBox", `0 0 ${crop.w} ${crop.h}`);
    }

    // Physical texture spacing derived from real-world meters via affine calibration
    const ppm = Math.max(18, Math.min(180, this._affine?.pxPerMeter || 80));
    const plankW = Math.max(4, Math.round(ppm * 0.22)); // ~22 cm plank width
    const plankL = Math.max(14, Math.round(ppm * 0.95)); // ~95 cm plank length
    const tileS = Math.max(6, Math.round(ppm * 0.45));   // ~45 cm ceramic tile

    const ctx = this._canvasEl.getContext("2d");
    const out = ctx.createImageData(crop.w, crop.h);
    const dst = out.data;

    const wallRgb = dark ? [216, 224, 236] : [58, 66, 80];
    const floorRgb = dark ? [62, 70, 84] : [216, 221, 228];
    const clamp = (v) => (v < 0 ? 0 : v > 255 ? 255 : v);

    for (let cy = 0; cy < crop.h; cy++) {
      const sy = crop.y + cy;
      const rowOff = sy * width;
      for (let cx = 0; cx < crop.w; cx++) {
        const sx = crop.x + cx;
        const idx = rowOff + sx;
        const cell = grid[idx];
        const o = (cy * crop.w + cx) * 4;

        if (cell === 0) {
          // Soft architectural drop shadow just below/right of exterior walls
          const upWall = sy > 0 && grid[idx - width] === 255;
          const leftWall = sx > 0 && grid[idx - 1] === 255;
          const diagWall = sy > 1 && sx > 1 && grid[(sy - 2) * width + (sx - 2)] !== 0 && grid[idx - width - 1] === 255;
          if (upWall || leftWall || diagWall) {
            dst[o] = 15;
            dst[o + 1] = 23;
            dst[o + 2] = 42;
            dst[o + 3] = dark ? 75 : 36;
          } else {
            dst[o + 3] = 0;
          }
          continue;
        }

        if (cell === 255) {
          dst[o] = wallRgb[0];
          dst[o + 1] = wallRgb[1];
          dst[o + 2] = wallRgb[2];
          dst[o + 3] = 255;
          continue;
        }

        const rm = roomById.get(cell);
        if (cell === 254 || !rm) {
          dst[o] = floorRgb[0];
          dst[o + 1] = floorRgb[1];
          dst[o + 2] = floorRgb[2];
          dst[o + 3] = 225;
          continue;
        }

        const theme = ROOM_THEMES[rm.colorIndex % 4];
        const isSel = this._mapMode === "rooms" && selected.has(cell);
        const isHov = this._mapMode === "rooms" && this._hoverRoom === cell;
        const isDone = completed.has(cell);
        const isCur = activeRoom === cell && this._st(this._ids.vacuum)?.state === "cleaning";

        const base = isSel ? theme.selected : dark ? theme.dark : theme.light;
        let r = base[0];
        let g = base[1];
        let b = base[2];
        let alpha = isSel ? 248 : dark ? 220 : 234;

        if (isDone && !isSel) {
          r = Math.round(r * 0.62 + 34 * 0.38);
          g = Math.round(g * 0.62 + 197 * 0.38);
          b = Math.round(b * 0.62 + 94 * 0.38);
        }

        // Apply floor material texture (Hardwood planks, Ceramic tile grid, or Woven carpet)
        const isPixelCarpet = (carpetMask && carpetMask[idx] === 1) || rm.floorMaterial === "carpet";
        if (isPixelCarpet) {
          const weave = ((sx + sy) & 1) === 0 ? -11 : (((sx * 3 + sy * 5) & 3) === 0 ? 7 : -3);
          r = clamp(r + weave - 6);
          g = clamp(g + weave - 6);
          b = clamp(b + weave - 2);
        } else if (rm.floorMaterial === "wood") {
          // Direction 90 = vertical planks, 0 = horizontal planks
          const across = rm.floorDirection === 90 ? sx : sy;
          const along = rm.floorDirection === 90 ? sy : sx;
          const strip = Math.floor(across / plankW);
          const stagger = (strip & 1) * Math.floor(plankL / 2);
          const plankIdx = Math.floor((along + stagger) / plankL);
          const onLongSeam = across % plankW === 0;
          const onEndJoint = (along + stagger) % plankL === 0;
          // Warm subtle wood tone variation per plank + crisp seam line
          const grainTone = (((strip * 7 + plankIdx * 13) & 3) - 1.5) * 3.5;
          if (onLongSeam || onEndJoint) {
            const groove = dark ? -16 : -19;
            r = clamp(r + groove + 3);
            g = clamp(g + groove);
            b = clamp(b + groove - 4);
          } else {
            r = clamp(r + grainTone + 4);
            g = clamp(g + grainTone);
            b = clamp(b + grainTone - 4);
          }
        } else if (rm.floorMaterial === "tile") {
          const tx = sx % tileS;
          const ty = sy % tileS;
          if (tx === 0 || ty === 0) {
            const grout = dark ? 16 : -16;
            r = clamp(r + grout);
            g = clamp(g + grout);
            b = clamp(b + grout);
          } else if (tx === 1 || ty === 1) {
            const bevel = dark ? -5 : 7;
            r = clamp(r + bevel);
            g = clamp(g + bevel);
            b = clamp(b + bevel);
          }
        }

        // Subtle ambient shadow right next to room walls for architectural depth
        const nearWall =
          (sx > 0 && grid[idx - 1] === 255) ||
          (sx + 1 < width && grid[idx + 1] === 255) ||
          (sy > 0 && grid[idx - width] === 255) ||
          (sy + 1 < height && grid[idx + width] === 255);
        if (nearWall) {
          r = clamp(r - 12);
          g = clamp(g - 12);
          b = clamp(b - 12);
        }

        if (isCur && !isSel) {
          r = clamp(r + 8);
          g = clamp(g + 8);
          b = clamp(b + 10);
          alpha = 248;
        }
        if (isHov && !isSel) {
          r = clamp(r + 16);
          g = clamp(g + 16);
          b = clamp(b + 16);
          alpha = Math.min(255, alpha + 15);
        }

        dst[o] = r;
        dst[o + 1] = g;
        dst[o + 2] = b;
        dst[o + 3] = alpha;
      }
    }

    ctx.putImageData(out, 0, 0);
    this._fitViewport();
    this._applyViewportTransform();
  }

  _applyViewportTransform() {
    if (!this._mapViewportEl) return;
    this._mapViewportEl.style.transform = `translate(${this._panX}px, ${this._panY}px) scale(${this._zoom})`;
  }

  _renderMapHud() {
    if (!this._mapHudEl) return;
    const snap = this._getStatusSnapshot();
    const md = this._mapData;
    const camAttrs = this._st(this._ids.map)?.attributes || {};
    const vacState = this._st(this._ids.vacuum)?.state || "unavailable";
    const taskBusy = vacState === "cleaning" || vacState === "returning" || vacState === "paused";

    const { maps, activeMapId, switching } = normalizeSavedMaps(camAttrs, this._pendingMapId);
    let floorHtml = "";
    if (maps.length > 4) {
      floorHtml = `
        <div class="floor-bar" title="${taskBusy ? "Finish or stop cleaning before switching floors" : "Select active floor"}">
          <ha-icon icon="mdi:layers-outline"></ha-icon>
          <select class="floor-select" data-floor-select="1" ${taskBusy ? "disabled" : ""}>
            ${maps
              .map(
                (m) =>
                  `<option value="${m.map_id}" ${m.map_id === activeMapId ? "selected" : ""}>${escapeHtml(m.name)}</option>`
              )
              .join("")}
          </select>
        </div>
      `;
    } else if (maps.length > 1) {
      floorHtml = `
        <div class="floor-bar" title="${taskBusy ? "Finish or stop cleaning before switching floors" : "Switch active floor"}">
          <ha-icon icon="mdi:layers-outline"></ha-icon>
          ${maps
            .map((m) => {
              const isAct = m.map_id === activeMapId;
              return `<button class="floor-btn ${isAct ? "active" : ""} ${isAct && switching ? "switching" : ""}"
                              data-floor-id="${m.map_id}"
                              data-floor-name="${escapeHtml(m.name)}"
                              ${taskBusy ? "disabled" : ""}>${escapeHtml(m.name)}</button>`;
            })
            .join("")}
        </div>
      `;
    } else if (maps.length === 1) {
      floorHtml = `
        <div class="floor-bar single" title="Active floor">
          <ha-icon icon="mdi:layers-outline"></ha-icon>
          <span>${escapeHtml(maps[0].name)}</span>
        </div>
      `;
    }

    let hasWood = false;
    let hasTile = false;
    let hasCarpet = Boolean(md?.carpetMask) || (Array.isArray(camAttrs.carpets) && camAttrs.carpets.length > 0);
    if (md?.rooms) {
      for (const r of md.rooms) {
        if (r.floorMaterial === "wood") hasWood = true;
        else if (r.floorMaterial === "tile") hasTile = true;
        else if (r.floorMaterial === "carpet") hasCarpet = true;
      }
    }
    const effPath = this._effectivePath(camAttrs);
    const hasPath =
      this._showPath &&
      ((Array.isArray(effPath) && effPath.length > 0) || this._liveTrail.length >= 2);
    const obsCount = Array.isArray(camAttrs.obstacles) ? camAttrs.obstacles.length : 0;

    const legendItems = [];
    if (hasWood) legendItems.push(`<span class="legend-chip"><span class="swatch wood"></span>Wood</span>`);
    if (hasTile) legendItems.push(`<span class="legend-chip"><span class="swatch tile"></span>Tile</span>`);
    if (hasCarpet) legendItems.push(`<span class="legend-chip"><span class="swatch carpet"></span>Carpet</span>`);
    if (hasPath) legendItems.push(`<span class="legend-chip"><span class="swatch path"></span>Path</span>`);
    if (obsCount > 0) legendItems.push(`<span class="legend-chip"><span class="swatch obstacle"></span>Obstacles (${obsCount})</span>`);

    const latestPend = this._latestPending();
    this._mapHudEl.innerHTML = `
      <div class="hud-status">
        ${
          latestPend
            ? `<span class="spin-ring sm" style="color:var(--dlc-accent)"></span>
               <span class="hud-headline" style="color:var(--dlc-accent)">Waiting: ${escapeHtml(latestPend.label)}</span>`
            : `<span class="hud-pulse ${snap.active ? "active" : ""}" style="background:${snap.color};color:${snap.color}"></span>
               <span class="hud-headline">${escapeHtml(snap.headline)}</span>
               ${snap.sub ? `<span class="hud-sub">· ${escapeHtml(snap.sub)}</span>` : ""}`
        }
      </div>
      <div class="hud-right">
        ${floorHtml}
        ${legendItems.length ? `<div class="hud-legend">${legendItems.join("")}</div>` : ""}
      </div>
    `;
  }

  _switchFloor(mapId, floorName) {
    if (typeof mapId !== "number" || Number.isNaN(mapId)) return;
    const curId = this._st(this._ids?.map)?.attributes?.map_id;
    if (mapId === curId && this._pendingMapId === null) return;
    this._pendingMapId = mapId;
    this._selectedRooms = [];
    this._zones = [];
    this._dragZone = null;
    this._pinTarget = null;
    this._liveTrail = [];
    this._cachedPath = [];
    this._cachedPathMapId = mapId;
    this._zoom = 1;
    this._panX = 0;
    this._panY = 0;
    const labelName = floorName || `Map ${mapId}`;
    this._sendVacCommand("selected_map", { map_id: mapId });
    this._setPending("map:floor", {
      label: `Switching floor to ${labelName}…`,
      timeoutMs: 15000,
      check: () => this._st(this._ids?.map)?.attributes?.map_id === mapId,
    });
    this._paintFloorCanvas();
    this._renderMapOverlay();
  }

  _onFloorSelectChange(e) {
    const sel = e.target.closest("select[data-floor-select]");
    if (!sel || sel.disabled) return;
    const mapId = Number(sel.value);
    const label = sel.options[sel.selectedIndex]?.textContent || `Map ${mapId}`;
    this._switchFloor(mapId, label);
  }

  _renderMapOverlay() {
    const md = this._mapData;
    if (!md || !this._svgEl || !this._affine) return;
    const { crop } = md;
    const camAttrs = this._st(this._ids.map)?.attributes || {};
    const vacAttrs = this._st(this._ids.vacuum)?.attributes || {};
    const vacState = this._st(this._ids.vacuum)?.state || "unavailable";
    const completed = new Set(camAttrs.completed_segments || vacAttrs.completed_segments || []);
    const activeRoom = vacAttrs.current_segment || 0;
    const dark = this._isDarkTheme();
    const snap = this._getStatusSnapshot();

    const diag = Math.hypot(crop.w, crop.h);
    const u = Math.max(0.55, Math.min(2.6, diag / 440));
    const patStep = (4.5 * u).toFixed(2);

    const parts = [
      `<defs>
        <filter id="dlc-shadow" x="-25%" y="-25%" width="150%" height="150%">
          <feDropShadow dx="0" dy="${(1.2 * u).toFixed(2)}" stdDeviation="${(1.6 * u).toFixed(2)}" flood-color="#0f172a" flood-opacity="0.32"/>
        </filter>
        <pattern id="dlc-carpet-pat" width="${patStep}" height="${patStep}" patternUnits="userSpaceOnUse">
          <rect width="${patStep}" height="${patStep}" fill="${dark ? "rgba(30,41,59,0.34)" : "rgba(71,85,105,0.18)"}"/>
          <path d="M0,${patStep} L${patStep},0 M0,0 L${patStep},${patStep}" stroke="${dark ? "rgba(226,232,240,0.22)" : "rgba(30,41,59,0.22)"}" stroke-width="${(0.65 * u).toFixed(2)}"/>
        </pattern>
        <pattern id="dlc-nogo-pat" width="${(6 * u).toFixed(2)}" height="${(6 * u).toFixed(2)}" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
          <line x1="0" y1="0" x2="0" y2="${(6 * u).toFixed(2)}" stroke="rgba(239,68,68,0.32)" stroke-width="${(2 * u).toFixed(2)}"/>
        </pattern>
      </defs>`,
    ];

    // 1. Vector Carpets / Rugs (detected polygons, added rectangles, round/oval rugs)
    if (Array.isArray(camAttrs.carpets)) {
      const cStroke = dark ? "rgba(226,232,240,0.55)" : "rgba(51,65,85,0.5)";
      const cDash = `${(2.8 * u).toFixed(1)} ${(2 * u).toFixed(1)}`;
      for (const c of camAttrs.carpets) {
        if (!c) continue;
        if (c.kind === "ellipse" && typeof c.cx === "number" && typeof c.rx === "number") {
          const ctr = this._affine.toPx(c.cx, c.cy);
          const edge = this._affine.toPx(c.cx + c.rx, c.cy + c.ry);
          const rx = Math.abs(edge.x - ctr.x);
          const ry = Math.abs(edge.y - ctr.y);
          parts.push(
            `<ellipse cx="${(ctr.x - crop.x).toFixed(1)}" cy="${(ctr.y - crop.y).toFixed(1)}" rx="${rx.toFixed(1)}" ry="${ry.toFixed(1)}"
                      fill="url(#dlc-carpet-pat)" stroke="${cStroke}" stroke-width="${(1.1 * u).toFixed(2)}" stroke-dasharray="${cDash}"/>`
          );
        } else if (c.kind === "poly" && Array.isArray(c.points) && c.points.length >= 6) {
          const pts = [];
          for (let i = 0; i + 1 < c.points.length; i += 2) {
            const p = this._affine.toPx(c.points[i], c.points[i + 1]);
            pts.push(`${(p.x - crop.x).toFixed(1)},${(p.y - crop.y).toFixed(1)}`);
          }
          parts.push(
            `<polygon points="${pts.join(" ")}" fill="url(#dlc-carpet-pat)" stroke="${cStroke}"
                      stroke-width="${(1.1 * u).toFixed(2)}" stroke-dasharray="${cDash}" stroke-linejoin="round"/>`
          );
        } else if (Array.isArray(c.box) && c.box.length === 4) {
          const tl = this._affine.toPx(c.box[0], c.box[3]);
          const br = this._affine.toPx(c.box[2], c.box[1]);
          const x = Math.min(tl.x, br.x) - crop.x;
          const y = Math.min(tl.y, br.y) - crop.y;
          const w = Math.abs(br.x - tl.x);
          const h = Math.abs(br.y - tl.y);
          parts.push(
            `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${w.toFixed(1)}" height="${h.toFixed(1)}" rx="${(2.5 * u).toFixed(1)}"
                   fill="url(#dlc-carpet-pat)" stroke="${cStroke}" stroke-width="${(1.1 * u).toFixed(2)}" stroke-dasharray="${cDash}"/>`
          );
        }
      }
    }

    // 2. Saved No-Mop, No-Go & Virtual Walls
    if (Array.isArray(camAttrs.no_mop)) {
      for (const b of camAttrs.no_mop) {
        if (!Array.isArray(b) || b.length < 4) continue;
        const tl = this._affine.toPx(b[0], b[3]);
        const br = this._affine.toPx(b[2], b[1]);
        const x = Math.min(tl.x, br.x) - crop.x;
        const y = Math.min(tl.y, br.y) - crop.y;
        parts.push(
          `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${Math.abs(br.x - tl.x).toFixed(1)}" height="${Math.abs(br.y - tl.y).toFixed(1)}"
                 fill="rgba(14,165,233,0.12)" stroke="rgba(14,165,233,0.75)" stroke-width="${(1.3 * u).toFixed(2)}" stroke-dasharray="${(3.5 * u).toFixed(1)} ${(2.5 * u).toFixed(1)}" rx="${(2 * u).toFixed(1)}"/>`
        );
      }
    }
    if (Array.isArray(camAttrs.no_go)) {
      for (const b of camAttrs.no_go) {
        if (!Array.isArray(b) || b.length < 4) continue;
        const tl = this._affine.toPx(b[0], b[3]);
        const br = this._affine.toPx(b[2], b[1]);
        const x = Math.min(tl.x, br.x) - crop.x;
        const y = Math.min(tl.y, br.y) - crop.y;
        parts.push(
          `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${Math.abs(br.x - tl.x).toFixed(1)}" height="${Math.abs(br.y - tl.y).toFixed(1)}"
                 fill="url(#dlc-nogo-pat)" stroke="rgba(239,68,68,0.8)" stroke-width="${(1.4 * u).toFixed(2)}" rx="${(2 * u).toFixed(1)}"/>`
        );
      }
    }
    if (Array.isArray(camAttrs.virtual_walls)) {
      for (const w of camAttrs.virtual_walls) {
        if (!Array.isArray(w) || w.length < 4) continue;
        const a = this._affine.toPx(w[0], w[1]);
        const b = this._affine.toPx(w[2], w[3]);
        parts.push(
          `<line x1="${(a.x - crop.x).toFixed(1)}" y1="${(a.y - crop.y).toFixed(1)}" x2="${(b.x - crop.x).toFixed(1)}" y2="${(b.y - crop.y).toFixed(1)}"
                 stroke="#ef4444" stroke-width="${(2.2 * u).toFixed(2)}" stroke-linecap="round"/>`
        );
      }
    }

    // 3. Traversed Cleaning Path (from robot `tr` polylines + live breadcrumb fallback)
    const vp = camAttrs.vacuum_position;
    const isMoving = vacState === "cleaning" || vacState === "returning";
    if (this._showPath) {
      const polylines = normalizePathPolylines(
        this._effectivePath(camAttrs),
        this._liveTrail,
        this._affine,
        crop,
        vp,
        isMoving
      );
      for (let i = 0; i < polylines.length; i++) {
        const seg = polylines[i];
        if (seg.mode === "M") {
          // Navigation transit line (dashed)
          parts.push(
            `<polyline points="${seg.points}" fill="none" stroke="${dark ? "rgba(248,250,252,0.55)" : "rgba(15,23,42,0.42)"}"
                       stroke-width="${(1.3 * u).toFixed(2)}" stroke-dasharray="${(3 * u).toFixed(1)} ${(2.6 * u).toFixed(1)}"
                       stroke-linecap="round" stroke-linejoin="round"/>`
          );
        } else {
          // Active Sweep (S) or Wet Mop (W) trajectory: soft swath halo + bright crisp centerline
          const halo =
            seg.mode === "W"
              ? dark ? "rgba(56,189,248,0.34)" : "rgba(14,165,233,0.3)"
              : dark ? "rgba(255,255,255,0.28)" : "rgba(255,255,255,0.62)";
          const core =
            seg.mode === "W"
              ? dark ? "#7dd3fc" : "#0284c7"
              : dark ? "#f8fafc" : "#0f172a";
          parts.push(
            `<polyline points="${seg.points}" fill="none" stroke="${halo}"
                       stroke-width="${(3.8 * u).toFixed(2)}" stroke-linecap="round" stroke-linejoin="round"/>`,
            `<polyline points="${seg.points}" fill="none" stroke="${core}" stroke-opacity="${dark ? "0.9" : "0.72"}"
                       stroke-width="${(1.45 * u).toFixed(2)}" stroke-linecap="round" stroke-linejoin="round"/>`
          );
        }
        if (i === 0 && seg.start) {
          parts.push(
            `<circle cx="${seg.start.x.toFixed(1)}" cy="${seg.start.y.toFixed(1)}" r="${(2.2 * u).toFixed(2)}"
                     fill="#fff" stroke="#0284c7" stroke-width="${(1.1 * u).toFixed(2)}"/>`
          );
        }
      }
    }

    // 4. Interactive Drawn Cleaning Zones + Active Drag Box
    const drawZoneRect = (pxBox, labelText, idx) => {
      const x = Math.min(pxBox[0], pxBox[2]) - crop.x;
      const y = Math.min(pxBox[1], pxBox[3]) - crop.y;
      const w = Math.abs(pxBox[2] - pxBox[0]);
      const h = Math.abs(pxBox[3] - pxBox[1]);
      parts.push(`
        <g>
          <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${w.toFixed(1)}" height="${h.toFixed(1)}"
                fill="rgba(45, 122, 232, 0.22)" stroke="#2d7ae8" stroke-width="${(2 * u).toFixed(2)}" stroke-dasharray="${idx === -1 ? `${(4 * u).toFixed(1)} ${(3 * u).toFixed(1)}` : "none"}" rx="${(3 * u).toFixed(1)}"/>
          <text x="${(x + w / 2).toFixed(1)}" y="${(y + h / 2 + 3.5 * u).toFixed(1)}" text-anchor="middle"
                fill="#fff" stroke="rgba(15,23,42,0.72)" stroke-width="${(2.6 * u).toFixed(2)}" paint-order="stroke"
                font-size="${(9.5 * u).toFixed(1)}" font-weight="700" font-family="system-ui, sans-serif">${escapeHtml(labelText)}</text>
        </g>
      `);
    };

    this._zones.forEach((z, idx) => {
      const wm = ((z.mm[2] - z.mm[0]) / 1000).toFixed(1);
      const hm = ((z.mm[3] - z.mm[1]) / 1000).toFixed(1);
      drawZoneRect(z.px, `Z${idx + 1} (${wm}×${hm}m)`, idx);
    });

    if (this._dragZone) {
      const a = this._dragZone.start;
      const b = this._dragZone.cur;
      const mm = zoneBoxMm(this._affine, a, b);
      const wm = ((mm[2] - mm[0]) / 1000).toFixed(1);
      const hm = ((mm[3] - mm[1]) / 1000).toFixed(1);
      drawZoneRect([a.x, a.y, b.x, b.y], `${wm}×${hm}m`, -1);
    }

    // 5. Pin & Go target marker
    if (this._mapMode === "goto" && this._pinTarget) {
      const px = this._pinTarget.px.x - crop.x;
      const py = this._pinTarget.px.y - crop.y;
      parts.push(`
        <g transform="translate(${px.toFixed(1)}, ${py.toFixed(1)}) scale(${u.toFixed(2)})" filter="url(#dlc-shadow)">
          <circle cx="0" cy="0" r="10" fill="rgba(239, 68, 68, 0.22)" stroke="#ef4444" stroke-width="1.5"/>
          <path d="M0,-14 C-5,-14 -8.5,-10.5 -8.5,-6 C-8.5,-0.5 0,2 0,2 C0,2 8.5,-0.5 8.5,-6 C8.5,-10.5 5,-14 0,-14 Z"
                fill="#ef4444" stroke="#fff" stroke-width="1.4"/>
          <circle cx="0" cy="-6.3" r="2.6" fill="#fff"/>
        </g>
      `);
    }

    // 6. Elevated Room Labels (with room-type icon, floor material tag, and selection/completion badge)
    for (const r of md.rooms) {
      const lx = r.sx - crop.x;
      const ly = r.sy - crop.y;
      const orderIdx = this._selectedRooms.indexOf(r.id);
      const isSel = this._mapMode === "rooms" && orderIdx !== -1;
      const isDone = completed.has(r.id);
      const isCur = activeRoom === r.id && vacState === "cleaning";

      const floorTag =
        r.floorMaterial === "wood"
          ? r.floorDirection === 90 ? "Wood ║" : "Wood ═"
          : r.floorMaterial === "tile"
          ? "Tile"
          : r.floorMaterial === "carpet"
          ? "Carpet"
          : "";

      const fs = 9.4 * u;
      const subFs = 6.9 * u;
      const hasSub = Boolean(floorTag);
      const pillH = (hasSub ? 24.5 : 19.5) * u;
      const leadSlot = 15 * u;
      const nameChars = Math.max(r.name.length, floorTag.length * 0.8);
      const pillW = Math.max(44 * u, leadSlot + nameChars * 5.7 * u + 12 * u);
      const bg = isSel
        ? "var(--dlc-accent, #2d7ae8)"
        : isCur
        ? "rgba(15, 23, 42, 0.9)"
        : "rgba(15, 23, 42, 0.78)";
      const stroke = isSel
        ? "#ffffff"
        : isCur
        ? "#38bdf8"
        : isDone
        ? "#4ade80"
        : "rgba(255, 255, 255, 0.42)";

      const leftIconCenterX = -pillW / 2 + 10 * u;
      const textX = leftIconCenterX + 8.5 * u;
      let leadVisual = "";
      if (isSel) {
        leadVisual = `
          <circle cx="${leftIconCenterX.toFixed(1)}" cy="0" r="${(6.5 * u).toFixed(1)}" fill="#fff"/>
          <text x="${leftIconCenterX.toFixed(1)}" y="${(3 * u).toFixed(1)}" text-anchor="middle" fill="#1d4ed8"
                font-size="${(8.3 * u).toFixed(1)}" font-weight="800" font-family="system-ui, sans-serif">${orderIdx + 1}</text>
        `;
      } else if (isDone) {
        leadVisual = `
          <circle cx="${leftIconCenterX.toFixed(1)}" cy="0" r="${(6.2 * u).toFixed(1)}" fill="#22c55e"/>
          <path d="M${(leftIconCenterX - 2.7 * u).toFixed(1)},0 L${(leftIconCenterX - 0.7 * u).toFixed(1)},${(2.1 * u).toFixed(1)} L${(leftIconCenterX + 3 * u).toFixed(1)},${(-2.2 * u).toFixed(1)}"
                fill="none" stroke="#fff" stroke-width="${(1.5 * u).toFixed(2)}" stroke-linecap="round" stroke-linejoin="round"/>
        `;
      } else {
        leadVisual = `
          <g transform="translate(${leftIconCenterX.toFixed(1)}, 0) scale(${(u * 0.92).toFixed(2)})" style="color:${isCur ? "#38bdf8" : "#cbd5e1"}">
            ${roomIconSvgPath(r.iconKind)}
          </g>
        `;
      }

      parts.push(`
        <g transform="translate(${lx.toFixed(1)}, ${ly.toFixed(1)})" filter="url(#dlc-shadow)">
          <rect x="${(-pillW / 2).toFixed(1)}" y="${(-pillH / 2).toFixed(1)}" width="${pillW.toFixed(1)}" height="${pillH.toFixed(1)}" rx="${(pillH / 2).toFixed(1)}"
                fill="${bg}" stroke="${stroke}" stroke-width="${((isSel || isCur ? 1.45 : 1) * u).toFixed(2)}"/>
          ${leadVisual}
          <text x="${textX.toFixed(1)}" y="${((hasSub ? -1.4 : 3.2) * u).toFixed(1)}" text-anchor="start" fill="#ffffff"
                font-size="${fs.toFixed(1)}" font-weight="650" font-family="system-ui, -apple-system, sans-serif">${escapeHtml(r.name)}</text>
          ${
            hasSub
              ? `<text x="${textX.toFixed(1)}" y="${(7.4 * u).toFixed(1)}" text-anchor="start" fill="${isSel ? "rgba(255,255,255,0.88)" : "#94a3b8"}"
                       font-size="${subFs.toFixed(1)}" font-weight="600" font-family="system-ui, -apple-system, sans-serif">${escapeHtml(floorTag)}</text>`
              : ""
          }
        </g>
      `);
    }

    // 6.5. AI Obstacle Detection Pins
    const obstacles = normalizeObstacles(camAttrs.obstacles, this._affine, crop);
    this._renderedObstacles = obstacles;
    for (const ob of obstacles) {
      const tip = `${ob.label}${ob.confidence ? ` (${ob.confidence}%)` : ""}`;
      parts.push(`
        <g transform="translate(${ob.cx.toFixed(1)}, ${ob.cy.toFixed(1)}) scale(${(u * 0.96).toFixed(2)})" filter="url(#dlc-shadow)">
          <title>${escapeHtml(tip)}</title>
          <circle cx="0" cy="0" r="8.2" fill="${ob.color}" stroke="#ffffff" stroke-width="1.5"/>
          <g style="color:#ffffff" transform="scale(0.95)">
            ${obstacleIconSvgPath(ob.icon)}
          </g>
        </g>
      `);
    }

    // 7. Base Station / Charger Dock Marker
    const ch = camAttrs.charger_position;
    if (ch && typeof ch.x === "number" && typeof ch.y === "number") {
      const cp = this._affine.toPx(ch.x, ch.y);
      const cx = cp.x - crop.x;
      const cy = cp.y - crop.y;
      const dockActive = snap.kind === "washing" || snap.kind === "drying" || snap.kind === "emptying";
      const dockColor = snap.kind === "washing" ? "#0ea5e9" : snap.kind === "drying" ? "#f59e0b" : "#38bdf8";
      parts.push(`
        <g transform="translate(${cx.toFixed(1)}, ${cy.toFixed(1)}) scale(${u.toFixed(2)})" filter="url(#dlc-shadow)">
          ${dockActive ? `<circle class="robot-pulse" cx="0" cy="0" r="12" fill="none" stroke="${dockColor}" stroke-width="2"/>` : ""}
          <rect x="-8.5" y="-7.5" width="17" height="15" rx="4.2" fill="#0f172a" stroke="#ffffff" stroke-width="1.6"/>
          <rect x="-5.5" y="-4.8" width="11" height="2.4" rx="1.2" fill="${dockColor}"/>
          <path d="M-0.8,-1.2 L-2.6,2.2 L0,2.2 L-0.8,5.4 L2.8,1.2 L0.2,1.2 Z" fill="#38bdf8"/>
        </g>
      `);
    }

    // 8. Robot Vacuum Marker (top-down chassis, bumper, LiDAR turret, heading cone) + Floating Status Callout
    if (vp && typeof vp.x === "number" && typeof vp.y === "number") {
      const rp = this._affine.toPx(vp.x, vp.y);
      const rx = rp.x - crop.x;
      const ry = rp.y - crop.y;
      const angle = typeof vp.a === "number" ? -vp.a : 0; // robot CCW -> SVG CW
      // Scale robot disc cleanly between true physical size (~0.35m diameter) and readable UI bounds
      const physR = (this._affine.pxPerMeter * 0.175) / u;
      const rScale = Math.max(0.85, Math.min(1.45, physR / 9.5)) * u;

      parts.push(`
        <g transform="translate(${rx.toFixed(1)}, ${ry.toFixed(1)})">
          ${
            snap.active
              ? `<g scale="${rScale.toFixed(2)}"><circle class="robot-pulse" cx="0" cy="0" r="${(11 * rScale).toFixed(1)}" fill="none" stroke="${snap.color}" stroke-width="${(2 * u).toFixed(2)}"/></g>`
              : ""
          }
          <g transform="rotate(${angle.toFixed(1)}) scale(${rScale.toFixed(2)})" filter="url(#dlc-shadow)">
            <!-- Heading beam -->
            <path d="M3,-6.5 L16,-11 A16,16 0 0,1 16,11 L3,6.5 Z" fill="${snap.color}" fill-opacity="0.22"/>
            <!-- Robot circular body -->
            <circle cx="0" cy="0" r="9.6" fill="#f8fafc" stroke="${snap.color}" stroke-width="2.1"/>
            <!-- Front bumper arc (faces +X at 0 deg) -->
            <path d="M4.8,-7.1 A8.6,8.6 0 0,1 4.8,7.1" fill="none" stroke="#334155" stroke-width="1.6" stroke-linecap="round"/>
            <!-- Heading chevron -->
            <path d="M7.1,0 L4.1,-2.2 L4.1,2.2 Z" fill="${snap.color}"/>
            <!-- LiDAR turret dome -->
            <circle cx="-1.2" cy="0" r="3.4" fill="${snap.color}" stroke="#ffffff" stroke-width="1.1"/>
          </g>
        </g>
      `);

      // Compact status callout right above (or below if near top edge) the robot
      const tagText = snap.tag;
      if (tagText) {
        const above = ry > 28 * u;
        const ty = ry + (above ? -17 * rScale : 18 * rScale);
        const tw = Math.max(36 * u, tagText.length * 5.4 * u + 14 * u);
        const th = 14.5 * u;
        const tx = Math.max(tw / 2 + 2, Math.min(crop.w - tw / 2 - 2, rx));
        parts.push(`
          <g transform="translate(${tx.toFixed(1)}, ${ty.toFixed(1)})" filter="url(#dlc-shadow)">
            <rect x="${(-tw / 2).toFixed(1)}" y="${(-th / 2).toFixed(1)}" width="${tw.toFixed(1)}" height="${th.toFixed(1)}" rx="${(th / 2).toFixed(1)}"
                  fill="${snap.color}" stroke="#ffffff" stroke-width="${(1 * u).toFixed(2)}"/>
            <text x="0" y="${(2.9 * u).toFixed(1)}" text-anchor="middle" fill="#ffffff"
                  font-size="${(7.9 * u).toFixed(1)}" font-weight="700" font-family="system-ui, -apple-system, sans-serif">${escapeHtml(tagText)}</text>
          </g>
        `);
      }
    }

    this._svgEl.innerHTML = parts.join("");
  }

  _renderMapBars() {
    if (!this._mapTopEl || !this._mapBottomEl) return;

    this._mapTopEl.innerHTML = `
      <div class="map-modes">
        <button class="m-tab ${this._mapMode === "rooms" ? "active" : ""}" data-mode="rooms">
          <ha-icon icon="mdi:floor-plan"></ha-icon><span>Rooms</span>
        </button>
        <button class="m-tab ${this._mapMode === "zone" ? "active" : ""}" data-mode="zone">
          <ha-icon icon="mdi:select-drag"></ha-icon><span>Zone</span>
        </button>
        <button class="m-tab ${this._mapMode === "goto" ? "active" : ""}" data-mode="goto">
          <ha-icon icon="mdi:map-marker"></ha-icon><span>Pin & Go</span>
        </button>
      </div>
      <div class="map-tools">
        <button class="icon-btn ${this._showPath ? "on" : ""}" data-tool="toggle-path" title="${this._showPath ? "Hide cleaning path" : "Show cleaning path"}">
          <ha-icon icon="mdi:vector-polyline"></ha-icon>
        </button>
        <button class="icon-btn" data-tool="zoom-in" title="Zoom in"><ha-icon icon="mdi:plus"></ha-icon></button>
        <button class="icon-btn" data-tool="zoom-out" title="Zoom out"><ha-icon icon="mdi:minus"></ha-icon></button>
        <button class="icon-btn" data-tool="zoom-reset" title="Reset view"><ha-icon icon="mdi:fit-to-screen-outline"></ha-icon></button>
        <button class="icon-btn ${this._pendingOps.has("map:refresh") ? "on" : ""}" data-tool="refresh-map" title="Request live map">
          ${this._pendingOps.has("map:refresh") ? `<span class="spin-ring sm"></span>` : `<ha-icon icon="mdi:refresh"></ha-icon>`}
        </button>
      </div>
    `;

    const repHtml = `
      <div class="rep-group" title="Cleaning passes">
        ${[1, 2, 3]
          .map(
            (n) =>
              `<button class="rep-btn ${this._repeats === n ? "active" : ""}" data-rep="${n}">${n}×</button>`
          )
          .join("")}
      </div>
    `;

    if (this._mapMode === "rooms") {
      const cnt = this._selectedRooms.length;
      const runPend = this._pendingOps.has("map:run-rooms");
      this._mapBottomEl.innerHTML = `
        <span class="map-hint">${cnt ? `${cnt} room${cnt > 1 ? "s" : ""} selected` : "Tap rooms on map to clean"}</span>
        <div class="map-bar-actions">
          ${repHtml}
          ${cnt ? `<button class="action-pill ghost" data-mact="clear-rooms">Clear</button>` : ""}
          <button class="action-pill ${runPend ? "is-pending" : ""}" data-mact="run-rooms" ${!cnt ? "disabled" : ""}>
            ${runPend ? `<span class="spin-ring sm"></span>` : `<ha-icon icon="mdi:play"></ha-icon>`}
            <span>${runPend ? "Starting…" : `Clean${cnt ? ` (${cnt})` : ""}`}</span>
          </button>
        </div>
      `;
    } else if (this._mapMode === "zone") {
      const cnt = this._zones.length;
      const runPend = this._pendingOps.has("map:run-zones");
      this._mapBottomEl.innerHTML = `
        <span class="map-hint">${cnt ? `${cnt}/${MAX_ZONES} zone${cnt > 1 ? "s" : ""}` : "Drag on map to draw zone"}</span>
        <div class="map-bar-actions">
          ${repHtml}
          ${cnt ? `<button class="action-pill ghost" data-mact="undo-zone">Undo</button>` : ""}
          ${cnt ? `<button class="action-pill ghost" data-mact="clear-zones">Clear</button>` : ""}
          <button class="action-pill ${runPend ? "is-pending" : ""}" data-mact="run-zones" ${!cnt ? "disabled" : ""}>
            ${runPend ? `<span class="spin-ring sm"></span>` : `<ha-icon icon="mdi:play"></ha-icon>`}
            <span>${runPend ? "Starting…" : `Clean Zone${cnt > 1 ? "s" : ""}`}</span>
          </button>
        </div>
      `;
    } else {
      const hasPin = Boolean(this._pinTarget);
      const runPend = this._pendingOps.has("map:run-goto");
      this._mapBottomEl.innerHTML = `
        <span class="map-hint">${
          hasPin
            ? `Target (${(this._pinTarget.mm.x / 1000).toFixed(2)}m, ${(this._pinTarget.mm.y / 1000).toFixed(2)}m)`
            : "Tap destination on map"
        }</span>
        <div class="map-bar-actions">
          ${hasPin ? `<button class="action-pill ghost" data-mact="clear-pin">Clear</button>` : ""}
          <button class="action-pill ${runPend ? "is-pending" : ""}" data-mact="run-goto" ${!hasPin ? "disabled" : ""}>
            ${runPend ? `<span class="spin-ring sm"></span>` : `<ha-icon icon="mdi:send"></ha-icon>`}
            <span>${runPend ? "Sending…" : "Go Here"}</span>
          </button>
        </div>
      `;
    }
  }

  _onMapBarClick(e) {
    const btn = e.target.closest("button");
    if (!btn || btn.disabled) return;

    if (btn.dataset.floorId !== undefined) {
      this._switchFloor(Number(btn.dataset.floorId), btn.dataset.floorName);
      return;
    }

    if (btn.dataset.mode) {
      this._mapMode = btn.dataset.mode;
      this._dragZone = null;
      this._paintFloorCanvas();
      this._renderMapOverlay();
      this._renderMapBars();
      return;
    }

    if (btn.dataset.rep) {
      this._repeats = Number(btn.dataset.rep) || 1;
      this._renderMapBars();
      return;
    }

    switch (btn.dataset.tool) {
      case "toggle-path":
        this._showPath = !this._showPath;
        this._renderMapOverlay();
        this._renderMapHud();
        this._renderMapBars();
        return;
      case "zoom-in":
        this._zoom = Math.min(4, +(this._zoom * 1.25).toFixed(2));
        this._applyViewportTransform();
        return;
      case "zoom-out":
        this._zoom = Math.max(0.8, +(this._zoom / 1.25).toFixed(2));
        if (this._zoom <= 1.02) {
          this._zoom = 1;
          this._panX = 0;
          this._panY = 0;
        }
        this._applyViewportTransform();
        return;
      case "zoom-reset":
        this._zoom = 1;
        this._panX = 0;
        this._panY = 0;
        this._applyViewportTransform();
        return;
      case "refresh-map": {
        const prevUpdated = this._st(this._ids?.map)?.last_updated;
        this._sendVacCommand("request_map");
        this._setPending("map:refresh", {
          label: "Requesting live map…",
          timeoutMs: 8000,
          check: () => Boolean(this._ids && this._st(this._ids.map)?.last_updated !== prevUpdated),
        });
        return;
      }
    }

    switch (btn.dataset.mact) {
      case "clear-rooms":
        this._selectedRooms = [];
        this._paintFloorCanvas();
        this._renderMapOverlay();
        this._renderMapBars();
        break;
      case "run-rooms":
        if (this._selectedRooms.length > 0) {
          this._liveTrail = [];
          this._cachedPath = [];
          const cnt = this._selectedRooms.length;
          this._sendVacCommand("clean_segment", {
            segments: this._selectedRooms.slice(),
            repeats: this._repeats,
          });
          this._setPending("map:run-rooms", {
            label: `Starting ${cnt} room${cnt > 1 ? "s" : ""} clean…`,
            check: () => this._st(this._ids?.vacuum)?.state === "cleaning" || this._val(this._ids?.baseStatus) === "washing",
          });
        }
        break;
      case "undo-zone":
        this._zones.pop();
        this._renderMapOverlay();
        this._renderMapBars();
        break;
      case "clear-zones":
        this._zones = [];
        this._renderMapOverlay();
        this._renderMapBars();
        break;
      case "run-zones":
        if (this._zones.length > 0) {
          this._liveTrail = [];
          this._cachedPath = [];
          const cnt = this._zones.length;
          this._sendVacCommand("clean_zone", {
            zones: this._zones.map((z) => z.mm),
            repeats: this._repeats,
          });
          this._setPending("map:run-zones", {
            label: `Starting ${cnt} zone${cnt > 1 ? "s" : ""} clean…`,
            check: () => this._st(this._ids?.vacuum)?.state === "cleaning" || this._val(this._ids?.baseStatus) === "washing",
          });
        }
        break;
      case "clear-pin":
        this._pinTarget = null;
        this._renderMapOverlay();
        this._renderMapBars();
        break;
      case "run-goto":
        if (this._pinTarget) {
          this._liveTrail = [];
          this._sendVacCommand("goto", {
            x: this._pinTarget.mm.x,
            y: this._pinTarget.mm.y,
          });
          this._setPending("map:run-goto", {
            label: "Sending robot to pin…",
            check: () => {
              const vs = this._st(this._ids?.vacuum)?.state;
              const rs = this._val(this._ids?.state) || "";
              return vs === "cleaning" || rs === "going_to_target" || rs === "cruising";
            },
          });
        }
        break;
    }
  }

  // -------------------------------------------------------------------------
  // Pointer Interaction on Map Canvas (Room Tap, Zone Drag, Pin & Go, Pan/Zoom)
  // -------------------------------------------------------------------------

  _clientToImagePx(clientX, clientY) {
    if (!this._canvasEl || !this._mapData) return null;
    const rect = this._canvasEl.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    const cx = ((clientX - rect.left) / rect.width) * this._mapData.crop.w;
    const cy = ((clientY - rect.top) / rect.height) * this._mapData.crop.h;
    return {
      x: cx + this._mapData.crop.x,
      y: cy + this._mapData.crop.y,
      inCrop: cx >= 0 && cx < this._mapData.crop.w && cy >= 0 && cy < this._mapData.crop.h,
    };
  }

  _roomAtImagePx(pt) {
    const md = this._mapData;
    if (!md || !pt) return 0;
    const ix = Math.floor(pt.x);
    const iy = Math.floor(pt.y);
    if (ix < 0 || ix >= md.width || iy < 0 || iy >= md.height) return 0;
    const v = md.grid[iy * md.width + ix];
    return v >= 1 && v <= 63 ? v : 0;
  }

  _bindMapPointerEvents() {
    const stage = this._mapStageEl;
    if (!stage) return;

    stage.addEventListener(
      "wheel",
      (e) => {
        if (!this._mapData) return;
        e.preventDefault();
        const factor = e.deltaY < 0 ? 1.12 : 1 / 1.12;
        this._zoom = Math.max(0.85, Math.min(4, +(this._zoom * factor).toFixed(3)));
        if (this._zoom <= 1.01) {
          this._zoom = 1;
          this._panX = 0;
          this._panY = 0;
        }
        this._applyViewportTransform();
      },
      { passive: false }
    );

    stage.addEventListener("pointermove", (e) => {
      if (!this._mapData) return;
      if (this._dragZone) {
        const pt = this._clientToImagePx(e.clientX, e.clientY);
        if (pt) {
          this._dragZone.cur = pt;
          this._renderMapOverlay();
        }
        return;
      }
      if (this._panDrag) {
        const dx = e.clientX - this._panDrag.startX;
        const dy = e.clientY - this._panDrag.startY;
        if (Math.hypot(dx, dy) > 5) this._panDrag.moved = true;
        if (this._panDrag.moved && this._zoom > 1) {
          this._panX = this._panDrag.origPanX + dx;
          this._panY = this._panDrag.origPanY + dy;
          this._applyViewportTransform();
        }
        return;
      }
      if (this._mapMode === "rooms") {
        const rid = this._roomAtImagePx(this._clientToImagePx(e.clientX, e.clientY));
        if (rid !== this._hoverRoom) {
          this._hoverRoom = rid;
          stage.style.cursor = rid ? "pointer" : "default";
          this._paintFloorCanvas();
        }
      } else {
        stage.style.cursor = "crosshair";
      }
    });

    stage.addEventListener("pointerleave", () => {
      if (this._hoverRoom !== 0) {
        this._hoverRoom = 0;
        this._paintFloorCanvas();
      }
    });

    stage.addEventListener("pointerdown", (e) => {
      if (!this._mapData || e.button !== 0) return;
      const pt = this._clientToImagePx(e.clientX, e.clientY);
      if (!pt || !pt.inCrop) return;
      stage.setPointerCapture(e.pointerId);

      if (this._mapMode === "zone" && this._affine) {
        if (this._zones.length >= MAX_ZONES) {
          this._toast(`Maximum ${MAX_ZONES} zones`);
          return;
        }
        this._dragZone = { start: pt, cur: pt, pointerId: e.pointerId };
        return;
      }

      this._panDrag = {
        pointerId: e.pointerId,
        startX: e.clientX,
        startY: e.clientY,
        origPanX: this._panX,
        origPanY: this._panY,
        moved: false,
      };
    });

    stage.addEventListener("pointerup", (e) => {
      if (!this._mapData) return;

      if (this._dragZone && this._dragZone.pointerId === e.pointerId) {
        const endPt = this._clientToImagePx(e.clientX, e.clientY) || this._dragZone.cur;
        const mm = zoneBoxMm(this._affine, this._dragZone.start, endPt);
        this._dragZone = null;
        if (mm[2] - mm[0] >= ZONE_MIN_MM && mm[3] - mm[1] >= ZONE_MIN_MM) {
          const tl = this._affine.toPx(mm[0], mm[3]);
          const br = this._affine.toPx(mm[2], mm[1]);
          this._zones.push({ px: [tl.x, tl.y, br.x, br.y], mm });
        } else {
          this._toast("Zone too small — drag a larger box");
        }
        this._renderMapOverlay();
        this._renderMapBars();
        return;
      }

      if (this._panDrag && this._panDrag.pointerId === e.pointerId) {
        const wasMoved = this._panDrag.moved;
        this._panDrag = null;
        if (wasMoved) return;

        const pt = this._clientToImagePx(e.clientX, e.clientY);
        if (!pt || !pt.inCrop) return;

        // Tap-to-inspect detected AI obstacles on mobile & desktop
        if (this._renderedObstacles && this._renderedObstacles.length > 0) {
          const { crop } = this._mapData;
          const diag = Math.hypot(crop.w, crop.h);
          const u = Math.max(0.55, Math.min(2.6, diag / 440));
          const cx = pt.x - crop.x;
          const cy = pt.y - crop.y;
          const hitOb = this._renderedObstacles.find((ob) => Math.hypot(ob.cx - cx, ob.cy - cy) <= 10.5 * u);
          if (hitOb) {
            this._toast(`Detected: ${hitOb.label}${hitOb.confidence ? ` (${hitOb.confidence}%)` : ""}`);
            return;
          }
        }

        if (this._mapMode === "rooms") {
          const rid = this._roomAtImagePx(pt);
          if (rid) {
            const idx = this._selectedRooms.indexOf(rid);
            if (idx === -1) this._selectedRooms.push(rid);
            else this._selectedRooms.splice(idx, 1);
            this._paintFloorCanvas();
            this._renderMapOverlay();
            this._renderMapBars();
          }
        } else if (this._mapMode === "goto" && this._affine) {
          const cell = this._mapData.grid[Math.floor(pt.y) * this._mapData.width + Math.floor(pt.x)];
          if (cell === 0) {
            this._toast("Pick a point inside the floorplan");
            return;
          }
          const mm = this._affine.toMm(pt.x, pt.y);
          this._pinTarget = { px: { x: pt.x, y: pt.y }, mm };
          this._renderMapOverlay();
          this._renderMapBars();
        }
      }
    });
  }
}

DreameLocalCard._pure = {
  derivePrefix,
  resolveRobotName,
  entityIdsFor,
  buildAffine,
  zoneBoxMm,
  classifyMapPixel,
  resolveRoomFloor,
  roomIconKind,
  buildCarpetMask,
  normalizePathPolylines,
  describeRobotMapStatus,
  describeWetnessLevel,
  normalizeSavedMaps,
  normalizeObstacles,
  segmentRoomsFromRgba,
  prettyKey,
};

// ---------------------------------------------------------------------------
// Visual Config Editor for Home Assistant Dashboard UI
// ---------------------------------------------------------------------------

class DreameLocalCardEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this._hass = null;
  }

  setConfig(config) {
    this._config = { ...config };
    this._render();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._render();
  }

  _render() {
    if (!this.shadowRoot) return;
    const vacuums = this._hass
      ? Object.keys(this._hass.states).filter((k) => k.startsWith("vacuum.")).sort()
      : [];
    const curEntity = this._config.entity || (this._config.prefix ? `vacuum.${this._config.prefix}` : "");
    const autoTitle = this._hass
      ? resolveRobotName({ ...this._config, title: "" }, this._hass, entityIdsFor(derivePrefix(this._config, this._hass)))
      : "Robot name";

    const showPath = this._config.show_path !== false;

    this.shadowRoot.innerHTML = `
      <style>
        .form { display: flex; flex-direction: column; gap: 12px; padding: 8px 0; }
        label { display: flex; flex-direction: column; gap: 4px; font-size: 0.85rem; font-weight: 500; }
        label.row { flex-direction: row; align-items: center; gap: 8px; }
        input[type="text"], select {
          font: inherit;
          padding: 8px 10px;
          border-radius: 8px;
          border: 1px solid var(--divider-color, #ccc);
          background: var(--card-background-color, #fff);
          color: var(--primary-text-color, #111);
        }
      </style>
      <div class="form">
        <label>
          <span>Vacuum Entity</span>
          <select id="entity">
            <option value="">Auto-detect</option>
            ${vacuums
              .map(
                (v) =>
                  `<option value="${escapeHtml(v)}" ${v === curEntity ? "selected" : ""}>${escapeHtml(v)}</option>`
              )
              .join("")}
          </select>
        </label>
        <label>
          <span>Card Title (optional)</span>
          <input id="title" type="text" placeholder="${escapeHtml(autoTitle)}" value="${escapeHtml(this._config.title || "")}" />
        </label>
        <label class="row">
          <input id="show_path" type="checkbox" ${showPath ? "checked" : ""} />
          <span>Show traversed cleaning path on map</span>
        </label>
      </div>
    `;

    this.shadowRoot.getElementById("entity").addEventListener("change", (e) => {
      const next = { ...this._config };
      if (e.target.value) next.entity = e.target.value;
      else delete next.entity;
      delete next.prefix;
      this._emit(next);
    });

    this.shadowRoot.getElementById("title").addEventListener("input", (e) => {
      const next = { ...this._config };
      if (e.target.value.trim()) next.title = e.target.value.trim();
      else delete next.title;
      this._emit(next);
    });

    this.shadowRoot.getElementById("show_path").addEventListener("change", (e) => {
      const next = { ...this._config };
      if (e.target.checked) delete next.show_path;
      else next.show_path = false;
      this._emit(next);
    });
  }

  _emit(config) {
    this._config = config;
    this.dispatchEvent(
      new CustomEvent("config-changed", {
        detail: { config },
        bubbles: true,
        composed: true,
      })
    );
  }
}

if (!customElements.get("dreame-local-card")) {
  customElements.define("dreame-local-card", DreameLocalCard);
}
if (!customElements.get("dreame-local-card-editor")) {
  customElements.define("dreame-local-card-editor", DreameLocalCardEditor);
}

window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === "dreame-local-card")) {
  window.customCards.push({
    type: "dreame-local-card",
    name: "Dreame / MOVA Local Card",
    description: "Interactive floorplan map with floor textures & cleaning path, station mop washing/drying, and suction/humidity controls.",
    preview: true,
  });
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { DreameLocalCard };
}
