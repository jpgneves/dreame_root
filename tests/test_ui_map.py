"""PHASE2 slice F8: the map page (mova_local/ui/map.*). Static checks (no external URL, no inline secret, no inline
script or style), every call maps to a route of mapedit.MapEdit, rooms.Rooms, the page's own provider or a named W
route, with the route's method; the class X calls go through one function that sends the typed `confirm`; the
page load only reads; the order/clear route is never referenced. Plus the page provider's /api/map geometry.

The coordinate test runs the page's own pure functions in node when node is installed (skipped otherwise).
"""
import asyncio
import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import http_request

from mova_local import cruise, frames, httpd, mapedit, rooms, settings, shortcuts, web
from mova_local.frames import Frame
from mova_local.mapvault import Vault
from mova_local.store import Store
from mova_local.ui import map as page

UI = Path(page.__file__).parent
HTML = (UI / "map.html").read_text()
CSS = (UI / "map.css").read_text()
JS = (UI / "map.js").read_text()
FILES = {"map.html": HTML, "map.css": CSS, "map.js": JS}

# Routes the page calls that slice W adds (see the report): a map request (6/1) before any class X edit.
W_ROUTES = {("POST", "/api/map/request")}
# Slice F's furniture route (mapedit.py, merged into p3-w after this branch was cut): {map_id, add?, move?, remove?}
F_ROUTES = {("POST", "/api/mapedit/furniture")}
X_PREFIX = "/api/mapedit/x/"
# Ingress class X routes that take no typed name: x/multi_floor and x/destructive take exactly {"on": bool}
NO_CONFIRM_X = {X_PREFIX + "multi_floor", X_PREFIX + "destructive"}


def known_routes(tmp_path):
    store = Store(tmp_path)
    edit = mapedit.MapEdit(None, store, Vault(store), lambda: None, lambda: None, "192.0.2.1", 1)
    mine = page.MapPage(lambda: None, lambda: None)
    return (set(edit.routes) | set(rooms.Rooms(store).routes) | set(mine.routes) | W_ROUTES | F_ROUTES
            | set(shortcuts.Shortcuts(None, store).routes) | set(cruise.Cruise().routes)
            | set(settings.Settings().routes))


def route_classes(tmp_path):
    store = Store(tmp_path)
    out = {}
    for prov in (mapedit.MapEdit(None, store, Vault(store), lambda: None, lambda: None, "192.0.2.1", 1),
                 rooms.Rooms(store), shortcuts.Shortcuts(None, store), cruise.Cruise(), settings.Settings()):
        out.update({k: cls for k, (_, cls) in prov.routes.items()})
    return out


CALL = re.compile(r'(?<![\w.])(get|post|xSend)\(\s*"(api/[^"?]*)')
IMAGE = re.compile(r'\.src\s*=\s*"(api/[^"?]*)')


def calls(js=JS):
    """(method, path) of every call the page makes, path made absolute as the add-on routes it."""
    out = [("GET" if m == "get" else "POST", "/" + p) for m, p in CALL.findall(js)]
    return out + [("GET", "/" + p) for p in IMAGE.findall(js)]


def literals(js=JS):
    return re.findall(r'"(api/[^"?]*)', js)


def functions(js=JS):
    """{name: text} of the script's top-level functions (a line `function x(` or `async function x(` up to `}`)."""
    out = {}
    for chunk in re.split(r"\n(?=[^\s}])", js):  # a top-level statement starts at column 0
        m = re.match(r"(?:async )?function (\w+)\(", chunk)
        if m:
            out[m.group(1)] = chunk
    return out


def reachable(start, funcs):
    seen, todo = set(), list(start)
    while todo:
        name = todo.pop()
        if name in seen or name not in funcs:
            continue
        seen.add(name)
        body = funcs[name].split("{", 1)[1]
        todo += [f for f in funcs if re.search(rf"(?<![\w.]){f}\b", body)]
    return seen


def table(name, js=JS):
    m = re.search(rf"^const {name} = {{(.*?)^}};", js, re.M | re.S)
    assert m, name
    return re.findall(r":\s*(\w+)", m.group(1))


# ---------------------------------------------------------------- static checks

@pytest.mark.parametrize("name", FILES)
def test_no_external_url(name):
    text = FILES[name]
    assert not re.search(r"https?:|wss?:|ftp:", text, re.I)
    assert not re.search(r"""["'(=]\s*//""", text)  # protocol-relative
    assert "xmlns" not in text and "@import" not in text and "url(" not in text


def test_external_url_check_catches_a_poisoned_sample():
    bad = 'img.src = "//cdn.example.test/x.png"; const a = "https://example.test";'
    assert re.search(r"https?:", bad) and re.search(r"""["'(=]\s*//""", bad)


def test_html_references_only_its_own_assets():
    refs = re.findall(r'\b(?:src|href|action|formaction)\s*=\s*"([^"]*)"', HTML)
    assert sorted(refs) == ["map.css", "map.js"]  # relative: ingress prefixes the path


def test_no_inline_script_style_or_handlers():
    assert not re.search(r"<script(?![^>]*\bsrc=)", HTML)
    assert not re.search(r"<style\b|\sstyle\s*=", HTML, re.I)
    assert not re.search(r"\son[a-z]+\s*=", HTML, re.I)
    # names and refusal texts are robot data on a page that reaches class X routes: text only, never markup
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                ".style.", "setAttribute(\"style"):
        assert bad not in JS, bad


@pytest.mark.parametrize("name", FILES)
def test_no_inline_secret(name):
    text = FILES[name]
    assert "-----BEGIN" not in text
    runs = re.findall(r"[A-Za-z0-9+/=_-]{20,}", text)  # a key, token or secret has digits among its letters
    assert [r for r in runs if sum(c.isdigit() for c in r) >= 2 and re.search(r"[A-Za-z]", r)] == []
    assert not re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text)  # no address
    assert not re.search(r"password|secret|token|bearer|authorization", text, re.I)


def test_secret_check_catches_a_poisoned_sample():
    bad = 'const k = "a1b2c3d4e5f6a7b8c9d0e1f2"; // 192.0.2.7'
    runs = re.findall(r"[A-Za-z0-9+/=_-]{20,}", bad)
    assert [r for r in runs if sum(c.isdigit() for c in r) >= 2] and re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", bad)


def test_buttons_are_buttons_and_inputs_are_labelled():
    assert "<form" not in HTML  # no implicit submit: every request is a button press
    buttons = re.findall(r"<button\b[^>]*>", HTML)
    assert buttons and all('type="button"' in b for b in buttons)
    labels = set(re.findall(r'<label\b[^>]*\bfor="([^"]+)"', HTML))
    for tag in re.findall(r"<(?:input|select|textarea)\b[^>]*>", HTML):
        ident = re.search(r'\bid="([^"]+)"', tag)
        assert ident and ident.group(1) in labels, tag
    assert 'aria-live="polite"' in HTML
    # buttons and inputs made by the script carry their own text or label
    assert 'type = "button"' in JS and "aria-label" in JS


def test_map_is_not_colour_only():
    # every zone kind has a text legend and a stroke style besides its colour, and every zone is listed as text
    for kind in ("no-go", "no-mop", "wall"):
        assert re.search(rf"\.{kind}\b[^}}]*stroke-dasharray|\.{kind}\b[^}}]*stroke-width", CSS), kind
    assert "No-go" in HTML and "No-mop" in HTML and "Virtual wall" in HTML
    assert "zone-list" in HTML


# ---------------------------------------------------------------- every call maps to a route, with its method

def test_every_call_is_a_known_route_with_its_method(tmp_path):
    known = known_routes(tmp_path)
    made = calls()
    assert made and set(made) <= known, set(made) - known


def test_every_api_literal_is_a_checked_call():
    # no path reaches fetch() by another way than get(), post(), xSend() or the map image
    assert sorted(literals()) == sorted(p[1:] for _, p in calls())
    assert not re.search(r'(?<![\w.])(?<!function )(get|xSend)\(\s*[^"\s)]', JS)
    assert len(re.findall(r"\bfetch\(", JS)) == 1  # one place talks to the add-on
    assert "fetch(" in functions()["request"]
    # post() with a non-literal path only inside xSend (its path is the literal its callers give)
    for name, body in functions().items():
        if re.search(r'(?<![\w.])post\(\s*[^"\s)]', body.split("{", 1)[1]):
            assert name == "xSend", name


def test_route_check_catches_a_poisoned_sample(tmp_path):
    known = known_routes(tmp_path)
    for bad in ('get("api/mapedit/undo")', 'post("api/mapedit/edits", {})', 'post("api/mapedit/x/wipe", {})'):
        assert not set(calls(bad)) <= known, bad


def test_page_uses_the_class_r_routes_it_offers(tmp_path):
    used = {p for _, p in calls()}
    for path in ("room/rename", "room/type", "room/hidden", "zones", "map/rename", "map/rotate", "map/select",
                 "edits", "undo"):
        assert "/api/mapedit/" + path in used, path
    assert {"/api/mapvault", "/api/mapvault/backup", "/api/rooms", "/api/rooms/settings", "/api/rooms/order",
            "/api/rooms/floor", "/api/map", "/api/map/image", "/api/map/request"} <= used
    x = {p for p in used if p.startswith(X_PREFIX)}
    assert x == {X_PREFIX + n for n in ("merge", "split", "delete", "temp", "restore", "mapping", "multi_floor",
                                        "destructive")}


def test_page_uses_the_phase3_routes(tmp_path):
    used = set(calls())
    for path in ("thresholds", "curtains", "low_lying", "carpets", "carpets/cleanset", "furniture", "floor_plan/wall", "floor_plan/reset", "select"):
        assert ("POST", "/api/mapedit/" + path) in used, path
    assert ("GET", "/api/mapedit/multi_floor") in used
    for path in ("create", "edit", "rename", "pin", "tasks", "delete"):
        assert ("POST", "/api/shortcuts/" + path) in used, path
    assert {("GET", "/api/shortcuts"), ("GET", "/api/cruise"), ("POST", "/api/cruise/create"),
            ("POST", "/api/cruise/enable"), ("POST", "/api/cruise/delete"), ("GET", "/api/settings/dnd"),
            ("POST", "/api/settings/dnd")} <= used
    # the page never sets the time zone and never runs a shortcut through a raw command
    assert "time_zone" not in JS and "api/command" not in JS


def test_every_ingress_write_is_a_class_x_route_with_its_own_guard(tmp_path):
    classes = route_classes(tmp_path)
    ingress = {p for (m, p) in set(calls()) if classes.get((m, p)) == "ingress"}
    assert ingress == {X_PREFIX + n for n in ("merge", "split", "delete", "temp", "restore", "mapping",
                                             "multi_floor", "destructive")} | {"/api/shortcuts/delete"}


def test_order_clear_is_never_referenced():
    for text in FILES.values():
        assert "order/clear" not in text and "/clear" not in text


def test_posts_send_json():
    assert '"Content-Type": "application/json"' in JS  # _run_route answers 415 otherwise
    assert "JSON.stringify(body)" in functions()["request"]


# ---------------------------------------------------------------- class X: typed name, one function, fresh frame

def test_x_calls_go_through_xsend_which_sends_the_typed_name():
    funcs = functions()
    x_calls = re.findall(r'(?<![\w.])(\w+)\(\s*"api/mapedit/x/(?!multi_floor"|destructive")', JS)
    assert x_calls and set(x_calls) == {"xSend"}
    # the two boolean ingress switches take exactly {on: bool} (a confirm key would be refused with 400)
    for sw in ("multi_floor", "destructive"):
        calls_sw = re.findall(rf'post\("api/mapedit/x/{sw}", (\{{[^}}]*\}})\)', JS)
        assert sorted(calls_sw) == ["{on: false}", "{on: true}"], sw
    assert {"/" + p for p in re.findall(r'"(api/mapedit/x/[^"]*)"', JS)} - {
        X_PREFIX + n for n in ("merge", "split", "delete", "temp", "restore", "mapping")} == NO_CONFIRM_X
    body = funcs["xSend"]
    assert re.search(r"confirm:\s*\$\(confirmId\)\.value\b", body)  # what the user typed, untrimmed
    assert "trim" not in body
    # a fresh live frame is asked for before the edit (X preflight reads the newest live frame)
    assert body.index("freshFrame(") < body.index("post(")
    assert 'post("api/map/request", {})' in funcs["freshFrame"]


def test_confirm_inputs_are_empty_and_never_filled_by_the_script():
    for tag in re.findall(r'<input\b[^>]*id="(?:x|sc)-[a-z]+-confirm"[^>]*>', HTML):
        assert "value=" not in tag and 'autocomplete="off"' in tag
    assert len(re.findall(r'id="x-[a-z]+-confirm"', HTML)) == 6
    assert len(re.findall(r'id="sc-delete-confirm"', HTML)) == 1  # shortcut delete (class X, ingress)
    # the script may only clear a confirm input (= ""), never put a value in it
    assert not re.search(r'confirm"\)\.value\s*=(?!\s*"";)', JS) and not re.search(r"confirm\w*\.value\s*=\s*\w", JS)
    assert re.search(r'confirm"\)\.value\s*=(?!\s*"";)', '$("x-a-confirm").value = name;')  # the check can fail


def test_shortcut_delete_sends_the_typed_name_untrimmed():
    body = functions()["doShortcutDelete"]
    assert re.search(r'confirm:\s*\$\("sc-delete-confirm"\)\.value\b', body) and "trim" not in body
    # outside the x-panel fieldset: shortcut delete and multi-floor are not behind map_destructive
    panel = HTML[HTML.index('<fieldset id="x-panel"'):HTML.index("</fieldset>")]
    for ident in ("sc-delete", "mf-on", "mf-off", "x-on", "x-off"):
        assert f'id="{ident}"' in HTML and f'id="{ident}"' not in panel, ident


def test_merge_takes_the_first_room_and_the_ticked_ones():
    assert 'id="x-merge-a"' in HTML and 'id="x-merge-rooms"' in HTML and 'id="x-merge-b"' not in HTML
    assert "mergeRooms(" in functions()["doMerge"]


def test_robot_reading_lists_are_not_read_after_every_map_action():
    # shortcuts (4.48), cruise (8.5), DND (5.4) and 6.7 each read the robot: not on every refresh
    funcs = functions()
    on_refresh = reachable(["refresh"], funcs)
    for name in ("loadShortcuts", "loadCruise", "loadDnd", "loadTasks", "doMultiFloorRead"):
        assert name not in on_refresh, name
    assert "loadTasks" in reachable(["load"], funcs) and "doMultiFloorRead" not in reachable(["load"], funcs)


def test_every_id_the_script_names_exists_in_the_page():
    ids = set(re.findall(r'\bid="([^"]+)"', HTML))
    named = set(re.findall(r'\$\("([^"]+)"\)', JS)) | set(table_keys("CLICKS")) | set(table_keys("INPUTS"))
    named |= {m for m in re.findall(r'fill\("([^"]+)"', JS)}
    assert named - ids == set(), named - ids
    assert set(GROUPS_IDS()) <= ids


def table_keys(name):
    m = re.search(rf"^const {name} = {{(.*?)^}};", JS, re.M | re.S)
    return re.findall(r'"([^"]+)":', m.group(1))


def GROUPS_IDS():
    m = re.search(r"^const GROUPS = {(.*?)};", JS, re.M)
    return re.findall(r':\s*"([^"]+)"', m.group(1))


def test_x_panel_shows_why_it_is_off():
    assert "turn on the map_destructive option" in HTML.lower()
    assert "destructive_enabled" in JS and "x-panel" in HTML
    assert re.search(r'id="x-panel"[^>]*\bdisabled\b', HTML)  # off until the server says otherwise


def test_refusals_are_shown_verbatim():
    assert re.search(r"\.error\b", functions()["why"])


# ---------------------------------------------------------------- page load only reads

def test_load_only_reads():
    funcs = functions()
    entry = re.findall(r'addEventListener\("DOMContentLoaded",\s*(\w+)\)', JS)
    assert entry and entry[0] in funcs
    assert "post" in funcs and "get" in funcs
    on_load = reachable(entry, funcs)
    assert "get" in on_load and "post" not in on_load, sorted(on_load)
    # writes happen only on a button click: from one click table and one delegated table of row buttons
    assert re.search(r'addEventListener\("click"', JS)
    writers = {n for n, b in funcs.items() if re.search(r'(?<![\w.])post\(', b.split("{", 1)[1])}
    clicks = set(table("CLICKS")) | set(table("ROW_ACTIONS"))
    assert writers - {"xSend", "freshFrame"} <= clicks | reachable(clicks, funcs) - on_load
    for name in ("INPUTS", "POINTER"):
        assert "post" not in reachable(table(name), funcs), name


def test_load_check_catches_a_poisoned_sample():
    bad = JS + '\nasync function sneaky() {\n  await post("api/mapedit/undo", {});\n}\n'
    bad = bad.replace("async function load() {\n", "async function load() {\n  sneaky();\n", 1)
    funcs = functions(bad)
    entry = re.findall(r'addEventListener\("DOMContentLoaded",\s*(\w+)\)', bad)
    assert "post" in reachable(entry, funcs)


# ---------------------------------------------------------------- pure functions, run in node or jsc

JSC_MAC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc")


def run_js(tmp_path, expr):
    """The value of `expr` evaluated after map.js in node or macOS JavaScriptCore (no DOM)."""
    node = shutil.which("node")
    script = tmp_path / "run.js"
    if node is not None:
        script.write_text(
            "const vm = require('vm'); const fs = require('fs');\n"
            "const ctx = {}; vm.createContext(ctx);\n"
            f"vm.runInContext(fs.readFileSync({json.dumps(str(UI / 'map.js'))}, 'utf8') + "
            f"';this.out = (' + {json.dumps(expr)} + ');', ctx);\n"
            "process.stdout.write(JSON.stringify(ctx.out));\n")
        done = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=30)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)
    jsc = shutil.which("jsc") or (str(JSC_MAC) if JSC_MAC.is_file() else None)
    if jsc is None:
        pytest.skip("neither node nor jsc installed: this test runs the page's own functions")
    script.write_text((UI / "map.js").read_text() + f"\nprint(JSON.stringify(({expr})));\n")
    done = subprocess.run([jsc, str(script)], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr or done.stdout
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_coordinates_round_trip_in_node(tmp_path):
    g = {"left": -1000, "top": -2000, "grid": 50, "width": 80, "height": 60, "scale": 4}
    corner, origin, back, box, rounded = run_js(
        tmp_path,
        f"(() => {{ const g = {json.dumps(g)}; return [toPx(g, -1000, -2000), toPx(g, 0, 0), "
        "toMm(g, toPx(g, 1234, -567)), boxMm(g, toPx(g, 500, 400), toPx(g, -300, -100)), "
        "boxMm(g, {x: 10.6, y: 20.2}, {x: 30.1, y: 5.9})]; })()")
    assert corner == {"x": 0, "y": 60 * 4}  # left/top is the image's lower-left corner (rows are flipped)
    assert origin == {"x": 1000 / 50 * 4, "y": (-2000 + 60 * 50 - 0) / 50 * 4}
    assert back == {"x": 1234, "y": -567}
    assert box == [-300, -100, 500, 400]  # sorted, robot millimetres
    assert all(type(v) is int for v in rounded)


def test_direct_manipulation_geometry_helpers(tmp_path):
    out = run_js(tmp_path, """[
      moveBoxMm([100, 200, 500, 700], -50.4, 25.2, false),
      moveBoxMm([500, 200, 100, 700], 10, -10, true),
      resizeBoxMm([100, 200, 500, 700], 0, {x: 600, y: 150}, false),
      resizeBoxMm([100, 200, 500, 700], 2, {x: 800, y: 900}, false),
      resizeBoxMm([100, 200, 500, 700], 1, {x: 999, y: -50}, true),
      snapWallPos(1000, 1249),
      snapWallPos(1000, 1251),
      snapWallPos(1000, 9000),
      Math.round(pointToSegDist({x: 5, y: 3}, {x: 0, y: 0}, {x: 10, y: 0}))
    ]""")
    moved_rect, moved_line, flipped_corner, grown_corner, moved_end, snap1, snap2, snap_clamp, seg_d = out
    assert moved_rect == [50, 225, 450, 725]
    assert moved_line == [510, 190, 110, 690]
    assert flipped_corner == [500, 150, 600, 700]
    assert grown_corner == [100, 200, 800, 900]
    assert moved_end == [100, 200, 999, -50]
    assert snap1 == 1200 and snap2 == 1300 and snap_clamp == 6000
    assert seg_d == 3


def test_list_bodies_echo_kept_items_raw_in_node(tmp_path):
    out = run_js(tmp_path, """[
      listBody("zones", 7, {no_go: [{box: [1, 2, 3, 4], raw: [3, 4, 1, 2, 15]}, {box: [0, 0, 9, 9], raw: null}],
                            walls: [{box: [0, 0, 5, 0], raw: [0, 0, 5, 0]}], no_mop: []}, new Set(["no_go"])),
      listBody("zones", 7, {no_go: [], walls: [], no_mop: []}, new Set(["passable"])),
      listBody("low_lying", 7, {low_lying: [{box: [0, 0, 10, 5], raw: null}, {box: null, raw: "odd"}]},
               new Set(["low_lying"])),
      listBody("curtains", 7, {curtains: [{box: [1, 1, 2, 2], raw: null}]}, new Set(["curtains"])),
      listBody("thresholds", 7, {passable: [], impassable: [{box: [0, 0, 1, 1], raw: null}], ramps: [{box: [0, 0, 4, 4],
               raw: [4, 4, 0, 0, 90]}]}, new Set(["impassable", "ramps"])),
      ellipse([0, 0, 200, 101]), quad([0, 1, 2, 3])]""")
    zones, none, low, curtains, sills, ell, q = out
    assert zones == {"map_id": 7, "no_go": [[3, 4, 1, 2, 15], [0, 0, 9, 9]]}  # walls not changed: not sent
    assert none is None  # a change of another group sends nothing here
    assert low == {"map_id": 7, "areas": [[0, 0, 10, 0, 10, 5, 0, 5], "odd"]}  # an unreadable item goes back as read
    assert curtains == {"map_id": 7, "lines": [[1, 1, 2, 2]]}
    assert sills == {"map_id": 7, "impassable": [[0, 0, 1, 1]], "ramps": [[4, 4, 0, 0, 90]]}
    assert ell == [100, 51, 100, 51] and q == [0, 1, 2, 1, 2, 3, 0, 3]


def test_carpet_and_furniture_bodies_in_node(tmp_path):
    out = run_js(tmp_path, """(() => {
      const model = [{id: 0, type: 22, name: "Plants", w: 300, h: 300, x: 0, y: 0, angle: 0, edit_type: 0,
                      x0: -150, y0: -150, x1: 150, y1: 150},
                     {id: 1, type: 2, name: "Double bed", w: 1500, h: 2000, x: 0, y: 0, angle: 0, edit_type: 3,
                      x0: 0, y0: 0, x1: 1, y1: 1},
                     {id: 2, type: 27, name: null, w: 10, h: 10, x: 5, y: 5, angle: 0, edit_type: 0,
                      x0: 0, y0: 0, x1: 10, y1: 10},
                     {id: 3, type: 4, name: "Two-seat sofa", w: 1400, h: 600, x: 0, y: 0, angle: 90, edit_type: 0,
                      x0: -300, y0: -700, x1: 300, y1: 700}];
      const items = furnItems(model);
      const kept = furnitureBody(3, items);
      items[0] = furnMove(items[0], 100, -50);
      items[2] = furnRotate(items[2]);
      items.push({id: null, type: 12, x: 9, y: 9, op: "add"});
      items[1].op = "remove";  // a type the app cannot edit: never sent, even if marked
      return [items.slice(0, 3).map(f => [f.id, f.fixed]), kept, furnitureBody(3, items, [[0], [1]]), items[0].box, items[2].w, items[2].h,
              carpetBody(3, [], []), carpetBody(3, [{shape: "ellipse", coords: [1, 2, 3, 4], type: 6,
              tassels: [1, 0, 0, 0], tassel_length: 2, box: [0, 0, 1, 1]}], [5]),
              mergeRooms(3, [1, 3, 5]), mergeRooms(3, []),
              shortcutTasks([{room: 1, suction: 1, water: 16, times: 1, clean: 0, packed: 33, temp: 0}]),
              shortcutTasks([]), packed({route: 1, mop_water: 2, mop_effect: 1}), packed({route: null}),
              weekText("1000001"), weekText("0000000"), furnitureBody(3, [{id: 9, op: "remove", fixed: false}], [[9]]),
              furnitureBody(3, [{id: null, type: 22, x: 1, y: 2, op: "add"}], [[9]])];
    })()""")
    (ids, kept, body, box, w, h, no_carpet, carpet, merge, merge1, tasks, no_tasks, pk, pk0, week, once, rm,
     add) = out
    assert ids == [[0, False], [2, True], [3, False]]  # the deleted row is left out; type 27 is shown only
    assert kept is None  # nothing changed: nothing to send
    assert body == {"map_id": 3, "add": [{"type": 12, "x": 9, "y": 9}],
                    "move": [{"id": 0, "x": 100, "y": -50, "angle": 0}, {"id": 3, "x": 0, "y": 0, "angle": 0}],
                    "read": [[0], [1]]}  # ids index the rows read: the add-on refuses them if /9 changed since
    # rotate: angle -90, no w/h (the add-on swaps them)
    assert rm == {"map_id": 3, "remove": [9], "read": [[9]]}
    assert add == {"map_id": 3, "add": [{"type": 22, "x": 1, "y": 2}]}  # an add indexes nothing
    assert box == [-50, -200, 250, 100] and (w, h) == (600, 1400)
    assert no_carpet is None and carpet == {"map_id": 3, "add": [{"shape": "ellipse", "coords": [1, 2, 3, 4], "type": 6,
                                                                 "tassels": [1, 0, 0, 0], "tassel_length": 2}],
                                            "remove": [5]}
    assert merge == [3, 1, 5] and merge1 == [3]
    assert tasks == [[[1, 1, 16, 1, 0, 33, 0]]] and no_tasks is None
    assert pk == 1 | 2 << 4 | 1 << 8 and pk0 == 33
    assert week == "Sun Sat" and once == "once"


# ---------------------------------------------------------------- the page provider and /api/map

def b64(s):
    import base64
    return base64.b64encode(s.encode()).decode()


TAIL = {"ris": 2, "seg_inf": {"1": {"name": b64("Atelier"), "type": 0, "index": 0}, "2": {"type": 4, "index": 0},
                              "3": {"type": 4, "index": 1}},
        "delsr": [3], "vw": {"line": [[0, 0, 100, 0]], "rect": [[1, 2, 3, 4]], "mop": []}}


def frame(map_id, tail, x=10, y=20):
    return Frame(map_id, 5, ord("I"), x, y, 90, 40, 60, 180, 50, 3, 1, -100, -100, b"\x01\x02\x03",
                 json.dumps(tail).encode())


def saved_file(tmp_path, curr=7):
    f = tmp_path / "9"
    f.write_text(json.dumps({"curr_id": curr, "mapstr": [
        {"map": frames.encode(frame(7, TAIL)), "name": "Ground", "angle": 90},
        {"map": frames.encode(frame(8, {"seg_inf": {}})), "angle": 0}]}))
    return f


def ctx(cache=None):
    return SimpleNamespace(cache={k: (v, 0) for k, v in (cache or {}).items()})


def get_map(p, c=None):
    return asyncio.run(p.routes[("GET", "/api/map")][0](c or ctx(), SimpleNamespace(query={}), None))


def test_provider_shape():
    p = page.MapPage(lambda: None, lambda: None)
    assert p.poll == () and p.commands == {} and p.send_commands == {}
    assert p.configs(None) == () and p.states(None) == {}
    assert {k: cls for k, (_, cls) in p.routes.items()} == {
        ("GET", "/map"): "ingress", ("GET", "/map.css"): "ingress", ("GET", "/map.js"): "ingress",
        ("GET", "/api/map"): "ha", ("GET", "/api/map/image"): "ha"}


def test_api_map_without_a_saved_map(tmp_path):
    status, body, _ = get_map(page.MapPage(lambda: None, lambda: None))
    assert status == 200 and body["map"] is False and body["reason"] and body["destructive_enabled"] is False
    status, body, _ = asyncio.run(page.MapPage(lambda: None, lambda: None).routes[("GET", "/api/map/image")][0](
        ctx(), SimpleNamespace(query={}), None))
    assert status == 404 and body["ok"] is False


def test_api_map_geometry_of_the_selected_saved_map(tmp_path):
    f = saved_file(tmp_path)
    live = frame(7, {"suw": 0}, x=111, y=222)
    p = page.MapPage(lambda: f, lambda: live, lambda: True)
    status, body, _ = get_map(p, ctx({(3, 2): 0, (4, 1): 1}))  # not on the dock: the live pose
    assert status == 200 and body["map"] is True and body["destructive_enabled"] is True
    assert (body["map_id"], body["name"], body["rotation"]) == (7, "Ground", 90)
    assert body["maps"] == [{"map_id": 7, "name": "Ground", "selected": True},
                            {"map_id": 8, "name": "Map 8", "selected": False}]  # F5's confirm name rule
    assert {k: body[k] for k in ("left", "top", "grid", "width", "height")} == {
        "left": -100, "top": -100, "grid": 50, "width": 3, "height": 1}
    assert body["scale"] >= 1
    names = {r["id"]: (r["name"], r["hidden"]) for r in body["rooms"]}
    assert names == {1: ("Atelier", False), 2: ("Kitchen", False), 3: ("Kitchen 2", True)}
    room1 = next(r for r in body["rooms"] if r["id"] == 1)
    assert (room1["x0"], room1["y0"], room1["x1"], room1["y1"]) == (-100, -100, -50, -50)
    assert body["walls"] == [[0, 0, 100, 0]] and body["no_go"] == [[1, 2, 3, 4]] and body["no_mop"] == []
    assert body["robot"] == {"x": 111, "y": 222, "a": 90} and body["charger"] == {"x": 40, "y": 60, "a": 180}
    assert body["live_frame_id"] == 5
    assert body["room_types"]["4"] == "Kitchen" and "0" not in body["room_types"]
    json.dumps(body)  # plain JSON


def test_api_map_on_the_dock_shows_the_robot_on_the_charger(tmp_path):
    f = saved_file(tmp_path)
    _, body, _ = get_map(page.MapPage(lambda: f, lambda: None), ctx({(3, 2): 1, (4, 1): 13}))
    assert body["robot"] == body["charger"] and body["live_frame_id"] is None


def test_api_map_with_no_selected_map_and_bad_file(tmp_path):
    f = saved_file(tmp_path, curr=99)
    _, body, _ = get_map(page.MapPage(lambda: f, lambda: None))
    assert body["map"] is False and "select" in body["reason"]
    assert [m["map_id"] for m in body["maps"]] == [7, 8]
    f.write_text("not json")
    _, body, _ = get_map(page.MapPage(lambda: f, lambda: None))
    assert body["map"] is False


def test_image_is_the_png_of_the_same_build(tmp_path):
    f = saved_file(tmp_path)
    p = page.MapPage(lambda: f, lambda: None)
    status, data, headers = asyncio.run(p.routes[("GET", "/api/map/image")][0](ctx(), SimpleNamespace(query={}),
                                                                              None))
    assert status == 200 and data.startswith(b"\x89PNG") and headers["Content-Type"] == "image/png"
    _, body, _ = get_map(p)
    w, h = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    assert (w, h) == (body["width"] * body["scale"], body["height"] * body["scale"])


def test_served_under_the_ingress_prefix_to_ingress_only(monkeypatch, tmp_path):
    f = saved_file(tmp_path)

    async def go():
        prov = page.MapPage(lambda: f, lambda: None)
        server = await web.serve("127.0.0.1", 0, lambda: {}, ctx=SimpleNamespace(providers=[prov], cache={}))
        port = server.sockets[0].getsockname()[1]
        try:
            denied = await http_request(port, "GET", "/api/hassio_ingress/tok/map.js", tls=False)
            data = await http_request(port, "GET", "/api/hassio_ingress/tok/api/map", tls=False)  # loopback = ha
            monkeypatch.setattr(web, "INGRESS_PEERS", {"127.0.0.1"})  # the test client stands in for the proxy
            got = {p: await http_request(port, "GET", "/api/hassio_ingress/tok" + p, tls=False)
                   for p in ("/map", "/map.css", "/map.js")}
        finally:
            await httpd.stop(server)
        return denied, data, got
    denied, data, got = asyncio.run(go())
    assert denied[0] == 403 and data[0] == 200 and json.loads(data[2])["map_id"] == 7
    assert got["/map"][2] == HTML.encode() and got["/map.css"][2] == CSS.encode() and got["/map.js"][2] == JS.encode()
    assert {p: r[1]["content-type"] for p, r in got.items()} == {
        "/map": "text/html; charset=utf-8", "/map.css": "text/css; charset=utf-8",
        "/map.js": "text/javascript; charset=utf-8"}
    for _, headers, _ in got.values():
        assert headers["cache-control"] == "no-store" and headers["x-content-type-options"] == "nosniff"
        assert "default-src 'self'" in headers["content-security-policy"]


# ---------------------------------------------------------------- phase 3: raw items of every full-list kind

P3_TAIL = {"ris": 2, "seg_inf": {"1": {"type": 4, "index": 0}},
           "vw": {"line": [[0, 0, 100, 0]], "rect": [[30, 40, 10, 20, 15], "not an item"], "mop": [],
                  "addcpt": [[0, 0, 200, 100, 3, 0, 6, 0, 1, 0, 1, 0, 2], [500, 500, 100, 50, 4, 1, 5, 0, 0, 0, 0, 0, 0]],
                  "nocpt": [], "cliff": [[1, 1, 2, 2]]},
           "vws": {"vwsl": [[0, 0, 0, 100, 1]], "npthrsd": [], "ramp": [[10, 10, 0, 0, 90]], "pthrsd": [[5, 5, 6, 6]]},
           "curtain": {"line": [[1, 2, 3, 4]]},
           "sneak_areas": [{"id": 1, "type": 1, "hide": 0, "roi": [0, 0, 100, 0, 100, 50, 0, 50]},
                           {"id": 2, "type": 0, "hide": 2, "roi": [0, 0, 9, 0, 9, 9]}],
           "carpetcleanset": [[1, 3, 2, 0]]}


def p3_file(tmp_path, tail=P3_TAIL):
    f = tmp_path / "9"
    f.write_text(json.dumps({"curr_id": 7, "mapstr": [{"map": frames.encode(frame(7, tail)), "name": "Ground"}]}))
    return f


def test_api_map_lists_every_item_verbatim_with_a_box(tmp_path):
    _, body, _ = get_map(page.MapPage(lambda: p3_file(tmp_path), lambda: None))
    lists = body["lists"]
    assert lists["walls"] == [{"box": [0, 0, 100, 0], "raw": [0, 0, 100, 0]}]  # a line keeps its direction
    # a rect shows sorted corners, keeps its angle in raw, and an item mapdata cannot read is still listed
    assert lists["no_go"] == [{"box": [10, 20, 30, 40], "raw": [30, 40, 10, 20, 15]}, {"box": None, "raw": "not an item"}]
    assert lists["no_mop"] == []
    assert lists["passable"] == [{"box": [0, 0, 0, 100], "raw": [0, 0, 0, 100, 1]}]
    assert lists["impassable"] == [] and lists["ramps"] == [{"box": [0, 0, 10, 10], "raw": [10, 10, 0, 0, 90]}]
    assert lists["curtains"] == [{"box": [1, 2, 3, 4], "raw": [1, 2, 3, 4]}]
    # low-lying: the drawn quads as asa holds them (the detected area the user hid is not drawn)
    assert lists["low_lying"] == [{"box": [0, 0, 100, 50], "raw": [0, 0, 100, 0, 100, 50, 0, 50]}]
    assert body["carpets"] == [
        {"id": 3, "shape": 0, "type": 6, "box": [0, 0, 200, 100], "raw": P3_TAIL["vw"]["addcpt"][0]},
        {"id": 4, "shape": 1, "type": 5, "box": [400, 450, 600, 550], "raw": P3_TAIL["vw"]["addcpt"][1]}]
    assert body["carpet_cleanset"] == [[1, 3, 2, 0]]
    assert body.get("furniture") is None  # no funiture_info (or no key before slice F): the page hides the section
    json.dumps(body)


def test_api_map_lists_of_a_map_without_the_keys(tmp_path):
    _, body, _ = get_map(page.MapPage(lambda: saved_file(tmp_path), lambda: None))
    assert body["lists"]["walls"] == [{"box": [0, 0, 100, 0], "raw": [0, 0, 100, 0]}]
    # absent keys are "nothing set": editable, empty
    assert {k: body["lists"][k] for k in ("passable", "impassable", "ramps", "curtains", "low_lying")} == dict.fromkeys(
        ("passable", "impassable", "ramps", "curtains", "low_lying"), [])
    assert body["carpets"] is None and body["carpet_cleanset"] is None


def test_lists_are_none_when_the_current_value_is_unknown():
    from mova_local import mapdata
    assert set(page.lists(mapdata.decode("not a tail")).values()) == {None}
    odd = page.lists(mapdata.decode({"ct": {"x": 1}, "sneak_areas": [{"id": 1, "roi": [0, 0, 1, 1, 2, 2], "type": 7}]}))
    assert odd["curtains"] is None and odd["low_lying"] is None and odd["walls"] == []


def test_carpet_cleanset_falls_back_to_the_live_frame_of_the_same_map(tmp_path):
    tail = {k: v for k, v in P3_TAIL.items() if k != "carpetcleanset"}
    f = p3_file(tmp_path, tail)
    live = frame(2, {"curid": "7", "carpetcleanset": [[0, 9, 6, -1]]})  # header id: a session counter
    assert get_map(page.MapPage(lambda: f, lambda: live))[1]["carpet_cleanset"] == [[0, 9, 6, -1]]
    other = frame(7, {"curid": 8, "carpetcleanset": [[0, 9, 6, -1]]})
    assert get_map(page.MapPage(lambda: f, lambda: other))[1]["carpet_cleanset"] is None


def test_furniture_is_passed_when_the_model_has_the_key(tmp_path, monkeypatch):
    from mova_local import mapdata
    item = {"id": 0, "type": 2, "name": "Double bed", "room": 1, "w": 1500, "h": 2000, "x": 0, "y": 0, "angle": 0,
            "scale": 1, "edit_type": 0, "hidden": 0, "x0": -750, "y0": -1000, "x1": 750, "y1": 1000,
            "raw": [0, 2, 1, 1500, 2000, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0]}  # slice F's item shape
    real = mapdata.from_frame
    monkeypatch.setattr(mapdata, "from_frame", lambda fr: {**real(fr), "furniture": [item]})
    assert get_map(page.MapPage(lambda: p3_file(tmp_path), lambda: None))[1]["furniture"] == [item]


def test_api_map_passes_the_floor_plan(tmp_path):
    from test_mapedit_walls import WALLS_INFO
    body = get_map(page.MapPage(lambda: p3_file(tmp_path, {**P3_TAIL, "walls_info": WALLS_INFO}), lambda: None))[1]
    fp = body["floor_plan"]
    assert [r["id"] for r in fp["rooms"]] == [1, 2, 3] and fp["doors"][0]["orig"] == [3000, 800, 3000, 1600]
    json.dumps(body)
    assert get_map(page.MapPage(lambda: p3_file(tmp_path), lambda: None))[1]["floor_plan"] is None  # section hidden


def test_api_map_exposes_saved_room_materials_and_detected_carpets(tmp_path):
    tail = {
        "ris": 2,
        "seg_inf": {"1": {"type": 1, "index": 0, "material": 3}, "2": {"type": 4, "index": 0, "material": 2}},
        "carpet_polygon": {"9": [[0, 0, 200, 0, 200, 150, 0, 150], 0, 0]},
    }
    fr = Frame(7, 5, ord("I"), 10, 20, 90, 40, 60, 180, 50, 3, 1, -100, -100, b"\x41\x02\x01",
               json.dumps(tail).encode())
    f = tmp_path / "9"
    f.write_text(json.dumps({"curr_id": 7, "mapstr": [{"map": frames.encode(fr), "name": "Ground"}]}))
    _, body, _ = get_map(page.MapPage(lambda: f, lambda: None))
    by_id = {r["id"]: r for r in body["rooms"]}
    assert by_id[1]["material"] == 1 and by_id[1]["direction"] == 90
    assert isinstance(by_id[1]["color_index"], int)
    assert by_id[2]["material"] == 2
    assert any(c["kind"] == "poly" for c in body["detected_carpets"])
    assert body["carpet_runs"] == [0, 0, 1]


def test_destructive_toggle_route_persists_in_setup_json(tmp_path):
    from mova_local import config, onboard
    store = Store(tmp_path)
    edit = mapedit.MapEdit(None, store, Vault(store), lambda: None, lambda: None, "192.0.2.1", 1,
                           destructive_enabled=False)
    route, peer = edit.routes[("POST", "/api/mapedit/x/destructive")]
    assert peer == "ingress"
    status, res, _ = asyncio.run(route(ctx(), None, {"on": True}))
    assert status == 200 and res == {"ok": True, "destructive_enabled": True} and edit.destructive_enabled is True
    applied = onboard.apply(config.Config(), store)
    assert applied.map_destructive is True
    status, res, _ = asyncio.run(route(ctx(), None, {"on": False}))
    assert status == 200 and res == {"ok": True, "destructive_enabled": False} and edit.destructive_enabled is False
    assert onboard.apply(config.Config(), store).map_destructive is False


def test_wall_list_and_move_body_in_node(tmp_path):
    out = run_js(tmp_path, """(() => {
      const seg = (o, now) => ({x0: now[0], y0: now[1], x1: now[2], y1: now[3], orig: o});
      const fp = {rooms: [{id: 1, walls: [seg([0, 0, 0, 100], [50, 0, 50, 100]), seg([0, 100, 90, 100], [50, 100, 90, 100]),
                                          seg([90, 100, 0, 0], [90, 100, 50, 0])]},
                          {id: 2, walls: [seg([5, 5, 5, 9], [5, 5, 5, 9])]}], doors: []};
      const walls = fpWalls(fp, new Set([2]));
      return [walls.map(w => [w.key, w.n, w.vertical, w.pos, w.stored]), wallMoveBody(7, walls[0], 150),
              fpWalls(null, new Set()).length];
    })()""")
    walls, body, none = out
    # room 2 is hidden; the slanted wall cannot move; pos is where the wall is now, stored where it was drawn
    assert walls == [["1:0", 1, True, 50, 0], ["1:1", 2, False, 100, 100]]
    assert body == {"map_id": 7, "room": 1, "wall": [0, 0, 0, 100], "position": 150} and none == 0
