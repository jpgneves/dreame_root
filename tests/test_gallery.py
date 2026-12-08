"""Offline tests for the gallery (PHASE2 §A6, §E F7). Every tail, list, frame and file is built here by code."""
import asyncio
import json
import subprocess
from types import SimpleNamespace

import pytest
from conftest import DID

from mova_local import cipher, frames, gallery, mapdata, photos, web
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

    def __init__(self, store, tail=None, cache=None, upload=True, deny=False, arrive=None):
        self.store, self.calls, self.upload, self.deny = store, [], upload, deny
        self.arrive = arrive  # (data, pwd) -> the bytes the robot uploads; default: as fds_hook.sh does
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
            body = json.loads(params["in"][0]["value"])
            target = self.store.resolve_upload(f"camera/{body['object']}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((self.arrive or robot_upload)(JPEG, body["pwd"]))
        return {"code": 0, "out": []}


def robot_upload(data, pwd):
    """fds_hook.sh: plain with an empty pwd; with one, encrypt_file_passwd (line 84, the exact command)."""
    if not pwd:
        return data
    return subprocess.run(["openssl", "enc", "-aes-128-ecb", "-pass", f"pass:{pwd}", "-nosalt", "-md", "md5"],
                          input=data, capture_output=True, check=True).stdout


def put(store, obj, data):
    path = store.resolve_upload(obj)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())


def saved_file(store):
    return store.resolve_upload(f"ali_dreame/{UID}/{DID}/9")


def make(tmp_path, request=True, album=True, **kw):
    store = Store(tmp_path)
    store.album_enabled, store.firmware = album, lambda: "4.3.9_test"  # the R22 canary runs only for the album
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
    body = json.loads(params["in"][0]["value"])
    assert body["name"] == PHOTO and body["object"] == "aiimg_42.jpg"
    assert body["pwd"] == "" if cipher.openssl_path() is None else len(body["pwd"]) == 32  # R22 canary
    assert store.resolve_upload("data/record/ai_image/42.jpg").read_bytes() == JPEG  # photos.py cache path
    assert get(g, ctx, "/api/gallery/obstacle", "n=0")[0] == 200
    assert len(ctx.calls) == 1  # never a second request


needs_openssl = pytest.mark.skipif(cipher.openssl_path() is None, reason="needs the openssl CLI")


@needs_openssl
def test_canary_an_encrypted_photo_proves_the_pwd(tmp_path):
    g, ctx, store = make(tmp_path, tail={"ai_obstacle": [obstacle()]})
    assert get(g, ctx, "/api/gallery/obstacle", "n=0")[1] == JPEG
    assert store.pwd_proven() and not store.album_halted()
    assert not store.resolve_upload("camera/aiimg_42.jpg").exists() and store.upload_pwd("aiimg_42.jpg") is None


@needs_openssl
def test_canary_a_plain_photo_after_a_pwd_halts_the_album_but_is_served(tmp_path):
    g, ctx, store = make(tmp_path, tail={"ai_obstacle": [obstacle()]})
    ctx.arrive = lambda data, pwd: data  # the pwd ignored
    assert get(g, ctx, "/api/gallery/obstacle", "n=0") == (200, JPEG, {"Content-Type": "image/jpeg"})
    assert (store.root / "album_halted").is_file() and store.album_halted() and not store.pwd_proven()
    assert store.resolve_upload("data/record/ai_image/42.jpg").read_bytes() == JPEG


@needs_openssl
def test_canary_an_unreadable_photo_is_quarantined_and_ends_the_canary(tmp_path):
    g, ctx, store = make(tmp_path, tail={"ai_obstacle": [obstacle(), obstacle(PHOTO2)]})
    ctx.arrive = lambda data, pwd: b"\x00" * 32
    assert get(g, ctx, "/api/gallery/obstacle", "n=0")[0] == 404
    assert [q.name.split("_", 1)[1] for q in (store.root / "album_quarantine").iterdir()] == ["aiimg_42.jpg"]
    assert store.canary_failed() and store.album_halted() and not store.pwd_proven()
    ctx.arrive = None
    assert get(g, ctx, "/api/gallery/obstacle", "n=1")[1] == JPEG
    assert sent_pwds(ctx)[-1] == ""  # back to the empty pwd: one photo lost at most


PHOTO2 = "/data/record/ai_image/43.jpg"


def sent_pwds(ctx):
    return [json.loads(p["in"][0]["value"])["pwd"] for m, p, _ in ctx.calls if (p["siid"], p["aiid"]) == (4, 6)]


@needs_openssl
def test_canary_once_per_firmware_then_empty_pwds(tmp_path):
    third = obstacle("/data/record/ai_image/44.jpg")
    g, ctx, store = make(tmp_path, tail={"ai_obstacle": [obstacle(), obstacle(PHOTO2), third]})
    assert get(g, ctx, "/api/gallery/obstacle", "n=0")[1] == JPEG and store.pwd_proven()
    assert get(g, ctx, "/api/gallery/obstacle", "n=1")[1] == JPEG
    assert [len(p) for p in sent_pwds(ctx)] == [32, 0]  # proven: back to 0.3.7
    store.firmware = lambda: "4.4.0"  # a firmware update: the canary runs once more
    assert not store.pwd_proven()
    assert get(g, ctx, "/api/gallery/obstacle", "n=2")[1] == JPEG and store.pwd_proven()
    assert [len(p) for p in sent_pwds(ctx)] == [32, 0, 32]


@needs_openssl
def test_canary_only_with_the_album_export_and_one_at_a_time(tmp_path, monkeypatch):
    g, ctx, store = make(tmp_path, album=False, tail={"ai_obstacle": [obstacle(), obstacle(PHOTO2)]})
    assert get(g, ctx, "/api/gallery/obstacle", "n=0")[1] == JPEG and sent_pwds(ctx) == [""]
    monkeypatch.setattr(photos, "ANSWER_WITHIN", 0.05)
    g, ctx, store = make(tmp_path / "b", tail={"ai_obstacle": [obstacle(), obstacle(PHOTO2)]})
    ctx.upload = False
    assert get(g, ctx, "/api/gallery/obstacle", "n=0")[0] == 404  # the canary is in flight
    assert get(g, ctx, "/api/gallery/obstacle", "n=1")[0] == 404
    assert [len(p) for p in sent_pwds(ctx)] == [32, 0]  # no second canary while one is pending


class Flaky:
    """The robot as the audit repro has it: request 1 times out (sent, upload late); then mode."""

    def __init__(self, mode, store):
        self.mode, self.sent, self.store = mode, [], store

    async def call(self, method, params, timeout=None, origin=None):
        from mova_local.broker import RobotOffline
        if self.mode == "offline":  # robot.call checks reachability before the guard: nothing ledgered or sent
            raise RobotOffline("robot not connected")
        self.sent.append(json.loads(params["in"][0]["value"]))
        if self.mode == "deny":
            raise Denied("R3", "asked once")
        self.store.ledger_add(PHOTO)  # what the guard does before the publish
        if self.mode == "drop":
            raise RobotOffline("robot connection changed")
        raise TimeoutError


@needs_openssl
@pytest.mark.parametrize("second", ["none", "deny", "again", "drop"])
def test_audit_repro_a_late_canary_arrival_is_served_as_jpeg(tmp_path, monkeypatch, second):
    monkeypatch.setattr(photos, "ANSWER_WITHIN", 0.05)
    store = Store(tmp_path)
    store.album_enabled, store.firmware = True, lambda: "4.3.9_test"
    robot = Flaky("drop" if second == "drop" else "ok", store)
    ph = photos.Photos(robot, store, pwd=True)
    assert asyncio.run(ph.get(PHOTO)) is None  # request 1: sent (or perhaps sent), upload late
    p1 = robot.sent[0]["pwd"]
    assert len(p1) == 32 and store.upload_pwd("aiimg_42.jpg") == p1  # H2: kept even after RobotOffline
    if second in ("deny", "again"):  # a gallery click while it is in flight
        robot.mode = "deny" if second == "deny" else "ok"
        assert asyncio.run(ph.get(PHOTO)) is None
        assert len(robot.sent) == 1 and store.upload_pwd("aiimg_42.jpg") == p1  # H1: never sent, never replaced
    put(store, "camera/aiimg_42.jpg", robot_upload(JPEG, p1))
    assert asyncio.run(ph.get(PHOTO)) == JPEG and store.pwd_proven()


@needs_openssl
def test_offline_before_the_guard_forgets_the_pwd_and_asks_later(tmp_path, monkeypatch):
    monkeypatch.setattr(photos, "ANSWER_WITHIN", 0.05)
    store = Store(tmp_path)
    store.album_enabled, store.firmware = True, lambda: "4.3.9_test"
    robot = Flaky("offline", store)
    ph = photos.Photos(robot, store, pwd=True)
    assert asyncio.run(ph.get(PHOTO)) is None and store.upload_pwd("aiimg_42.jpg") is None
    robot.mode = "ok"
    assert asyncio.run(ph.get(PHOTO)) is None and len(robot.sent) == 1  # asked once it is reachable


@needs_openssl
def test_no_canary_while_the_firmware_is_unknown(tmp_path):
    g, ctx, store = make(tmp_path, tail={"ai_obstacle": [obstacle()]})
    store.firmware = lambda: None
    assert get(g, ctx, "/api/gallery/obstacle", "n=0")[1] == JPEG and sent_pwds(ctx) == [""]


def test_a_photo_already_in_the_ledger_is_never_requested(tmp_path):
    g, ctx, store = make(tmp_path, tail={"ai_obstacle": [obstacle()]})
    store.ledger_add(PHOTO)
    assert get(g, ctx, "/api/gallery/obstacle", "n=0")[0] == 404 and ctx.calls == []
    assert store.upload_pwd("aiimg_42.jpg") is None


@needs_openssl
def test_two_takers_of_one_arrival(tmp_path):
    import threading
    store = Store(tmp_path)
    store.firmware = lambda: "4.3.9_test"
    store.upload_pwd_set("aiimg_42.jpg", "a1B2c3D4e5F6g7H8", PHOTO)
    put(store, "camera/aiimg_42.jpg", robot_upload(JPEG, "a1B2c3D4e5F6g7H8"))
    cache = store.resolve_upload("data/record/ai_image/42.jpg")
    arrival = store.resolve_upload("camera/aiimg_42.jpg")
    out, errors = [], []

    def take(ph):
        try:
            out.append(ph._take(cache, arrival))
        except Exception as e:  # noqa: BLE001 - the test reports it
            errors.append(e)
    takers = [threading.Thread(target=take, args=(photos.Photos(None, store, request=False),)) for _ in range(4)]
    for t in takers:
        t.start()
    for t in takers:
        t.join()
    assert errors == [] and out == [JPEG] * 4 and not arrival.exists()
    assert not [f for f in cache.parent.iterdir() if f.name.startswith(".")]  # no temp file left


@needs_openssl
def test_canary_a_late_encrypted_arrival_opens_with_the_stored_pwd(tmp_path, monkeypatch):
    monkeypatch.setattr(photos, "ANSWER_WITHIN", 0.05)
    g, ctx, store = make(tmp_path, tail={"ai_obstacle": [obstacle()]})
    ctx.upload = False
    assert get(g, ctx, "/api/gallery/obstacle", "n=0")[0] == 404
    pwd = store.upload_pwd("aiimg_42.jpg")
    assert pwd and (tmp_path / "secrets" / "upload_pwds.json").stat().st_mode & 0o077 == 0  # on disk, 0600
    put(store, "camera/aiimg_42.jpg", robot_upload(JPEG, pwd))  # after a restart: a new Photos, as photo_export's
    assert asyncio.run(photos.Photos(None, store, request=False).get(PHOTO)) == JPEG and store.pwd_proven()


def test_canary_a_denied_request_forgets_its_pwd(tmp_path):
    g, ctx, store = make(tmp_path, tail={"ai_obstacle": [obstacle()]}, deny=True)
    assert get(g, ctx, "/api/gallery/obstacle", "n=0")[0] == 404
    assert store.upload_pwd("aiimg_42.jpg") is None
    put(store, "camera/aiimg_42.jpg", JPEG)  # an older empty-pwd request's arrival: plain, and fine
    ctx.deny = False
    assert get(g, ctx, "/api/gallery/obstacle", "n=0")[1] == JPEG and not store.album_halted()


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
