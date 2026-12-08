"""Album export (album.py, RULES R22). Fixtures are encrypted here with the robot's own openssl commands
(fds_hook.sh:84 encrypt_file_passwd, fmgr.sh:23-31 encrypt_file_iv, msgcvt rsa_encrypt) and decrypted by ours."""
import asyncio
import base64
import hashlib
import json
import os
import stat
import subprocess
from collections import deque
from types import SimpleNamespace

import pytest

from mova_local import album
from mova_local.guard import ALBUM_PWD, INTERNAL, Denied, Guard
from mova_local.store import ALBUM_HALTED, PWD_PROVEN, QUARANTINE, Store

pytestmark = pytest.mark.skipif(album.openssl_path() is None, reason="needs the openssl CLI")

TEST_IV = "0123456789abcdef"  # made up: the real one is the user's option album_iv, never in this repo (R6)
IV_HEX = TEST_IV.encode().hex()  # how album_iv is written: the hex of the 16 bytes
FILE_KEY = "Q7xk2Lm9Pw4Rt6Zs"  # built here, never a robot's key (R6)
JPEG = b"\xff\xd8\xff\xe0" + b"jpeg body " * 50
GIF = b"GIF89a" + b"gif body " * 40
DOCKED = {(2, 1): (13, 0), (3, 2): (1, 0), (4, 7): (0, 0)}
T0 = 1_765_100_000.0
FW = "4.3.9_test"


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(album, "PAUSE", 0.0)
    monkeypatch.setattr(album, "POLL", 0.01)
    monkeypatch.setattr(album, "WAIT", 0.3)


def sh(args, data):
    return subprocess.run(["openssl", *args], input=data, capture_output=True, check=True).stdout


def robot_ecb(data, pwd):
    """fds_hook.sh:84, the exact command."""
    return sh(["enc", "-aes-128-ecb", "-pass", f"pass:{pwd}", "-nosalt", "-md", "md5"], data)


def robot_cbc(data, secret, iv=TEST_IV):
    """fmgr.sh:27-29: ENC_IV=`echo -n IV | xxd -p`, ENC_KEY=`echo -n KEY | md5sum | xxd -p`."""
    key = hashlib.md5(secret.encode()).hexdigest().encode().hex()
    return sh(["enc", "-e", "-aes-256-cbc", "-K", key, "-iv", iv.encode().hex()], data)


def robot_rsa(pub_b64, plain):
    """msgcvt convertToPEM (64-char lines, BEGIN/END PUBLIC KEY) + RSA_public_encrypt padding 4, then base64 with
    + and / made URL-safe (CalPrivateKey)."""
    lines = [pub_b64[i:i + 64] for i in range(0, len(pub_b64), 64)]
    pem = "-----BEGIN PUBLIC KEY-----\n" + "\n".join(lines) + "\n-----END PUBLIC KEY-----\n"
    path = FakeRobot.tmp / "robot_pub.pem"
    path.write_text(pem)
    sealed = sh(["pkeyutl", "-encrypt", "-pubin", "-inkey", str(path), "-pkeyopt", "rsa_padding_mode:oaep"], plain)
    return base64.b64encode(sealed).decode().replace("+", "-").replace("/", "_")


class FakeRobot:
    """The guard, then the robot side of get_file_memory, 4/6 (keep-original copy) and 14/1."""
    tmp = None

    def __init__(self, store, guard, files, used=None, key=FILE_KEY):
        self.store, self.guard, self.files, self.key = store, guard, files, key
        self.used = sum(map(len, files.values())) if used is None else used
        self.calls, self.uploads, self.skip, self.plain = [], [], set(), set()
        self.key_reply = None  # a 14/1 answer to send instead of the sealed key

    async def call(self, method, params, timeout, origin=INTERNAL):
        safe = self.guard.check(method, params, origin)
        self.calls.append((method, safe))
        if method == "get_file_memory":
            return {"used": self.used, "total": 200 * 2 ** 20}
        if (safe["siid"], safe["aiid"]) == (14, 1):
            value = self.key_reply or robot_rsa(safe["in"][0]["value"], self.key.encode())
            return {"code": 0, "out": [{"piid": 5, "value": value}]}
        body = json.loads(safe["in"][0]["value"])
        self.uploads.append(body)
        if body["name"] in self.skip or body["name"] not in self.files:
            return {"code": 0}  # no upload comes
        arrival = self.store.resolve_upload(f"camera/{body['object']}")
        arrival.parent.mkdir(parents=True, exist_ok=True)
        data = self.files[body["name"]]  # a name in self.plain: as if the pwd were ignored (the deleting branch)
        arrival.write_bytes(data if body["name"] in self.plain else robot_ecb(data, body["pwd"]))
        return {"code": 0}


def conf(*names):
    return json.dumps([{"name": n, "module": "pet" if n.endswith(".gif") else "cruise",
                        "path": "/data/fileManage/", "size": 100, "timestamp": 1765101000} for n in names]).encode()


def make(tmp_path, files, proven=True, **kw):
    FakeRobot.tmp = tmp_path
    store = Store(tmp_path / "data")
    store.album_enabled, store.firmware = True, lambda: FW
    if proven:  # the canary (photos.py) has passed
        store.prove_pwd()
    guard = Guard(store, wall=lambda: T0)
    robot = FakeRobot(store, guard, files, **kw)
    ex = album.AlbumExport(robot, guard, store, tmp_path / "media", IV_HEX, connected_at=lambda: 0.0, clock=lambda: T0)
    ex.sink = SimpleNamespace(last=None, events=deque(maxlen=30))
    ctx = SimpleNamespace(cache=dict(DOCKED))
    return ex, robot, ctx, store


def check(ex, ctx, force=False):
    return asyncio.run(ex.check(ctx, force))


def files(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def quarantined(store):
    folder = store.root / QUARANTINE
    return sorted(folder.iterdir()) if folder.is_dir() else []


def uploads(store):
    folder = store.root / "uploads" / "camera"
    return sorted(folder.glob("album_*")) if folder.is_dir() else []


CRUISE, PETGIF = "20261207101500123.jpg", "pet_1.gif"
ALBUM = {"/data/fileManage/conf.json": conf(CRUISE, PETGIF),
         "/data/fileManage/" + CRUISE: robot_cbc(JPEG, FILE_KEY) if album.openssl_path() else b"",  # at rest
         "/data/fileManage/" + PETGIF: GIF}  # not encrypted yet (no key when it was stored)


# ---- crypto against the robot's commands ----

def test_transport_and_at_rest_layers_round_trip():
    pwd = "a1B2c3D4e5F6g7H8i9J0"
    assert album.ecb_decrypt(robot_ecb(JPEG, pwd), pwd) == JPEG
    assert album.cbc_decrypt(robot_cbc(JPEG, FILE_KEY), FILE_KEY, IV_HEX) == JPEG
    with pytest.raises(album.AlbumError):
        album.ecb_decrypt(robot_ecb(JPEG, pwd), "Zz" * 10)


def test_rsa_key_exchange_round_trip(tmp_path):
    FakeRobot.tmp = tmp_path
    key = tmp_path / "k.pem"
    key.write_bytes(album.new_rsa_key())
    pub = album.public_b64(key)
    assert "\n" not in pub and base64.b64decode(pub)[:1] == b"\x30"
    sealed = base64.b64decode(robot_rsa(pub, FILE_KEY.encode()).replace("-", "+").replace("_", "/"))
    assert album.rsa_decrypt(key, sealed) == FILE_KEY.encode()


def test_memory_and_index_parsing():
    assert album.memory({"used": 5, "total": 9}) == (5, 9)
    assert album.memory('{"used": 0, "total": 209715200}') == (0, 209715200)
    for bad in ("ok", {"used": -1}, {"used": "5"}, {"used": True}, [], None, "{"):
        assert album.memory(bad) == (None, None)
    got = album.entries(json.dumps([{"name": CRUISE, "module": "cruise", "size": 3, "timestamp": 7},
                                    {"name": "../etc.jpg"}, {"name": "a.png"}, "x", {"name": 5}]))
    assert got == [{"name": CRUISE, "module": "cruise", "size": 3, "timestamp": 7}]
    assert album.entries(b"{}") is None and album.entries(b"\xff") is None
    assert album._day({"name": CRUISE, "timestamp": None}) == "2026-12-07"
    assert album._day({"name": "p.gif", "timestamp": None}) is None


# ---- the pass ----

def test_pass_exports_plain_and_encrypted_files_once(tmp_path):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM))
    assert check(ex, ctx) == 2
    media = tmp_path / "media"
    day = album.datetime.fromtimestamp(1765101000).strftime("%Y-%m-%d")
    assert files(media) == sorted([f"album/2026-12-07/{CRUISE}", "album/2026-12-07/20261207101500123.json",
                                   f"album/{day}/{PETGIF}", f"album/{day}/pet_1.json"])
    assert (media / "album/2026-12-07" / CRUISE).read_bytes() == JPEG
    assert (media / f"album/{day}" / PETGIF).read_bytes() == GIF
    side = json.loads((media / "album/2026-12-07/20261207101500123.json").read_text())
    assert side["event_type"] == "album" and side["module"] == "cruise" and side["robot_timestamp"] == 1765101000
    assert [e["event_type"] for e in ex.sink.events] == ["album", "album"]
    assert ex.sink.last[0] == JPEG  # the image entity: JPEGs only
    # every album request had a fresh object and a pwd; the key was asked once (the GIF was plain)
    assert all(ALBUM_PWD.fullmatch(u["pwd"]) for u in robot.uploads)
    assert len({u["object"] for u in robot.uploads}) == len(robot.uploads) == 3
    assert sum(1 for m, p in robot.calls if m == "action" and p["siid"] == 14) == 1
    for name in (album.RSA_KEY, album.FILE_KEY):
        assert stat.S_IMODE(os.stat(store.root / name).st_mode) == 0o600
    assert uploads(store) == [] and quarantined(store) == []  # decrypted and saved: the ciphertexts removed
    assert store.read_json("secrets/upload_pwds.json") == {}  # and their pwds
    assert not (store.root / "ai_image_requests.txt").exists()  # no R3 ledger line
    # unchanged album: only the storage figure
    robot.calls.clear()
    assert check(ex, ctx) == 0 and [m for m, _ in robot.calls] == ["get_file_memory"]
    # a new photo: only it is fetched; the cached key needs no 14/1
    robot.files["/data/fileManage/20261208090000000.jpg"] = robot_cbc(JPEG + b"2", FILE_KEY)
    robot.files["/data/fileManage/conf.json"] = conf(CRUISE, PETGIF, "20261208090000000.jpg")
    robot.used += 10
    ex.guard._wall = lambda: T0 + 601  # conf.json is limited to one per 10 min
    robot.calls.clear()
    assert check(ex, ctx) == 1
    assert [p["in"][0]["value"] for m, p in robot.calls if m == "action"][-1].count("20261208090000000.jpg") == 1
    assert not any(m == "action" and p["siid"] == 14 for m, p in robot.calls)
    assert json.loads((store.root / album.STATE).read_text())["used"] == robot.used


def test_state_survives_a_restart(tmp_path):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM))
    check(ex, ctx)
    again = album.AlbumExport(robot, ex.guard, store, tmp_path / "media", IV_HEX, connected_at=lambda: 0.0)
    assert again.done_used == robot.used and set(again.exported) == {CRUISE, PETGIF}


def test_empty_album_does_nothing(tmp_path):
    ex, robot, ctx, _ = make(tmp_path, dict(ALBUM), used=0)
    assert check(ex, ctx) == 0 and [m for m, _ in robot.calls] == ["get_file_memory"]
    assert check(ex, ctx, force=True) == 0 and [m for m, _ in robot.calls] == ["get_file_memory"] * 2


def test_unknown_memory_reply_does_nothing(tmp_path):
    ex, robot, ctx, _ = make(tmp_path, dict(ALBUM))
    robot.used = "lots"
    assert check(ex, ctx) == 0 and ex.error == "get_file_memory reply not understood" and len(robot.calls) == 1


@pytest.mark.parametrize("iv", ["", "0" * 31, "g" * 32, None])
def test_without_album_iv_nothing_is_asked(tmp_path, iv):
    ex, robot, ctx, _ = make(tmp_path, dict(ALBUM))
    ex = album.AlbumExport(robot, ex.guard, ex.store, tmp_path / "media", iv, connected_at=lambda: 0.0)
    ex.sink = SimpleNamespace(last=None, events=deque(maxlen=30))
    assert ex.status()["album_iv_set"] is False and "album_iv not set" in ex.status()["error"]
    assert check(ex, ctx) == 0 and check(ex, ctx, force=True) == 0 and robot.calls == []


def test_album_iv_option(tmp_path, caplog):
    from test_config import REQUIRED, write

    from mova_local.config import ConfigError, load
    assert load(write(tmp_path, REQUIRED)).album_iv == ""
    cfg = load(write(tmp_path, {**REQUIRED, "album_iv": IV_HEX}))
    assert cfg.album_iv == IV_HEX and IV_HEX not in repr(cfg)  # a secret option: never in repr or logs
    for bad in ("0" * 31, "z" * 32, IV_HEX + "0", 5):
        with pytest.raises(ConfigError) as e:
            load(write(tmp_path, {**REQUIRED, "album_iv": bad}))
        assert str(bad) not in str(e.value) or bad == 5


def test_without_openssl_nothing_is_asked(tmp_path, monkeypatch):
    ex, robot, ctx, _ = make(tmp_path, dict(ALBUM))
    monkeypatch.setattr(album, "openssl_path", lambda: None)
    assert check(ex, ctx) == 0 and robot.calls == [] and "openssl" in ex.error
    assert ex.status()["openssl"] is False


def test_a_missing_upload_stops_the_pass_and_the_next_check_retries(tmp_path):
    ex, robot, ctx, _ = make(tmp_path, dict(ALBUM))
    robot.skip.add("/data/fileManage/" + CRUISE)
    assert check(ex, ctx) == 0 and ex.error.startswith(CRUISE) and ex.done_used is None
    assert len(robot.uploads) == 2  # conf.json, then the failing file: the GIF waits for the next pass
    assert ex.fails == {CRUISE: 1} and not store_halted(ex)
    robot.skip.clear()
    ex.guard._wall = lambda: T0 + 601
    assert check(ex, ctx) == 2 and ex.done_used == robot.used


def test_a_file_asked_three_times_today_is_skipped_and_the_rest_goes_on(tmp_path):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM))
    for i in range(3):
        store.album_request_add({"t": T0 - 10, "name": "/data/fileManage/" + CRUISE, "object": f"o{i}"},
                                lambda e: True)
    assert check(ex, ctx) == 1 and ex.skipped == 1 and ex.error is None
    assert [u["name"] for u in robot.uploads] == ["/data/fileManage/conf.json", "/data/fileManage/" + PETGIF]
    assert ex.done_used is None  # a throttled file leaves the pass incomplete


def test_wrong_file_key_is_an_error_not_a_bad_file(tmp_path):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM), key="WrongKey12345678")
    assert check(ex, ctx) == 0 and "not a JPEG" in ex.error and not (tmp_path / "media" / "album" / "2026-12-07").exists()
    assert len(quarantined(store)) == 1 and uploads(store) == [] and not store.album_halted()  # kept, not deleted


def test_a_taken_name_is_never_overwritten(tmp_path):
    ex, robot, ctx, _ = make(tmp_path, dict(ALBUM))
    folder = tmp_path / "media" / "album" / "2026-12-07"
    folder.mkdir(parents=True)
    (folder / CRUISE).write_bytes(b"older")
    check(ex, ctx)
    assert (folder / CRUISE).read_bytes() == b"older" and (folder / "20261207101500123_1.jpg").read_bytes() == JPEG


@pytest.mark.parametrize("where", [("nas", "robot"), ()])  # a share not mounted; photo_export_dir = /media
def test_first_folder_under_media_is_never_created(tmp_path, monkeypatch, where):
    monkeypatch.setattr(album.photo_export, "MEDIA", str(tmp_path / "media"))
    ex, robot, ctx, _ = make(tmp_path, dict(ALBUM))
    (tmp_path / "media").mkdir()
    ex.dir = tmp_path.joinpath("media", *where)
    assert check(ex, ctx) == 0 and ex.error.startswith("conf.json") and robot.uploads == []
    assert files(tmp_path / "media") == [] and not (tmp_path / "media" / "album").exists()


def store_halted(ex):
    return ex.store.album_halted()


@pytest.mark.parametrize("plain", [None, b"{}", b"[]", b'""', b'{"files": []}', b"null"])
def test_a_plain_index_is_saved_and_halts_everything(tmp_path, plain):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM))
    if plain is not None:  # any JSON at all: an ECB upload never parses
        robot.files["/data/fileManage/conf.json"] = plain
    robot.plain.add("/data/fileManage/conf.json")
    data = robot.files["/data/fileManage/conf.json"]
    assert check(ex, ctx) == 0 and store_halted(ex) and "halted" in ex.error
    assert (store.root / ALBUM_HALTED).is_file()
    assert [u["name"] for u in robot.uploads] == ["/data/fileManage/conf.json"]  # no photo was asked for
    today = album.datetime.fromtimestamp(T0).strftime("%Y-%m-%d")
    assert (tmp_path / "media" / "album" / today / "conf.json").read_bytes() == data  # saved
    assert [q.read_bytes() for q in quarantined(store)] == [data] and uploads(store) == []  # and kept
    robot.calls.clear()
    assert check(ex, ctx, force=True) == 0 and robot.calls == []  # not even the storage figure
    again = album.AlbumExport(robot, ex.guard, store, tmp_path / "media", IV_HEX)
    assert again.status()["halted"] and check(again, ctx, force=True) == 0 and robot.calls == []
    with pytest.raises(Denied):  # the guard refuses it too
        robot.guard.check("action", {"siid": 4, "aiid": 6, "in": [{"piid": 10, "value": json.dumps(
            {"name": "/data/fileManage/conf.json", "object": "album_" + "a" * 32 + ".json", "pwd": "a" * 20})}]},
            INTERNAL)
    (store.root / ALBUM_HALTED).unlink()  # only the owner, by hand
    ex.guard._wall = lambda: T0 + 601
    robot.plain.clear()
    robot.files["/data/fileManage/conf.json"] = conf(CRUISE, PETGIF)
    assert check(ex, ctx) == 2


def test_an_index_that_does_not_open_with_its_pwd_halts(tmp_path):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM))
    robot.files["/data/fileManage/conf.json"] = b"\x00" * 64  # neither plain nor ECB under its pwd
    robot.plain.add("/data/fileManage/conf.json")
    assert check(ex, ctx) == 0 and store_halted(ex) and len(quarantined(store)) == 1


def test_an_unencrypted_file_is_saved_then_everything_halts(tmp_path):
    ex, robot, ctx, store = make(tmp_path, {**ALBUM, "/data/fileManage/" + CRUISE: JPEG})
    robot.plain.add("/data/fileManage/" + CRUISE)
    assert check(ex, ctx) == 1 and store_halted(ex) and CRUISE in store.album_halt_reason()  # saved as it came
    assert (tmp_path / "media" / "album" / "2026-12-07" / CRUISE).read_bytes() == JPEG  # perhaps the only copy
    assert [q.read_bytes() for q in quarantined(store)] == [JPEG] and uploads(store) == []
    assert [u["name"] for u in robot.uploads] == ["/data/fileManage/conf.json", "/data/fileManage/" + CRUISE]


def test_a_file_only_at_rest_encrypted_halts_even_when_ecb_passes_by_chance(tmp_path, monkeypatch):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM))
    robot.plain.add("/data/fileManage/" + CRUISE)  # the at-rest ciphertext, without the pwd layer
    real = album.ecb_decrypt
    monkeypatch.setattr(album, "ecb_decrypt", lambda d, p: b"garbage" if d == ALBUM["/data/fileManage/" + CRUISE]
                        else real(d, p))  # the 1-in-256 padding pass
    assert check(ex, ctx) == 1 and store_halted(ex)  # the one saved as it came
    assert (tmp_path / "media" / "album" / "2026-12-07" / CRUISE).read_bytes() == JPEG
    assert len(quarantined(store)) == 1


def test_halt_marker_write_failure_still_refuses_album_requests(tmp_path, monkeypatch):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM))
    robot.plain.add("/data/fileManage/conf.json")
    real = store.write_atomic
    monkeypatch.setattr(store, "write_atomic", lambda n, d: (_ for _ in ()).throw(OSError("full")) if n == ALBUM_HALTED
                        else real(n, d))
    assert check(ex, ctx) == 0 and not (store.root / ALBUM_HALTED).exists() and store_halted(ex)
    robot.calls.clear()
    assert check(ex, ctx, force=True) == 0 and robot.calls == []


def test_a_state_file_that_does_not_parse_stays_halted_after_restart(tmp_path):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM))
    (store.root / album.STATE).write_text("{not json")
    again = album.AlbumExport(robot, ex.guard, store, tmp_path / "media", IV_HEX, connected_at=lambda: 0.0)
    again.sink = ex.sink
    assert check(again, ctx, force=True) == 0 and robot.calls == [] and "does not parse" in again.error
    again._write_state()
    assert (store.root / album.STATE).read_text() == "{not json"  # never healed by a write


def test_nothing_album_related_is_sent_before_the_pwd_canary(tmp_path):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM), proven=False)
    assert check(ex, ctx) == 0 and check(ex, ctx, force=True) == 0 and robot.calls == []
    assert "canary" in ex.error and ex.status()["pwd_proven"] is False
    store.prove_pwd()
    assert check(ex, ctx) == 2


@pytest.mark.parametrize("content", ["plain", "ecb", "unknown"])
def test_leftover_uploads_are_kept_and_plain_or_unopenable_ones_halt(tmp_path, content):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM))
    obj = "album_" + "f" * 32 + ".jpg"
    late = store.resolve_upload("camera/" + obj)
    late.parent.mkdir(parents=True)
    pwd = "a1B2c3D4e5F6g7H8"
    late.write_bytes({"plain": JPEG, "ecb": robot_ecb(JPEG, pwd), "unknown": b"\x00" * 32}[content])
    if content == "ecb":
        store.upload_pwd_set(obj, pwd)
    late.with_name(obj + ".part").write_bytes(b"half")  # an upload in progress: never touched
    n = check(ex, ctx)
    assert [q.name.split("_", 1)[1] for q in quarantined(store)] == [obj]  # kept
    assert late.with_name(obj + ".part").read_bytes() == b"half"
    if content == "ecb":
        assert n == 2 and not store_halted(ex)
    else:
        assert n == 0 and store_halted(ex) and robot.calls == []


def test_the_key_exchange_is_bounded_and_its_reply_reused(tmp_path):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM))
    robot.key_reply = base64.b64encode(b"\x01" * 256).decode()  # does not decrypt with our key
    assert check(ex, ctx) == 0 and "does not decrypt" in ex.error
    assert (store.root / album.KEY_REPLY).read_bytes() == b"\x01" * 256  # stored before the decrypt
    assert stat.S_IMODE(os.stat(store.root / album.KEY_REPLY).st_mode) == 0o600
    for day in (1, 2, 3):  # later passes: the stored reply again, never a new 14/1
        ex.guard._wall = lambda: T0 + day * 86400
        check(ex, ctx, force=True)
    assert sum(1 for m, p in robot.calls if m == "action" and p["siid"] == 14) == 1
    assert len(quarantined(store)) >= 1 and uploads(store) == []


def test_a_decrypted_key_of_the_wrong_length_is_refused(tmp_path):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM), key="short")
    assert check(ex, ctx) == 0 and "16 printable" in ex.error and not (store.root / album.FILE_KEY).exists()


def test_a_file_failing_three_passes_is_parked_until_used_changes(tmp_path):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM))
    robot.skip.add("/data/fileManage/" + CRUISE)
    for i in range(3):
        ex.guard._wall = lambda: T0 + i * 86400
        check(ex, ctx, force=True)
    assert ex.fails[CRUISE] == 3
    ex.guard._wall = lambda: T0 + 4 * 86400
    robot.uploads.clear()
    check(ex, ctx, force=True)
    # parked: not asked; the GIF behind it gets its turn
    assert [u["name"] for u in robot.uploads] == ["/data/fileManage/conf.json", "/data/fileManage/" + PETGIF]
    assert ex.parked == 1 and ex.done_used == robot.used  # parked files do not hold the pass open
    robot.calls.clear()
    assert check(ex, ctx) == 0 and [m for m, _ in robot.calls] == ["get_file_memory"]
    robot.used += 1  # the album changed: its turn again
    robot.skip.clear()
    ex.guard._wall = lambda: T0 + 5 * 86400
    assert check(ex, ctx) == 1 and ex.fails == {}


def test_backoff_after_failed_checks(tmp_path):
    ex, *_ = make(tmp_path, dict(ALBUM))
    t = [0.0]
    ex._mono = lambda: t[0]
    gaps = []
    for _ in range(7):
        ex._schedule(True)
        gaps.append(ex._next / 60)
    assert gaps == [15, 30, 60, 120, 240, 360, 360]
    ex._schedule(False)
    assert ex._next == album.CHECK_EVERY and ex._streak == 0


def test_cap_per_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(album, "CAP", 1)
    ex, robot, ctx, _ = make(tmp_path, dict(ALBUM))
    assert check(ex, ctx) == 1 and ex.done_used is None  # more to do: the next check runs a pass again


def test_debug_route(tmp_path):
    ex, robot, ctx, _ = make(tmp_path, dict(ALBUM))
    handler, cls = ex.routes[("POST", "/debug/album")]
    assert cls == "ingress"
    assert asyncio.run(handler(ctx, None, {"x": 1}))[0] == 400
    ctx.cache[(2, 1)] = (1, 0)  # cleaning
    assert asyncio.run(handler(ctx, None, {}))[0] == 409 and robot.calls == []
    ctx.cache[(2, 1)] = (13, 0)
    status, body, _ = asyncio.run(handler(ctx, None, {}))
    assert status == 200 and body["exported"] == 2 and body["status"]["used"] == robot.used
    ex.sink = None
    assert asyncio.run(handler(ctx, None, {}))[0] == 503


def test_option_default_and_type(tmp_path):
    from test_config import REQUIRED, write

    from mova_local.config import ConfigError, load
    assert load(write(tmp_path, REQUIRED)).album_export is False
    assert load(write(tmp_path, {**REQUIRED, "album_export": True})).album_export is True
    with pytest.raises(ConfigError):
        load(write(tmp_path, {**REQUIRED, "album_export": "yes"}))


def test_halt_falls_back_to_the_state_file_and_survives_a_restart(tmp_path, monkeypatch):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM))
    check(ex, ctx)
    real = store.write_atomic
    monkeypatch.setattr(store, "write_atomic", lambda n, d: (_ for _ in ()).throw(OSError("ro")) if n == ALBUM_HALTED
                        else real(n, d))
    store.halt_album("test reason")
    assert not (store.root / ALBUM_HALTED).exists()
    assert json.loads((store.root / album.STATE).read_text())["halted"] == "test reason"
    ex._write_state()  # the album's own writes keep it
    restarted = Store(store.root)
    restarted.album_enabled, restarted.firmware = True, lambda: FW
    assert restarted.album_halt_reason() == "test reason"
    monkeypatch.setattr(store, "write_atomic", lambda n, d: (_ for _ in ()).throw(OSError("ro")))
    (store.root / album.STATE).unlink()
    store._album_halted = False
    store.halt_album("nowhere")  # both paths fail: refused in memory, until restart
    assert store.album_halted() and not Store(store.root).album_halted()


def test_a_throttled_index_counts_as_a_failed_check(tmp_path, monkeypatch):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM))
    check(ex, ctx)
    robot.used += 1  # changed: a pass, but conf.json was asked less than 10 min ago
    monkeypatch.setattr(album.photo_export, "TICK", 0)
    t = [1000.0]
    ex._mono = lambda: t[0]

    async def one_check():
        task = asyncio.create_task(ex.run(ctx))
        for _ in range(10000):
            if ex._streak:
                break
            await asyncio.sleep(0)
        task.cancel()
    asyncio.run(one_check())
    assert "10 min" in ex.error and ex._streak == 1 and ex._next == t[0] + album.CHECK_EVERY


def test_a_passing_openssl_failure_is_retried_from_quarantine(tmp_path, monkeypatch):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM))
    real, calls = album.ecb_decrypt, []

    def flaky(data, pwd):  # the 2nd ECB step (the first file, after conf.json): openssl did not run
        calls.append(1)
        if len(calls) == 2:
            raise album.OpensslUnavailable("openssl enc did not run")
        return real(data, pwd)
    monkeypatch.setattr(album, "ecb_decrypt", flaky)
    assert check(ex, ctx) == 0 and "did not run" in ex.error and not store_halted(ex)
    assert len(quarantined(store)) == 1  # kept, its pwd too
    ex.guard._wall = lambda: T0 + 601
    robot.uploads.clear()
    assert check(ex, ctx, force=True) == 2
    assert [u["name"] for u in robot.uploads] == ["/data/fileManage/conf.json", "/data/fileManage/" + PETGIF]
    assert quarantined(store) == [] and store.read_json("secrets/upload_pwds.json") == {}


def test_after_robot_offline_the_pwd_stays_for_a_late_arrival(tmp_path):
    from mova_local.broker import RobotOffline
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM))
    real = robot.call

    async def drop(method, params, timeout, origin=INTERNAL):
        if method == "action" and params.get("siid") == 4 and "conf.json" not in params["in"][0]["value"]:
            await real(method, params, timeout, origin)  # published, then the link drops
            raise RobotOffline("robot connection changed")
        return await real(method, params, timeout, origin)
    robot.call = drop
    check(ex, ctx)
    assert "RobotOffline" in ex.error and not store_halted(ex)
    obj = robot.uploads[-1]["object"]
    assert store.upload_pwd(obj) == robot.uploads[-1]["pwd"]


def test_a_late_index_is_never_reused(tmp_path):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM))
    obj, pwd = "album_" + "e" * 32 + ".json", "a1B2c3D4e5F6g7H8"
    late = store.resolve_upload("camera/" + obj)
    late.parent.mkdir(parents=True)
    late.write_bytes(robot_ecb(conf(CRUISE), pwd))  # an old index: opens with its pwd
    store.upload_pwd_set(obj, pwd, "/data/fileManage/conf.json")
    assert check(ex, ctx) == 2 and not store_halted(ex)
    assert robot.uploads[0]["name"] == "/data/fileManage/conf.json"  # a fresh index request
    assert len(quarantined(store)) == 1 and store.upload_pwd(obj) is None


# ---- the photo canary: a Take photo file proves the pwd branch before anything else is asked ----

TAKEN = "/data/image/upload/20261208071009207.jpg"  # the live reply path (08/12 07:10)
SNAP = "20261208071009207.jpg"
CANARY = "/data/fileManage/" + SNAP
AT_REST = robot_cbc(JPEG, FILE_KEY) if album.openssl_path() else b""


def canary(tmp_path, content=AT_REST, after=album.CANARY_AFTER + 1, **kw):
    files = {CANARY: content, "/data/fileManage/conf.json": conf(SNAP, CRUISE),
             "/data/fileManage/" + CRUISE: ALBUM["/data/fileManage/" + CRUISE]}
    ex, robot, ctx, store = make(tmp_path, files, proven=False, **kw)
    ex.photo_taken(TAKEN)  # takephoto.py after code 0
    ex._clock = lambda: T0 + after
    return ex, robot, ctx, store


def sent_canary(robot):
    """The exact 4/6 the robot got for the canary (after the guard)."""
    body = robot.uploads[0]
    assert body["name"] == CANARY and ALBUM_PWD.fullmatch(body["pwd"]) and album.ALBUM_OBJECT.fullmatch(body["object"])
    assert robot.calls[0] == ("action", {"siid": 4, "aiid": 6, "in": [{"piid": 10, "value": json.dumps(
        {"name": CANARY, "object": body["object"], "pwd": body["pwd"]}, separators=(",", ":"))}]})
    return body


def test_photo_canary_at_rest_proves_then_saves_with_the_file_key(tmp_path):
    ex, robot, ctx, store = canary(tmp_path)
    assert store.photo_canary()["name"] == CANARY and not store.pwd_proven()
    assert check(ex, ctx) == 1 and ex.error is None
    sent_canary(robot)
    assert [c[1]["siid"] for c in robot.calls] == [4, 14]  # the 4/6, then (now allowed) 14/1
    assert store.pwd_proven() and not store.album_halted() and not store.canary_failed()
    saved = tmp_path / "media" / "album" / "2026-12-08" / SNAP
    assert saved.read_bytes() == JPEG and json.loads(saved.with_suffix(".json").read_text())["module"] == "take_photo"
    assert ex.sink.last[0] == JPEG and ex.sink.events[-1]["event_type"] == "album"
    rec = ex.status()["photo_canary"]
    assert rec["result"] == "proven; saved" and rec["sent"] == T0 + album.CANARY_AFTER + 1
    assert uploads(store) == [] and quarantined(store) == [] and store._pwds() == {}
    assert check(ex, ctx) == 1  # the normal loop: conf.json, then only the file not exported yet
    assert [u["name"] for u in robot.uploads] == [CANARY, "/data/fileManage/conf.json", "/data/fileManage/" + CRUISE]


def test_photo_canary_not_yet_encrypted_at_rest_proves_without_the_file_key(tmp_path):
    ex, robot, ctx, store = canary(tmp_path, JPEG)
    assert check(ex, ctx) == 1 and store.pwd_proven() and [c[1]["siid"] for c in robot.calls] == [4]
    assert (tmp_path / "media" / "album" / "2026-12-08" / SNAP).read_bytes() == JPEG


def test_photo_canary_waits_for_the_robot_to_store_the_photo(tmp_path):
    ex, robot, ctx, store = canary(tmp_path, after=5)
    assert check(ex, ctx) == 0 and robot.calls == [] and ex._due == album.CANARY_AFTER - 5
    ex._clock = lambda: T0 + album.CANARY_AFTER
    assert check(ex, ctx) == 1 and store.pwd_proven()


@pytest.mark.parametrize("arrival", ["jpeg", "bad padding", "chance padding"])
def test_photo_canary_without_the_pwd_branch_fails_closed(tmp_path, monkeypatch, arrival):
    content = {"jpeg": JPEG, "bad padding": b"\x01" * 33, "chance padding": AT_REST}[arrival]
    ex, robot, ctx, store = canary(tmp_path, content)
    robot.plain.add(CANARY)  # sent as it is on the robot
    if arrival == "chance padding":  # valid padding by chance, not one full block
        real = album.ecb_decrypt
        monkeypatch.setattr(album, "ecb_decrypt", lambda d, p: d[:-5] if d == AT_REST else real(d, p))
    assert check(ex, ctx) == 0
    assert store.canary_failed() and store.album_halted() and not store.pwd_proven()
    assert [c[1]["siid"] for c in robot.calls] == [4]  # never 14/1, never conf.json
    assert [q.read_bytes() for q in quarantined(store)] == [content] and uploads(store) == []
    assert store.photo_canary()["result"].startswith("not proven")
    saved = tmp_path / "media" / "album" / "2026-12-08" / SNAP
    assert saved.is_file() == (arrival == "jpeg")  # a plain photo is saved as it came (perhaps the only copy)
    robot.calls.clear()
    assert check(ex, ctx, force=True) == 0 and robot.calls == []


def test_photo_canary_proven_but_the_file_key_does_not_open_it(tmp_path):
    ex, robot, ctx, store = canary(tmp_path, key="Zz9Yy8Xx7Ww6Vv5U")
    assert check(ex, ctx) == 0 and store.pwd_proven() and not store.album_halted()
    assert store.photo_canary()["result"].startswith("proven; file not saved")
    assert len(quarantined(store)) == 1 and store.quarantined_upload(CANARY) is not None  # one retry from it later


def test_photo_canary_is_asked_once_ever(tmp_path):
    ex, robot, ctx, store = canary(tmp_path)
    robot.skip.add(CANARY)  # no upload comes
    assert check(ex, ctx) == 0 and "no upload arrived" in store.photo_canary()["result"]
    assert check(ex, ctx, force=True) == 0 and len(robot.uploads) == 1  # sent once: not again
    guard = Guard(store, wall=lambda: T0 + 100)  # a restart
    again = album.AlbumExport(robot, guard, store, tmp_path / "media", IV_HEX, connected_at=lambda: 0.0,
                              clock=lambda: T0 + 100)
    again.sink = ex.sink
    assert check(again, ctx) == 0 and len(robot.uploads) == 1
    store.upload_pwd_drop(robot.uploads[0]["object"])  # as a day later
    store.photo_canary_update(sent=None)  # even a record reset by hand: the guard's log says no
    assert check(again, ctx) == 0 and len(robot.uploads) == 1 and "once ever" in again.error
    assert store.photo_canary()["sent"] is None and store.photo_canary()["result"].startswith("not sent")


def test_photo_canary_refused_by_the_guard_is_not_marked_sent(tmp_path):
    ex, robot, ctx, store = canary(tmp_path)
    store.firmware = lambda: "4.4.0"  # issued on another firmware
    assert check(ex, ctx) == 0 and robot.calls == [] and "not sent" in ex.error
    assert store.photo_canary()["sent"] is None and store._pwds() == {}


def test_photo_canary_waits_while_an_obstacle_canary_is_in_flight(tmp_path):
    ex, robot, ctx, store = canary(tmp_path)
    store.upload_pwd_set("aiimg_1.jpg", "a1B2c3D4e5F6g7H8", "/data/record/ai_image/1.jpg")
    assert check(ex, ctx) == 0 and robot.calls == [] and "in flight" in ex.error


def test_photo_canary_from_the_debug_route(tmp_path):
    ex, robot, ctx, store = canary(tmp_path)
    handler, _ = ex.routes[("POST", "/debug/album")]
    status, body, _ = asyncio.run(handler(ctx, None, {}))
    assert status == 200 and body["exported"] == 1 and body["status"]["photo_canary"]["result"] == "proven; saved"


def test_no_photo_canary_once_proven(tmp_path):
    ex, robot, ctx, store = make(tmp_path, dict(ALBUM))
    ex.photo_taken(TAKEN)
    assert store.photo_canary() is None and ex._next <= ex._mono() + 60
