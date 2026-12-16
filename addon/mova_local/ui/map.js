"use strict";
// Dreame / mova-local Map Studio. Relative URLs only: ingress prefixes the path.
// Loading the page only reads. Every write is a button press. Destructive edits send the exact name the user typed.

// ---------------------------------------------------------------- pure functions (no DOM; run by tests in node / jsc)

// Robot millimetres to image pixels. Image rows are flipped: robot y grows upwards, image y downwards.
function toPx(g, x, y) {
  return {x: (x - g.left) / g.grid * g.scale, y: (g.top + g.height * g.grid - y) / g.grid * g.scale};
}

// Image pixels to robot millimetres, whole numbers (the add-on accepts ints only).
function toMm(g, p) {
  return {x: Math.round(g.left + p.x / g.scale * g.grid),
          y: Math.round(g.top + g.height * g.grid - p.y / g.scale * g.grid)};
}

// Rectangle between two image points: [x0, y0, x1, y1] in millimetres, x0 <= x1 and y0 <= y1.
function boxMm(g, a, b) {
  const p = toMm(g, a), q = toMm(g, b);
  return [Math.min(p.x, q.x), Math.min(p.y, q.y), Math.max(p.x, q.x), Math.max(p.y, q.y)];
}

function lineMm(g, a, b) {
  const p = toMm(g, a), q = toMm(g, b);
  return [p.x, p.y, q.x, q.y];
}

// A low-lying area is an 8-value quad, corners in the app's order (map.md EditSneakAreaPage).
function quad(b) {
  return [b[0], b[1], b[2], b[1], b[2], b[3], b[0], b[3]];
}

// A carpet ellipse is cx, cy, rx, ry (radii at least 1 mm) from the box it is drawn in.
function ellipse(b) {
  return [Math.round((b[0] + b[2]) / 2), Math.round((b[1] + b[3]) / 2),
          Math.max(1, Math.round((b[2] - b[0]) / 2)), Math.max(1, Math.round((b[3] - b[1]) / 2))];
}

// Translate a box or line by (dx, dy) in whole millimetres.
function moveBoxMm(b, dx, dy, isLine) {
  const rx = Math.round(dx), ry = Math.round(dy);
  const out = [b[0] + rx, b[1] + ry, b[2] + rx, b[3] + ry];
  if (isLine) return out;
  return [Math.min(out[0], out[2]), Math.min(out[1], out[3]), Math.max(out[0], out[2]), Math.max(out[1], out[3])];
}

// Resize a rectangle corner (handle 0..3: [x0,y0], [x1,y0], [x1,y1], [x0,y1]) or line endpoint (0 or 1).
function resizeBoxMm(b, handle, pt, isLine) {
  const px = Math.round(pt.x), py = Math.round(pt.y);
  if (isLine) return handle === 0 ? [px, py, b[2], b[3]] : [b[0], b[1], px, py];
  const ax = (handle === 0 || handle === 3) ? b[2] : b[0];
  const ay = (handle === 0 || handle === 1) ? b[3] : b[1];
  return [Math.min(ax, px), Math.min(ay, py), Math.max(ax, px), Math.max(ay, py)];
}

// Snap a dragged wall coordinate to 100 mm steps within stored +/- 5000 mm.
function snapWallPos(stored, rawMm) {
  const delta = Math.max(-5000, Math.min(5000, Math.round((rawMm - stored) / 100) * 100));
  return stored + delta;
}

// Euclidean distance from point p to segment a-b in 2D.
function pointToSegDist(p, a, b) {
  const vx = b.x - a.x, vy = b.y - a.y, wx = p.x - a.x, wy = p.y - a.y;
  const lenSq = vx * vx + vy * vy;
  const t = lenSq > 0 ? Math.max(0, Math.min(1, (wx * vx + wy * vy) / lenSq)) : 0;
  const dx = p.x - (a.x + t * vx), dy = p.y - (a.y + t * vy);
  return Math.hypot(dx, dy);
}

// kind: [label, short label, css class, geometry, group (one route), key of the list in that route's body]
const KINDS = {
  no_go: ["No-go", "NG", "no-go", "rect", "zones", "no_go"],
  no_mop: ["No-mop", "NM", "no-mop", "rect", "zones", "no_mop"],
  walls: ["Virtual wall", "W", "wall", "line", "zones", "walls"],
  passable: ["Threshold", "T", "sill", "line", "thresholds", "passable"],
  impassable: ["Impassable threshold", "IT", "sill-no", "line", "thresholds", "impassable"],
  ramps: ["Ramp", "R", "ramp", "rect", "thresholds", "ramps"],
  curtains: ["Curtain", "C", "curtain", "line", "curtains", "lines"],
  low_lying: ["Low-lying area", "L", "low", "rect", "low_lying", "areas"],
};
const GROUPS = {zones: "zone-list", thresholds: "threshold-list", curtains: "curtain-list", low_lying: "low-list"};

function kindsOf(group) { return Object.keys(KINDS).filter(k => KINDS[k][4] === group); }

// An item kept from the map goes back exactly as the robot holds it (raw); a new or resized one is its box.
function itemOut(kind, item) {
  if (item.raw !== null && item.raw !== undefined) return item.raw;
  return kind === "low_lying" ? quad(item.box) : item.box.slice();
}

// The body of one group's full-list route: only the lists changed here, or null when none is.
function listBody(group, mapId, lists, changed) {
  const body = {map_id: mapId};
  for (const kind of kindsOf(group)) {
    if (changed.has(kind) && lists[kind]) body[KINDS[kind][5]] = lists[kind].map(i => itemOut(kind, i));
  }
  return Object.keys(body).length > 1 ? body : null;
}

function carpetBody(mapId, add, remove) {
  const body = {map_id: mapId};
  if (add.length) body.add = add.map(c => ({shape: c.shape, coords: c.coords, type: c.type, tassels: c.tassels,
                                             tassel_length: c.tassel_length}));
  if (remove.length) body.remove = remove.slice();
  return body.add || body.remove ? body : null;
}

// Catalogue of the app (Common.FURNITURE_TYPE): [type, name, width mm, depth mm].
const FURNITURE = [
  [1, "Single bed", 1000, 2000], [2, "Double bed", 1500, 2000], [3, "Armchair", 800, 700],
  [4, "Two-seat sofa", 1400, 600], [5, "Three-seat sofa", 2300, 700], [6, "Dining table and chairs", 1200, 800],
  [7, "Nightstand", 500, 400], [8, "Coffee table (round)", 1000, 1000], [9, "Toilet", 400, 600],
  [10, "Open litter box", 300, 500], [11, "Pet bed", 500, 400], [12, "Food bowl", 400, 200],
  [13, "Pee pad", 400, 600], [14, "Refrigerator", 600, 600], [15, "Washing machine", 600, 600],
  [16, "Enclosed litter box", 300, 500], [17, "Air conditioner", 400, 400], [18, "TV cabinet", 1600, 300],
  [19, "Bookshelf", 800, 300], [20, "Shoe cabinet", 800, 400], [21, "Wardrobe", 2000, 600], [22, "Plants", 300, 300],
  [23, "Floor mirror", 800, 400], [24, "L-shaped sofa", 2800, 1700], [25, "Coffee table (square)", 800, 800],
];
const MAX_FURNITURE = 30;

// The model's items (slice F): rows already deleted (edit type 3) are left out; types without a name are fixed.
function furnItems(model) {
  return model.filter(f => f.edit_type !== 3).map(f => ({
    id: f.id, type: f.type, name: f.name || "Furniture type " + f.type, fixed: !f.name, x: f.x, y: f.y, w: f.w,
    h: f.h, angle: f.angle || 0, box: [f.x0, f.y0, f.x1, f.y1], op: null}));
}

function furnBox(f) {
  if (Array.isArray(f.box) && f.box.length === 4) return f.box;
  return [f.x - f.w / 2, f.y - f.h / 2, f.x + f.w / 2, f.y + f.h / 2];
}

// Move by whole millimetres: the box moves with the centre.
function furnMove(f, dx, dy) {
  const b = furnBox(f);
  return {...f, x: f.x + dx, y: f.y + dy, box: [b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy],
          op: f.op || "move"};
}

// The app's rotate button: the angle steps by -90 and width and depth swap.
function furnRotate(f) {
  const w = f.h, h = f.w;
  return {...f, w, h, angle: (f.angle + 270) % 360, box: [f.x - w / 2, f.y - h / 2, f.x + w / 2, f.y + h / 2],
          op: f.op || "move"};
}

// read: the funiture_info rows the ids index; the add-on refuses a move or remove when /9 changed since.
function furnitureBody(mapId, items, read) {
  const body = {map_id: mapId};
  items = items.filter(f => !f.fixed);
  const add = items.filter(f => f.op === "add").map(f => ({type: f.type, x: f.x, y: f.y}));
  const move = items.filter(f => f.op === "move" && f.id !== null)
    .map(f => ({id: f.id, x: f.x, y: f.y, angle: f.angle}));
  const remove = items.filter(f => f.op === "remove" && f.id !== null).map(f => f.id);
  if (add.length) body.add = add;
  if (move.length) body.move = move;
  if (remove.length) body.remove = remove;
  if (move.length || remove.length) body.read = read;
  return Object.keys(body).length > 1 ? body : null;
}

// Merge: the first room, then the ticked ones (each once). The add-on asks for the first room's name.
function mergeRooms(first, ticked) {
  return [first, ...ticked.filter(r => r !== first)].filter((r, i, a) => r !== null && a.indexOf(r) === i);
}

const DEFAULT_PACKED = 33;

function packed(set) {
  if (!set || set.route === null || set.route === undefined || set.mop_water === null || set.mop_water === undefined ||
      set.mop_effect === null || set.mop_effect === undefined) return DEFAULT_PACKED;
  return set.route | set.mop_water << 4 | set.mop_effect << 8;
}

function shortcutTasks(rows) {
  if (!rows.length) return null;
  return [rows.map(r => [r.room, r.suction, r.water, r.times, r.clean, r.packed, r.temp])];
}

const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

function weekText(week) {
  if (typeof week !== "string" || week.length !== 7) return "?";
  const on = DAYS.filter((d, i) => week[i] === "1");
  return on.length ? on.join(" ") : "once";
}

// The straight walls of the visible rooms.
function fpWalls(fp, hidden) {
  const out = [];
  for (const r of fp ? fp.rooms : []) {
    if (hidden.has(r.id)) continue;
    r.walls.forEach((w, i) => {
      const v = w.orig[0] === w.orig[2];
      if (!v && w.orig[1] !== w.orig[3]) return;
      out.push({key: r.id + ":" + i, room: r.id, n: i + 1, vertical: v, pos: v ? w.x0 : w.y0,
                stored: v ? w.orig[0] : w.orig[1], seg: w});
    });
  }
  return out;
}

function wallMoveBody(mapId, wall, position) {
  return {map_id: mapId, room: wall.room, wall: wall.seg.orig.slice(), position};
}

// ---------------------------------------------------------------- talking to the add-on

async function request(method, path, body) {
  const init = {method, cache: "no-store", headers: {}};
  if (body !== undefined) {
    init.headers = {"Content-Type": "application/json"};
    init.body = JSON.stringify(body);
  }
  return fetch(path, init);
}

async function readJson(r) {
  try {
    return await r.json();
  } catch (e) {
    return null;
  }
}

async function get(path) {
  try {
    const r = await request("GET", path);
    return {status: r.status, data: await readJson(r)};
  } catch (e) {
    return {status: 0, data: null};
  }
}

async function post(path, body) {
  try {
    const r = await request("POST", path, body);
    return {status: r.status, data: await readJson(r)};
  } catch (e) {
    return {status: 0, data: null};
  }
}

// ---------------------------------------------------------------- state and UI helpers

const SUCTION = ["Quiet", "Standard", "Turbo", "Max"];
function wetLabel(n) {
  const band = n <= 5 ? "Slightly Dry" : n <= 26 ? "Moist" : "Wet";
  const tag = (n === 5 || n === 16 || n === 27) ? ", preset" : "";
  return n + " / 32 (" + band + tag + ")";
}
const WETNESS = Array.from({length: 32}, (v, i) => [i + 1, wetLabel(i + 1)]);
const MATERIAL = {0: "None", 1: "Wood", 2: "Tile"};
const MODES = [[0, "Vacuum"], [1, "Mop"], [2, "Vacuum and mop"]];
const CLEAN_TYPES = [[0, "Vacuum"], [1, "Mop"], [2, "Vacuum and mop"], [3, "Mop after vacuum"]];
const NUMBERS = (n, name) => Array.from({length: n}, (v, i) => [i, name + " " + i]);
const CARPET_TYPES = {5: "long pile", 6: "short pile", 7: "other"};
const CLEANSET_FROM = {0: "Detected carpet", 1: "Added carpet", 2: "Room carpet"};
const CLEANSET_TYPES = [[1, "Avoid"], [2, "Lift the mop"], [3, "Remove the mop"], [6, "Ignore"], [7, "Cross"]];
const CLEANSET_BITS = [[1, "First"], [2, "Boost"], [4, "Fine"], [8, "Side brush"], [16, "Raise"]];
const TEMP_NAME = "temporary map", NEW_MAP = "new map";
const CUSTOM_CLEAN = 25;
const TABS = ["rooms", "zones", "carpets", "structure", "x", "tasks", "floors"];

const ROOM_PALETTE_LIGHT = [
  "#bfd9f7", "#f5cfa8", "#bfe5c8", "#dfc4eb",
  "#bce3e0", "#f7c6c7", "#e8dfa8", "#c8cdf5"
];
const ROOM_PALETTE_DARK = [
  "#27466b", "#5c4228", "#275239", "#4b335c",
  "#234e52", "#5c2f38", "#544b24", "#323a63"
];

const S = {
  map: null, edits: null, editsWhy: "", vault: null, vaultWhy: "", rooms: null, roomsWhy: "",
  lists: null, changed: new Set(), carpetAdd: [], carpetRemove: new Set(), furn: null, furnRead: null, cruisePoints: [],
  shortcuts: null, shortcutsWhy: "", scTasks: {}, cruise: null, cruiseWhy: "", dnd: null, dndWhy: "",
  mf: null, drag: null, splitLine: null, busy: false,
  tab: "rooms", selRoom: null, selShape: null, mergePickMode: false, spaceDown: false,
  layers: {labels: true, zones: true, carpets: true, walls: true, furniture: true},
  seg: null, texCache: null, view: null, fittedMapId: null, floorDraft: {}, syncTimer: null, syncTarget: null
};

function $(id) { return document.getElementById(id); }

function say(text) { $("status").textContent = text || ""; }

function why(res) {
  if (res.data && typeof res.data.error === "string") return res.data.error;
  return res.status ? "HTTP " + res.status : "no answer from the add-on";
}

function ok(res) { return res.status === 200 && !(res.data && res.data.ok === false); }

function mapSignature() {
  if (!S.map || !S.map.map) return "";
  return JSON.stringify([S.map.map_id, S.map.name, S.map.rotation, S.map.rooms, S.map.lists, S.map.carpets,
                         S.map.furniture, S.map.floor_plan]);
}

function stopSyncWatch() {
  if (S.syncTimer !== null) {
    clearTimeout(S.syncTimer);
    S.syncTimer = null;
  }
  S.syncTarget = null;
  $("sync-badge").hidden = true;
}

// Gentle GET-only background poll after a map edit so the canvas updates automatically when /9 lands.
function startSyncWatch(beforeSig) {
  stopSyncWatch();
  S.syncTarget = beforeSig;
  $("sync-badge").hidden = false;
  let left = 22;
  const tick = async () => {
    S.syncTimer = null;
    if (S.busy) {
      S.syncTimer = setTimeout(tick, 2000);
      return;
    }
    await Promise.all([loadMap(), loadEdits(), loadRooms()]);
    render();
    const pending = S.rooms && Array.isArray(S.rooms.pending) && S.rooms.pending.length > 0;
    if (mapSignature() !== S.syncTarget && !pending) {
      stopSyncWatch();
      say("Map updated from robot.");
      return;
    }
    left -= 1;
    if (left > 0) S.syncTimer = setTimeout(tick, 2500);
    else stopSyncWatch();
  };
  S.syncTimer = setTimeout(tick, 2200);
}

// tasks: the action was on shortcuts, cruise or do-not-disturb, so those lists are read again (not the map)
async function after(res, done, tasks, watchSync) {
  const prevSig = mapSignature();
  if (ok(res)) say(done);
  else say("Not done (" + (res.status || "no answer") + "): " + why(res));
  if (tasks) {
    await loadTasks();
    renderTasks();
  } else {
    await refresh(false);
    if (ok(res) && watchSync !== false) startSyncWatch(prevSig);
  }
}

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null) n.textContent = String(text);
  return n;
}

function button(text, act, data, label, cls) {
  const b = el("button", cls || null, text);
  b.type = "button";
  b.dataset.act = act;
  for (const [k, v] of Object.entries(data || {})) b.dataset[k] = String(v);
  if (label) b.setAttribute("aria-label", label);
  return b;
}

function select(id, label, options, value) {
  const s = el("select");
  s.id = id;
  s.setAttribute("aria-label", label);
  for (const [v, text] of options) {
    const o = el("option", null, text);
    o.value = String(v);
    s.append(o);
  }
  if (value !== null && value !== undefined) s.value = String(value);
  return s;
}

function svgEl(tag, cls) {
  const n = document.createElementNS($("overlay").namespaceURI, tag);
  if (cls) n.setAttribute("class", cls);
  return n;
}

function int(id) {
  const node = $(id);
  if (!node) return null;
  const v = node.value;
  return v === "" ? null : Number(v);
}

function checkbox(id, label, checked) {
  const c = el("input");
  c.type = "checkbox";
  c.id = id;
  c.checked = !!checked;
  c.setAttribute("aria-label", label);
  return c;
}

function keepValues(root) {
  const out = {};
  for (const n of root.querySelectorAll("input, select")) {
    if (n.id) out[n.id] = n.type === "checkbox" ? n.checked : n.value;
  }
  return out;
}

function restoreValues(root, kept) {
  for (const n of root.querySelectorAll("input, select")) {
    if (!(n.id in kept)) continue;
    if (n.type === "checkbox") n.checked = kept[n.id];
    else n.value = kept[n.id];
  }
}

function rooms() { return S.map && S.map.map ? S.map.rooms : []; }

function room(id) { return rooms().find(r => r.id === id) || null; }

function selectedName() {
  const m = S.map && S.map.maps ? S.map.maps.find(e => e.selected) : null;
  return m ? m.name : null;
}

function isDark() {
  return typeof window !== "undefined" && window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
}

function fmtSizeMm(box, isLine) {
  if (!box) return "";
  if (isLine) {
    const len = Math.hypot(box[2] - box[0], box[3] - box[1]);
    return (len / 1000).toFixed(2) + " m";
  }
  const w = Math.abs(box[2] - box[0]) / 1000, h = Math.abs(box[3] - box[1]) / 1000;
  return w.toFixed(2) + " x " + h.toFixed(2) + " m";
}

// ---------------------------------------------------------------- loading (reads only)

async function loadMap() {
  const res = await get("api/map");
  S.map = res.status === 200 && res.data ? res.data : null;
  const fresh = S.map && S.map.map && S.map.lists ? S.map.lists : null;
  if (!fresh) {
    if (!S.changed.size) S.lists = null;
  } else {
    S.lists = S.lists || {};
    for (const kind of Object.keys(KINDS)) {
      if (!S.changed.has(kind)) S.lists[kind] = fresh[kind] ? fresh[kind].map(i => ({box: i.box, raw: i.raw})) : null;
    }
  }
  const furn = S.map && S.map.map && Array.isArray(S.map.furniture) ? S.map.furniture : null;
  if (!S.furn || !S.furn.some(f => f.op)) {
    S.furn = furn ? furnItems(furn) : null;
    S.furnRead = furn ? furn.map(f => f.raw) : null;
  }
  if (S.map && S.map.map && S.map.rooms && S.map.rooms.length) {
    if (!S.selRoom || !S.map.rooms.some(r => r.id === S.selRoom)) {
      const firstVis = S.map.rooms.find(r => !r.hidden) || S.map.rooms[0];
      S.selRoom = firstVis ? firstVis.id : null;
    }
  }
  return res;
}

async function loadEdits() {
  const res = await get("api/mapedit/edits");
  S.edits = res.status === 200 && res.data && Array.isArray(res.data.edits) ? res.data.edits : null;
  S.editsWhy = S.edits ? "" : why(res);
}

async function loadVault() {
  const res = await get("api/mapvault");
  S.vault = res.status === 200 && res.data && Array.isArray(res.data.entries) ? res.data.entries : null;
  S.vaultWhy = S.vault ? "" : why(res);
}

async function loadRooms() {
  const res = await get("api/rooms");
  S.rooms = res.status === 200 && res.data ? res.data : null;
  S.roomsWhy = S.rooms ? "" : why(res);
}

async function refresh(announce) {
  const [m] = await Promise.all([loadMap(), loadEdits(), loadVault(), loadRooms()]);
  render();
  if (announce !== false) say(S.map ? (S.map.map ? "Map loaded." : S.map.reason) : "Map not available: " + why(m));
}

async function loadShortcuts() {
  const res = await get("api/shortcuts");
  if (res.status === 200 && res.data && Array.isArray(res.data.shortcuts)) S.shortcuts = res.data;
  S.shortcutsWhy = res.status === 200 ? "" : why(res);
}

async function loadCruise() {
  const res = await get("api/cruise");
  if (res.status === 200 && res.data && Array.isArray(res.data.tasks)) S.cruise = res.data;
  S.cruiseWhy = res.status === 200 ? "" : why(res);
}

async function loadDnd() {
  const res = await get("api/settings/dnd");
  if (res.status === 200 && res.data && Array.isArray(res.data.periods)) S.dnd = res.data;
  S.dndWhy = res.status === 200 ? "" : why(res);
}

async function loadTasks() {
  await Promise.all([loadShortcuts(), loadCruise(), loadDnd()]);
}

// ---------------------------------------------------------------- architectural pixel segmentation & canvas shader

function classifyPngPixel(r, g, b, a) {
  if (a < 16) return {kind: "outside", ci: -1};
  if (Math.abs(r - g) <= 8 && Math.abs(g - b) <= 8) {
    return r < 170 ? {kind: "wall", ci: -1} : {kind: "floor", ci: -1};
  }
  const pal = [[110, 165, 235], [240, 165, 100], [115, 200, 130], [200, 130, 215]];
  let best = 0, bestD = Infinity;
  for (let i = 0; i < 4; i++) {
    const dr = r - pal[i][0], dg = g - pal[i][1], db = b - pal[i][2];
    const d = dr * dr + dg * dg + db * db;
    if (d < bestD) {
      bestD = d;
      best = i;
    }
  }
  return {kind: "room", ci: best};
}

function segmentMapImage(img, m) {
  const w = img.naturalWidth, h = img.naturalHeight;
  if (!w || !h || !m || !m.map) return null;
  const off = document.createElement("canvas");
  off.width = w;
  off.height = h;
  const ctx = off.getContext("2d");
  ctx.drawImage(img, 0, 0);
  const rgba = ctx.getImageData(0, 0, w, h).data;
  const n = w * h;
  const grid = new Uint8Array(n);
  const ciBuf = new Int8Array(n);
  ciBuf.fill(-1);

  let minX = w, minY = h, maxX = -1, maxY = -1;
  for (let y = 0; y < h; y++) {
    const row = y * w;
    for (let x = 0; x < w; x++) {
      const idx = row + x, o = idx * 4;
      const cls = classifyPngPixel(rgba[o], rgba[o + 1], rgba[o + 2], rgba[o + 3]);
      if (cls.kind === "outside") {
        grid[idx] = 0;
      } else {
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
        if (cls.kind === "wall") grid[idx] = 255;
        else if (cls.kind === "floor") grid[idx] = 254;
        else {
          grid[idx] = 253;
          ciBuf[idx] = cls.ci;
        }
      }
    }
  }
  if (maxX < minX) {
    minX = 0; minY = 0; maxX = Math.max(0, w - 1); maxY = Math.max(0, h - 1);
  }

  const rList = [];
  for (const r of m.rooms || []) {
    if (r.x0 === null || r.x === null) continue;
    const tl = toPx(m, r.x0, r.y1), br = toPx(m, r.x1, r.y0), sd = toPx(m, r.x, r.y);
    const ci = typeof r.color_index === "number" ? r.color_index : (r.id % 4);
    rList.push({
      id: r.id, ci,
      bx0: Math.floor(Math.min(tl.x, br.x)) - 3, by0: Math.floor(Math.min(tl.y, br.y)) - 3,
      bx1: Math.ceil(Math.max(tl.x, br.x)) + 3, by1: Math.ceil(Math.max(tl.y, br.y)) + 3,
      sx: Math.round(sd.x), sy: Math.round(sd.y)
    });
  }

  const q = new Int32Array(n);
  for (const rm of rList) {
    let start = -1;
    for (let rad = 0; rad <= 7 && start === -1; rad++) {
      for (let dy = -rad; dy <= rad && start === -1; dy++) {
        for (let dx = -rad; dx <= rad && start === -1; dx++) {
          const px = rm.sx + dx, py = rm.sy + dy;
          if (px >= 0 && px < w && py >= 0 && py < h) {
            const k = py * w + px;
            if (grid[k] === 253 && ciBuf[k] === rm.ci) start = k;
          }
        }
      }
    }
    if (start === -1) continue;
    let head = 0, tail = 0;
    q[tail++] = start;
    grid[start] = rm.id;
    while (head < tail) {
      const cur = q[head++], cy = Math.floor(cur / w), cx = cur - cy * w;
      const nbs = [
        cx > rm.bx0 && cx > 0 ? cur - 1 : -1,
        cx < rm.bx1 && cx + 1 < w ? cur + 1 : -1,
        cy > rm.by0 && cy > 0 ? cur - w : -1,
        cy < rm.by1 && cy + 1 < h ? cur + w : -1
      ];
      for (let i = 0; i < 4; i++) {
        const nb = nbs[i];
        if (nb >= 0 && grid[nb] === 253 && ciBuf[nb] === rm.ci) {
          grid[nb] = rm.id;
          q[tail++] = nb;
        }
      }
    }
  }

  for (let y = minY; y <= maxY; y++) {
    const row = y * w;
    for (let x = minX; x <= maxX; x++) {
      const idx = row + x;
      if (grid[idx] !== 253) continue;
      const ci = ciBuf[idx];
      let bestId = 254, bestDist = Infinity;
      for (const rm of rList) {
        if (rm.ci === ci && x >= rm.bx0 && x <= rm.bx1 && y >= rm.by0 && y <= rm.by1) {
          const d = (x - rm.sx) * (x - rm.sx) + (y - rm.sy) * (y - rm.sy);
          if (d < bestDist) {
            bestDist = d;
            bestId = rm.id;
          }
        }
      }
      grid[idx] = bestId;
    }
  }

  const pad = Math.max(10, Math.round(Math.max(maxX - minX, maxY - minY) * 0.06));
  const cx0 = Math.max(0, minX - pad), cy0 = Math.max(0, minY - pad);
  const cx1 = Math.min(w, maxX + pad + 1), cy1 = Math.min(h, maxY + pad + 1);
  return {grid, width: w, height: h, crop: {x: cx0, y: cy0, w: Math.max(1, cx1 - cx0), h: Math.max(1, cy1 - cy0)},
          mapId: m.map_id};
}

function roomFloorInfo(rid) {
  if (S.floorDraft[rid]) return S.floorDraft[rid];
  const fmNode = $("fm-" + rid), fdNode = $("fd-" + rid);
  if (fmNode && fmNode.value !== "") {
    return {material: Number(fmNode.value), direction: fdNode && fdNode.value !== "" ? Number(fdNode.value) : 0};
  }
  const live = S.rooms && S.rooms.rooms ? S.rooms.rooms.find(x => x.id === rid) : null;
  if (live && live.material !== null && live.material !== undefined) {
    return {material: live.material, direction: live.direction || 0};
  }
  const saved = room(rid);
  if (saved && saved.material !== null && saved.material !== undefined) {
    return {material: saved.material, direction: saved.direction || 0};
  }
  return {material: 0, direction: 0};
}

function parseHexRgb(hex) {
  const v = parseInt(hex.slice(1), 16);
  return [(v >> 16) & 255, (v >> 8) & 255, v & 255];
}

function stageMetrics() {
  const box = $("stage").getBoundingClientRect();
  return {w: Math.max(200, Math.round(box.width || 640)), h: Math.max(160, Math.round(box.height || 480))};
}

function ensureView(forceFit) {
  const m = S.map;
  if (!m || !m.map) {
    S.view = null;
    return null;
  }
  const fullW = m.width * m.scale, fullH = m.height * m.scale;
  const base = S.seg && S.seg.mapId === m.map_id ? S.seg.crop : {x: 0, y: 0, w: fullW, h: fullH};
  if (forceFit || !S.view || S.fittedMapId !== m.map_id) {
    S.view = {cx: base.x + base.w / 2, cy: base.y + base.h / 2, zoom: 1, baseW: base.w, baseH: base.h};
    if (S.seg && S.seg.mapId === m.map_id) S.fittedMapId = m.map_id;
  }
  const st = stageMetrics(), aspect = st.w / st.h;
  let fitW = S.view.baseW, fitH = S.view.baseH;
  if (fitW / fitH > aspect) fitH = fitW / aspect;
  else fitW = fitH * aspect;
  const vw = fitW / S.view.zoom, vh = fitH / S.view.zoom;
  $("zoom-label").textContent = Math.round(S.view.zoom * 100) + "%";
  return {x: S.view.cx - vw / 2, y: S.view.cy - vh / 2, w: vw, h: vh, stageW: st.w, stageH: st.h};
}

function activeMergeSet() {
  const out = new Set();
  if (S.tab !== "x") return out;
  const a = int("x-merge-a");
  if (a !== null) out.add(a);
  for (const r of rooms()) {
    const cb = $("xm-" + r.id);
    if (cb && cb.checked) out.add(r.id);
  }
  return out;
}

function drawMapCanvas(vb) {
  const canvas = $("map-canvas"), m = S.map;
  if (!canvas) return;
  const dpr = (typeof window !== "undefined" && window.devicePixelRatio) || 1;
  const cw = Math.round((vb ? vb.stageW : 640) * dpr), ch = Math.round((vb ? vb.stageH : 480) * dpr);
  if (canvas.width !== cw || canvas.height !== ch) {
    canvas.width = cw;
    canvas.height = ch;
  }
  const ctx = canvas.getContext("2d");
  const dark = isDark();
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.fillStyle = dark ? "#131a24" : "#eef2f7";
  ctx.fillRect(0, 0, cw, ch);

  if (!m || !m.map || !vb) return;

  // Subtle architectural background grid (1 m spacing)
  const scaleX = cw / vb.w, scaleY = ch / vb.h;
  const meterPx = (1000 / m.grid) * m.scale;
  if (meterPx * scaleX >= 18) {
    ctx.strokeStyle = dark ? "rgba(148, 163, 184, 0.08)" : "rgba(100, 116, 139, 0.09)";
    ctx.lineWidth = 1;
    const gx0 = Math.floor(vb.x / meterPx) * meterPx, gy0 = Math.floor(vb.y / meterPx) * meterPx;
    ctx.beginPath();
    for (let gx = gx0; gx <= vb.x + vb.w; gx += meterPx) {
      const sx = (gx - vb.x) * scaleX;
      ctx.moveTo(sx, 0);
      ctx.lineTo(sx, ch);
    }
    for (let gy = gy0; gy <= vb.y + vb.h; gy += meterPx) {
      const sy = (gy - vb.y) * scaleY;
      ctx.moveTo(0, sy);
      ctx.lineTo(cw, sy);
    }
    ctx.stroke();
  }

  if (!S.seg || S.seg.mapId !== m.map_id) {
    const img = $("map-img");
    if (img && img.complete && img.naturalWidth > 0) {
      ctx.setTransform(scaleX, 0, 0, scaleY, -vb.x * scaleX, -vb.y * scaleY);
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(img, 0, 0);
    }
    return;
  }

  // Build textured image buffer at map pixel resolution, cached across pan/zoom/drag frames
  const seg = S.seg, w = seg.width, h = seg.height, grid = seg.grid;
  const mergeSet = activeMergeSet();
  const focusRoom = S.tab === "rooms" ? S.selRoom : null;
  const floorKey = (m.rooms || []).map(r => {
    const fl = roomFloorInfo(r.id);
    return r.id + ":" + (r.hidden ? 1 : 0) + ":" + (fl.material || 0) + ":" + (fl.direction || 0);
  }).join(",");
  const cacheKey = [m.map_id, w, h, dark ? 1 : 0, focusRoom, [...mergeSet].join(","), floorKey].join("|");

  let off = S.texCache && S.texCache.key === cacheKey && S.texCache.seg === seg ? S.texCache.canvas : null;
  if (!off) {
    off = document.createElement("canvas");
    off.width = w;
    off.height = h;
    const octx = off.getContext("2d");
    const imgData = octx.createImageData(w, h);
    const out = imgData.data;

    const pal = dark ? ROOM_PALETTE_DARK : ROOM_PALETTE_LIGHT;
    const roomColor = {}, roomMat = {}, roomDir = {}, roomHidden = {};
    for (const r of m.rooms || []) {
      const ci = typeof r.color_index === "number" ? r.color_index : (r.id % pal.length);
      let rgb = parseHexRgb(pal[ci % pal.length]);
      if (r.hidden) {
        rgb = dark ? [34, 42, 54] : [214, 220, 228];
      } else if (mergeSet.has(r.id)) {
        rgb = [Math.min(255, Math.round(rgb[0] * 0.72 + 124 * 0.28)),
               Math.min(255, Math.round(rgb[1] * 0.72 + 58 * 0.28)),
               Math.min(255, Math.round(rgb[2] * 0.72 + 237 * 0.28))];
      } else if (focusRoom === r.id) {
        rgb = dark
          ? [Math.min(255, rgb[0] + 24), Math.min(255, rgb[1] + 28), Math.min(255, rgb[2] + 36)]
          : [Math.min(255, rgb[0] + 14), Math.min(255, rgb[1] + 16), Math.min(255, rgb[2] + 20)];
      }
      roomColor[r.id] = rgb;
      const fl = roomFloorInfo(r.id);
      roomMat[r.id] = fl.material || 0;
      roomDir[r.id] = fl.direction || 0;
      roomHidden[r.id] = !!r.hidden;
    }

    const wallRgb = dark ? [196, 208, 224] : [45, 58, 75];
    const floorRgb = dark ? [44, 55, 70] : [222, 228, 236];
    const plankPitch = Math.max(4, Math.round(m.scale * 3));
    const plankLen = plankPitch * 5;
    const tilePitch = Math.max(5, Math.round(m.scale * 4));

    for (let y = 0; y < h; y++) {
      const row = y * w;
      for (let x = 0; x < w; x++) {
        const idx = row + x, cell = grid[idx];
        if (cell === 0) continue;
        const o = idx * 4;
        if (cell === 255) {
          out[o] = wallRgb[0];
          out[o + 1] = wallRgb[1];
          out[o + 2] = wallRgb[2];
          out[o + 3] = 255;
          continue;
        }
        const base = cell === 254 ? floorRgb : (roomColor[cell] || floorRgb);
        let r = base[0], g = base[1], b = base[2];

        const nearWall = (x > 0 && grid[idx - 1] === 255) || (y > 0 && grid[idx - w] === 255);
        if (nearWall) {
          const f = dark ? 0.84 : 0.91;
          r = Math.round(r * f); g = Math.round(g * f); b = Math.round(b * f);
        }

        if (cell >= 1 && cell <= 63 && !roomHidden[cell]) {
          const mat = roomMat[cell];
          if (mat === 1) {
            const vert = roomDir[cell] === 90;
            const across = vert ? x : y, along = vert ? y : x;
            const band = Math.floor(across / plankPitch);
            const seam = (across % plankPitch) === 0 || ((along + (band % 2) * Math.floor(plankLen / 2)) % plankLen) === 0;
            if (seam) {
              const sf = dark ? 0.82 : 0.88;
              r = Math.round(r * sf); g = Math.round(g * sf); b = Math.round(b * sf);
            } else if (band % 2 === 1) {
              const tf = dark ? 1.05 : 0.97;
              r = Math.min(255, Math.round(r * tf));
              g = Math.min(255, Math.round(g * tf));
              b = Math.min(255, Math.round(b * tf));
            }
          } else if (mat === 2) {
            if ((x % tilePitch) === 0 || (y % tilePitch) === 0) {
              const gf = dark ? 0.8 : 0.87;
              r = Math.round(r * gf); g = Math.round(g * gf); b = Math.round(b * gf);
            }
          }
          if (focusRoom === cell) {
            const edge = (x > 0 && grid[idx - 1] !== cell && grid[idx - 1] !== 255) ||
                         (x + 1 < w && grid[idx + 1] !== cell && grid[idx + 1] !== 255) ||
                         (y > 0 && grid[idx - w] !== cell && grid[idx - w] !== 255) ||
                         (y + 1 < h && grid[idx + w] !== cell && grid[idx + w] !== 255);
            if (edge) {
              r = 37; g = 99; b = 235;
            }
          }
        }

        out[o] = r;
        out[o + 1] = g;
        out[o + 2] = b;
        out[o + 3] = 255;
      }
    }
    octx.putImageData(imgData, 0, 0);
    S.texCache = {key: cacheKey, seg, canvas: off};
  }

  ctx.setTransform(scaleX, 0, 0, scaleY, -vb.x * scaleX, -vb.y * scaleY);
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(off, 0, 0);

  // Draw detected ultrasonic carpet runs & polygon carpets when Carpets layer is on
  if (S.layers.carpets) {
    const runs = m.carpet_runs;
    if (Array.isArray(runs) && runs.length >= 3) {
      ctx.fillStyle = dark ? "rgba(250, 204, 21, 0.2)" : "rgba(180, 130, 20, 0.18)";
      const sc = m.scale;
      for (let i = 0; i + 2 < runs.length; i += 3) {
        const rx = runs[i] * sc, ry = (m.height - 1 - runs[i + 1]) * sc, rw = runs[i + 2] * sc;
        ctx.fillRect(rx, ry, rw, sc);
      }
    }
    for (const dc of m.detected_carpets || []) {
      if (dc.kind === "poly" && Array.isArray(dc.points) && dc.points.length >= 6) {
        ctx.save();
        ctx.beginPath();
        for (let i = 0; i + 1 < dc.points.length; i += 2) {
          const p = toPx(m, dc.points[i], dc.points[i + 1]);
          if (i === 0) ctx.moveTo(p.x, p.y);
          else ctx.lineTo(p.x, p.y);
        }
        ctx.closePath();
        ctx.fillStyle = dark ? "rgba(250, 204, 21, 0.16)" : "rgba(202, 138, 4, 0.14)";
        ctx.fill();
        ctx.strokeStyle = dark ? "rgba(250, 204, 21, 0.55)" : "rgba(161, 98, 7, 0.5)";
        ctx.lineWidth = 1.5 / Math.max(0.5, scaleX / dpr);
        ctx.stroke();
        ctx.restore();
      }
    }
  }
}

function onMapImageLoad() {
  const img = $("map-img"), m = S.map;
  if (!img || !m || !m.map) return;
  const firstForMap = S.fittedMapId !== m.map_id;
  S.seg = segmentMapImage(img, m);
  if (firstForMap) S.view = null;
  renderOverlay();
}

// ---------------------------------------------------------------- rendering

let lastImgMapKey = "";

function render() {
  const m = S.map, img = $("map-img");
  const note = $("map-note");
  if (m && !m.map && m.reason) {
    note.textContent = m.reason;
    note.hidden = false;
  } else {
    note.textContent = "";
    note.hidden = true;
  }
  const badge = $("map-badge");
  if (m && m.map) {
    badge.textContent = m.name + " (#" + m.map_id + ")";
    badge.hidden = false;
    const key = m.map_id + ":" + m.width + "x" + m.height + ":" + m.rotation + ":" + (S.edits ? S.edits.length : 0);
    if (key !== lastImgMapKey) {
      lastImgMapKey = key;
      img.src = "api/map/image?map=" + m.map_id + "&v=" + Date.now();
    }
    img.alt = "Image of the saved map " + m.name;
    img.hidden = false;
  } else {
    badge.hidden = true;
    img.hidden = true;
    S.seg = null;
  }
  syncToolHighlight();
  renderDirtyBanner();
  renderOverlay();
  renderZones();
  renderCarpets();
  renderFurniture();
  renderWalls();
  renderRooms();
  renderMaps();
  renderEdits();
  renderVault();
  renderX();
  renderTasks();
}

function renderTasks() {
  renderShortcuts();
  renderCruise();
  renderDnd();
}

function changedFloorItems() {
  const live = S.rooms && S.rooms.rooms ? S.rooms.rooms : [], items = [];
  for (const r of rooms()) {
    if (!$("fm-" + r.id)) continue;
    const set = live.find(x => x.id === r.id) || {};
    const curMat = set.material !== undefined && set.material !== null ? set.material : r.material;
    const curDir = set.direction !== undefined && set.direction !== null ? set.direction : (r.direction || 0);
    const material = int("fm-" + r.id), direction = int("fd-" + r.id);
    if (material === null) continue;
    if (material === curMat && (material !== 1 || direction === curDir)) continue;
    items.push(material === 1 ? {room: r.id, material, direction: direction || 0} : {room: r.id, material});
  }
  return items;
}

function dirtyParts() {
  const parts = [];
  if (S.map && S.map.map && S.lists) {
    if (listBody("zones", S.map.map_id, S.lists, S.changed)) parts.push("Zones");
    if (listBody("thresholds", S.map.map_id, S.lists, S.changed)) parts.push("Thresholds");
    if (listBody("curtains", S.map.map_id, S.lists, S.changed)) parts.push("Curtains");
    if (listBody("low_lying", S.map.map_id, S.lists, S.changed)) parts.push("Low areas");
  }
  if (S.carpetAdd.length || S.carpetRemove.size) parts.push("Carpets");
  if (S.map && S.map.map && S.furn && furnitureBody(S.map.map_id, S.furn, S.furnRead)) parts.push("Furniture");
  const w = pickedWall(), to = w ? int("wall-pos") : null;
  if (w && to !== null && to !== w.pos) parts.push("Wall move");
  if (changedFloorItems().length) parts.push("Floor materials");
  return parts;
}

function renderDirtyBanner() {
  const parts = dirtyParts(), bar = $("dirty-bar");
  if (!parts.length) {
    bar.hidden = true;
    return;
  }
  $("dirty-text").textContent = "Unsaved changes: " + parts.join(", ");
  bar.hidden = false;
}

function isSel(type, kind, index) {
  return !!(S.selShape && S.selShape.type === type && S.selShape.kind === kind && S.selShape.index === index);
}

function selectedShapeInfo() {
  const sel = S.selShape;
  if (!sel || !S.map || !S.map.map) return null;
  if (sel.type === "list" && S.lists && S.lists[sel.kind] && S.lists[sel.kind][sel.index]) {
    const it = S.lists[sel.kind][sel.index], isLine = KINDS[sel.kind][3] === "line";
    if (!it.box) return null;
    return {label: KINDS[sel.kind][0] + " " + (sel.index + 1), box: it.box, isLine, canRot: false};
  }
  if (sel.type === "carpetAdd" && S.carpetAdd[sel.index]) {
    const c = S.carpetAdd[sel.index];
    return {label: "New carpet " + (sel.index + 1), box: c.box, isLine: false, canRot: false};
  }
  if (sel.type === "carpetSaved" && S.map.carpets) {
    const c = S.map.carpets.find(x => x.id === sel.index);
    if (!c) return null;
    return {label: "Carpet " + c.id, box: c.box, isLine: false, canRot: false};
  }
  if (sel.type === "furn" && S.furn && S.furn[sel.index]) {
    const f = S.furn[sel.index];
    if (f.fixed || f.op === "remove") return null;
    return {label: f.name, box: furnBox(f), isLine: false, canRot: f.id !== null, noResize: true};
  }
  if (sel.type === "split" && S.splitLine) {
    return {label: "Room split line", box: S.splitLine, isLine: true, canRot: false};
  }
  return null;
}

function renderSelBanner() {
  const info = selectedShapeInfo(), bar = $("sel-bar");
  if (!info) {
    bar.hidden = true;
    return;
  }
  $("sel-text").textContent = "Selected: " + info.label + " (" + fmtSizeMm(info.box, info.isLine) + ")";
  $("sel-rot").hidden = !info.canRot;
  bar.hidden = false;
}

function label(svg, g, x, y, text, cls) {
  const p = toPx(g, x, y), t = svgEl("text", cls);
  t.setAttribute("x", p.x);
  t.setAttribute("y", p.y);
  t.setAttribute("text-anchor", "middle");
  t.setAttribute("dominant-baseline", "central");
  t.textContent = text;
  svg.append(t);
  return t;
}

function drawHandles(svg, g, box, isLine, rPx) {
  const pts = isLine
    ? [toPx(g, box[0], box[1]), toPx(g, box[2], box[3])]
    : [toPx(g, box[0], box[1]), toPx(g, box[2], box[1]), toPx(g, box[2], box[3]), toPx(g, box[0], box[3])];
  pts.forEach((p, idx) => {
    const c = svgEl("circle", "handle");
    c.setAttribute("cx", p.x);
    c.setAttribute("cy", p.y);
    c.setAttribute("r", rPx);
    c.dataset.handle = String(idx);
    svg.append(c);
  });
}

function shape(svg, g, kind, item, n, cls, title_, text, selected) {
  const a = toPx(g, item[0], item[1]), b = toPx(g, item[2], item[3]);
  const isLine = kind === "split" || (KINDS[kind] && KINDS[kind][3] === "line");
  if (isLine) {
    const hit = svgEl("line", "shape-hit");
    hit.setAttribute("x1", a.x);
    hit.setAttribute("y1", a.y);
    hit.setAttribute("x2", b.x);
    hit.setAttribute("y2", b.y);
    svg.append(hit);
  }
  let node;
  const fullCls = cls + (selected ? " selected-shape" : "");
  if (kind === "ellipse") {
    node = svgEl("ellipse", fullCls);
    node.setAttribute("cx", (a.x + b.x) / 2);
    node.setAttribute("cy", (a.y + b.y) / 2);
    node.setAttribute("rx", Math.abs(b.x - a.x) / 2);
    node.setAttribute("ry", Math.abs(b.y - a.y) / 2);
  } else if (isLine) {
    node = svgEl("line", fullCls);
    node.setAttribute("x1", a.x);
    node.setAttribute("y1", a.y);
    node.setAttribute("x2", b.x);
    node.setAttribute("y2", b.y);
  } else {
    node = svgEl("rect", fullCls);
    node.setAttribute("x", Math.min(a.x, b.x));
    node.setAttribute("y", Math.min(a.y, b.y));
    node.setAttribute("width", Math.abs(b.x - a.x));
    node.setAttribute("height", Math.abs(b.y - a.y));
  }
  const title = svgEl("title");
  title.textContent = title_ || (kind === "split" ? "Split line" : KINDS[kind][0] + " " + n);
  node.append(title);
  svg.append(node);
  const tag = text !== undefined ? text : kind === "split" ? null : KINDS[kind][1] + n;
  if (tag) label(svg, g, (item[0] + item[2]) / 2, (item[1] + item[3]) / 2, tag, "shape-tag");
}

function renderRoomPill(svg, m, r, fs) {
  if (r.x === null) return;
  const p = toPx(m, r.x, r.y);
  const live = S.rooms && S.rooms.rooms ? S.rooms.rooms.find(x => x.id === r.id) : null;
  const ord = live && live.order ? "#" + live.order + " " : "";
  const fl = roomFloorInfo(r.id);
  const matTag = fl.material === 1 ? (fl.direction === 90 ? " · Wood V" : " · Wood H") : fl.material === 2 ? " · Tile" : "";
  const txt = ord + (r.hidden ? r.name + " (hidden)" : r.name) + matTag;
  const mergePicked = activeMergeSet().has(r.id);
  const isActive = (S.selRoom === r.id && S.tab === "rooms") || mergePicked;

  const padX = fs * 0.55, pillH = fs * 1.48, pillW = Math.max(fs * 2.8, txt.length * fs * 0.56 + padX * 2);
  const rect = svgEl("rect", "room-pill" + (mergePicked ? " merge-pick" : isActive ? " active" : ""));
  rect.setAttribute("x", p.x - pillW / 2);
  rect.setAttribute("y", p.y - pillH / 2);
  rect.setAttribute("width", pillW);
  rect.setAttribute("height", pillH);
  rect.setAttribute("rx", pillH / 2);
  svg.append(rect);

  const t = label(svg, m, r.x, r.y, txt,
    "room-label" + (r.hidden ? " hidden-room" : "") + (isActive ? " active-label" : ""));
  t.setAttribute("font-size", fs * 0.88);
}

function renderOverlay() {
  const svg = $("overlay"), m = S.map;
  const mode = $("draw-mode").value;
  svg.setAttribute("class", S.drag && S.drag.kind === "pan" ? "panning" : mode ? "drawing-mode" : "");
  svg.replaceChildren();
  renderDirtyBanner();
  renderSelBanner();

  if (!m || !m.map) {
    svg.setAttribute("viewBox", "0 0 1 1");
    drawMapCanvas(null);
    return;
  }

  const vb = ensureView(false);
  svg.setAttribute("viewBox", vb.x + " " + vb.y + " " + vb.w + " " + vb.h);
  drawMapCanvas(vb);

  const pxPerScreen = vb.w / Math.max(240, vb.stageW);
  const fs = Math.max(2.5, 12.5 * pxPerScreen);
  const handleR = Math.max(1.5, 6.5 * pxPerScreen);
  svg.setAttribute("font-size", fs);

  if (S.layers.walls && m.floor_plan) {
    for (const r of m.floor_plan.rooms) {
      for (const w of r.walls) {
        const a = toPx(m, w.x0, w.y0), b = toPx(m, w.x1, w.y1);
        const hit = svgEl("line", "fp-wall-hit");
        hit.setAttribute("x1", a.x); hit.setAttribute("y1", a.y);
        hit.setAttribute("x2", b.x); hit.setAttribute("y2", b.y);
        svg.append(hit);
        shape(svg, m, "split", [w.x0, w.y0, w.x1, w.y1], 0, "fp-wall", "Room outline wall (click to select)", null);
      }
    }
    m.floor_plan.doors.forEach((d, i) => {
      shape(svg, m, "split", [d.x0, d.y0, d.x1, d.y1], 0, "fp-door", "Door " + (i + 1), null);
    });
    const w = pickedWall(), to = w ? int("wall-pos") : null;
    if (w) shape(svg, m, "split", [w.seg.x0, w.seg.y0, w.seg.x1, w.seg.y1], 0, "fp-wall picked", "Selected wall", null);
    if (w && to !== null && to !== w.pos) {
      const s = w.seg, b = w.vertical ? [to, s.y0, to, s.y1] : [s.x0, to, s.x1, to];
      shape(svg, m, "split", b, 0, "fp-wall moved", "New wall position (unsaved)", null);
    }
  }

  if (S.layers.carpets) {
    (m.carpets || []).forEach(c => {
      const gone = S.carpetRemove.has(c.id);
      shape(svg, m, c.shape === 1 ? "ellipse" : "rect", c.box, 0, "carpet" + (gone ? " removed" : ""),
        "Carpet " + c.id + (gone ? " (marked for removal)" : ""), "K" + c.id, isSel("carpetSaved", null, c.id));
    });
    S.carpetAdd.forEach((c, i) => {
      shape(svg, m, c.shape === "ellipse" ? "ellipse" : "rect", c.box, 0, "carpet changed", "New carpet " + (i + 1),
        "K+" + (i + 1), isSel("carpetAdd", null, i));
    });
  }

  if (S.layers.furniture) {
    (S.furn || []).forEach((f, i) => {
      shape(svg, m, "rect", furnBox(f), 0, "furniture" + (f.op === "remove" ? " removed" : f.op ? " changed" : ""),
        f.name + (f.op ? " (" + f.op + ", unsaved)" : ""), f.name, isSel("furn", null, i));
    });
  }

  if (S.layers.zones) {
    for (const kind of Object.keys(KINDS)) {
      ((S.lists && S.lists[kind]) || []).forEach((item, i) => {
        if (item.box) {
          shape(svg, m, kind, item.box, i + 1, KINDS[kind][2] + (S.changed.has(kind) ? " changed" : ""),
            undefined, undefined, isSel("list", kind, i));
        }
      });
    }
  }

  if (S.layers.labels) {
    for (const r of m.rooms) renderRoomPill(svg, m, r, fs);
  }

  S.cruisePoints.forEach((pt, i) => {
    const p = toPx(m, pt[0], pt[1]), r = svgEl("circle", "cruise");
    r.setAttribute("cx", p.x);
    r.setAttribute("cy", p.y);
    r.setAttribute("r", fs * 0.45);
    svg.append(r);
    label(svg, m, pt[0], pt[1], "P" + (i + 1)).setAttribute("dy", -fs * 0.85);
  });

  if (S.splitLine) shape(svg, m, "split", S.splitLine, 0, "split", "Room split line", null, isSel("split", null, 0));

  for (const ob of m.obstacles || []) {
    if (typeof ob.x !== "number" || typeof ob.y !== "number") continue;
    const p = toPx(m, ob.x, ob.y);
    const pin = svgEl("circle", "obstacle-pin");
    pin.setAttribute("cx", p.x);
    pin.setAttribute("cy", p.y);
    pin.setAttribute("r", fs * 0.44);
    const t = svgEl("title");
    t.textContent = (ob.label || "Obstacle") + (ob.confidence ? " (" + ob.confidence + "%)" : "");
    pin.append(t);
    svg.append(pin);
    const bang = label(svg, m, ob.x, ob.y, "!", "active-label");
    bang.setAttribute("font-size", fs * 0.62);
  }

  for (const [pose, cls, text] of [[m.charger, "dock", "Dock"], [m.robot, "robot", "Robot"]]) {
    if (!pose) continue;
    const p = toPx(m, pose.x, pose.y), rad = cls === "robot" ? fs * 0.62 : fs * 0.52;
    const c = svgEl("circle", cls);
    c.setAttribute("cx", p.x);
    c.setAttribute("cy", p.y);
    c.setAttribute("r", rad);
    svg.append(c);
    if (cls === "robot" && typeof pose.a === "number") {
      const ang = (-pose.a * Math.PI) / 180;
      const hLine = svgEl("line", "robot-heading");
      hLine.setAttribute("x1", p.x);
      hLine.setAttribute("y1", p.y);
      hLine.setAttribute("x2", p.x + Math.cos(ang) * rad * 0.9);
      hLine.setAttribute("y2", p.y + Math.sin(ang) * rad * 0.9);
      svg.append(hLine);
    }
    label(svg, m, pose.x, pose.y, text).setAttribute("dy", -rad - fs * 0.55);
  }

  const selInfo = selectedShapeInfo();
  if (selInfo && !selInfo.noResize) {
    drawHandles(svg, m, selInfo.box, selInfo.isLine, handleR);
  }

  if (S.drag && S.drag.kind === "draw") {
    const a = S.drag.a, b = S.drag.b;
    let node;
    if (mode === "split" || (KINDS[mode] && KINDS[mode][3] === "line")) {
      node = svgEl("line", "drag");
      node.setAttribute("x1", a.x); node.setAttribute("y1", a.y);
      node.setAttribute("x2", b.x); node.setAttribute("y2", b.y);
    } else if (mode === "carpet_ellipse") {
      node = svgEl("ellipse", "drag");
      node.setAttribute("cx", (a.x + b.x) / 2); node.setAttribute("cy", (a.y + b.y) / 2);
      node.setAttribute("rx", Math.abs(b.x - a.x) / 2); node.setAttribute("ry", Math.abs(b.y - a.y) / 2);
    } else {
      node = svgEl("rect", "drag");
      node.setAttribute("x", Math.min(a.x, b.x)); node.setAttribute("y", Math.min(a.y, b.y));
      node.setAttribute("width", Math.abs(b.x - a.x)); node.setAttribute("height", Math.abs(b.y - a.y));
    }
    svg.append(node);
  }
}

function renderZones() {
  for (const [group, listId] of Object.entries(GROUPS)) {
    const list = $(listId);
    list.replaceChildren();
    if (!S.lists) {
      list.append(el("li", null, "No saved map loaded yet."));
      continue;
    }
    for (const kind of kindsOf(group)) {
      if (!S.lists[kind]) {
        list.append(el("li", null, KINDS[kind][0] + ": unavailable on this map."));
        continue;
      }
      S.lists[kind].forEach((item, i) => {
        const z = item.box, isLine = KINDS[kind][3] === "line";
        const li = el("li", isSel("list", kind, i) ? "selected-item" : null);
        const desc = KINDS[kind][0] + " " + (i + 1) + " (" + KINDS[kind][1] + (i + 1) + ")" +
          (z ? " · " + fmtSizeMm(z, isLine) : " · preserved raw item") +
          (S.changed.has(kind) ? " · unsaved" : "");
        li.append(el("span", null, desc));
        const acts = el("div", "item-actions");
        if (z) acts.append(button("Focus", "focus-zone", {kind, n: i}, "Select " + KINDS[kind][0] + " " + (i + 1), "btn-subtle"));
        acts.append(button("Remove", "remove-zone", {kind, n: i}, "Remove " + KINDS[kind][0] + " " + (i + 1), "btn-danger"));
        li.append(acts);
        list.append(li);
      });
    }
    if (!list.children.length) list.append(el("li", null, "None on this floor."));
  }
  $("x-split-line").textContent = S.splitLine
    ? "Split line ready (" + fmtSizeMm(S.splitLine, true) + ": " + S.splitLine.join(", ") + " mm). Drag endpoints on map to adjust."
    : "Click \"Draw Split Line\" and drag across the room on the map.";
}

function renderCarpets() {
  const list = $("carpet-list"), m = S.map;
  list.replaceChildren();
  const detCount = (m && Array.isArray(m.detected_carpets) ? m.detected_carpets.length : 0);
  const hasRuns = !!(m && Array.isArray(m.carpet_runs) && m.carpet_runs.length);
  $("detected-carpet-note").textContent = detCount
    ? detCount + " robot-detected carpet area(s) shown on floorplan."
    : hasRuns ? "Ultrasonic carpet pixels shown on floorplan." : "";

  if (!m || !m.map) {
    list.append(el("li", null, "No saved map yet."));
  } else if (!m.carpets) {
    list.append(el("li", null, "Manual carpets are not available on this map."));
  } else {
    for (const c of m.carpets) {
      const gone = S.carpetRemove.has(c.id);
      const li = el("li", isSel("carpetSaved", null, c.id) ? "selected-item" : null);
      li.append(el("span", null, "Carpet " + c.id + " (K" + c.id + ") · " + (c.shape === 1 ? "oval" : "rect") +
        ", " + (CARPET_TYPES[c.type] || "rug") + " · " + fmtSizeMm(c.box, false) + (gone ? " · marked removed" : "")));
      if (c.id !== null) {
        li.append(button(gone ? "Keep" : "Remove", "carpet-remove", {id: c.id},
          (gone ? "Keep" : "Remove") + " carpet " + c.id, gone ? "btn-subtle" : "btn-danger"));
      }
      list.append(li);
    }
    S.carpetAdd.forEach((c, i) => {
      const li = el("li", isSel("carpetAdd", null, i) ? "selected-item" : null);
      li.append(el("span", null, "New carpet " + (i + 1) + " (K+" + (i + 1) + ") · " + c.shape + ", " +
        CARPET_TYPES[c.type] + " · " + fmtSizeMm(c.box, false) + " (unsaved)"));
      li.append(button("Drop", "carpet-drop", {n: i}, "Drop new carpet " + (i + 1), "btn-danger"));
      list.append(li);
    });
    if (!list.children.length) list.append(el("li", null, "No custom carpets added yet."));
  }

  const cs = $("cleanset-list"), sets = m && m.map ? m.carpet_cleanset : null;
  cs.replaceChildren();
  $("cleanset-note").textContent = sets ? "Save each carpet's behaviour individually." :
    "No per-carpet cleaning settings reported in the saved or live map yet.";
  (sets || []).forEach((c, i) => {
    if (!Array.isArray(c) || c.length < 4) return;
    const name = (CLEANSET_FROM[c[0]] || "Carpet") + " " + c[1], li = el("li"), row = el("div", "row");
    row.append(el("strong", null, name), select("cst-" + i, "What the robot does on " + name, CLEANSET_TYPES, c[2]),
      checkbox("csd-" + i, "Robot default extras on " + name, c[3] === -1), el("span", "note", "Default extras"));
    for (const [bit, text] of CLEANSET_BITS) {
      row.append(checkbox("csb-" + i + "-" + bit, text + " on " + name, c[3] > 0 && (c[3] & bit) !== 0), el("span", null, text));
    }
    row.append(button("Save", "carpet-cleanset", {n: i}, "Save cleaning on " + name, "btn-primary"));
    li.append(row);
    cs.append(li);
  });
}

function updateStructureEmpty() {
  const noWalls = $("sec-walls").hidden, noFurn = $("sec-furniture").hidden;
  $("structure-empty").hidden = !(noWalls && noFurn);
}

function renderFurniture() {
  const sec = $("sec-furniture"), on = !!(S.map && S.map.map && Array.isArray(S.map.furniture));
  sec.hidden = !on;
  updateStructureEmpty();
  fill("furn-type", FURNITURE.map(([t, name, w, h]) => [t, name + " (" + (w / 10) + "x" + (h / 10) + " cm)"]));
  const list = $("furn-list");
  list.replaceChildren();
  if (!on) return;
  S.furn.forEach((f, i) => {
    const li = el("li", isSel("furn", null, i) ? "selected-item" : null);
    li.append(el("span", null, f.name + " (" + f.angle + " deg)" + (f.op ? " · " + f.op + " unsaved" : "")));
    const acts = el("div", "item-actions");
    if (f.fixed) {
      acts.append(el("span", "note", "Fixed type"));
    } else if (f.op !== "remove") {
      for (const [text, dx, dy] of [["L", -100, 0], ["R", 100, 0], ["U", 0, 100], ["D", 0, -100]]) {
        acts.append(button(text, "furn-nudge", {n: i, dx, dy}, "Move " + f.name + " " + text + " 10 cm", "btn-subtle"));
      }
      if (f.id !== null) acts.append(button("Rotate", "furn-rotate", {n: i}, "Rotate " + f.name + " 90 degrees", "btn-subtle"));
    }
    if (!f.fixed) {
      acts.append(button(f.op === "remove" ? "Keep" : "Remove", "furn-remove", {n: i},
        (f.op === "remove" ? "Keep " : "Remove ") + f.name, f.op === "remove" ? "btn-subtle" : "btn-danger"));
    }
    li.append(acts);
    list.append(li);
  });
  if (!S.furn.length) list.append(el("li", null, "No furniture placed yet."));
}

function hiddenRooms() {
  return new Set(rooms().filter(r => r.hidden).map(r => r.id));
}

function pickedWall() {
  const fp = S.map && S.map.map ? S.map.floor_plan : null;
  return fpWalls(fp, hiddenRooms()).find(w => w.key === $("wall-pick").value) || null;
}

function renderWalls() {
  const fp = S.map && S.map.map ? S.map.floor_plan : null;
  $("sec-walls").hidden = !fp;
  updateStructureEmpty();
  fill("wall-pick", fpWalls(fp, hiddenRooms()).map(w => [w.key, (room(w.room) ? room(w.room).name : "Room " + w.room) +
    " · wall " + w.n + " (" + (w.vertical ? "vertical x=" : "horizontal y=") + w.pos + " mm" +
    (w.pos !== w.stored ? ", orig " + w.stored : "") + ")"]));
  onWallPick();
}

function onWallPick() {
  const w = pickedWall();
  $("wall-pos").value = w ? w.pos : "";
  renderOverlay();
}

function renderShortcuts() {
  const list = $("sc-list"), data = S.shortcuts;
  list.replaceChildren();
  $("sc-note").textContent = S.shortcutsWhy ? "Shortcuts not read: " + S.shortcutsWhy :
    data ? data.shortcuts.length + " of " + data.max + " shortcuts." : "";
  const own = data ? data.shortcuts.filter(s => s.id !== CUSTOM_CLEAN) : [];
  for (const s of data ? data.shortcuts : []) {
    const li = el("li"), row = el("div", "row");
    row.append(el("strong", null, s.name + " (#" + s.id + ")" + (s.pinned ? " · Pinned" : "") + (s.running ? " · Running" : "")),
      button("Rooms", "sc-tasks", {id: s.id}, "Show the rooms of " + s.name, "btn-subtle"),
      button("Run Now", "sc-run", {id: s.id}, "Run " + s.name + " now", "btn-primary"));
    if (s.id !== CUSTOM_CLEAN) {
      const input = el("input");
      input.id = "scn-" + s.id;
      input.type = "text";
      input.maxLength = 32;
      input.placeholder = "New name";
      input.setAttribute("aria-label", "New name for " + s.name);
      row.append(input, button("Rename", "sc-rename", {id: s.id}, "Rename " + s.name, "btn-subtle"),
        button(s.pinned ? "Unpin" : "Pin", "sc-pin", {id: s.id, pin: !s.pinned}, (s.pinned ? "Unpin " : "Pin ") + s.name, "btn-subtle"),
        button("Replace Rooms", "sc-edit", {id: s.id}, "Replace the rooms of " + s.name + " with ticked rooms", "btn-subtle"));
    }
    li.append(row);
    if (S.scTasks[s.id] !== undefined) li.append(el("p", "note", "Tasks: " + JSON.stringify(S.scTasks[s.id])));
    list.append(li);
  }
  if (data && !data.shortcuts.length) list.append(el("li", null, "No shortcuts created yet."));
  fill("sc-delete-id", own.map(s => [s.id, s.name + " (#" + s.id + ")"]));
  renderShortcutRooms();
  renderShortcutHint();
}

function renderShortcutHint() {
  const s = S.shortcuts ? S.shortcuts.shortcuts.find(x => x.id === int("sc-delete-id")) : null;
  $("sc-delete-hint").textContent = s ? "Expected: " + s.name : "No shortcut to delete.";
}

function renderShortcutRooms() {
  const body = $("sc-rooms-body"), kept = keepValues(body);
  body.replaceChildren();
  for (const r of rooms().filter(x => !x.hidden)) {
    const tr = el("tr"), th = el("th", null, r.name);
    th.scope = "row";
    tr.append(th);
    const cells = [checkbox("scu-" + r.id, "Use " + r.name, false),
      select("scs-" + r.id, "Suction in " + r.name, SUCTION.map((t, i) => [i, t]), 1),
      select("scw-" + r.id, "Water in " + r.name, WETNESS, 16),
      select("sct-" + r.id, "Passes in " + r.name, [[1, "1x"], [2, "2x"], [3, "3x"]], 1),
      select("scc-" + r.id, "Cleaning in " + r.name, CLEAN_TYPES, 0)];
    for (const c of cells) {
      const td = el("td");
      td.append(c);
      tr.append(td);
    }
    body.append(tr);
  }
  restoreValues(body, kept);
}

function renderCruise() {
  const list = $("cruise-list"), data = S.cruise;
  list.replaceChildren();
  $("cruise-note").textContent = S.cruiseWhy ? "Cruise schedules not read: " + S.cruiseWhy :
    data ? data.tasks.length + " of " + data.max_tasks + " schedules (up to " + data.max_points + " waypoints each)." : "";
  for (const t of data ? data.tasks : []) {
    const id = Number(t.id), on = t.enable === 1;
    const li = el("li");
    li.append(el("span", null, t.hour + " · " + weekText(t.week) + " · " +
      (Array.isArray(t.tpoint) ? t.tpoint.length : "?") + " pts · " + (on ? "Enabled" : "Disabled")));
    const acts = el("div", "item-actions");
    acts.append(button(on ? "Disable" : "Enable", "cruise-enable", {id, enabled: !on},
      (on ? "Disable" : "Enable") + " cruise " + t.id, "btn-subtle"),
      button("Delete", "cruise-delete", {id}, "Delete cruise " + t.id, "btn-danger"));
    li.append(acts);
    list.append(li);
  }
  if (data && !data.tasks.length) list.append(el("li", null, "No cruise schedules."));
  const pts = $("cruise-points");
  pts.replaceChildren();
  S.cruisePoints.forEach((pt, i) => {
    const li = el("li");
    li.append(el("span", null, "P" + (i + 1) + ": " + pt[0] + ", " + pt[1] + " mm"),
      button("Remove", "cruise-point-remove", {n: i}, "Remove point " + (i + 1), "btn-danger"));
    pts.append(li);
  });
}

function renderDnd() {
  const list = $("dnd-list"), data = S.dnd;
  list.replaceChildren();
  $("dnd-note").textContent = S.dndWhy ? "Periods not read: " + S.dndWhy :
    data ? data.periods.length + " of " + data.max + " quiet periods." : "";
  (data ? data.periods : []).forEach((d, i) => {
    const li = el("li");
    li.append(el("span", null, d.st + " - " + d.et + " · " + (d.en ? "Active" : "Off") + (i === 0 ? " (primary)" : "")));
    const acts = el("div", "item-actions");
    acts.append(button(d.en ? "Turn Off" : "Turn On", "dnd-enable", {id: d.id, enabled: !d.en},
      (d.en ? "Turn off" : "Turn on") + " the period " + d.st + " to " + d.et, "btn-subtle"));
    if (i > 0) acts.append(button("Delete", "dnd-delete", {id: d.id}, "Delete the period " + d.st + " to " + d.et, "btn-danger"));
    li.append(acts);
    list.append(li);
  });
}

function renderRooms() {
  const body = $("rooms-body"), chips = $("room-chips"), info = S.rooms;
  const kept = keepValues(body);
  body.replaceChildren();
  chips.replaceChildren();

  const notes = [];
  if (!info) notes.push("Live per-room cleaning settings unavailable: " + S.roomsWhy);
  else if (!info.map) notes.push("Docked robot has not sent a live room frame yet.");
  else if (info.customized_cleaning === false) notes.push("Customised room cleaning is disabled on the robot: turn it on to save per-room suction/water.");
  if (info && info.pending && info.pending.length) notes.push("Waiting for robot confirmation: " + info.pending.join(", ") + ".");
  const noteEl = $("rooms-note");
  noteEl.replaceChildren();
  if (notes.length) {
    noteEl.append(el("span", null, notes.join(" ") + " "));
    if (S.map && S.map.map && info && !info.map) {
      noteEl.append(button("Fetch Live Room Settings", "fetch-live", {}, "Request a live map frame from the docked robot", "btn-primary"));
    }
  }

  const types = S.map && S.map.room_types ? Object.entries(S.map.room_types) : [];
  const live = info && info.rooms ? info.rooms : [];

  for (const r of rooms()) {
    const set = live.find(x => x.id === r.id) || {}, name = r.name, isSelRoom = S.selRoom === r.id;
    const chip = button((set.order ? "#" + set.order + " " : "") + name + (r.hidden ? " (hidden)" : ""),
      "pick-room", {room: r.id}, "Inspect " + name, "room-chip" + (isSelRoom ? " active" : ""));
    chips.append(chip);

    const tr = el("tr", "room-card" + (isSelRoom ? " selected-room" : " collapsed-room"));
    const th = el("th");
    th.scope = "row";
    const head = el("div", "room-card-head");
    const titleWrap = el("div", "room-card-title");
    titleWrap.append(el("span", null, name), el("span", "pill-badge", "ID " + r.id + (set.order ? " · #" + set.order : "")));
    head.append(titleWrap);
    if (!isSelRoom) {
      head.append(button("Edit Room", "pick-room", {room: r.id}, "Edit " + name, "btn-subtle"));
    }
    th.append(head);
    tr.append(th);

    // Name
    let td = el("td"), row = el("div", "row");
    td.append(el("span", "room-section-label", "Room Name"));
    const input = el("input");
    input.id = "rn-" + r.id;
    input.type = "text";
    input.maxLength = 40;
    input.placeholder = name;
    input.setAttribute("aria-label", "New name for " + name);
    row.append(input, button("Rename", "rename-room", {room: r.id}, "Rename " + name, "btn-primary"));
    td.append(row);
    tr.append(td);

    // Room Type
    td = el("td");
    td.append(el("span", "room-section-label", "Room Category"));
    row = el("div", "row");
    row.append(select("rt-" + r.id, "Room type of " + name, [["", "Default"], ...types], r.type || ""),
      button("Set Type", "room-type", {room: r.id}, "Set the type of " + name, "btn-subtle"));
    td.append(row);
    tr.append(td);

    // Visibility & Order
    td = el("td");
    td.append(el("span", "room-section-label", "Visibility"));
    row = el("div", "row");
    row.append(el("span", "pill-badge", r.hidden ? "Hidden on map" : "Visible"),
      button(r.hidden ? "Restore Room" : "Hide Room", "room-hidden", {room: r.id, hidden: !r.hidden},
        (r.hidden ? "Show " : "Hide ") + name, "btn-subtle"));
    td.append(row);
    tr.append(td);

    td = el("td");
    if (!r.hidden && info && info.map) {
      td.append(el("span", "room-section-label", "Cleaning Sequence"));
      row = el("div", "row");
      row.append(el("span", "pill-badge", set.order ? "Order #" + set.order : "Unordered"),
        button("Move Earlier", "room-order", {room: r.id, step: -1}, "Clean " + name + " earlier", "btn-subtle"),
        button("Move Later", "room-order", {room: r.id, step: 1}, "Clean " + name + " later", "btn-subtle"));
      td.append(row);
    }
    tr.append(td);

    // Cleaning settings
    td = el("td");
    if (info && info.map) {
      td.append(el("span", "room-section-label", "Custom Suction & Mopping"));
      const curWet = (typeof set.water === "number" && set.water >= 1 && set.water <= 32)
        ? set.water
        : ({1: 5, 2: 16, 3: 27}[set.water_level] || "");
      row = el("div", "row");
      row.append(
        select("mo-" + r.id, "Mode for " + name, [["", "Mode..."], ...MODES], set.mode),
        select("su-" + r.id, "Suction for " + name, [["", "Suction..."], ...SUCTION.map((t, i) => [i, t])], set.suction),
        select("wt-" + r.id, "Mop humidity for " + name, [["", "Humidity..."], ...WETNESS], curWet),
        select("ti-" + r.id, "Passes for " + name, [["", "Passes..."], [1, "1 pass"], [2, "2 passes"], [3, "3 passes"]], set.times),
        button("Save Cleaning", "room-settings", {room: r.id}, "Save cleaning settings of " + name, "btn-primary"));
      const adv = el("details", "sub-details");
      adv.append(el("summary", null, "Advanced route & mop pad parameters"));
      const more = el("div", "row");
      more.append(
        select("ro-" + r.id, "Route for " + name, [["", "route ?"], ...NUMBERS(16, "route")], set.route),
        select("mw-" + r.id, "Mop water for " + name, [["", "mop water ?"], ...NUMBERS(16, "mop water")], set.mop_water),
        select("me-" + r.id, "Mop effect for " + name, [["", "mop effect ?"], ...NUMBERS(4, "mop effect")], set.mop_effect),
        select("mt-" + r.id, "Mop temperature for " + name, [["", "mop temp ?"], [0, "Normal"], [1, "Warm"]], set.mop_temp));
      adv.append(more);
      td.append(row, adv);
    }
    tr.append(td);

    // Floor material (visual quick pills + selects)
    td = el("td");
    if (info && info.map) {
      td.append(el("span", "room-section-label", "Floor Surface Material"));
      const matVal = set.material !== undefined && set.material !== null ? set.material : r.material;
      const dirVal = set.direction !== undefined && set.direction !== null ? set.direction : (r.direction || 0);
      const pills = el("div", "floor-pills");
      for (const [labelTxt, mv, dv] of [["Default", 0, 0], ["Wood Horizontal", 1, 0], ["Wood Vertical", 1, 90], ["Ceramic Tile", 2, 0]]) {
        const active = matVal === mv && (mv !== 1 || (dirVal || 0) === dv);
        pills.append(button(labelTxt, "quick-floor", {room: r.id, mat: mv, dir: dv},
          "Set " + name + " floor to " + labelTxt, "floor-pill btn-subtle" + (active ? " active" : "")));
      }
      row = el("div", "row");
      row.append(select("fm-" + r.id, "Floor of " + name, [["", "?"], ...Object.entries(MATERIAL)], matVal),
        select("fd-" + r.id, "Wood direction of " + name, [[0, "Horizontal"], [90, "Vertical"]], dirVal),
        button("Save Floor", "room-floor", {room: r.id}, "Save floor of " + name, "btn-subtle"));
      td.append(pills, row);
    }
    tr.append(td);
    body.append(tr);
  }
  restoreValues(body, kept);
}

function renderMaps() {
  const s = $("map-select"), maps = S.map && S.map.maps ? S.map.maps : [];
  s.replaceChildren();
  for (const m of maps) {
    const o = el("option", null, m.name + (m.selected ? " (active)" : ""));
    o.value = String(m.map_id);
    o.selected = m.selected;
    s.append(o);
  }
  showSavedMaps();
  if (S.map && S.map.map) $("map-rotation").value = String(S.map.rotation);
}

function renderEdits() {
  const list = $("edit-list");
  list.replaceChildren();
  if (!S.edits) {
    list.append(el("li", null, "Edits not available: " + S.editsWhy));
    return;
  }
  for (const e of S.edits) {
    const t = e.t || e.time;
    list.append(el("li", e.undone ? "undone" : null, (t ? new Date(t * 1000).toLocaleString() : "?") + " · " +
      e.kind + (e.id ? " (#" + e.id + ")" : "") + (e.undone ? " (undone)" : e.sealed ? " (sealed)" : "")));
  }
  if (!S.edits.length) list.append(el("li", null, "No edits recorded yet."));
}

function renderVault() {
  const list = $("vault-list");
  list.replaceChildren();
  if (!S.vault) {
    list.append(el("li", null, "Backups not available: " + S.vaultWhy));
    return;
  }
  for (const e of S.vault) {
    list.append(el("li", null, e.time + " · map " + e.map_id + " · " + (e.kind === "list" ? "list" : "archive") +
      " (" + e.size + " B)" + (e.kept ? " · pinned" : "")));
  }
  if (!S.vault.length) list.append(el("li", null, "No vault backups yet."));
}

function fill(id, options) {
  const s = $(id), keep = s.value;
  s.replaceChildren();
  for (const [v, text] of options) {
    const o = el("option", null, text);
    o.value = String(v);
    s.append(o);
  }
  if (options.some(([v]) => String(v) === keep)) s.value = keep;
}

function renderX() {
  const on = !!(S.map && S.map.destructive_enabled === true);
  $("x-panel").disabled = !on;
  $("x-on").hidden = on;
  $("x-off").hidden = !on;
  $("x-state").className = on ? "note callout-note" : "warn";
  $("x-state").textContent = on
    ? "Unlocked: automatic pre-edit backup enabled. Robot must be docked and idle."
    : "Locked: click Enable below (or turn on the map_destructive option) to unlock Split, Merge & Recovery. A backup of the map is taken before each one.";
  const visible = rooms().filter(r => !r.hidden).map(r => [r.id, r.name]);
  fill("x-merge-a", visible);
  const box = $("x-merge-rooms"), kept = keepValues(box);
  box.replaceChildren();
  for (const [id, name] of visible) {
    const l = el("label", null, name);
    l.htmlFor = "xm-" + id;
    const cb = checkbox("xm-" + id, "Merge " + name, false);
    cb.addEventListener("change", renderOverlay);
    box.append(cb, l);
  }
  restoreValues(box, kept);
  fill("x-split-room", visible);
  const id = S.map && S.map.map ? S.map.map_id : null;
  fill("x-restore-name", (S.vault || []).filter(e => e.map_id === id && e.kind === "archive")
    .map(e => [e.name, e.time + (e.kept ? " (pinned)" : "")]));
  renderHints();
}

function renderHints() {
  const name = S.map && S.map.map ? S.map.name : null, a = room(int("x-merge-a")), s = room(int("x-split-room"));
  const hint = (id, text) => { $(id).textContent = text ? "Type exactly: " + text : "Nothing available to edit."; };
  hint("x-merge-hint", a ? a.name : null);
  hint("x-split-hint", s ? s.name : null);
  hint("x-delete-hint", name);
  hint("x-restore-hint", name);
  hint("x-temp-hint", $("x-temp-action").value === "replace" ? name : TEMP_NAME);
  hint("x-mapping-hint", selectedName() || NEW_MAP);
  renderOverlay();
}

// ---------------------------------------------------------------- tabs, tools, zoom & direct canvas interaction

function switchTab(tab) {
  if (!TABS.includes(tab)) return;
  S.tab = tab;
  if (tab !== "x") {
    S.mergePickMode = false;
    $("merge-map-toggle").classList.remove("active");
  }
  for (const t of TABS) {
    $("panel-" + t).hidden = t !== tab;
  }
  for (const b of $("tab-nav").querySelectorAll("button[data-tab]")) {
    b.classList.toggle("active", b.dataset.tab === tab);
  }
  renderOverlay();
}

function syncToolHighlight() {
  const cur = $("draw-mode").value;
  for (const b of document.querySelectorAll("button[data-act='set-tool']")) {
    if (b.classList.contains("tool-btn") || b.classList.contains("palette-card")) {
      b.classList.toggle("active", b.dataset.tool === cur);
    }
  }
}

function setTool(mode) {
  $("draw-mode").value = mode;
  S.drag = null;
  syncToolHighlight();
  renderOverlay();
  say(mode ? "Tool active: drag or click on the map." : "Select / Pan active: click rooms or shapes to inspect, drag background to pan.");
}

function doSwitchTab(b) {
  switchTab(b.dataset.tab);
}

function doSetTool(b) {
  const tool = b.dataset.tool || "";
  setTool(tool);
  if (tool === "split") switchTab("x");
  else if (tool === "furniture") switchTab("structure");
  else if (tool === "cruise") switchTab("tasks");
  else if (tool === "carpet_rect" || tool === "carpet_ellipse") switchTab("carpets");
  else if (KINDS[tool]) switchTab("zones");
}

function doToggleLayer(b) {
  const k = b.dataset.layer;
  if (!(k in S.layers)) return;
  S.layers[k] = !S.layers[k];
  b.classList.toggle("active", S.layers[k]);
  renderOverlay();
}

function doPickRoom(b) {
  S.selRoom = Number(b.dataset.room);
  renderRooms();
  renderOverlay();
}

function doQuickFloor(b) {
  const id = Number(b.dataset.room), mat = Number(b.dataset.mat), dir = Number(b.dataset.dir);
  if ($("fm-" + id)) $("fm-" + id).value = String(mat);
  if ($("fd-" + id)) $("fd-" + id).value = String(dir);
  S.floorDraft[id] = {material: mat, direction: dir};
  renderRooms();
  renderOverlay();
  say("Floor preview updated on map. Click \"Save Floor\" or \"Save All Changed Floors\" to apply.");
}

function doFocusZone(b) {
  S.selShape = {type: "list", kind: b.dataset.kind, index: Number(b.dataset.n)};
  renderZones();
  renderOverlay();
}

function doJumpSplit() {
  switchTab("x");
  if (S.selRoom && $("x-split-room")) {
    $("x-split-room").value = String(S.selRoom);
    renderHints();
  }
  setTool("split");
  say("Drag across the room on the map to place the split line.");
}

function doJumpMerge() {
  switchTab("x");
  if (S.selRoom && $("x-merge-a")) {
    $("x-merge-a").value = String(S.selRoom);
    renderHints();
  }
  S.mergePickMode = true;
  $("merge-map-toggle").classList.add("active");
  setTool("");
  say("Click adjacent rooms on the map to add or remove them from the merge.");
}

function doMergeMapToggle() {
  S.mergePickMode = !S.mergePickMode;
  $("merge-map-toggle").classList.toggle("active", S.mergePickMode);
  if (S.mergePickMode) setTool("");
  say(S.mergePickMode ? "Click rooms on the map to toggle them for merging." : "Map merge picker off.");
}

function zoomBy(factor, pivotPx) {
  if (!S.map || !S.map.map) return;
  const vb = ensureView(false);
  const oldZ = S.view.zoom;
  const newZ = Math.max(0.5, Math.min(12, oldZ * factor));
  if (pivotPx) {
    const rx = (pivotPx.x - vb.x) / vb.w, ry = (pivotPx.y - vb.y) / vb.h;
    const newW = vb.w * (oldZ / newZ), newH = vb.h * (oldZ / newZ);
    S.view.cx = pivotPx.x - (rx - 0.5) * newW;
    S.view.cy = pivotPx.y - (ry - 0.5) * newH;
  }
  S.view.zoom = newZ;
  renderOverlay();
}

function doZoomIn() { zoomBy(1.3); }
function doZoomOut() { zoomBy(1 / 1.3); }
function doZoomFit() {
  ensureView(true);
  renderOverlay();
}

function onWheel(e) {
  if (!S.map || !S.map.map) return;
  e.preventDefault();
  const p = svgPoint(e);
  zoomBy(e.deltaY < 0 ? 1.16 : 1 / 1.16, p);
}

function svgPoint(e) {
  const svg = $("overlay"), ctm = svg.getScreenCTM();
  if (!ctm) return {x: 0, y: 0};
  const pt = svg.createSVGPoint();
  pt.x = e.clientX;
  pt.y = e.clientY;
  const p = pt.matrixTransform(ctm.inverse());
  return {x: p.x, y: p.y};
}

function hitTolerancePx() {
  const vb = S.view ? ensureView(false) : null;
  return vb ? Math.max(3, 11 * (vb.w / Math.max(240, vb.stageW))) : 8;
}

function handleAt(p) {
  const info = selectedShapeInfo();
  if (!info || info.noResize) return -1;
  const pts = info.isLine
    ? [toPx(S.map, info.box[0], info.box[1]), toPx(S.map, info.box[2], info.box[3])]
    : [toPx(S.map, info.box[0], info.box[1]), toPx(S.map, info.box[2], info.box[1]),
       toPx(S.map, info.box[2], info.box[3]), toPx(S.map, info.box[0], info.box[3])];
  const tol = hitTolerancePx() * 1.25;
  for (let i = 0; i < pts.length; i++) {
    if (Math.hypot(p.x - pts[i].x, p.y - pts[i].y) <= tol) return i;
  }
  return -1;
}

function furnAt(p) {
  if (!S.layers.furniture) return -1;
  const q = toMm(S.map, p);
  for (let i = (S.furn || []).length - 1; i >= 0; i--) {
    const f = S.furn[i], b = furnBox(f);
    if (!f.fixed && f.op !== "remove" && q.x >= b[0] && q.x <= b[2] && q.y >= b[1] && q.y <= b[3]) return i;
  }
  return -1;
}

function wallAt(p) {
  if (!S.layers.walls || !S.map || !S.map.floor_plan) return null;
  const walls = fpWalls(S.map.floor_plan, hiddenRooms());
  const tol = hitTolerancePx();
  let best = null, bestD = tol;
  for (const w of walls) {
    const a = toPx(S.map, w.seg.x0, w.seg.y0), b = toPx(S.map, w.seg.x1, w.seg.y1);
    const d = pointToSegDist(p, a, b);
    if (d <= bestD) {
      bestD = d;
      best = w;
    }
  }
  return best;
}

function shapeAt(p) {
  const q = toMm(S.map, p), tol = hitTolerancePx();
  if (S.splitLine) {
    const a = toPx(S.map, S.splitLine[0], S.splitLine[1]), b = toPx(S.map, S.splitLine[2], S.splitLine[3]);
    if (pointToSegDist(p, a, b) <= tol) return {type: "split", kind: null, index: 0};
  }
  const fi = furnAt(p);
  if (fi >= 0) return {type: "furn", kind: null, index: fi};
  if (S.layers.zones && S.lists) {
    const kinds = Object.keys(KINDS);
    for (let ki = kinds.length - 1; ki >= 0; ki--) {
      const kind = kinds[ki], list = S.lists[kind] || [], isLine = KINDS[kind][3] === "line";
      for (let i = list.length - 1; i >= 0; i--) {
        const b = list[i].box;
        if (!b) continue;
        if (isLine) {
          if (pointToSegDist(p, toPx(S.map, b[0], b[1]), toPx(S.map, b[2], b[3])) <= tol) {
            return {type: "list", kind, index: i};
          }
        } else if (q.x >= b[0] && q.x <= b[2] && q.y >= b[1] && q.y <= b[3]) {
          return {type: "list", kind, index: i};
        }
      }
    }
  }
  if (S.layers.carpets) {
    for (let i = S.carpetAdd.length - 1; i >= 0; i--) {
      const b = S.carpetAdd[i].box;
      if (q.x >= b[0] && q.x <= b[2] && q.y >= b[1] && q.y <= b[3]) return {type: "carpetAdd", kind: null, index: i};
    }
    const saved = (S.map && S.map.carpets) || [];
    for (let i = saved.length - 1; i >= 0; i--) {
      const c = saved[i], b = c.box;
      if (!S.carpetRemove.has(c.id) && q.x >= b[0] && q.x <= b[2] && q.y >= b[1] && q.y <= b[3]) {
        return {type: "carpetSaved", kind: null, index: c.id};
      }
    }
  }
  return null;
}

function roomAt(p) {
  if (!S.map || !S.map.map) return null;
  if (S.seg && S.seg.mapId === S.map.map_id) {
    const ix = Math.floor(p.x), iy = Math.floor(p.y);
    if (ix >= 0 && ix < S.seg.width && iy >= 0 && iy < S.seg.height) {
      const cell = S.seg.grid[iy * S.seg.width + ix];
      if (cell >= 1 && cell <= 63 && room(cell)) return cell;
    }
  }
  const q = toMm(S.map, p);
  let best = null, bestArea = Infinity;
  for (const r of S.map.rooms) {
    if (r.x0 !== null && q.x >= r.x0 && q.x <= r.x1 && q.y >= r.y0 && q.y <= r.y1) {
      const area = (r.x1 - r.x0) * (r.y1 - r.y0);
      if (area < bestArea) {
        bestArea = area;
        best = r.id;
      }
    }
  }
  return best;
}

function applySelBox(sel, newBox) {
  if (sel.type === "list") {
    S.lists[sel.kind][sel.index] = {box: newBox, raw: null};
    S.changed.add(sel.kind);
  } else if (sel.type === "carpetAdd") {
    const c = S.carpetAdd[sel.index];
    c.box = newBox;
    c.coords = c.shape === "ellipse" ? ellipse(newBox) : newBox;
  } else if (sel.type === "carpetSaved") {
    const orig = (S.map.carpets || []).find(x => x.id === sel.index);
    if (orig) {
      S.carpetRemove.add(orig.id);
      const ell = orig.shape === 1;
      const idx = S.carpetAdd.length;
      S.carpetAdd.push({shape: ell ? "ellipse" : "rect", coords: ell ? ellipse(newBox) : newBox, box: newBox,
                        type: orig.type || 6, tassel_length: 0, tassels: [0, 0, 0, 0]});
      S.selShape = {type: "carpetAdd", kind: null, index: idx};
    }
  } else if (sel.type === "split") {
    S.splitLine = newBox;
  }
}

function onDown(e) {
  if (!S.map || !S.map.map) return;
  const mode = $("draw-mode").value, p = svgPoint(e);

  // Middle click, right click, Alt+drag, or Space+drag always pans
  if (e.button === 1 || e.altKey || S.spaceDown) {
    ensureView(false);
    S.drag = {kind: "pan", startClient: {x: e.clientX, y: e.clientY}, startCenter: {cx: S.view.cx, cy: S.view.cy}};
    $("overlay").setPointerCapture(e.pointerId);
    renderOverlay();
    return;
  }
  if (e.button !== 0) return;

  // 1. Resize handle of the selected shape works in any mode
  const hIdx = handleAt(p);
  if (hIdx >= 0 && S.selShape) {
    const info = selectedShapeInfo();
    S.drag = {kind: "resize", sel: {...S.selShape}, handle: hIdx, origBox: info.box.slice(), isLine: info.isLine};
    $("overlay").setPointerCapture(e.pointerId);
    return;
  }

  // 2. Furniture mode
  if (mode === "furniture") {
    const fi = furnAt(p);
    if (fi >= 0) {
      S.selShape = {type: "furn", kind: null, index: fi};
      S.drag = {kind: "moveFurn", index: fi, origFurn: {...S.furn[fi]}, a: p, b: p};
    } else {
      S.drag = {kind: "placeFurn", a: p, b: p, startClient: {x: e.clientX, y: e.clientY}};
    }
    $("overlay").setPointerCapture(e.pointerId);
    renderOverlay();
    return;
  }

  // 3. Cruise waypoint mode
  if (mode === "cruise") {
    S.drag = {kind: "cruise", a: p, b: p, startClient: {x: e.clientX, y: e.clientY}};
    $("overlay").setPointerCapture(e.pointerId);
    return;
  }

  // 4. Select & Pan mode ("")
  if (!mode) {
    if (S.tab === "structure") {
      const w = wallAt(p);
      if (w) {
        $("wall-pick").value = w.key;
        onWallPick();
        S.drag = {kind: "wall", wall: w};
        $("overlay").setPointerCapture(e.pointerId);
        say("Drag wall to adjust (snaps to 10 cm steps), then click \"Send Wall Move\".");
        return;
      }
    }
    const hit = shapeAt(p);
    if (hit) {
      S.selShape = hit;
      if (hit.type === "furn") {
        S.drag = {kind: "moveFurn", index: hit.index, origFurn: {...S.furn[hit.index]}, a: p, b: p};
      } else {
        const info = selectedShapeInfo();
        S.drag = {kind: "moveShape", sel: {...hit}, origBox: info.box.slice(), isLine: info.isLine, a: p, b: p};
      }
      $("overlay").setPointerCapture(e.pointerId);
      renderOverlay();
      return;
    }
    ensureView(false);
    S.drag = {kind: "panOrClick", a: p, b: p, startClient: {x: e.clientX, y: e.clientY},
              startCenter: {cx: S.view.cx, cy: S.view.cy}, moved: false};
    $("overlay").setPointerCapture(e.pointerId);
    return;
  }

  // 5. Drawing a zone, barrier, carpet, or split line
  S.drag = {kind: "draw", a: p, b: p, startClient: {x: e.clientX, y: e.clientY}};
  $("overlay").setPointerCapture(e.pointerId);
  renderOverlay();
}

function onMove(e) {
  if (!S.drag || !S.map || !S.map.map) return;
  const d = S.drag;

  if (d.kind === "pan" || d.kind === "panOrClick") {
    const dxScreen = e.clientX - d.startClient.x, dyScreen = e.clientY - d.startClient.y;
    if (Math.hypot(dxScreen, dyScreen) >= 4) d.moved = true;
    if (d.kind === "pan" || d.moved) {
      const vb = ensureView(false);
      S.view.cx = d.startCenter.cx - (dxScreen / vb.stageW) * vb.w;
      S.view.cy = d.startCenter.cy - (dyScreen / vb.stageH) * vb.h;
      renderOverlay();
    }
    return;
  }

  const p = svgPoint(e);
  if (d.kind === "wall") {
    const mm = toMm(S.map, p);
    const snapped = snapWallPos(d.wall.stored, d.wall.vertical ? mm.x : mm.y);
    $("wall-pos").value = String(snapped);
    renderOverlay();
    return;
  }

  if (d.kind === "resize") {
    const ptMm = toMm(S.map, p);
    applySelBox(S.selShape, resizeBoxMm(d.origBox, d.handle, ptMm, d.isLine));
    renderOverlay();
    return;
  }

  if (d.kind === "moveShape") {
    const aMm = toMm(S.map, d.a), bMm = toMm(S.map, p);
    applySelBox(S.selShape, moveBoxMm(d.origBox, bMm.x - aMm.x, bMm.y - aMm.y, d.isLine));
    renderOverlay();
    return;
  }

  if (d.kind === "moveFurn") {
    const aMm = toMm(S.map, d.a), bMm = toMm(S.map, p);
    S.furn[d.index] = furnMove(d.origFurn, bMm.x - aMm.x, bMm.y - aMm.y);
    renderOverlay();
    return;
  }

  d.b = p;
  renderOverlay();
}

function handleRoomClickOnMap(rid) {
  if (S.tab === "x" && S.mergePickMode) {
    const primary = int("x-merge-a");
    if (primary === null || primary === rid) {
      $("x-merge-a").value = String(rid);
    } else {
      const cb = $("xm-" + rid);
      if (cb) cb.checked = !cb.checked;
    }
    renderHints();
    say("Updated merge selection on map.");
    return;
  }
  if (S.tab === "tasks") {
    const cb = $("scu-" + rid);
    if (cb) {
      cb.checked = !cb.checked;
      const r = room(rid);
      say((cb.checked ? "Added " : "Removed ") + (r ? r.name : "room") + " in Shortcut Builder.");
      return;
    }
  }
  S.selRoom = rid;
  if ($("x-split-room")) $("x-split-room").value = String(rid);
  renderRooms();
  renderHints();
  const r = room(rid);
  if (r) say("Selected room: " + r.name + ".");
}

function onUp(e) {
  if (!S.drag) return;
  const d = S.drag, mode = $("draw-mode").value;
  S.drag = null;

  if (d.kind === "pan") {
    renderOverlay();
    return;
  }

  if (d.kind === "panOrClick") {
    if (!d.moved) {
      S.selShape = null;
      const rid = roomAt(d.a);
      if (rid !== null) handleRoomClickOnMap(rid);
    }
    renderOverlay();
    return;
  }

  if (d.kind === "wall") {
    renderOverlay();
    return;
  }

  if (d.kind === "resize" || d.kind === "moveShape") {
    renderZones();
    renderCarpets();
    renderOverlay();
    say("Adjusted on map. Save pending edits to apply.");
    return;
  }

  if (d.kind === "moveFurn") {
    renderFurniture();
    renderOverlay();
    say("Furniture moved. Save pending edits to apply.");
    return;
  }

  const screenMoved = d.startClient ? Math.hypot(e.clientX - d.startClient.x, e.clientY - d.startClient.y) : 99;
  if (d.kind === "placeFurn") {
    if (screenMoved < 6) placeFurniture(toMm(S.map, d.a));
    else renderOverlay();
    return;
  }

  if (d.kind === "cruise") {
    if (screenMoved < 6) addCruisePoint(toMm(S.map, d.a));
    else renderOverlay();
    return;
  }

  if (d.kind === "draw") {
    if (Math.abs(d.a.x - d.b.x) + Math.abs(d.a.y - d.b.y) < 2.5) {
      renderOverlay();
      return;
    }
    const isLine = mode === "split" || (KINDS[mode] && KINDS[mode][3] === "line");
    if (mode === "split") {
      const mid = {x: (d.a.x + d.b.x) / 2, y: (d.a.y + d.b.y) / 2};
      const rid = roomAt(mid) || roomAt(d.a) || roomAt(d.b);
      if (rid !== null && $("x-split-room")) {
        $("x-split-room").value = String(rid);
        renderHints();
      }
      switchTab("x");
    }
    addShape(mode, isLine ? lineMm(S.map, d.a, d.b) : boxMm(S.map, d.a, d.b));
  }
}

function placeFurniture(q) {
  if (!S.furn) return;
  if (S.furn.filter(f => f.op !== "remove").length >= MAX_FURNITURE) {
    say("At most " + MAX_FURNITURE + " furniture items.");
    renderOverlay();
    return;
  }
  const t = FURNITURE.find(f => f[0] === int("furn-type")) || FURNITURE[0];
  const idx = S.furn.length;
  S.furn.push({id: null, type: t[0], name: t[1], fixed: false, x: q.x, y: q.y, w: t[2], h: t[3], angle: 0, box: null,
               op: "add"});
  S.selShape = {type: "furn", kind: null, index: idx};
  renderOverlay();
  renderFurniture();
  say(t[1] + " placed. Drag to adjust, then click \"Save Pending Edits\".");
}

function moveFurniture(i, dx, dy) {
  S.furn[i] = furnMove(S.furn[i], dx, dy);
  renderOverlay();
  renderFurniture();
  say("Moved 10 cm. Save furniture changes to apply.");
}

function addCruisePoint(q) {
  const max = S.cruise ? S.cruise.max_points : 20;
  if (S.cruisePoints.length >= max) {
    say("At most " + max + " waypoints.");
  } else {
    S.cruisePoints.push([q.x, q.y]);
    say("Waypoint P" + S.cruisePoints.length + " added.");
  }
  renderOverlay();
  renderCruise();
}

function onCancel() {
  S.drag = null;
  renderOverlay();
}

function onMode() {
  S.drag = null;
  syncToolHighlight();
  renderOverlay();
  say($("draw-mode").value ? "Drag on the map to draw." : "Select / Pan mode active.");
}

function addShape(mode, item) {
  if (mode === "split") {
    S.splitLine = item;
    S.selShape = {type: "split", kind: null, index: 0};
  } else if (mode === "carpet_rect" || mode === "carpet_ellipse") {
    const ell = mode === "carpet_ellipse";
    const idx = S.carpetAdd.length;
    S.carpetAdd.push({shape: ell ? "ellipse" : "rect", coords: ell ? ellipse(item) : item, box: item,
                      type: int("carpet-type"), tassel_length: int("carpet-tlen"),
                      tassels: [0, 1, 2, 3].map(i => $("carpet-t" + i).checked ? 1 : 0)});
    S.selShape = {type: "carpetAdd", kind: null, index: idx};
  } else if (KINDS[mode] && S.lists && S.lists[mode]) {
    const idx = S.lists[mode].length;
    S.lists[mode].push({box: item, raw: null});
    S.changed.add(mode);
    S.selShape = {type: "list", kind: mode, index: idx};
  } else {
    say("This barrier list is unavailable on the current map.");
    return;
  }
  renderOverlay();
  renderZones();
  renderCarpets();
  say(mode === "split"
    ? "Split line drawn. Drag endpoints to fine-tune, then confirm room name to split."
    : "Added on map. Drag handles to fine-tune or click \"Save Pending Edits\".");
}

function doSelDelete() {
  const sel = S.selShape;
  if (!sel) return;
  S.selShape = null;
  if (sel.type === "list" && S.lists && S.lists[sel.kind]) {
    S.lists[sel.kind].splice(sel.index, 1);
    S.changed.add(sel.kind);
    renderZones();
  } else if (sel.type === "carpetAdd") {
    S.carpetAdd.splice(sel.index, 1);
    renderCarpets();
  } else if (sel.type === "carpetSaved") {
    S.carpetRemove.add(sel.index);
    renderCarpets();
  } else if (sel.type === "furn" && S.furn && S.furn[sel.index]) {
    const f = S.furn[sel.index];
    if (f.op === "add") S.furn.splice(sel.index, 1);
    else f.op = "remove";
    renderFurniture();
  } else if (sel.type === "split") {
    S.splitLine = null;
    renderZones();
  }
  renderOverlay();
  say("Removed from map. Save pending edits to apply.");
}

function doSelRotate() {
  const sel = S.selShape;
  if (!sel || sel.type !== "furn" || !S.furn || !S.furn[sel.index]) return;
  S.furn[sel.index] = furnRotate(S.furn[sel.index]);
  renderFurniture();
  renderOverlay();
}

function doSelDeselect() {
  S.selShape = null;
  renderZones();
  renderCarpets();
  renderFurniture();
  renderOverlay();
}

// ---------------------------------------------------------------- button actions

async function doAddShape() {
  const mode = $("draw-mode").value, v = ["shape-x0", "shape-y0", "shape-x1", "shape-y1"].map(int);
  if (mode === "furniture" || mode === "cruise") {
    say("Click directly on the map to place it.");
    return;
  }
  if (!mode || v.some(x => x === null || !Number.isInteger(x))) {
    say("Pick a shape tool and enter four whole numbers (millimetres).");
    return;
  }
  const item = mode === "split" || (KINDS[mode] && KINDS[mode][3] === "line") ? v :
    [Math.min(v[0], v[2]), Math.min(v[1], v[3]), Math.max(v[0], v[2]), Math.max(v[1], v[3])];
  addShape(mode, item);
}

async function doRemoveZone(b) {
  if (!S.lists || !S.lists[b.dataset.kind]) return;
  const n = Number(b.dataset.n);
  if (isSel("list", b.dataset.kind, n)) S.selShape = null;
  S.lists[b.dataset.kind].splice(n, 1);
  S.changed.add(b.dataset.kind);
  renderOverlay();
  renderZones();
  say("Removed locally. Click \"Save Pending Edits\" or \"Save Zones\" to apply.");
}

async function doDiscardZones() {
  S.changed.clear();
  S.carpetAdd = [];
  S.carpetRemove.clear();
  S.splitLine = null;
  S.furn = null;
  S.selShape = null;
  S.floorDraft = {};
  await refresh(false);
  say("Unsaved map changes discarded.");
}

function groupBodyOrSay(group) {
  const body = S.map && S.map.map && S.lists ? listBody(group, S.map.map_id, S.lists, S.changed) : null;
  if (!body) say("No changes in this group to send.");
  return body;
}

async function sentGroup(res, group) {
  if (res.status === 200) for (const kind of kindsOf(group)) S.changed.delete(kind);
  await after(res, "Changes sent to robot. Syncing updated map...");
}

async function doSendZones() {
  const body = groupBodyOrSay("zones");
  if (body) await sentGroup(await post("api/mapedit/zones", body), "zones");
}

async function doSendThresholds() {
  const body = groupBodyOrSay("thresholds");
  if (body) await sentGroup(await post("api/mapedit/thresholds", body), "thresholds");
}

async function doSendCurtains() {
  const body = groupBodyOrSay("curtains");
  if (body) await sentGroup(await post("api/mapedit/curtains", body), "curtains");
}

async function doSendLowLying() {
  const body = groupBodyOrSay("low_lying");
  if (body) await sentGroup(await post("api/mapedit/low_lying", body), "low_lying");
}

async function doApplyDirty() {
  if (!S.map || !S.map.map) return;
  const mapId = S.map.map_id;
  if (S.lists) {
    const zb = listBody("zones", mapId, S.lists, S.changed);
    if (zb) {
      const r = await post("api/mapedit/zones", zb);
      if (!ok(r)) { await after(r, ""); return; }
      for (const k of kindsOf("zones")) S.changed.delete(k);
    }
    const tb = listBody("thresholds", mapId, S.lists, S.changed);
    if (tb) {
      const r = await post("api/mapedit/thresholds", tb);
      if (!ok(r)) { await after(r, ""); return; }
      for (const k of kindsOf("thresholds")) S.changed.delete(k);
    }
    const cb = listBody("curtains", mapId, S.lists, S.changed);
    if (cb) {
      const r = await post("api/mapedit/curtains", cb);
      if (!ok(r)) { await after(r, ""); return; }
      for (const k of kindsOf("curtains")) S.changed.delete(k);
    }
    const lb = listBody("low_lying", mapId, S.lists, S.changed);
    if (lb) {
      const r = await post("api/mapedit/low_lying", lb);
      if (!ok(r)) { await after(r, ""); return; }
      for (const k of kindsOf("low_lying")) S.changed.delete(k);
    }
  }
  const cpb = carpetBody(mapId, S.carpetAdd, [...S.carpetRemove]);
  if (cpb) {
    const r = await post("api/mapedit/carpets", cpb);
    if (!ok(r)) { await after(r, ""); return; }
    S.carpetAdd = [];
    S.carpetRemove.clear();
  }
  const fb = S.furn ? furnitureBody(mapId, S.furn, S.furnRead) : null;
  if (fb) {
    const r = await post("api/mapedit/furniture", fb);
    if (!ok(r)) { await after(r, ""); return; }
    S.furn = null;
  }
  const w = pickedWall(), to = w ? int("wall-pos") : null;
  if (w && to !== null && to !== w.pos) {
    const r = await post("api/mapedit/floor_plan/wall", wallMoveBody(mapId, w, to));
    if (!ok(r)) { await after(r, ""); return; }
  }
  const fl = changedFloorItems();
  if (fl.length) {
    const r = await post("api/rooms/floor", {rooms: fl});
    if (!ok(r)) { await after(r, ""); return; }
    S.floorDraft = {};
  }
  S.selShape = null;
  const prevSig = mapSignature();
  await refresh(false);
  startSyncWatch(prevSig);
  say("All pending edits saved. Syncing updated map from robot...");
}

// ---- carpets

async function doCarpetRemove(b) {
  const id = Number(b.dataset.id);
  if (S.carpetRemove.has(id)) S.carpetRemove.delete(id);
  else S.carpetRemove.add(id);
  renderOverlay();
  renderCarpets();
}

async function doCarpetDrop(b) {
  S.carpetAdd.splice(Number(b.dataset.n), 1);
  S.selShape = null;
  renderOverlay();
  renderCarpets();
}

async function doSendCarpets() {
  const body = S.map && S.map.map ? carpetBody(S.map.map_id, S.carpetAdd, [...S.carpetRemove]) : null;
  if (!body) {
    say("No carpet changes to send.");
    return;
  }
  const res = await post("api/mapedit/carpets", body);
  if (res.status === 200) {
    S.carpetAdd = [];
    S.carpetRemove.clear();
    S.selShape = null;
  }
  await after(res, "Carpets sent. Syncing updated map...");
}

async function doCarpetCleanset(b) {
  const n = Number(b.dataset.n), c = S.map.carpet_cleanset[n];
  const bits = $("csd-" + n).checked ? -1 :
    CLEANSET_BITS.reduce((sum, [bit]) => sum + ($("csb-" + n + "-" + bit).checked ? bit : 0), 0);
  const res = await post("api/mapedit/carpets/cleanset", {map_id: S.map.map_id, carpets: [[c[0], c[1], int("cst-" + n), bits]]});
  await after(res, "Carpet cleaning behaviour saved.");
}

// ---- walls and furniture

async function doWallMinus() {
  const v = int("wall-pos");
  if (v === null) return;
  $("wall-pos").value = v - 100;
  renderOverlay();
}

async function doWallPlus() {
  const v = int("wall-pos");
  if (v === null) return;
  $("wall-pos").value = v + 100;
  renderOverlay();
}

async function doResetWalls() {
  await after(await post("api/mapedit/floor_plan/reset", {map_id: S.map.map_id}),
    "Wall reset sent. Syncing updated map...");
}

async function doSendWall() {
  const w = pickedWall(), to = int("wall-pos");
  if (!w || to === null || to === w.pos) {
    say("Select a wall and move it first.");
    return;
  }
  await after(await post("api/mapedit/floor_plan/wall", wallMoveBody(S.map.map_id, w, to)),
    "Wall move sent. Syncing updated map...");
}

async function doFurnNudge(b) {
  moveFurniture(Number(b.dataset.n), Number(b.dataset.dx), Number(b.dataset.dy));
}

async function doFurnRotate(b) {
  const i = Number(b.dataset.n);
  S.furn[i] = furnRotate(S.furn[i]);
  renderOverlay();
  renderFurniture();
  say("Rotated 90 degrees. Save furniture to apply.");
}

async function doFurnRemove(b) {
  const i = Number(b.dataset.n), f = S.furn[i];
  if (f.op === "add") S.furn.splice(i, 1);
  else if (f.op === "remove") f.op = f.moved ? "move" : null;
  else {
    f.moved = f.op === "move";
    f.op = "remove";
  }
  renderOverlay();
  renderFurniture();
}

async function doFurnDiscard() {
  S.furn = null;
  S.selShape = null;
  await refresh(false);
  say("Furniture changes discarded.");
}

async function doSendFurniture() {
  const body = S.map && S.map.map && S.furn ? furnitureBody(S.map.map_id, S.furn, S.furnRead) : null;
  if (!body) {
    say("No furniture changes to send.");
    return;
  }
  const res = await post("api/mapedit/furniture", body);
  if (res.status === 200) {
    S.furn = null;
    S.selShape = null;
  }
  await after(res, "Furniture saved. Syncing updated map...");
}

// ---- rooms & floors

async function doFetchLive() {
  say("Requesting live room settings from robot...");
  await freshFrame();
  await refresh(false);
  say(S.rooms && S.rooms.map ? "Live room settings loaded." : "Requested live frame; waiting for robot reply.");
}

async function doFloorsAll() {
  const items = changedFloorItems();
  if (!items.length) {
    say("No floor material was changed.");
    return;
  }
  const res = await post("api/rooms/floor", {rooms: items});
  if (ok(res)) S.floorDraft = {};
  await after(res, "Saved floor materials (" + items.length + " room" + (items.length === 1 ? "" : "s") + ").");
}

async function doRenameRoom(b) {
  const id = Number(b.dataset.room);
  const res = await post("api/mapedit/room/rename", {map_id: S.map.map_id, room: id, name: $("rn-" + id).value});
  await after(res, "Room renamed. Syncing updated map...");
}

async function doRoomType(b) {
  const id = Number(b.dataset.room);
  const res = await post("api/mapedit/room/type", {map_id: S.map.map_id, room: id, type: int("rt-" + id)});
  await after(res, "Room category updated.");
}

async function doRoomHidden(b) {
  const res = await post("api/mapedit/room/hidden", {map_id: S.map.map_id, room: Number(b.dataset.room),
                                                     hidden: b.dataset.hidden === "true"});
  await after(res, "Room visibility updated.");
}

async function doRoomOrder(b) {
  const id = Number(b.dataset.room), step = Number(b.dataset.step);
  const order = (S.rooms.order || []).slice();
  if (!order.includes(id)) order.push(id);
  const i = order.indexOf(id), j = i + step;
  if (j < 0 || j >= order.length) {
    say("Already at that end of the sequence.");
    return;
  }
  [order[i], order[j]] = [order[j], order[i]];
  const res = await post("api/rooms/order", {order});
  await after(res, "Cleaning order updated.");
}

async function doRoomSettings(b) {
  const id = Number(b.dataset.room), body = {room: id};
  for (const [key, prefix] of [["suction", "su-"], ["wetness", "wt-"], ["times", "ti-"], ["mode", "mo-"], ["route", "ro-"],
                               ["mop_water", "mw-"], ["mop_effect", "me-"], ["mop_temp", "mt-"]]) {
    const v = int(prefix + id);
    if (v !== null) body[key] = v;
  }
  const res = await post("api/rooms/settings", body);
  await after(res, "Room cleaning settings saved.");
}

async function doRoomFloor(b) {
  const id = Number(b.dataset.room), material = int("fm-" + id);
  const body = {room: id, material};
  if (material === 1) body.direction = int("fd-" + id);
  const res = await post("api/rooms/floor", body);
  if (ok(res)) delete S.floorDraft[id];
  await after(res, "Room floor material saved.");
}

async function doSelectTopMap() {
  const id = int("map-select");
  if (id === null) return;
  const res = await post("api/mapedit/map/select", {map_id: id});
  await after(res, "Switched active floor.");
}

async function doRenameMap() {
  const res = await post("api/mapedit/map/rename", {map_id: S.map.map_id, name: $("map-name").value});
  await after(res, "Floor renamed.");
}

async function doRotateMap() {
  const res = await post("api/mapedit/map/rotate", {map_id: S.map.map_id, rotation: int("map-rotation")});
  await after(res, "Map rotation updated.");
}

async function doUndo() {
  const res = await post("api/mapedit/undo", {});
  await after(res, "Undid latest edit. Syncing updated map...");
}

async function doBackup() {
  if (!S.map || !S.map.map) {
    say("No active map to back up.");
    return;
  }
  say("Creating map backup (may take up to a minute)...");
  const res = await post("api/mapvault/backup", {map_id: S.map.map_id});
  await after(res, "Backup stored in Map Vault.", false, false);
}

// ---------------------------------------------------------------- shortcuts, cruise, do not disturb

function tickedRooms() {
  const live = S.rooms && S.rooms.rooms ? S.rooms.rooms : [];
  return rooms().filter(r => !r.hidden && $("scu-" + r.id) && $("scu-" + r.id).checked).map(r => {
    const set = live.find(x => x.id === r.id);
    return {room: r.id, suction: int("scs-" + r.id), water: int("scw-" + r.id), times: int("sct-" + r.id),
            clean: int("scc-" + r.id), packed: packed(set), temp: set && set.mop_temp !== null && set.mop_temp !== undefined ? set.mop_temp : 0};
  });
}

async function doShortcutCreate() {
  const tasks = shortcutTasks(tickedRooms());
  if (!tasks || !$("sc-name").value) {
    say("Tick at least one room and enter a shortcut name.");
    return;
  }
  const res = await post("api/shortcuts/create", {name: $("sc-name").value, tasks});
  await after(res, "Shortcut created.", true);
}

async function doShortcutEdit(b) {
  const tasks = shortcutTasks(tickedRooms());
  if (!tasks) {
    say("Tick at least one room in the builder first.");
    return;
  }
  const res = await post("api/shortcuts/edit", {id: Number(b.dataset.id), tasks});
  await after(res, "Shortcut rooms updated.", true);
}

async function doShortcutRun(b) {
  const res = await post("api/shortcuts/run", {id: Number(b.dataset.id)});
  await after(res, "Shortcut started.", true);
}

async function doShortcutTasks(b) {
  const id = Number(b.dataset.id), res = await post("api/shortcuts/tasks", {id});
  if (ok(res) && res.data) S.scTasks[id] = res.data.tasks;
  await after(res, "Shortcut rooms loaded.", true);
}

async function doShortcutRename(b) {
  const id = Number(b.dataset.id);
  const res = await post("api/shortcuts/rename", {id, name: $("scn-" + id).value});
  await after(res, "Shortcut renamed.", true);
}

async function doShortcutPin(b) {
  const res = await post("api/shortcuts/pin", {id: Number(b.dataset.id), pin: b.dataset.pin === "true"});
  await after(res, b.dataset.pin === "true" ? "Shortcut pinned." : "Shortcut unpinned.", true);
}

// Class X, ingress only: the name exactly as typed, never filled by the script.
async function doShortcutDelete() {
  if (!$("sc-delete-confirm").value || int("sc-delete-id") === null) {
    say("Pick a shortcut and type its exact name first.");
    return;
  }
  const body = {id: int("sc-delete-id"), confirm: $("sc-delete-confirm").value};
  if ($("sc-delete-ignore").checked) body.ignore_schedules = true;
  const res = await post("api/shortcuts/delete", body);
  $("sc-delete-confirm").value = "";
  await after(res, "Shortcut deleted.", true);
}

async function doTasksReload() {
  await loadTasks();
  renderTasks();
  say("Refreshed from robot.");
}

async function doCruiseCreate() {
  const time = $("cruise-time").value;
  if (!S.cruisePoints.length || !time) {
    say("Place at least one waypoint on the map and choose a time.");
    return;
  }
  const days = DAYS.map((d, i) => i).filter(i => $("cruise-d" + i).checked);
  const res = await post("api/cruise/create", {time, days, enabled: $("cruise-enabled").checked, points: S.cruisePoints});
  if (ok(res)) S.cruisePoints = [];
  renderOverlay();
  await after(res, "Cruise schedule created.", true);
}

async function doCruiseClear() {
  S.cruisePoints = [];
  renderOverlay();
  renderCruise();
}

async function doCruisePointRemove(b) {
  S.cruisePoints.splice(Number(b.dataset.n), 1);
  renderOverlay();
  renderCruise();
}

async function doCruiseEnable(b) {
  const res = await post("api/cruise/enable", {id: Number(b.dataset.id), enabled: b.dataset.enabled === "true"});
  await after(res, "Cruise schedule updated.", true);
}

async function doCruiseDelete(b) {
  const res = await post("api/cruise/delete", {id: Number(b.dataset.id)});
  await after(res, "Cruise schedule deleted.", true);
}

async function doDndAdd() {
  const start = $("dnd-start").value, end = $("dnd-end").value;
  if (!start || !end) {
    say("Choose both a start and an end time.");
    return;
  }
  const res = await post("api/settings/dnd", {op: "add", start, end});
  await after(res, "Quiet period added.", true);
}

async function doDndEnable(b) {
  const res = await post("api/settings/dnd", {op: "edit", id: Number(b.dataset.id), enabled: b.dataset.enabled === "true"});
  await after(res, "Quiet period updated.", true);
}

async function doDndDelete(b) {
  const res = await post("api/settings/dnd", {op: "delete", id: Number(b.dataset.id)});
  await after(res, "Quiet period deleted.", true);
}

// ---------------------------------------------------------------- multi-floor maps (6.7)

function showMultiFloor() {
  const s = S.mf;
  $("mf-state").textContent = !s ? "State not read." : (s.on === null ? "State unknown" : s.on ? "Enabled" : "Disabled") +
    (s.maps === null ? "" : " · " + s.maps + " floor" + (s.maps === 1 ? "" : "s"));
}

function showSavedMaps() {
  const pick = $("map-pick");
  if (!pick) return;
  pick.textContent = "";
  for (const m of (S.map && S.map.maps) || []) {
    const o = document.createElement("option");
    o.value = String(m.map_id);
    o.selected = !!m.selected;
    o.textContent = m.name + (m.selected ? " (active)" : "");
    pick.appendChild(o);
  }
}

async function doPickSavedMap() {
  if (!$("map-pick").options.length) showSavedMaps();
  const id = parseInt($("map-pick").value, 10);
  if (!Number.isInteger(id)) {
    say("No saved map available.");
    return;
  }
  await after(await post("api/mapedit/select", {map_id: id}), "Selected floor map.");
}

async function doMultiFloorRead() {
  const res = await get("api/mapedit/multi_floor");
  S.mf = ok(res) && res.data ? res.data : null;
  showMultiFloor();
  showSavedMaps();
  say(S.mf ? "Multi-floor state read." : "Not read: " + why(res));
}

async function doMultiFloorOn() {
  await after(await post("api/mapedit/x/multi_floor", {on: true}), "Multi-floor support enabled.", false, false);
  await doMultiFloorRead();
}

async function doMultiFloorOff() {
  await after(await post("api/mapedit/x/multi_floor", {on: false}), "Multi-floor support disabled.", false, false);
  await doMultiFloorRead();
}

async function doDestructiveOn() {
  await after(await post("api/mapedit/x/destructive", {on: true}),
    "Structural edits unlocked. Draw a split line or pick rooms to merge.", false, false);
}

async function doDestructiveOff() {
  await after(await post("api/mapedit/x/destructive", {on: false}),
    "Structural edits locked.", false, false);
}

// ---------------------------------------------------------------- destructive edits (class X)

async function freshFrame() {
  const before = S.map ? S.map.live_frame_id : null;
  const res = await post("api/map/request", {});
  if (res.status !== 200) return;
  for (let i = 0; i < 10; i++) {
    await new Promise(r => setTimeout(r, 1000));
    const m = await get("api/map");
    if (m.status === 200 && m.data && m.data.live_frame_id !== null && m.data.live_frame_id !== before) return;
  }
}

async function xSend(path, body, confirmId) {
  if (!$(confirmId).value) {
    say("Type the confirmation name first.");
    return;
  }
  say("Requesting fresh live state & backing up map before applying...");
  await freshFrame();
  const res = await post(path, {...body, confirm: $(confirmId).value});
  $(confirmId).value = "";
  await after(res, "Operation completed. Syncing updated map...");
}

async function doMerge() {
  const ticked = rooms().filter(r => $("xm-" + r.id) && $("xm-" + r.id).checked).map(r => r.id);
  const list = mergeRooms(int("x-merge-a"), ticked);
  if (list.length < 2 || list.length > 20) {
    say("Select 1 to 19 rooms to merge into the primary room.");
    return;
  }
  const body = {map_id: S.map.map_id, rooms: list};
  if ($("x-merge-nobackup").checked) body.no_backup = true;
  await xSend("api/mapedit/x/merge", body, "x-merge-confirm");
}

async function doSplit() {
  if (!S.splitLine) {
    say("Draw the split line across the room on the map first.");
    return;
  }
  const body = {map_id: S.map.map_id, room: int("x-split-room"), line: S.splitLine};
  if ($("x-split-nobackup").checked) body.no_backup = true;
  await xSend("api/mapedit/x/split", body, "x-split-confirm");
}

async function doDelete() {
  await xSend("api/mapedit/x/delete", {map_id: S.map.map_id}, "x-delete-confirm");
}

async function doTemp() {
  const action = $("x-temp-action").value, body = {action};
  if (action === "replace") body.map_id = S.map.map_id;
  await xSend("api/mapedit/x/temp", body, "x-temp-confirm");
}

async function doRestore() {
  await xSend("api/mapedit/x/restore", {map_id: S.map.map_id, name: $("x-restore-name").value}, "x-restore-confirm");
}

async function doMapping() {
  await xSend("api/mapedit/x/mapping", {mode: $("x-mapping-mode").value}, "x-mapping-confirm");
}

// ---------------------------------------------------------------- wiring

const CLICKS = {
  "reload": refresh,
  "apply-dirty": doApplyDirty,
  "zones-send": doSendZones,
  "zones-discard": doDiscardZones,
  "shape-add": doAddShape,
  "thresholds-send": doSendThresholds,
  "curtains-send": doSendCurtains,
  "low-send": doSendLowLying,
  "carpets-send": doSendCarpets,
  "furn-send": doSendFurniture,
  "furn-discard": doFurnDiscard,
  "wall-minus": doWallMinus,
  "wall-plus": doWallPlus,
  "wall-send": doSendWall,
  "wall-reset": doResetWalls,
  "floors-send": doFloorsAll,
  "sc-reload": doTasksReload,
  "sc-create": doShortcutCreate,
  "sc-delete": doShortcutDelete,
  "cruise-reload": doTasksReload,
  "cruise-create": doCruiseCreate,
  "cruise-clear": doCruiseClear,
  "dnd-reload": doTasksReload,
  "dnd-add": doDndAdd,
  "mf-read": doMultiFloorRead,
  "map-pick-btn": doPickSavedMap,
  "mf-on": doMultiFloorOn,
  "mf-off": doMultiFloorOff,
  "undo": doUndo,
  "undo-history-btn": doUndo,
  "backup": doBackup,
  "backup-vault-btn": doBackup,
  "map-select-btn": doSelectTopMap,
  "map-rename-btn": doRenameMap,
  "map-rotate-btn": doRotateMap,
  "x-on": doDestructiveOn,
  "x-off": doDestructiveOff,
  "x-merge": doMerge,
  "x-split": doSplit,
  "x-delete": doDelete,
  "x-temp": doTemp,
  "x-restore": doRestore,
  "x-mapping": doMapping,
  "zoom-in": doZoomIn,
  "zoom-out": doZoomOut,
  "zoom-fit": doZoomFit,
  "sel-delete": doSelDelete,
  "sel-rot": doSelRotate,
  "sel-deselect": doSelDeselect,
  "jump-split": doJumpSplit,
  "jump-merge": doJumpMerge,
  "merge-map-toggle": doMergeMapToggle,
};
const ROW_ACTIONS = {
  "switch-tab": doSwitchTab,
  "set-tool": doSetTool,
  "toggle-layer": doToggleLayer,
  "pick-room": doPickRoom,
  "quick-floor": doQuickFloor,
  "focus-zone": doFocusZone,
  "fetch-live": doFetchLive,
  "rename-room": doRenameRoom,
  "room-type": doRoomType,
  "room-hidden": doRoomHidden,
  "room-order": doRoomOrder,
  "room-settings": doRoomSettings,
  "room-floor": doRoomFloor,
  "remove-zone": doRemoveZone,
  "carpet-remove": doCarpetRemove,
  "carpet-drop": doCarpetDrop,
  "carpet-cleanset": doCarpetCleanset,
  "furn-nudge": doFurnNudge,
  "furn-rotate": doFurnRotate,
  "furn-remove": doFurnRemove,
  "sc-tasks": doShortcutTasks,
  "sc-run": doShortcutRun,
  "sc-rename": doShortcutRename,
  "sc-pin": doShortcutPin,
  "sc-edit": doShortcutEdit,
  "cruise-enable": doCruiseEnable,
  "cruise-delete": doCruiseDelete,
  "cruise-point-remove": doCruisePointRemove,
  "dnd-enable": doDndEnable,
  "dnd-delete": doDndDelete,
};
const INPUTS = {
  "draw-mode": onMode,
  "x-merge-a": renderHints,
  "x-split-room": renderHints,
  "x-temp-action": renderHints,
  "sc-delete-id": renderShortcutHint,
  "wall-pick": onWallPick,
  "wall-pos": renderOverlay,
};
const POINTER = {
  "pointerdown": onDown,
  "pointermove": onMove,
  "pointerup": onUp,
  "pointercancel": onCancel,
};

// One action at a time: a second click while one runs is ignored.
async function run(fn, arg) {
  if (S.busy) return;
  S.busy = true;
  document.body.setAttribute("aria-busy", "true");
  try {
    await fn(arg);
  } finally {
    S.busy = false;
    document.body.removeAttribute("aria-busy");
  }
}

function wire() {
  for (const [id, fn] of Object.entries(CLICKS)) $(id).addEventListener("click", () => run(fn));
  document.addEventListener("click", e => {
    const b = e.target.closest("button[data-act]");
    if (b && ROW_ACTIONS[b.dataset.act]) run(ROW_ACTIONS[b.dataset.act], b);
  });
  for (const [id, fn] of Object.entries(INPUTS)) $(id).addEventListener("change", fn);
  for (const [ev, fn] of Object.entries(POINTER)) $("overlay").addEventListener(ev, fn);
  $("overlay").addEventListener("wheel", onWheel, {passive: false});
  $("map-img").addEventListener("load", onMapImageLoad);
  window.addEventListener("resize", renderOverlay);
  document.addEventListener("keydown", e => {
    const tag = e.target && e.target.tagName ? e.target.tagName.toLowerCase() : "";
    if (tag === "input" || tag === "select" || tag === "textarea") return;
    if (e.code === "Space") S.spaceDown = true;
    if (e.key === "Escape") {
      if ($("draw-mode").value) setTool("");
      else if (S.selShape) doSelDeselect();
    } else if ((e.key === "Delete" || e.key === "Backspace") && S.selShape) {
      e.preventDefault();
      doSelDelete();
    }
  });
  document.addEventListener("keyup", e => {
    if (e.code === "Space") S.spaceDown = false;
  });
}

async function load() {
  wire();
  await Promise.all([refresh(), loadTasks()]);
  renderTasks();
}

if (typeof document !== "undefined") document.addEventListener("DOMContentLoaded", load);
