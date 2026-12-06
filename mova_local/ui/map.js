"use strict";
// mova-local map page (PHASE2 slice F8). Relative URLs only: ingress prefixes the path.
// Loading the page only reads. Every change is a button press. Destructive edits send the name the user typed.

// ---------------------------------------------------------------- pure functions (no DOM; run by the tests in node)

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

// An item kept from the map goes back exactly as the robot holds it (raw); a new one is its box (a quad for an area).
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

// Catalogue of the app (Common.FURNITURE_TYPE): [type, name, width mm, depth mm]. Sizes only draw a new item here;
// the add-on sends none for an added item, so the robot's defaults apply (the depth of type 25 is not known).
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

// The model's items (slice F): rows already deleted (edit type 3) are left out; types the app does not show (no
// name) are drawn but cannot be edited.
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

// The app's rotate button: the angle steps by -90 and width and depth swap (furniture.md).
function furnRotate(f) {
  const w = f.h, h = f.w;
  return {...f, w, h, angle: (f.angle + 270) % 360, box: [f.x - w / 2, f.y - h / 2, f.x + w / 2, f.y + h / 2],
          op: f.op || "move"};
}

// read: the funiture_info rows the ids index (the model's raw rows when S.furn was built); the add-on refuses a move
// or remove when /9 changed since.
function furnitureBody(mapId, items, read) {
  const body = {map_id: mapId};
  items = items.filter(f => !f.fixed);  // types the app does not show are never edited
  const add = items.filter(f => f.op === "add").map(f => ({type: f.type, x: f.x, y: f.y}));
  // no w, h: the add-on swaps them itself on a quarter turn (slice F), so sending them swapped would swap twice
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

// Shortcut room item (tasks.md AddTaskNewPage): [room, suction, water 1..32, passes, cleaning type, route |
// mop water << 4 | mop effect << 8, mop temperature]. One step holding every ticked room.
const DEFAULT_PACKED = 33;  // [inferred] route 1, mop water 2: the value of slice B's live test example

function packed(set) {
  if (!set || set.route === null || set.route === undefined || set.mop_water === null || set.mop_water === undefined ||
      set.mop_effect === null || set.mop_effect === undefined) return DEFAULT_PACKED;
  return set.route | set.mop_water << 4 | set.mop_effect << 8;
}

function shortcutTasks(rows) {
  if (!rows.length) return null;
  return [rows.map(r => [r.room, r.suction, r.water, r.times, r.clean, r.packed, r.temp])];
}

const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];  // 0 = Sunday, as the add-on counts them

function weekText(week) {
  if (typeof week !== "string" || week.length !== 7) return "?";
  const on = DAYS.filter((d, i) => week[i] === "1");
  return on.length ? on.join(" ") : "once";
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
    return null;  // a 500 or a proxy page is not JSON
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

// ---------------------------------------------------------------- state and small helpers

const SUCTION = ["Quiet", "Standard", "Turbo", "Max"];
const WATER = {1: "Low", 2: "Medium", 3: "High"};
const WETNESS = [[5, "Low"], [16, "Medium"], [27, "High"]];  // rooms.WATER: level to raw wetness
const MATERIAL = {0: "None", 1: "Wood", 2: "Tile"};
const MODES = [[0, "Vacuum"], [1, "Mop"], [2, "Vacuum and mop"]];
const CLEAN_TYPES = [[0, "Vacuum"], [1, "Mop"], [2, "Vacuum and mop"], [3, "Mop after vacuum"]];
const NUMBERS = (n, name) => Array.from({length: n}, (v, i) => [i, name + " " + i]);  // [unpinned] value names
const CARPET_TYPES = {5: "long pile", 6: "short pile", 7: "other"};
const CLEANSET_FROM = {0: "Detected carpet", 1: "Added carpet", 2: "Room carpet"};
const CLEANSET_TYPES = [[1, "Avoid"], [2, "Lift the mop"], [3, "Remove the mop"], [6, "Ignore"], [7, "Cross"]];
const CLEANSET_BITS = [[1, "First"], [2, "Boost"], [4, "Fine"], [8, "Side brush"], [16, "Raise"]];  // [unpinned] names
const TEMP_NAME = "temporary map", NEW_MAP = "new map";  // mapedit.TEMP_NAME, mapedit.NEW_MAP
const CUSTOM_CLEAN = 25;  // the app's own shortcut: never renamed, edited or deleted
const S = {map: null, edits: null, editsWhy: "", vault: null, vaultWhy: "", rooms: null, roomsWhy: "",
           lists: null, changed: new Set(), carpetAdd: [], carpetRemove: new Set(), furn: null, furnRead: null, cruisePoints: [],
           shortcuts: null, shortcutsWhy: "", scTasks: {}, cruise: null, cruiseWhy: "", dnd: null, dndWhy: "",
           mf: null, drag: null, splitLine: null, busy: false};

function $(id) { return document.getElementById(id); }

function say(text) { $("status").textContent = text || ""; }

function why(res) {
  if (res.data && typeof res.data.error === "string") return res.data.error;  // the server's text, as it is
  return res.status ? "HTTP " + res.status : "no answer from the add-on";
}

function ok(res) { return res.status === 200 && !(res.data && res.data.ok === false); }

// tasks: the action was on shortcuts, cruise or do-not-disturb, so those lists are read again (not the map)
async function after(res, done, tasks) {
  if (ok(res)) say(done);
  else say("Not done (" + (res.status || "no answer") + "): " + why(res));
  if (tasks) {
    await loadTasks();
    renderTasks();
  } else {
    await refresh(false);
  }
}

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null) n.textContent = String(text);
  return n;
}

function button(text, act, data, label) {
  const b = el("button", null, text);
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
  const v = $(id).value;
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

// Values typed into script-made controls survive a re-render (keyed by id).
function keepValues(root) {
  const out = {};
  for (const n of root.querySelectorAll("input, select")) out[n.id] = n.type === "checkbox" ? n.checked : n.value;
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

// ---------------------------------------------------------------- loading (reads only)

async function loadMap() {
  const res = await get("api/map");
  S.map = res.status === 200 && res.data ? res.data : null;
  const fresh = S.map && S.map.map && S.map.lists ? S.map.lists : null;
  if (!fresh) {
    if (!S.changed.size) S.lists = null;  // unsent changes survive a failed read, as before
  } else {
    S.lists = S.lists || {};
    for (const kind of Object.keys(KINDS)) {  // a list changed here and not sent yet stays as it is
      if (!S.changed.has(kind)) S.lists[kind] = fresh[kind] ? fresh[kind].map(i => ({box: i.box, raw: i.raw})) : null;
    }
  }
  const furn = S.map && S.map.map && Array.isArray(S.map.furniture) ? S.map.furniture : null;
  if (!S.furn || !S.furn.some(f => f.op)) {
    S.furn = furn ? furnItems(furn) : null;
    S.furnRead = furn ? furn.map(f => f.raw) : null;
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

// Shortcuts, cruise and do-not-disturb each read the robot: read at page load and after their own actions only.
// A refusal (rate limit, robot offline) keeps the list already shown and says why.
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

// ---------------------------------------------------------------- rendering

// ---- walls and doors (the app's wall editor). The add-on works out what moves with a wall (the same wall in
// every room, their neighbouring walls, the door on it); the page picks one wall and its new position.

// The straight walls of the visible rooms. pos: where it is now (x of a vertical wall, y of a horizontal one);
// stored: where the robot drew it.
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

function render() {
  const m = S.map, img = $("map-img");
  $("map-note").textContent = m && !m.map ? m.reason : "";
  if (m && m.map) {
    img.src = "api/map/image?map=" + m.map_id + "&v=" + Date.now();
    img.alt = "Image of the saved map " + m.name;
    img.hidden = false;
  } else {
    img.hidden = true;
  }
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

function label(svg, g, x, y, text, cls) {
  const p = toPx(g, x, y), t = svgEl("text", cls);
  t.setAttribute("x", p.x);
  t.setAttribute("y", p.y);
  t.setAttribute("text-anchor", "middle");
  t.textContent = text;
  svg.append(t);
  return t;
}

function shape(svg, g, kind, item, n, cls, title_, text) {
  const a = toPx(g, item[0], item[1]), b = toPx(g, item[2], item[3]);
  let node;
  if (kind === "ellipse") {
    node = svgEl("ellipse", cls);
    node.setAttribute("cx", (a.x + b.x) / 2);
    node.setAttribute("cy", (a.y + b.y) / 2);
    node.setAttribute("rx", Math.abs(b.x - a.x) / 2);
    node.setAttribute("ry", Math.abs(b.y - a.y) / 2);
  } else if (kind === "split" || (KINDS[kind] && KINDS[kind][3] === "line")) {
    node = svgEl("line", cls);
    node.setAttribute("x1", a.x);
    node.setAttribute("y1", a.y);
    node.setAttribute("x2", b.x);
    node.setAttribute("y2", b.y);
  } else {
    node = svgEl("rect", cls);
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
  if (tag) label(svg, g, (item[0] + item[2]) / 2, (item[1] + item[3]) / 2, tag);
}

function renderOverlay() {
  const svg = $("overlay"), m = S.map;
  svg.replaceChildren();
  if (!m || !m.map) {
    svg.setAttribute("viewBox", "0 0 1 1");
    return;
  }
  const w = m.width * m.scale, h = m.height * m.scale;
  svg.setAttribute("viewBox", "0 0 " + w + " " + h);
  const fs = Math.max(w, h) / 40;  // about 19 px when the map is 48rem wide
  svg.setAttribute("font-size", fs);
  for (const r of m.rooms) {
    if (r.x === null) continue;
    label(svg, m, r.x, r.y, r.hidden ? r.name + " (hidden)" : r.name, "room-label" + (r.hidden ? " hidden-room" : ""));
  }
  for (const kind of Object.keys(KINDS)) {
    ((S.lists && S.lists[kind]) || []).forEach((item, i) => {
      if (item.box) shape(svg, m, kind, item.box, i + 1, KINDS[kind][2] + (S.changed.has(kind) ? " changed" : ""));
    });
  }
  (m.carpets || []).forEach(c => {
    const gone = S.carpetRemove.has(c.id);
    shape(svg, m, c.shape === 1 ? "ellipse" : "rect", c.box, 0, "carpet" + (gone ? " removed" : ""),
      "Carpet " + c.id + (gone ? " (removed here)" : ""), "K" + c.id);
  });
  S.carpetAdd.forEach((c, i) => {
    shape(svg, m, c.shape === "ellipse" ? "ellipse" : "rect", c.box, 0, "carpet changed", "New carpet " + (i + 1),
      "K+" + (i + 1));
  });
  (S.furn || []).forEach((f, i) => {
    shape(svg, m, "rect", furnBox(f), 0, "furniture" + (f.op === "remove" ? " removed" : f.op ? " changed" : ""),
      f.name + (f.op ? " (" + f.op + ", not sent)" : ""), f.name);
  });
  if (m.floor_plan) {
    for (const r of m.floor_plan.rooms) {
      for (const w of r.walls) shape(svg, m, "split", [w.x0, w.y0, w.x1, w.y1], 0, "fp-wall", "Room outline", null);
    }
    m.floor_plan.doors.forEach((d, i) => {
      shape(svg, m, "split", [d.x0, d.y0, d.x1, d.y1], 0, "fp-door", "Door " + (i + 1), null);
    });
    const w = pickedWall(), to = w ? int("wall-pos") : null;
    if (w) shape(svg, m, "split", [w.seg.x0, w.seg.y0, w.seg.x1, w.seg.y1], 0, "fp-wall picked", "Picked wall", null);
    if (w && to !== null && to !== w.pos) {
      const s = w.seg, b = w.vertical ? [to, s.y0, to, s.y1] : [s.x0, to, s.x1, to];
      shape(svg, m, "split", b, 0, "fp-wall moved", "New position (not sent)", null);
    }
  }
  S.cruisePoints.forEach((pt, i) => {
    const p = toPx(m, pt[0], pt[1]), r = svgEl("rect", "cruise");
    r.setAttribute("x", p.x - fs / 4);
    r.setAttribute("y", p.y - fs / 4);
    r.setAttribute("width", fs / 2);
    r.setAttribute("height", fs / 2);
    svg.append(r);
    label(svg, m, pt[0], pt[1], "P" + (i + 1)).setAttribute("dy", -fs * .5);
  });
  if (S.splitLine) shape(svg, m, "split", S.splitLine, 0, "split");
  for (const [pose, cls, text] of [[m.charger, "dock", "Dock"], [m.robot, "robot", "Robot"]]) {
    if (!pose) continue;
    const p = toPx(m, pose.x, pose.y), c = svgEl("circle", cls);
    c.setAttribute("cx", p.x);
    c.setAttribute("cy", p.y);
    c.setAttribute("r", fs / 2);
    svg.append(c);
    label(svg, m, pose.x, pose.y, text).setAttribute("dy", -fs * .8);
  }
  if (S.drag && S.drag.furn === undefined) {
    const a = S.drag.a, b = S.drag.b, mode = $("draw-mode").value;
    let node;
    if (mode === "split" || (KINDS[mode] && KINDS[mode][3] === "line")) {
      node = svgEl("line", "drag");
      node.setAttribute("x1", a.x);
      node.setAttribute("y1", a.y);
      node.setAttribute("x2", b.x);
      node.setAttribute("y2", b.y);
    } else {
      node = svgEl("rect", "drag");
      node.setAttribute("x", Math.min(a.x, b.x));
      node.setAttribute("y", Math.min(a.y, b.y));
      node.setAttribute("width", Math.abs(b.x - a.x));
      node.setAttribute("height", Math.abs(b.y - a.y));
    }
    svg.append(node);
  }
}

function renderZones() {
  for (const [group, listId] of Object.entries(GROUPS)) {
    const list = $(listId);
    list.replaceChildren();
    if (!S.lists) {
      list.append(el("li", null, "Nothing to show: no saved map yet."));
      continue;
    }
    for (const kind of kindsOf(group)) {
      if (!S.lists[kind]) {
        list.append(el("li", null, KINDS[kind][0] + ": the current list is unknown, so it cannot be edited here."));
        continue;
      }
      S.lists[kind].forEach((item, i) => {
        const z = item.box;
        const li = el("li", null, KINDS[kind][0] + " " + (i + 1) + " (" + KINDS[kind][1] + (i + 1) + "): " +
          (z ? z[0] + ", " + z[1] + " to " + z[2] + ", " + z[3] + " mm" : "an item this page cannot draw (kept)") +
          (S.changed.has(kind) ? " (changed here, not sent)" : "") + " ");
        li.append(button("Remove", "remove-zone", {kind, n: i}, "Remove " + KINDS[kind][0] + " " + (i + 1)));
        list.append(li);
      });
    }
    if (!list.children.length) list.append(el("li", null, "None on this map."));
  }
  $("x-split-line").textContent = S.splitLine ? "Split line: " + S.splitLine.join(", ") + " mm" :
    "Draw the line with the shape \"Split line\".";
}

function renderCarpets() {
  const list = $("carpet-list"), m = S.map;
  list.replaceChildren();
  if (!m || !m.map) {
    list.append(el("li", null, "No saved map yet."));
  } else if (!m.carpets) {
    list.append(el("li", null, "The carpets of this map are unknown, so none can be added or removed here."));
  } else {
    for (const c of m.carpets) {
      const gone = S.carpetRemove.has(c.id);
      const li = el("li", null, "Carpet " + c.id + " (K" + c.id + "): " + (c.shape === 1 ? "ellipse" : "rectangle") +
        ", " + (CARPET_TYPES[c.type] || "type ?") + ", " + c.box.join(", ") + " mm" +
        (gone ? " (removed here, not sent)" : "") + " ");
      if (c.id !== null) {
        li.append(button(gone ? "Keep" : "Remove", "carpet-remove", {id: c.id}, (gone ? "Keep" : "Remove") + " carpet " + c.id));
      }
      list.append(li);
    }
    S.carpetAdd.forEach((c, i) => {
      const li = el("li", null, "New carpet " + (i + 1) + " (K+" + (i + 1) + "): " + c.shape + ", " +
        CARPET_TYPES[c.type] + " (not sent) ");
      li.append(button("Drop", "carpet-drop", {n: i}, "Drop new carpet " + (i + 1)));
      list.append(li);
    });
    if (!list.children.length) list.append(el("li", null, "No carpets added by hand."));
  }
  const cs = $("cleanset-list"), sets = m && m.map ? m.carpet_cleanset : null;
  cs.replaceChildren();
  $("cleanset-note").textContent = sets ? "Each line is saved on its own." :
    "No carpet cleaning settings in the saved map or the newest live map of it.";
  (sets || []).forEach((c, i) => {
    if (!Array.isArray(c) || c.length < 4) return;
    const name = (CLEANSET_FROM[c[0]] || "Carpet") + " " + c[1], li = el("li"), row = el("div", "row");
    row.append(el("span", null, name), select("cst-" + i, "What the robot does on " + name, CLEANSET_TYPES, c[2]),
      checkbox("csd-" + i, "Robot default extras on " + name, c[3] === -1));
    for (const [bit, text] of CLEANSET_BITS) {
      row.append(checkbox("csb-" + i + "-" + bit, text + " on " + name, c[3] > 0 && (c[3] & bit) !== 0), el("span", null, text));
    }
    row.append(button("Save", "carpet-cleanset", {n: i}, "Save cleaning on " + name));
    li.append(row);
    cs.append(li);
  });
}

function renderFurniture() {
  const sec = $("sec-furniture"), on = !!(S.map && S.map.map && Array.isArray(S.map.furniture));
  sec.hidden = !on;
  fill("furn-type", FURNITURE.map(([t, name, w, h]) => [t, name + " (" + w + " x " + h + " mm)"]));
  const list = $("furn-list");
  list.replaceChildren();
  if (!on) return;
  S.furn.forEach((f, i) => {
    const li = el("li", null, f.name + " at " + Math.round(f.x) + ", " + Math.round(f.y) + " mm, " + f.angle +
      " degrees" + (f.op ? " (" + f.op + ", not sent)" : "") + " ");
    if (f.fixed) {
      li.append(el("span", "note", "(shown only: the app cannot edit this type)"));
    } else if (f.op !== "remove") {
      for (const [text, dx, dy] of [["Left", -100, 0], ["Right", 100, 0], ["Up", 0, 100], ["Down", 0, -100]]) {
        li.append(button(text, "furn-nudge", {n: i, dx, dy}, "Move " + f.name + " " + text.toLowerCase() + " 10 cm"));
      }
      if (f.id !== null) li.append(button("Rotate 90", "furn-rotate", {n: i}, "Rotate " + f.name + " 90 degrees"));
    }
    if (!f.fixed) {
      li.append(button(f.op === "remove" ? "Keep" : "Remove", "furn-remove", {n: i},
        (f.op === "remove" ? "Keep " : "Remove ") + f.name));
    }
    list.append(li);
  });
  if (!S.furn.length) list.append(el("li", null, "No furniture on this map."));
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
  fill("wall-pick", fpWalls(fp, hiddenRooms()).map(w => [w.key, (room(w.room) ? room(w.room).name : "Room " + w.room) +
    ", wall " + w.n + ": " + (w.vertical ? "upright, x = " : "flat, y = ") + w.pos + " mm" +
    (w.pos !== w.stored ? " (drawn at " + w.stored + ")" : "")]));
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
    row.append(el("span", null, s.name + " (id " + s.id + ")" + (s.pinned ? ", pinned" : "") + (s.running ? ", running" : "")),
      button("Show rooms", "sc-tasks", {id: s.id}, "Show the rooms of " + s.name),
      button("Run", "sc-run", {id: s.id}, "Run " + s.name + " now (the robot leaves the dock)"));
    if (s.id !== CUSTOM_CLEAN) {
      const input = el("input");
      input.id = "scn-" + s.id;
      input.type = "text";
      input.maxLength = 32;
      input.setAttribute("aria-label", "New name for " + s.name);
      row.append(input, button("Rename", "sc-rename", {id: s.id}, "Rename " + s.name),
        button(s.pinned ? "Unpin" : "Pin", "sc-pin", {id: s.id, pin: !s.pinned}, (s.pinned ? "Unpin " : "Pin ") + s.name),
        button("Use the ticked rooms", "sc-edit", {id: s.id}, "Replace the rooms of " + s.name + " with the ticked rooms"));
    }
    li.append(row);
    if (S.scTasks[s.id] !== undefined) li.append(el("p", "note", "Rooms: " + JSON.stringify(S.scTasks[s.id])));
    list.append(li);
  }
  if (data && !data.shortcuts.length) list.append(el("li", null, "No shortcuts."));
  fill("sc-delete-id", own.map(s => [s.id, s.name + " (id " + s.id + ")"]));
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
    const tr = el("tr"), th = el("th", null, r.name + " (" + r.id + ")");
    th.scope = "row";
    tr.append(th);
    const cells = [checkbox("scu-" + r.id, "Use " + r.name, false),
      select("scs-" + r.id, "Suction in " + r.name, SUCTION.map((t, i) => [i, t]), 1),
      select("scw-" + r.id, "Water in " + r.name, WETNESS, 16),
      select("sct-" + r.id, "Passes in " + r.name, [[1, "1 pass"], [2, "2 passes"], [3, "3 passes"]], 1),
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
    data ? data.tasks.length + " of " + data.max_tasks + " schedules, up to " + data.max_points + " points each." : "";
  for (const t of data ? data.tasks : []) {
    const id = Number(t.id), on = t.enable === 1;
    const li = el("li", null, "Cruise " + t.id + " at " + t.hour + ", " + weekText(t.week) + ", " +
      (Array.isArray(t.tpoint) ? t.tpoint.length : "?") + " points, map " + t.mapId + ", " + (on ? "enabled" : "disabled") + " ");
    li.append(button(on ? "Disable" : "Enable", "cruise-enable", {id, enabled: !on}, (on ? "Disable" : "Enable") + " cruise " + t.id),
      button("Delete", "cruise-delete", {id}, "Delete cruise " + t.id));
    list.append(li);
  }
  if (data && !data.tasks.length) list.append(el("li", null, "No cruise schedules."));
  const pts = $("cruise-points");
  pts.replaceChildren();
  S.cruisePoints.forEach((pt, i) => {
    const li = el("li", null, "P" + (i + 1) + ": " + pt[0] + ", " + pt[1] + " mm ");
    li.append(button("Remove", "cruise-point-remove", {n: i}, "Remove point " + (i + 1)));
    pts.append(li);
  });
}

function renderDnd() {
  const list = $("dnd-list"), data = S.dnd;
  list.replaceChildren();
  $("dnd-note").textContent = S.dndWhy ? "Periods not read: " + S.dndWhy :
    data ? data.periods.length + " of " + data.max + " periods. The first one is the do-not-disturb switch." : "";
  (data ? data.periods : []).forEach((d, i) => {
    const li = el("li", null, d.st + " to " + d.et + ", " + (d.en ? "on" : "off") + (i === 0 ? " (main period)" : "") + " ");
    li.append(button(d.en ? "Turn off" : "Turn on", "dnd-enable", {id: d.id, enabled: !d.en},
      (d.en ? "Turn off" : "Turn on") + " the period " + d.st + " to " + d.et));
    if (i > 0) li.append(button("Delete", "dnd-delete", {id: d.id}, "Delete the period " + d.st + " to " + d.et));
    list.append(li);
  });
}

function renderRooms() {
  const body = $("rooms-body"), info = S.rooms;
  body.replaceChildren();
  const notes = [];
  if (!info) notes.push("Per-room settings are not available: " + S.roomsWhy);
  else if (!info.map) notes.push("Per-room settings need the live map: none yet.");
  else if (info.customized_cleaning === false) notes.push("Customised cleaning is off: cleaning settings cannot be saved.");
  if (info && info.pending && info.pending.length) notes.push("Waiting for the robot to confirm: " + info.pending.join(", ") + ".");
  $("rooms-note").textContent = notes.join(" ");
  const types = S.map && S.map.room_types ? Object.entries(S.map.room_types) : [];
  const live = info && info.rooms ? info.rooms : [];
  for (const r of rooms()) {
    const set = live.find(x => x.id === r.id) || {}, tr = el("tr"), name = r.name;
    tr.append(el("th", null, name + " (" + r.id + ")"));
    tr.lastChild.scope = "row";
    let td = el("td"), row = el("div", "row");
    const input = el("input");
    input.id = "rn-" + r.id;
    input.type = "text";
    input.maxLength = 40;
    input.setAttribute("aria-label", "New name for " + name);
    row.append(input, button("Rename", "rename-room", {room: r.id}, "Rename " + name));
    td.append(row);
    tr.append(td);
    td = el("td");
    row = el("div", "row");
    row.append(select("rt-" + r.id, "Room type of " + name, [["", "?"], ...types], r.type || ""),
      button("Set type", "room-type", {room: r.id}, "Set the type of " + name));
    td.append(row);
    tr.append(td);
    td = el("td");
    td.append(el("span", null, r.hidden ? "Hidden " : "Shown "),
      button(r.hidden ? "Show" : "Hide", "room-hidden", {room: r.id, hidden: !r.hidden}, (r.hidden ? "Show " : "Hide ") + name));
    tr.append(td);
    td = el("td");
    if (!r.hidden && info && info.map) {
      td.append(el("span", null, set.order ? "#" + set.order + " " : "not set "),
        button("Up", "room-order", {room: r.id, step: -1}, "Clean " + name + " earlier"),
        button("Down", "room-order", {room: r.id, step: 1}, "Clean " + name + " later"));
    }
    tr.append(td);
    td = el("td");
    if (info && info.map) {
      row = el("div", "row");
      row.append(select("su-" + r.id, "Suction for " + name, [["", "?"], ...SUCTION.map((t, i) => [i, t])], set.suction),
        select("wa-" + r.id, "Water for " + name, [["", "?"], ...Object.entries(WATER)], set.water_level),
        select("ti-" + r.id, "Passes for " + name, [["", "?"], [1, "1 pass"], [2, "2 passes"], [3, "3 passes"]], set.times),
        button("Save", "room-settings", {room: r.id}, "Save cleaning settings of " + name));
      const more = el("div", "row");
      more.append(select("mo-" + r.id, "Mode for " + name, [["", "mode ?"], ...MODES], set.mode),
        select("ro-" + r.id, "Route for " + name, [["", "route ?"], ...NUMBERS(16, "route")], set.route),
        select("mw-" + r.id, "Mop water for " + name, [["", "mop water ?"], ...NUMBERS(16, "mop water")], set.mop_water),
        select("me-" + r.id, "Mop effect for " + name, [["", "mop effect ?"], ...NUMBERS(4, "mop effect")], set.mop_effect),
        select("mt-" + r.id, "Mop temperature for " + name, [["", "mop temp ?"], [0, "Normal"], [1, "Warm"]], set.mop_temp));
      td.append(row, more);
    }
    tr.append(td);
    td = el("td");
    if (info && info.map) {
      row = el("div", "row");
      row.append(select("fm-" + r.id, "Floor of " + name, [["", "?"], ...Object.entries(MATERIAL)], set.material),
        select("fd-" + r.id, "Wood direction of " + name, [[0, "Horizontal"], [90, "Vertical"]], set.direction),
        button("Save", "room-floor", {room: r.id}, "Save floor of " + name));
      td.append(row);
    }
    tr.append(td);
    body.append(tr);
  }
}

function renderMaps() {
  const s = $("map-select"), maps = S.map && S.map.maps ? S.map.maps : [];
  s.replaceChildren();
  for (const m of maps) {
    const o = el("option", null, m.name + (m.selected ? " (selected)" : ""));
    o.value = String(m.map_id);
    o.selected = m.selected;
    s.append(o);
  }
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
    const t = e.t || e.time;  // map edits write t, per-room edits write time
    list.append(el("li", e.undone ? "undone" : null, (t ? new Date(t * 1000).toLocaleString() : "?") + ": " +
      e.kind + (e.id ? " (#" + e.id + ")" : "") + (e.undone ? ", undone" : e.sealed ? ", before a map restore or rebuild: cannot be undone" : "")));
  }
  if (!S.edits.length) list.append(el("li", null, "No edits yet."));
}

function renderVault() {
  const list = $("vault-list");
  list.replaceChildren();
  if (!S.vault) {
    list.append(el("li", null, "Backups not available: " + S.vaultWhy));
    return;
  }
  for (const e of S.vault) {
    list.append(el("li", null, e.time + ", map " + e.map_id + ", " + (e.kind === "list" ? "backup list" : "backup") +
      ", " + e.size + " bytes" + (e.kept ? ", kept" : "")));
  }
  if (!S.vault.length) list.append(el("li", null, "No backups yet."));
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
  $("x-state").textContent = on ? "Available. Each edit takes a backup first and checks that the robot is on its " +
    "dock with no task. It cannot be undone." : "Off: turn on the map_destructive option to use these. A backup of the map " +
    "is taken before each one, and a vault archive can be restored.";
  const visible = rooms().filter(r => !r.hidden).map(r => [r.id, r.name]);
  fill("x-merge-a", visible);
  const box = $("x-merge-rooms"), kept = keepValues(box);
  box.replaceChildren();
  for (const [id, name] of visible) {
    const l = el("label", null, name);
    l.htmlFor = "xm-" + id;
    box.append(checkbox("xm-" + id, "Merge " + name, false), l);
  }
  restoreValues(box, kept);
  fill("x-split-room", visible);
  const id = S.map && S.map.map ? S.map.map_id : null;
  fill("x-restore-name", (S.vault || []).filter(e => e.map_id === id && e.kind === "archive")
    .map(e => [e.name, e.time + (e.kept ? ", kept" : "")]));
  renderHints();
}

function renderHints() {
  const name = S.map && S.map.map ? S.map.name : null, a = room(int("x-merge-a")), s = room(int("x-split-room"));
  const hint = (id, text) => { $(id).textContent = text ? "Expected: " + text : "No name to type: nothing to edit."; };
  hint("x-merge-hint", a ? a.name : null);
  hint("x-split-hint", s ? s.name : null);
  hint("x-delete-hint", name);
  hint("x-restore-hint", name);
  hint("x-temp-hint", $("x-temp-action").value === "replace" ? name : TEMP_NAME);
  hint("x-mapping-hint", selectedName() || NEW_MAP);
}

// ---------------------------------------------------------------- drawing (no robot call)

function svgPoint(e) {
  const svg = $("overlay"), pt = svg.createSVGPoint();
  pt.x = e.clientX;
  pt.y = e.clientY;
  const p = pt.matrixTransform(svg.getScreenCTM().inverse());
  return {x: p.x, y: p.y};
}

// The furniture item under an image point (newest first), or -1.
function furnAt(p) {
  const q = toMm(S.map, p);
  for (let i = (S.furn || []).length - 1; i >= 0; i--) {
    const f = S.furn[i], b = furnBox(f);
    if (!f.fixed && f.op !== "remove" && q.x >= b[0] && q.x <= b[2] && q.y >= b[1] && q.y <= b[3]) return i;
  }
  return -1;
}

function onDown(e) {
  const mode = $("draw-mode").value;
  if (!mode || !S.map || !S.map.map) return;
  const p = svgPoint(e);
  S.drag = {a: p, b: p};
  if (mode === "furniture") {
    const i = furnAt(p);
    if (i >= 0) S.drag.furn = i;
  }
  $("overlay").setPointerCapture(e.pointerId);
  renderOverlay();
}

function onMove(e) {
  if (!S.drag) return;
  S.drag.b = svgPoint(e);
  renderOverlay();
}

function onUp(e) {
  if (!S.drag) return;
  const {a, b, furn} = S.drag, mode = $("draw-mode").value;
  S.drag = null;
  const click = Math.abs(a.x - b.x) + Math.abs(a.y - b.y) < 3;
  if (mode === "furniture") {
    if (furn !== undefined && !click) {
      const p = toMm(S.map, a), q = toMm(S.map, b);
      moveFurniture(furn, q.x - p.x, q.y - p.y);
    } else if (furn === undefined && click) {
      placeFurniture(toMm(S.map, b));
    } else {
      renderOverlay();
    }
    return;
  }
  if (mode === "cruise") {
    if (click) addCruisePoint(toMm(S.map, b));
    else renderOverlay();
    return;
  }
  if (click) {
    renderOverlay();
    return;
  }
  addShape(mode, mode === "split" || (KINDS[mode] && KINDS[mode][3] === "line") ? lineMm(S.map, a, b) : boxMm(S.map, a, b));
}

function placeFurniture(q) {
  if (!S.furn) return;
  if (S.furn.filter(f => f.op !== "remove").length >= MAX_FURNITURE) {
    say("At most " + MAX_FURNITURE + " furniture items.");
    renderOverlay();
    return;
  }
  const t = FURNITURE.find(f => f[0] === int("furn-type")) || FURNITURE[0];
  S.furn.push({id: null, type: t[0], name: t[1], fixed: false, x: q.x, y: q.y, w: t[2], h: t[3], angle: 0, box: null,
               op: "add"});
  renderOverlay();
  renderFurniture();
  say(t[1] + " placed here. Send the furniture changes to apply it.");
}

function moveFurniture(i, dx, dy) {
  S.furn[i] = furnMove(S.furn[i], dx, dy);
  renderOverlay();
  renderFurniture();
  say("Moved here. Send the furniture changes to apply it.");
}

function addCruisePoint(q) {
  const max = S.cruise ? S.cruise.max_points : 20;
  if (S.cruisePoints.length >= max) {
    say("At most " + max + " points.");
  } else {
    S.cruisePoints.push([q.x, q.y]);
    say("Point " + S.cruisePoints.length + " added.");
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
  say($("draw-mode").value ? "Drag on the map to draw." : "");
}

function addShape(mode, item) {
  if (mode === "split") {
    S.splitLine = item;
  } else if (mode === "carpet_rect" || mode === "carpet_ellipse") {
    const ell = mode === "carpet_ellipse";
    S.carpetAdd.push({shape: ell ? "ellipse" : "rect", coords: ell ? ellipse(item) : item, box: item,
                      type: int("carpet-type"), tassel_length: int("carpet-tlen"),
                      tassels: [0, 1, 2, 3].map(i => $("carpet-t" + i).checked ? 1 : 0)});
  } else if (KINDS[mode] && S.lists && S.lists[mode]) {
    S.lists[mode].push({box: item, raw: null});
    S.changed.add(mode);
  } else {
    say("This list cannot be edited here.");
    return;
  }
  renderOverlay();
  renderZones();
  renderCarpets();
  say(mode === "split" ? "Split line drawn." : "Shape added here. Send its group's changes to apply it.");
}

// ---------------------------------------------------------------- button actions

async function doAddShape() {
  const mode = $("draw-mode").value, v = ["shape-x0", "shape-y0", "shape-x1", "shape-y1"].map(int);
  if (mode === "furniture" || mode === "cruise") {
    say("Click on the map to place it.");
    return;
  }
  if (!mode || v.some(x => x === null || !Number.isInteger(x))) {
    say("Pick a shape and type four whole numbers (millimetres).");
    return;
  }
  const item = mode === "split" || (KINDS[mode] && KINDS[mode][3] === "line") ? v :
    [Math.min(v[0], v[2]), Math.min(v[1], v[3]), Math.max(v[0], v[2]), Math.max(v[1], v[3])];
  addShape(mode, item);
}

async function doRemoveZone(b) {
  if (!S.lists || !S.lists[b.dataset.kind]) return;
  S.lists[b.dataset.kind].splice(Number(b.dataset.n), 1);
  S.changed.add(b.dataset.kind);
  renderOverlay();
  renderZones();
  say("Removed here. Send the zone changes to apply it.");
}

async function doDiscardZones() {
  S.changed.clear();
  S.carpetAdd = [];
  S.carpetRemove.clear();
  S.splitLine = null;
  await refresh(false);
  say("Changes on this page discarded (furniture and cruise points apart).");
}

// One group of lists: its body, or null after saying there is nothing to send.
function groupBodyOrSay(group) {
  const body = S.map && S.map.map && S.lists ? listBody(group, S.map.map_id, S.lists, S.changed) : null;
  if (!body) say("No changes of this group to send.");
  return body;
}

async function sentGroup(res, group) {
  if (res.status === 200) for (const kind of kindsOf(group)) S.changed.delete(kind);  // the other groups stay
  await after(res, "Sent. The map shows it once the robot uploads it again (Reload).");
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
  }
  await after(res, "Carpets sent. The map shows them once the robot uploads it again (Reload).");
}

async function doCarpetCleanset(b) {
  const n = Number(b.dataset.n), c = S.map.carpet_cleanset[n];
  const bits = $("csd-" + n).checked ? -1 :
    CLEANSET_BITS.reduce((sum, [bit]) => sum + ($("csb-" + n + "-" + bit).checked ? bit : 0), 0);
  const res = await post("api/mapedit/carpets/cleanset", {map_id: S.map.map_id, carpets: [[c[0], c[1], int("cst-" + n), bits]]});
  await after(res, "Carpet cleaning sent.");
}

// ---- furniture

// ---- walls and doors

async function doWallStep(step) {
  const v = int("wall-pos");
  if (v === null) return;
  $("wall-pos").value = v + step;
  renderOverlay();
}

async function doResetWalls() {
  await after(await post("api/mapedit/floor_plan/reset", {map_id: S.map.map_id}),
    "Walls reset sent. The map shows it once the robot uploads it again (Reload).");
}

async function doSendWall() {
  const w = pickedWall(), to = int("wall-pos");
  if (!w || to === null || to === w.pos) {
    say("Pick a wall and a new position first.");
    return;
  }
  await after(await post("api/mapedit/floor_plan/wall", wallMoveBody(S.map.map_id, w, to)),
    "Wall move sent. The map shows it once the robot uploads it again (Reload).");
}

async function doFurnNudge(b) {
  moveFurniture(Number(b.dataset.n), Number(b.dataset.dx), Number(b.dataset.dy));
}

async function doFurnRotate(b) {
  const i = Number(b.dataset.n);
  S.furn[i] = furnRotate(S.furn[i]);
  renderOverlay();
  renderFurniture();
  say("Rotated here. Send the furniture changes to apply it.");
}

async function doFurnRemove(b) {
  const i = Number(b.dataset.n), f = S.furn[i];
  if (f.op === "add") S.furn.splice(i, 1);  // never sent: just dropped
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
  if (res.status === 200) S.furn = null;
  await after(res, "Furniture sent. The map shows it once the robot uploads it again (Reload).");
}

// ---- floors of several rooms

async function doFloorsAll() {
  const live = S.rooms && S.rooms.rooms ? S.rooms.rooms : [], items = [];
  for (const r of rooms()) {
    if (!$("fm-" + r.id)) continue;
    const set = live.find(x => x.id === r.id) || {}, material = int("fm-" + r.id), direction = int("fd-" + r.id);
    if (material === null) continue;
    if (material === set.material && (material !== 1 || direction === set.direction)) continue;
    items.push(material === 1 ? {room: r.id, material, direction} : {room: r.id, material});
  }
  if (!items.length) {
    say("No floor was changed.");
    return;
  }
  const res = await post("api/rooms/floor", {rooms: items});
  await after(res, "Floors sent (" + items.length + " rooms).");
}

async function doRenameRoom(b) {
  const id = Number(b.dataset.room);
  const res = await post("api/mapedit/room/rename", {map_id: S.map.map_id, room: id, name: $("rn-" + id).value});
  await after(res, "Room renamed. The map shows it once the robot uploads it again (Reload).");
}

async function doRoomType(b) {
  const id = Number(b.dataset.room);
  const res = await post("api/mapedit/room/type", {map_id: S.map.map_id, room: id, type: int("rt-" + id)});
  await after(res, "Room type sent.");
}

async function doRoomHidden(b) {
  const res = await post("api/mapedit/room/hidden", {map_id: S.map.map_id, room: Number(b.dataset.room),
                                                     hidden: b.dataset.hidden === "true"});
  await after(res, "Room visibility sent.");
}

async function doRoomOrder(b) {
  const id = Number(b.dataset.room), step = Number(b.dataset.step);
  const order = (S.rooms.order || []).slice();
  if (!order.includes(id)) order.push(id);
  const i = order.indexOf(id), j = i + step;
  if (j < 0 || j >= order.length) {
    say("Already there.");
    return;
  }
  [order[i], order[j]] = [order[j], order[i]];
  const res = await post("api/rooms/order", {order});
  await after(res, "Cleaning order sent.");
}

async function doRoomSettings(b) {
  const id = Number(b.dataset.room), body = {room: id};
  for (const [key, prefix] of [["suction", "su-"], ["water", "wa-"], ["times", "ti-"], ["mode", "mo-"], ["route", "ro-"],
                               ["mop_water", "mw-"], ["mop_effect", "me-"], ["mop_temp", "mt-"]]) {
    const v = int(prefix + id);
    if (v !== null) body[key] = v;
  }
  const res = await post("api/rooms/settings", body);
  await after(res, "Cleaning settings sent.");
}

async function doRoomFloor(b) {
  const id = Number(b.dataset.room), material = int("fm-" + id);
  const body = {room: id, material};
  if (material === 1) body.direction = int("fd-" + id);
  const res = await post("api/rooms/floor", body);
  await after(res, "Floor sent.");
}

async function doSelectMap() {
  const res = await post("api/mapedit/map/select", {map_id: int("map-select")});
  await after(res, "Map selected.");
}

async function doRenameMap() {
  const res = await post("api/mapedit/map/rename", {map_id: S.map.map_id, name: $("map-name").value});
  await after(res, "Map renamed.");
}

async function doRotateMap() {
  const res = await post("api/mapedit/map/rotate", {map_id: S.map.map_id, rotation: int("map-rotation")});
  await after(res, "Rotation sent.");
}

async function doUndo() {
  const res = await post("api/mapedit/undo", {});
  await after(res, "Undone. The map shows it once the robot uploads it again (Reload).");
}

async function doBackup() {
  if (!S.map || !S.map.map) {
    say("No selected map to back up.");
    return;
  }
  say("Backing up: this can take a minute...");
  const res = await post("api/mapvault/backup", {map_id: S.map.map_id});
  await after(res, "Backup stored.");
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
    say("Tick at least one room and type a name.");
    return;
  }
  const res = await post("api/shortcuts/create", {name: $("sc-name").value, tasks});
  await after(res, "Shortcut created.", true);
}

async function doShortcutEdit(b) {
  const tasks = shortcutTasks(tickedRooms());
  if (!tasks) {
    say("Tick at least one room first.");
    return;
  }
  const res = await post("api/shortcuts/edit", {id: Number(b.dataset.id), tasks});
  await after(res, "Shortcut rooms replaced.", true);
}

async function doShortcutRun(b) {
  const res = await post("api/shortcuts/run", {id: Number(b.dataset.id)});
  await after(res, "Shortcut started.", true);
}

async function doShortcutTasks(b) {
  const id = Number(b.dataset.id), res = await post("api/shortcuts/tasks", {id});
  if (ok(res) && res.data) S.scTasks[id] = res.data.tasks;
  await after(res, "Rooms read.", true);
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
    say("Pick a shortcut and type its name first.");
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
  say("Read again.");
}

async function doCruiseCreate() {
  const time = $("cruise-time").value;
  if (!S.cruisePoints.length || !time) {
    say("Click at least one point on the map and pick a time.");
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
  await after(res, "Cruise schedule changed.", true);
}

async function doCruiseDelete(b) {
  const res = await post("api/cruise/delete", {id: Number(b.dataset.id)});
  await after(res, "Cruise schedule deleted.", true);
}

async function doDndAdd() {
  const start = $("dnd-start").value, end = $("dnd-end").value;
  if (!start || !end) {
    say("Pick a start and an end time.");
    return;
  }
  const res = await post("api/settings/dnd", {op: "add", start, end});
  await after(res, "Period added.", true);
}

async function doDndEnable(b) {
  const res = await post("api/settings/dnd", {op: "edit", id: Number(b.dataset.id), enabled: b.dataset.enabled === "true"});
  await after(res, "Period changed.", true);
}

async function doDndDelete(b) {
  const res = await post("api/settings/dnd", {op: "delete", id: Number(b.dataset.id)});
  await after(res, "Period deleted.", true);
}

// ---------------------------------------------------------------- multi-floor maps (6.7)

function showMultiFloor() {
  const s = S.mf;
  $("mf-state").textContent = !s ? "State not read." : (s.on === null ? "State unknown" : s.on ? "On" : "Off") +
    (s.maps === null ? "." : ", " + s.maps + " saved map" + (s.maps === 1 ? "." : "s."));
}

function showSavedMaps() {
  const pick = $("map-pick");
  if (!pick) return;
  pick.textContent = "";
  for (const m of (S.map && S.map.maps) || []) {
    const o = document.createElement("option");
    o.value = String(m.map_id);
    o.textContent = m.name + (m.selected ? " (selected)" : "");
    pick.appendChild(o);
  }
}

async function doSelectMap() {
  if (!$("map-pick").options.length) showSavedMaps();
  const id = parseInt($("map-pick").value, 10);
  if (!Number.isInteger(id)) {
    say("No saved map to select.");
    return;
  }
  await after(await post("api/mapedit/select", {map_id: id}), "Map selected. Reload shows it.");
}

async function doMultiFloorRead() {
  const res = await get("api/mapedit/multi_floor");
  S.mf = ok(res) && res.data ? res.data : null;
  showMultiFloor();
  showSavedMaps();
  say(S.mf ? "Multi-floor state read." : "Not read: " + why(res));
}

// Ingress route with a ticket, but no typed name: the add-on takes exactly {"on": bool} and refuses "off" unless
// exactly one map is saved.
async function doMultiFloorOn() {
  await after(await post("api/mapedit/x/multi_floor", {on: true}), "Multi-floor maps turned on.");
  await doMultiFloorRead();
}

async function doMultiFloorOff() {
  await after(await post("api/mapedit/x/multi_floor", {on: false}), "Multi-floor maps turned off.");
  await doMultiFloorRead();
}

// ---------------------------------------------------------------- destructive edits

// Class X preflight reads the newest live map frame: ask the robot for one and wait up to 10 s for it to land.
// A refusal or a missing route is not an error here: the add-on's own checks decide, and their text is shown.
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
    say("Type the name first.");
    return;
  }
  say("Asking the robot for a fresh map, then sending...");
  await freshFrame();
  const res = await post(path, {...body, confirm: $(confirmId).value});
  $(confirmId).value = "";
  await after(res, "Done.");
}

async function doMerge() {
  const ticked = rooms().filter(r => $("xm-" + r.id) && $("xm-" + r.id).checked).map(r => r.id);
  const list = mergeRooms(int("x-merge-a"), ticked);
  if (list.length < 2 || list.length > 20) {
    say("Tick 1 to 19 rooms besides the first room.");
    return;
  }
  const body = {map_id: S.map.map_id, rooms: list};
  if ($("x-merge-nobackup").checked) body.no_backup = true;
  await xSend("api/mapedit/x/merge", body, "x-merge-confirm");
}

async function doSplit() {
  if (!S.splitLine) {
    say("Draw the split line first (shape \"Split line\").");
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
  "reload": refresh, "zones-send": doSendZones, "zones-discard": doDiscardZones, "shape-add": doAddShape,
  "thresholds-send": doSendThresholds, "curtains-send": doSendCurtains, "low-send": doSendLowLying,
  "carpets-send": doSendCarpets, "furn-send": doSendFurniture, "furn-discard": doFurnDiscard,
  "wall-minus": () => doWallStep(-100), "wall-plus": () => doWallStep(100), "wall-send": doSendWall, "wall-reset": doResetWalls,
  "floors-send": doFloorsAll, "sc-reload": doTasksReload, "sc-create": doShortcutCreate, "sc-delete": doShortcutDelete,
  "cruise-reload": doTasksReload, "cruise-create": doCruiseCreate, "cruise-clear": doCruiseClear,
  "dnd-reload": doTasksReload, "dnd-add": doDndAdd, "mf-read": doMultiFloorRead, "map-select": doSelectMap, "mf-on": doMultiFloorOn,
  "mf-off": doMultiFloorOff,
  "undo": doUndo, "backup": doBackup, "map-select-btn": doSelectMap, "map-rename-btn": doRenameMap,
  "map-rotate-btn": doRotateMap, "x-merge": doMerge, "x-split": doSplit, "x-delete": doDelete, "x-temp": doTemp,
  "x-restore": doRestore, "x-mapping": doMapping,
};
const ROW_ACTIONS = {
  "rename-room": doRenameRoom, "room-type": doRoomType, "room-hidden": doRoomHidden, "room-order": doRoomOrder,
  "room-settings": doRoomSettings, "room-floor": doRoomFloor, "remove-zone": doRemoveZone,
  "carpet-remove": doCarpetRemove, "carpet-drop": doCarpetDrop, "carpet-cleanset": doCarpetCleanset,
  "furn-nudge": doFurnNudge, "furn-rotate": doFurnRotate, "furn-remove": doFurnRemove,
  "sc-tasks": doShortcutTasks, "sc-run": doShortcutRun, "sc-rename": doShortcutRename, "sc-pin": doShortcutPin, "sc-edit": doShortcutEdit,
  "cruise-enable": doCruiseEnable, "cruise-delete": doCruiseDelete, "cruise-point-remove": doCruisePointRemove,
  "dnd-enable": doDndEnable, "dnd-delete": doDndDelete,
};
const INPUTS = {
  "draw-mode": onMode, "x-merge-a": renderHints, "x-split-room": renderHints, "x-temp-action": renderHints,
  "sc-delete-id": renderShortcutHint, "wall-pick": onWallPick, "wall-pos": renderOverlay,
};
const POINTER = {
  "pointerdown": onDown, "pointermove": onMove, "pointerup": onUp, "pointercancel": onCancel,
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
}

async function load() {
  wire();
  await Promise.all([refresh(), loadTasks()]);
  renderTasks();
}

if (typeof document !== "undefined") document.addEventListener("DOMContentLoaded", load);
