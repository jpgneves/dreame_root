"""Offline tests for the gallery (PHASE2 §A6, §E F7). Every tail, list, frame and file is built here by code."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from conftest import DID

from mova_local import frames, gallery, mapdata, photos, web
from mova_local.frames import Frame
from mova_local.guard import Denied
from mova_local.store import Store

UID = "uid-placeholder-77"
JPEG = b"\xff\xd8\xff\xe0" + b"photo-bytes"
PNG = b"\x89PNG\r\n\x1a\n"
PHOTO = "/data/record/ai_image/42.jpg"


def frame(map_id=3, kind="I", tail=None, pixels=b"\x01\x02\x00\x80", width=2, height=2):
    t = json.dumps(tail if tail is not None else {}).encode()
    return Frame(map_id, 1, ord(kind), 0, 0, 0, 0, 0, 0, 50, width, height, -100, -100, pixels, t)


def obstacle(file=PHOTO, status="2"):
    return ["120.5", "-80", "142", "0.87", "1001", file, "key-a", "0.1", "0.2", "0.3", "0.4", status, "6", "0"]


class Ctx:
    """The parts of provider.Context the gallery uses. call() plays the robot for 4/6 and 6/4."""

    def __init__(self, store, tail=None, cache=None, upload=True, deny=False):
        self.store, self.calls, self.upload, self.deny = store, [], upload, deny
        self.map = mapdata.decode(tail) if tail is not None else None
        self.cache = cache or {}

    def value(self, siid, piid):
        item = self.cache.get((siid, piid))
        return None if item is None else item[0]

    async def call(self, method, params, key=None, period=1.0):
        self.calls.append((method, params, period))
        if self.deny:
            raise Denied("R3", "file already requested once")
        if (params["siid"], params["aiid"]) == (4, 6) and self.upload:
            obj = json.loads(params["in"][0]["value"])["object"]
            target = self.store.resolve_upload(f"camera/{obj}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(JPEG)
        return {"code": 0, "out": []}


def put(store, obj, data):
    path = store.resolve_upload(obj)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())


def saved_file(store):
    return store.resolve_upload(f"ali_dreame/{UID}/{DID}/9")


def make(tmp_path, request=True, **kw):
    store = Store(tmp_path)
    g = gallery.Gallery(store, lambda: saved_file(store), request)
    return g, Ctx(store, **kw), store


def get(g, ctx, path, query=""):
    handler, peer = g.routes[("GET", path)]
    assert peer == "ha"
    return asyncio.run(handler(ctx, SimpleNamespace(query=query), None))


def wifi_frame():
    # W frame: low nibble 0 outside, 2 wall, 10 unreached, 11..14 signal levels [T map.py:4575-4582, types.py:4609-4617]
    return frame(map_id=3, kind="W", pixels=bytes([0x02, 0x0B, 0x0E, 0x00]))


def saved_doc():
    tail = {"whm": frames.encode(wifi_frame())}
    return {"curr_id": 22, "mapstr": [
        {"map": frames.encode(frame(map_id=21)), "name": "Upstairs"},
        {"map": frames.encode(frame(map_id=22, tail=tail)), "name": "Ground"},
        {"map": "abc,somekey", "name": "Locked"},
    ]}


# ---------- provider shape ----------

def test_provider_shape_and_routes_are_ha_only(tmp_path):
    g, ctx, _ = make(tmp_path)
    assert g.configs(ctx) == () and g.states(ctx) == {}
    assert g.commands == {} and g.send_commands == {}
    for (method, path), (handler, peer) in g.routes.items():
        assert method in ("GET", "POST") and path.startswith("/api/gallery") and peer == "ha"
    assert all(type(s) is int and type(p) is int for s, p in g.poll)


# ---------- obstacles ----------

def test_obstacle_list_from_a_tail():
    tail = {"ai_obstacle": [obstacle(), obstacle(file="", status="0"), obstacle(status="1")]}
    out = gallery.obstacle_list(mapdata.decode(tail))
    assert [o["n"] for o in out] == [0, 1, 2]
    assert [o["photo"] for o in out] == [True, False, False]  # picture status 2 only [T map.py:1231-1233]
    assert (out[0]["x"], out[0]["y"], out[0]["type"], out[0]["possibility"]) == (120.5, -80.0, 142, 87)
    assert "file" not in out[0]  # robot paths stay inside the add-on
    assert gallery.obstacle_list(None) is None
    assert gallery.obstacle_list(mapdata.decode({})) is None


def test_photo_is_requested_once_and_served_from_the_cache_after(tmp_path):
    g, ctx, store = make(tmp_path, tail={"ai_obstacle": [obstacle()]})
    assert get(g, ctx, "/api/gallery/obstacle", "n=0") == (200, JPEG, {"Content-Type": "image/jpeg"})
    assert len(ctx.calls) == 1
    method, params, _ = ctx.calls[0]
    assert method == "action" and (params["siid"], params["aiid"]) == (4, 6)
    assert json.loads(params["in"][0]["value"]) == {"name": PHOTO, "object": "aiimg_42.jpg", "pwd": ""}
    assert store.resolve_upload("data/record/ai_image/42.jpg").read_bytes() == JPEG  # photos.py cache path
    assert get(g, ctx, "/api/gallery/obstacle", "n=0")[0] == 200
    assert len(ctx.calls) == 1  # never a second request


def test_photo_already_cached_sends_nothing(tmp_path):
    g, ctx, store = make(tmp_path, tail={"ai_obstacle": [obstacle()]})
    put(store, "data/record/ai_image/42.jpg", JPEG)
    assert get(g, ctx, "/api/gallery/obstacle", "n=0")[1] == JPEG
    assert ctx.calls == []


def test_photo_option_off_serves_only_the_cache(tmp_path):
    g, ctx, store = make(tmp_path, request=False, tail={"ai_obstacle": [obstacle()]})
    status, body, _ = get(g, ctx, "/api/gallery/obstacle", "n=0")
    assert status == 404 and body["available"] is False and ctx.calls == []


def test_photo_refused_by_the_ledger_is_not_available(tmp_path):
    g, ctx, _ = make(tmp_path, tail={"ai_obstacle": [obstacle()]}, deny=True)
    status, body, _ = get(g, ctx, "/api/gallery/obstacle", "n=0")
    assert status == 404 and body == {"available": False, "reason": "no photo"}


def test_photo_not_uploaded_in_time(tmp_path, monkeypatch):
    monkeypatch.setattr(photos, "ANSWER_WITHIN", 0.05)
    monkeypatch.setattr(photos, "POLL", 0.01)
    g, ctx, _ = make(tmp_path, tail={"ai_obstacle": [obstacle()]}, upload=False)
    assert get(g, ctx, "/api/gallery/obstacle", "n=0")[0] == 404
    assert len(ctx.calls) == 1


def test_photo_that_is_not_a_jpeg_is_never_served(tmp_path):
    g, ctx, store = make(tmp_path, tail={"ai_obstacle": [obstacle()]})
    put(store, "data/record/ai_image/42.jpg", b"\x00encrypted bytes")
    status, body, _ = get(g, ctx, "/api/gallery/obstacle", "n=0")
    assert status == 404 and body["reason"] == "not a JPEG"


@pytest.mark.parametrize("query, tail", [
    ("n=0", None),                                         # no live map yet
    ("n=5", {"ai_obstacle": [obstacle()]}),                # no such obstacle
    ("n=0", {"ai_obstacle": [obstacle(file="")]}),         # no photo file
    ("n=0", {"ai_obstacle": [obstacle(status="1")]}),      # picture status not 2
    ("n=0", {"ai_obstacle": [obstacle(file="/etc/passwd")]}),  # not an ai_image path: photos.py refuses it
    ("n=-1", {"ai_obstacle": [obstacle()]}),
    ("n=x", {"ai_obstacle": [obstacle()]}),
    ("", {"ai_obstacle": [obstacle()]}),
    ("n=0&n=1", {"ai_obstacle": [obstacle()]}),
])
def test_obstacle_photo_refusals_send_nothing(tmp_path, query, tail):
    g, ctx, _ = make(tmp_path, tail=tail)
    status, body, _ = get(g, ctx, "/api/gallery/obstacle", query)
    assert status in (400, 404) and ctx.calls == []
    assert isinstance(body, dict)


# ---------- saved maps and Wi-Fi map ----------

def test_saved_map_list_and_pictures(tmp_path):
    g, ctx, store = make(tmp_path)
    put(store, f"ali_dreame/{UID}/{DID}/9", json.dumps(saved_doc()))
    status, index, _ = get(g, ctx, "/api/gallery")
    assert status == 200
    maps = index["saved_maps"]
    assert [(m["map_id"], m["name"], m["selected"], m["available"]) for m in maps] == \
        [(21, "Upstairs", False, True), (22, "Ground", True, True), (None, "Locked", False, False)]
    assert maps[2]["reason"] == "encrypted"
    assert [m["wifi_map"] for m in maps] == [False, True, False]
    status, body, headers = get(g, ctx, "/api/gallery/saved_map", "id=21")
    assert status == 200 and body.startswith(PNG) and headers == {"Content-Type": "image/png"}
    status, body, _ = get(g, ctx, "/api/gallery/saved_map", "id=99")
    assert status == 404 and body["available"] is False
    assert ctx.calls == []


def test_saved_map_list_without_a_file(tmp_path):
    g, ctx, _ = make(tmp_path)
    index = get(g, ctx, "/api/gallery")[1]
    assert index["saved_maps"] == [] and index["obstacles"] is None
    assert get(g, ctx, "/api/gallery/saved_map", "id=21")[0] == 404


def test_wifi_map_picture_only_from_a_w_frame(tmp_path):
    g, ctx, store = make(tmp_path)
    doc = saved_doc()
    doc["mapstr"][0]["map"] = frames.encode(frame(map_id=21, tail={"whm": frames.encode(frame(kind="I"))}))
    put(store, f"ali_dreame/{UID}/{DID}/9", json.dumps(doc))
    status, body, headers = get(g, ctx, "/api/gallery/wifi_map", "id=22")
    assert status == 200 and body.startswith(PNG) and headers["Content-Type"] == "image/png"
    status, body, _ = get(g, ctx, "/api/gallery/wifi_map", "id=21")  # whm decodes but is not a W frame
    assert status == 404 and body["reason"] == "unknown format"


def test_wifi_png_palette_and_junk():
    png = gallery.wifi_png(wifi_frame())
    assert png.startswith(PNG)
    assert gallery.wifi_png(frame(kind="W", pixels=b"\x00\x00\x00\x00")) is None  # nothing known to draw
    assert gallery.wifi_png(frame(kind="W", width=0, height=0, pixels=b"")) is None


def test_wifi_map_request_sends_one_action(tmp_path):
    g, ctx, _ = make(tmp_path)
    handler, peer = g.routes[("POST", "/api/gallery/wifi_map")]
    assert peer == "ha"
    status, body, _ = asyncio.run(handler(ctx, SimpleNamespace(query=""), {}))
    assert status == 200 and body["ok"] is True
    assert ctx.calls == [("action", {"siid": 6, "aiid": 4, "in": []}, gallery.WIFI_PERIOD)]
    status, _, _ = asyncio.run(handler(ctx, SimpleNamespace(query=""), {"x": 1}))
    assert status == 400 and len(ctx.calls) == 1


# ---------- recovery maps ----------

def recovery_doc():
    return [{"id": 22, "info": [
        {"time": 1700000000, "thb": "t", "rismobj": "ali_dreame/rec/a", "objname": "o", "first": 1},
        {"time": 1700000100, "rismobj": "ali_dreame/rec/b,somekey", "first": 0},
        {"time": 1700000200, "rismobj": "ali_dreame/rec/missing", "first": 2},
        {"time": 1700000300, "rismobj": "ali_dreame/rec/bad", "first": 2},
    ]}]


@pytest.mark.parametrize("named", [True, False])
def test_recovery_list_and_pictures(tmp_path, named):
    cache = {(6, 9): (json.dumps({"object_name": "ali_dreame/rec/list"}), 0)} if named else {}
    g, ctx, store = make(tmp_path, cache=cache)
    put(store, "ali_dreame/rec/list" if named else f"ali_dreame/{UID}/{DID}/8", json.dumps(recovery_doc()))
    put(store, "ali_dreame/rec/a", frames.encode(frame(map_id=22)))
    put(store, "ali_dreame/rec/bad", "!!!")
    rec = get(g, ctx, "/api/gallery")[1]["recovery_maps"]
    assert [(r["n"], r["map_id"], r["time"], r["first"]) for r in rec] == \
        [(0, 22, 1700000000, 1), (1, 22, 1700000100, 0), (2, 22, 1700000200, 2), (3, 22, 1700000300, 2)]
    assert [r["reason"] for r in rec] == [None, "encrypted", "not stored", "undecodable"]
    status, body, headers = get(g, ctx, "/api/gallery/recovery_map", "n=0")
    assert status == 200 and body.startswith(PNG) and headers == {"Content-Type": "image/png"}
    for n in (1, 2, 3, 9):
        assert get(g, ctx, "/api/gallery/recovery_map", f"n={n}")[0] == 404
    assert ctx.calls == []


def test_recovery_list_name_as_plain_string_and_bad_names(tmp_path):
    g, ctx, store = make(tmp_path, cache={(6, 9): ("ali_dreame/rec/list", 0)})
    put(store, "ali_dreame/rec/list", json.dumps(recovery_doc()))
    assert len(get(g, ctx, "/api/gallery")[1]["recovery_maps"]) == 4
    for bad in ("../../etc/passwd", "/abs", json.dumps({"obj_name": "../x"})):
        ctx.cache = {(6, 9): (bad, 0)}
        assert get(g, ctx, "/api/gallery")[1]["recovery_maps"] == []
    put(store, f"ali_dreame/{UID}/{DID}/8", json.dumps([{"id": 21, "info": [{"time": 5}]}]))
    assert [r["map_id"] for r in get(g, ctx, "/api/gallery")[1]["recovery_maps"]] == [21]  # named one not stored: /8


# ---------- history maps ----------

def history_events(store):
    store.append_event(4, 1, [{"piid": 9, "value": "ali_dreame/hist/plain"}, {"piid": 13, "value": 1}], t=100)
    store.append_event(4, 1, [{"piid": 9, "value": "ali_dreame/hist/locked,0123abcd"}], t=200)
    store.append_event(4, 1, [{"piid": 1, "value": 3}], t=250)  # no file name
    store.append_event(4, 1, [{"piid": 9, "value": "ali_dreame/hist/gone"}], t=300)
    store.append_event(4, 2, [{"piid": 9, "value": "ali_dreame/hist/other"}], t=400)  # another event


def test_history_list_and_encrypted_file_is_not_available(tmp_path):
    g, ctx, store = make(tmp_path)
    history_events(store)
    put(store, "ali_dreame/hist/plain", frames.encode(frame(map_id=22)))
    put(store, "ali_dreame/hist/locked", "this would be AES ciphertext")
    hist = get(g, ctx, "/api/gallery")[1]["history_maps"]
    assert [(h["n"], h["time"], h["reason"]) for h in hist] == \
        [(0, 300, "not stored"), (1, 200, "encrypted"), (2, 100, None)]
    status, body, headers = get(g, ctx, "/api/gallery/history_map", "n=2")
    assert status == 200 and body.startswith(PNG) and headers == {"Content-Type": "image/png"}
    status, body, headers = get(g, ctx, "/api/gallery/history_map", "n=1")
    assert status == 404 and body == {"available": False, "reason": "encrypted"} and headers == {}
    assert get(g, ctx, "/api/gallery/history_map", "n=0")[0] == 404
    put(store, "ali_dreame/hist/gone.part", frames.encode(frame(map_id=22)))  # still uploading under that name
    store.append_event(4, 1, [{"piid": 9, "value": "ali_dreame/hist/gone.part"}], t=500)
    assert get(g, ctx, "/api/gallery/history_map", "n=0")[1]["reason"] == "not stored"
    assert ctx.calls == []


def test_render_text_reasons():
    assert gallery.render_text("a,b") == (None, "encrypted")
    assert gallery.render_text("!!!") == (None, "undecodable")
    assert gallery.render_text(frames.encode(frame(width=0, height=0, pixels=b""))) == (None, "empty")
    png, reason = gallery.render_text(frames.encode(frame()))
    assert png.startswith(PNG) and reason is None
    assert gallery.render_text(None) == (None, "undecodable")


def test_routes_do_not_collide_with_built_in_paths(tmp_path):
    g, _, _ = make(tmp_path)
    assert all(web._built_in_class(path) is None for _method, path in g.routes)
    assert web._provider_routes(SimpleNamespace(providers=(g,)))  # the web listener accepts them


def test_photo_through_the_real_context_guard_and_ledger(tls_files, tmp_path):
    """The real chain: route -> photos.py -> provider.Context.call -> guard (ledger R2/R3) -> robot."""
    from test_cloud_api import app_ctx, ctrl, reply

    from mova_local.provider import Context

    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, _aport, _bport):
            store = Store(tmp_path)
            g = gallery.Gallery(store, lambda: saved_file(store))
            ctx = Context(app.robot, [g])
            ctx.map = mapdata.decode({"ai_obstacle": [obstacle()]})
            handler = g.routes[("GET", "/api/gallery/obstacle")][0]
            req = SimpleNamespace(query="n=0")
            task = asyncio.create_task(handler(ctx, req, None))
            cmd = await ctrl(c)
            assert (cmd["params"]["siid"], cmd["params"]["aiid"]) == (4, 6)
            assert (tmp_path / "ai_image_requests.txt").read_text().splitlines() == [PHOTO]
            await reply(c, cmd["id"], {"code": 0, "out": []})
            put(store, "camera/aiimg_42.jpg", JPEG)
            assert (await task)[1] == JPEG
            assert (await handler(ctx, req, None))[1] == JPEG
            await c.nothing()  # served from the cache
            store.resolve_upload("data/record/ai_image/42.jpg").unlink()
            assert (await handler(ctx, req, None))[0] == 404
            await c.nothing()  # the ledger never lets it be asked twice
    asyncio.run(go())
