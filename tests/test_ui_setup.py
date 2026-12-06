"""PHASE2 slice O4: the setup page (mova_local/ui/setup.*). Static checks as F8 (no external URL, no inline secret,
no inline script or style), every call maps to an O3 route of onboard.Onboard or to a named W route, typed
confirmations, GET-only page load, and recipes built only from the names and address they are given.

The recipe test runs the page's own pure functions in node when node is installed (skipped otherwise, by name).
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

from mova_local import httpd, onboard, web
from mova_local.config import Config
from mova_local.store import Store
from mova_local.ui import setup as page

UI = Path(page.__file__).parent
HTML = (UI / "setup.html").read_text()
CSS = (UI / "setup.css").read_text()
JS = (UI / "setup.js").read_text()
FILES = {"setup.html": HTML, "setup.css": CSS, "setup.js": JS}

# Routes the page calls that slice W adds (see the report): the O1 checks and the add-on restart.
W_ROUTES = {("GET", "/api/setup/preflight"), ("POST", "/api/setup/restart")}


def onboard_routes(tmp_path):
    return set(onboard.Onboard(Store(tmp_path), Config()).routes)


def calls():
    """(method, path) of every get()/post() call in the page script, path made absolute as the add-on routes it."""
    return [(m.upper(), "/" + p) for m, p in re.findall(r'(?<![\w.])(get|post)\(\s*"([^"]*)"', JS)]


def functions():
    """{name: body} of the script's top-level functions (a line `function x(` or `async function x(` up to `}`)."""
    out = {}
    for chunk in re.split(r"\n(?=[^\s}])", JS):  # a top-level statement starts at column 0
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


# ---------------------------------------------------------------- static checks (as F8)

@pytest.mark.parametrize("name", FILES)
def test_no_external_url(name):
    text = FILES[name]
    assert not re.search(r"https?:|wss?:|ftp:", text, re.I)
    assert not re.search(r"""["'(=]\s*//""", text)  # protocol-relative
    assert "xmlns" not in text and "@import" not in text and "url(" not in text


def test_html_references_only_its_own_assets():
    refs = re.findall(r'\b(?:src|href|action|formaction)\s*=\s*"([^"]*)"', HTML)
    assert sorted(refs) == ["map", "setup.css", "setup.js"]  # relative: ingress prefixes the path; "map" = MapPage


def test_no_inline_script_style_or_handlers():
    assert not re.search(r"<script(?![^>]*\bsrc=)", HTML)
    assert not re.search(r"<style\b|\sstyle\s*=", HTML, re.I)
    assert not re.search(r"\son[a-z]+\s*=", HTML, re.I)
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert bad not in JS


@pytest.mark.parametrize("name", FILES)
def test_no_inline_secret(name):
    text = FILES[name]
    assert "-----BEGIN" not in text
    runs = re.findall(r"[A-Za-z0-9+/=_-]{20,}", text)  # a key, token or secret has digits among its letters
    assert [r for r in runs if sum(c.isdigit() for c in r) >= 2 and re.search(r"[A-Za-z]", r)] == []
    assert not re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text)  # no address
    assert not re.search(r"tx_device_secret|deviceSecret|device_secret|productKey", text)


def test_no_hard_coded_host_name_in_script():
    literals = re.findall(r'"([^"\n]*)"', JS) + re.findall(r"'([^'\n]*)'", JS)
    hosts = [s for s in literals if re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}", s, re.I)
             and not s.endswith(".json")]
    assert hosts == []


def test_buttons_are_buttons_and_inputs_are_labelled():
    assert "<form" not in HTML  # no implicit submit: every request is a button press
    buttons = re.findall(r"<button\b[^>]*>", HTML)
    assert buttons and all('type="button"' in b for b in buttons)
    labels = set(re.findall(r'<label\b[^>]*\bfor="([^"]+)"', HTML))
    for tag in re.findall(r"<(?:input|select|textarea)\b[^>]*>", HTML):
        ident = re.search(r'\bid="([^"]+)"', tag)
        assert ident and ident.group(1) in labels, tag
    assert 'aria-live="polite"' in HTML


# ---------------------------------------------------------------- every call maps to a route

def test_every_call_is_an_onboard_or_named_w_route(tmp_path):
    known = onboard_routes(tmp_path) | W_ROUTES
    made = calls()
    assert made and set(made) <= known, set(made) - known


def test_every_onboard_route_has_a_step(tmp_path):
    assert onboard_routes(tmp_path) <= set(calls())


def test_paths_are_relative_and_literal():
    assert all(not p.startswith("//") for _, p in calls())
    # every get()/post() call names its path as a literal, so the check above sees all of them
    assert not re.search(r'(?<![\w.])(?<!function )(get|post)\(\s*[^"\s)]', JS)
    assert len(re.findall(r"\bfetch\(", JS)) == 1  # one place talks to the add-on
    assert "fetch(" in functions()["request"]


def test_posts_send_json():
    assert '"Content-Type": "application/json"' in JS  # _run_route answers 415 otherwise


# ---------------------------------------------------------------- typed confirmations, read-only load

@pytest.mark.parametrize("word, path", [("SWITCH", "api/setup/licence/switch"),
                                        ("ROLLBACK", "api/setup/licence/rollback")])
def test_typed_confirmation(word, path):
    assert f'"{word}"' in JS and word in HTML
    assert re.search(rf'post\("{path}",\s*{{\s*confirm:', JS)


def test_load_only_reads():
    funcs = functions()
    entry = re.findall(r'addEventListener\("DOMContentLoaded",\s*(\w+)\)', JS)
    assert entry and entry[0] in funcs
    assert "post" in funcs and "get" in funcs
    on_load = reachable(entry, funcs)
    assert "get" in on_load and "post" not in on_load, sorted(on_load)
    # button handlers come from one table, wired to "click" only; input handlers never post
    assert re.search(r'addEventListener\("click"', JS)
    inputs = re.search(r"^const INPUTS = {(.*?)^};", JS, re.M | re.S)
    assert inputs
    handlers = re.findall(r":\s*(\w+)", inputs.group(1))
    assert handlers and "post" not in reachable(handlers, funcs)


def test_switch_waits_for_restart_and_checks():
    # D4 steps 4-5 and the O3 note: the add-on restarts between generate and switch, and the page lets the
    # switch through only after the PSK self-test and the DNS checks for the new product key passed
    assert "restart" in HTML.lower() and "api/setup/restart" in JS
    assert '"python_psk"' in JS and '"dns:"' in JS


# ---------------------------------------------------------------- recipes

def test_recipes_use_only_the_names_given(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed: recipe test needs it to run the page's own functions")
    names = ["robot-mqtt.example.test", "sdk.video.example.test"]  # RFC 2606 placeholders
    ip = "192.0.2.10"  # RFC 5737
    script = tmp_path / "run.js"
    script.write_text(
        "const vm = require('vm'); const fs = require('fs');\n"
        "const ctx = {}; vm.createContext(ctx);\n"
        f"vm.runInContext(fs.readFileSync({json.dumps(str(UI / 'setup.js'))}, 'utf8') + "
        f"';this.out = [recipes({json.dumps(names)}, {json.dumps(ip)}), recipes([], {json.dumps(ip)}), "
        f"recipes({json.dumps(names)}, \"not-an-ip\"), recipes({json.dumps(names + ['bad name;rm'])}, "
        f"{json.dumps(ip)})];', ctx);\n"
        "process.stdout.write(JSON.stringify(ctx.out));\n")
    done = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    full, empty, bad_ip, bad_name = json.loads(done.stdout)
    assert len(full) >= 7  # D3: AdGuard Home, Pi-hole, dnsmasq/OpenWrt, UniFi, OPNsense/pfSense, MikroTik, Technitium
    for r in full:
        assert r["title"] and all(n in r["text"] for n in names) and ip in r["text"]
        hosts = set(re.findall(r"(?:[a-z0-9-]+\.)+[a-z]{2,}", r["text"]))
        # nothing but the names given (a host override splits one into host and domain)
        assert all(any(n == h or n.endswith("." + h) for n in names) for h in hosts), r["title"]
        assert re.findall(r"\d+\.\d+\.\d+\.\d+", r["text"]) and set(re.findall(r"\d+\.\d+\.\d+\.\d+", r["text"])) == {ip}
    assert empty == [] and bad_ip == []  # no names, or an address that is not IPv4: no recipe at all
    assert bad_name == full  # a name that is not a DNS name is left out


# ---------------------------------------------------------------- the page provider

def test_provider_shape():
    p = page.SetupPage()
    assert p.poll == () and p.commands == {} and p.send_commands == {}
    assert p.configs(None) == () and p.states(None) == {}
    assert set(p.routes) == {("GET", "/"), ("GET", "/setup"), ("GET", "/setup.css"), ("GET", "/setup.js")}
    assert {cls for _, cls in p.routes.values()} == {"ingress"}


def test_served_under_the_ingress_prefix_to_ingress_only(monkeypatch):
    async def go():
        server = await web.serve("127.0.0.1", 0, lambda: {}, ctx=SimpleNamespace(providers=[page.SetupPage()]))
        port = server.sockets[0].getsockname()[1]
        try:
            denied = await http_request(port, "GET", "/api/hassio_ingress/tok/setup.js", tls=False)
            monkeypatch.setattr(web, "INGRESS_PEERS", {"127.0.0.1"})  # the test client stands in for the proxy
            got = {p: await http_request(port, "GET", "/api/hassio_ingress/tok" + p, tls=False)
                   for p in ("/", "/setup", "/setup.css", "/setup.js")}
            post = await http_request(port, "POST", "/api/hassio_ingress/tok/setup.js", b"{}",
                                      {"Content-Type": "application/json"}, tls=False)
        finally:
            await httpd.stop(server)
        return denied, got, post
    denied, got, post = asyncio.run(go())
    assert denied[0] == 403
    assert got["/"][2] == got["/setup"][2] == HTML.encode()
    assert got["/setup.css"][2] == CSS.encode() and got["/setup.js"][2] == JS.encode()
    types = {p: r[1]["content-type"] for p, r in got.items()}
    assert types == {"/": "text/html; charset=utf-8", "/setup": "text/html; charset=utf-8",
                     "/setup.css": "text/css; charset=utf-8", "/setup.js": "text/javascript; charset=utf-8"}
    for _, headers, _ in got.values():
        assert headers["cache-control"] == "no-store" and headers["x-content-type-options"] == "nosniff"
        assert "default-src 'self'" in headers["content-security-policy"]
    assert post[0] == 405


# ---------------------------------------------------------------- camera PIN (PLAN3 slice D)

def test_pin_text_and_gate():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed: the PIN test needs it to run the page's own functions")
    cases = {
        "none": None, "running": {"wired": True, "pin_state": None, "pin_pending": False},
        "wrong": {"wired": True, "pin_state": {"code": 1, "fail": 2}, "pin_pending": True},
        "locked": {"wired": True, "pin_state": {"code": 3, "fail": 5}},
    }
    ok = {"wired": True, "pin_change": True, "pin_change_blocked": None, "pin_state": None}
    gates = [[ok, "1357", "1357", True], [ok, "1357", "1358", True], [ok, "135", "135", True],
             [ok, "1357", "1357", False], [{**ok, "pin_change": False}, "1357", "1357", True],
             [{**ok, "pin_change_blocked": "why"}, "1357", "1357", True],
             [{**ok, "pin_state": {"code": 1, "fail": 1}}, "1357", "1357", True]]
    code = (f"const C = {json.dumps(cases)}; const G = {json.dumps(gates)};"
            "this.out = [Object.fromEntries(Object.entries(C).map(([k, v]) => [k, pinText(v)])),"
            "G.map(g => pinBlock(...g))];")
    script = f"const vm = require('vm'); const fs = require('fs'); const ctx = {{}}; vm.createContext(ctx);\n" \
             f"vm.runInContext(fs.readFileSync({json.dumps(str(UI / 'setup.js'))}, 'utf8') + {json.dumps(code)}, ctx);\n" \
             "process.stdout.write(JSON.stringify(ctx.out));\n"
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    texts, blocks = json.loads(done.stdout)
    assert "not available" in texts["none"] and texts["running"] == "PIN checks are running."
    assert "rejected" in texts["wrong"] and "Tries left before the lock: 3." in texts["wrong"]
    assert "not settled" in texts["wrong"]
    assert "locked" in texts["locked"] and "Tries left before the lock: 0." in texts["locked"]
    assert blocks[0] == "" and all(blocks[1:])
    assert blocks[5] == "why"


def test_pin_change_sends_the_flag_and_both_pins():
    assert re.search(r'post\("api/setup/camera/pin",\s*{new_pin: a, new_pin_again: b, stored_in_password_manager:',
                     JS)
    assert 'type="password"' in HTML.split('id="h-camera"')[1]  # the new PIN is never shown
