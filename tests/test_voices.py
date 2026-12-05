"""EXTRAS slice 3: voice packs (§5): catalogue, robot-facing file route, install through 7.4, and the select (§4.4)."""
import asyncio
import hashlib
import json
import logging
from types import SimpleNamespace

import pytest
from conftest import DID, http_request
from test_cloud_api import app_ctx, ctrl, reply, run
from test_discovery import BASE, ha_ctx

from mova_local import discovery, voices
from mova_local.store import Store
from mova_local.uploads import Uploads, serve

PACK = b"synthetic voice pack"  # EXTRAS §12 slice 3 vector
MD5 = "b224245b1c6f21346bb1b08fd64b9a0f"
CHANGE = '{"id":"TEST1","url":"http://ha.example.test:19980/voice/TEST1.pack","md5":"b224245b1c6f21346bb1b08fd64b9a0f","size":20}'
CFG = SimpleNamespace(advertise_host="ha.example.test", upload_http_port=19980)
DEVICE = "192.0.2.7"


def voice(id, md5=MD5, size=len(PACK), name="Test voice"):
    return {"id": id, "name": {"default": name, "fr": "autre"}, "md5sum": md5, "size": size, "url": "ignored"}


def write_catalogue(folder, *entries, raw=None):
    (folder / "catalog.json").write_text(raw if raw is not None else json.dumps({"code": 0, "data": {"voices": list(entries)}}))


@pytest.fixture
def pack(voice_folder):
    """TEST1.pack with the spec's 20 bytes and a catalogue entry for it."""
    (voice_folder / "TEST1.pack").write_bytes(PACK)
    write_catalogue(voice_folder, voice("TEST1"))
    return voice_folder


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(discovery, "TICK", 0.05)
    monkeypatch.setattr(voices, "FIRST_READ", 0.05)
    monkeypatch.setattr(voices, "READ_EVERY", 0.05)
    monkeypatch.setattr(voices, "INSTALL_WAIT", 0.5)


def test_spec_vector_md5():
    assert hashlib.md5(PACK).hexdigest() == MD5 and len(PACK) == 20


# catalogue (§5.2)

def test_options_list_only_valid_keys_with_a_file(voice_folder, tmp_path):
    for key in ("TEST1", "NONAME", "BADMD5", "ZERO", "BOOL", "DUP", "OUT", "LINK", "a b"):
        (voice_folder / f"{key}.pack").write_bytes(PACK)
    outside = tmp_path / "outside.pack"
    outside.write_bytes(PACK)
    (voice_folder / "OUT.pack").unlink()
    (voice_folder / "OUT.pack").symlink_to(outside)  # a symlink out of the folder is never listed
    (voice_folder / "LINK.pack").unlink()
    (voice_folder / "LINK.pack").symlink_to(voice_folder / "TEST1.pack")  # inside the folder: allowed
    write_catalogue(voice_folder,
                    voice("TEST1", name="  Test voice  "), voice("NOFILE"), voice("../TEST1"), voice("a b"), voice(""),
                    voice("BADMD5", md5="z" * 32), voice("ZERO", size=0), voice("BOOL", size=True),
                    voice("DUP"), voice("dup", name="second spelling"), voice("OUT"), voice("LINK", md5=MD5.upper()),
                    {"id": "NONAME", "md5sum": MD5, "size": 20}, "not an object", 7)
    assert [(e["key"], e["label"]) for e in voices.catalogue()] == [
        ("TEST1", "TEST1 Test voice"), ("DUP", "DUP Test voice"), ("LINK", "LINK Test voice"), ("NONAME", "NONAME")]


@pytest.mark.parametrize("raw", [None, "", "not json", "[]", '{"code":0}', '{"data":[]}', '{"data":{"voices":{}}}',
                                 '{"data":{"voices":null}}', "[" * 100000])
def test_missing_or_odd_catalogue_gives_no_options(voice_folder, raw):
    (voice_folder / "TEST1.pack").write_bytes(PACK)
    if raw is not None:
        write_catalogue(voice_folder, raw=raw)
    assert voices.catalogue() == []


# file route (§5.1, §2.2)

class _Get:
    def __init__(self, path, peer=DEVICE, method="GET"):
        self.method, self.path, self.peer = method, path, peer


def test_route_refuses_other_peers_and_needs_device_ip(pack, tmp_path, caplog):
    async def go():
        u = Uploads(Store(tmp_path), DEVICE)
        for peer in ("192.0.2.8", "::ffff:192.0.2.8", None):
            for method in ("GET", "HEAD"):
                assert (await u.handle(_Get("/voice/TEST1.pack", peer, method)))[0] == 403
        assert (await Uploads(Store(tmp_path), "not-an-ip").handle(_Get("/voice/TEST1.pack")))[0] == 403
        off = Uploads(Store(tmp_path))
        for peer in (DEVICE, "127.0.0.1"):
            assert (await off.handle(_Get("/voice/TEST1.pack", peer)))[0] == 403
        assert (await off.handle(_Get("/upload/x")))[0] == 200  # the generic probe answer is unchanged
    with caplog.at_level("WARNING", logger="mova_local.uploads"):
        run(go())
    assert sum("voice pack files are not served" in r.getMessage() for r in caplog.records) == 1


BAD_NAMES = ["../outside.pack", "..%2foutside.pack", "%2e%2e/TEST1.pack", "sub%2fTEST1.pack", "sub/TEST1.pack",
             "TEST1.txt", "TEST1", "catalog.json", "", "/TEST1.pack", "TEST1.pack/", "MISSING.pack", "OUT.pack",
             "LOOP.pack", "A" * 65 + ".pack"]


@pytest.fixture
def traps(pack):
    """Real files behind every bad name, so only the check under test can refuse them."""
    outside = pack.parent / "outside.pack"  # what ../outside.pack would reach
    outside.write_bytes(b"secret")
    (pack / "OUT.pack").symlink_to(outside)
    (pack / "LOOP.pack").symlink_to(pack / "LOOP.pack")
    (pack / "sub").mkdir()
    (pack / "sub" / "TEST1.pack").write_bytes(PACK)
    (pack / "TEST1.txt").write_bytes(PACK)
    (pack / "TEST1").write_bytes(PACK)
    return pack


@pytest.mark.parametrize("name", BAD_NAMES)
def test_pack_file_refuses_bad_names_traversal_and_symlinks(traps, name):
    assert voices.pack_file(name) is None
    assert voices.pack_file("TEST1.pack") == (traps / "TEST1.pack").resolve()


@pytest.mark.parametrize("path", ["/voice/" + n for n in BAD_NAMES] + ["/voice"])
def test_route_refuses_bad_names_traversal_and_symlinks(traps, tmp_path, path):
    async def go():
        for method in ("GET", "HEAD"):
            status, body, _ = await Uploads(Store(tmp_path), DEVICE).handle(_Get(path, method=method))
            assert status == 404 and body != "ok"
    run(go())


def test_route_serves_the_device_with_content_length(pack, tmp_path, caplog):
    big = bytes(range(256)) * 600  # several 64 KiB pieces
    (pack / "BIG.pack").write_bytes(big)
    write_catalogue(pack, voice("TEST1"), voice("BIG", hashlib.md5(big).hexdigest(), len(big)))

    async def go():
        server = await serve("127.0.0.1", 0, Uploads(Store(tmp_path), "127.0.0.1"))
        try:
            port = server.sockets[0].getsockname()[1]
            status, headers, body = await http_request(port, "GET", "/voice/TEST1.pack", tls=False)
            assert (status, body) == (200, PACK)
            assert headers["content-length"] == "20" and headers["content-type"] == "application/octet-stream"
            status, headers, body = await http_request(port, "GET", "/voice/BIG.pack?x=1", tls=False)
            assert (status, headers["content-length"], body) == (200, str(len(big)), big)
            status, headers, body = await http_request(port, "HEAD", "/voice/TEST1.pack", tls=False)
            assert (status, headers["content-length"], body) == (200, "20", b"")
            for path in ("/voice/x", "/voice/../x.pack"):  # never the generic 200 "ok"
                assert (await http_request(port, "GET", path, tls=False))[0] == 404
        finally:
            from mova_local import httpd
            await httpd.stop(server)
    with caplog.at_level("INFO"):
        run(go())
    assert "voice pack TEST1.pack served (20 bytes)" in caplog.text and "127.0.0.1" not in caplog.text


@pytest.mark.parametrize("name, data", [("UNLISTED.pack", PACK), ("TEST1.pack", PACK[:-1] + b"X"),
                                        ("TEST1.pack", PACK + b"!")])
def test_route_serves_only_packs_that_match_the_catalogue(pack, tmp_path, name, data):
    (pack / name).write_bytes(data)

    async def go():
        for method in ("GET", "HEAD"):
            assert (await Uploads(Store(tmp_path), DEVICE).handle(_Get(f"/voice/{name}", method=method)))[0] == 404
        (pack / "catalog.json").unlink()
        assert (await Uploads(Store(tmp_path), DEVICE).handle(_Get("/voice/TEST1.pack")))[0] == 404
    run(go())


# install (§5.2)

async def install(app, option="TEST1 Test voice", state=6):
    app.robot.cache[(2, 1)] = (state, 0)
    v = voices.Voices(app.robot, CFG)
    return v, asyncio.create_task(v.install(option))


async def answer_state(c, value=6, code=0):
    """The fresh 2.1 read right before the 7.4 write."""
    cmd = await ctrl(c)
    assert cmd["method"] == "get_properties" and cmd["params"] == [{"did": DID, "siid": 2, "piid": 1}]
    await reply(c, cmd["id"], [{"siid": 2, "piid": 1, "code": code, **({"value": value} if code == 0 else {})}])


async def expect_change(c):
    await answer_state(c)
    cmd = await ctrl(c)
    assert cmd["method"] == "set_properties" and cmd["params"] == [{"did": DID, "siid": 7, "piid": 4, "value": CHANGE}]
    await reply(c, cmd["id"], [{"siid": 7, "piid": 4, "code": 0}])


async def read_back(c, active, status=1):
    cmd = await ctrl(c)
    assert cmd["method"] == "get_properties" and [(i["siid"], i["piid"]) for i in cmd["params"]] == [(7, 2), (7, 3)]
    await reply(c, cmd["id"], [{"siid": 7, "piid": 2, "code": 0, "value": active},
                               {"siid": 7, "piid": 3, "code": 0, "value": status}])


def test_install_writes_the_exact_value_and_succeeds(pack, tls_files, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)

    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, _, _):
            _, task = await install(app)
            await expect_change(c)
            await read_back(c, "FR", 1)
            await read_back(c, "test1", 2)  # compared upper-case
            await task
            await c.nothing()
    run(go())
    assert "voice pack TEST1 installed" in caplog.text and "change status 2" in caplog.text
    assert "ha.example.test" not in caplog.text and MD5 not in caplog.text  # the 7.4 value is never logged


def test_install_gives_up_after_the_wait(pack, tls_files, tmp_path, caplog):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, _, _):
            app.robot.cache[(7, 2)] = ("FR", 0)
            _, task = await install(app)
            await expect_change(c)
            while not task.done():
                try:
                    cmd = await ctrl(c, 0.3)
                except TimeoutError:
                    break
                await reply(c, cmd["id"], [{"siid": 7, "piid": 2, "code": 0, "value": "FR"},
                                           {"siid": 7, "piid": 3, "code": 0, "value": {"odd": 1}}])
            await task
    with caplog.at_level("INFO", logger="mova_local.voices"):
        run(go())
    assert "voice pack TEST1: not active after" in caplog.text and "change status dict" in caplog.text


@pytest.mark.parametrize("state", [None, 1, 9, 21, 22, "6"])
def test_install_not_docked_writes_nothing(pack, tls_files, tmp_path, state):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, _, _):
            _, task = await install(app, state=state)
            if state is None:
                del app.robot.cache[(2, 1)]
            await task
            await c.nothing(0.3)
    run(go())


@pytest.mark.parametrize("data, entry", [
    (PACK[:-1] + b"X", voice("TEST1")),  # same size, other MD5
    (PACK + b"!", voice("TEST1")), (b"", voice("TEST1")),
    (PACK, voice("TEST1", size=21)),  # right MD5, wrong catalogue size
])
def test_install_md5_or_size_mismatch_writes_nothing(pack, tls_files, tmp_path, data, entry, caplog):
    (pack / "TEST1.pack").write_bytes(data)
    write_catalogue(pack, entry)

    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, _, _):
            await (await install(app))[1]
            await c.nothing(0.3)
    run(go())
    assert "voice pack TEST1: file size or MD5 differs" in caplog.text


@pytest.mark.parametrize("option", ["TEST1", "NOPE x", "", "TEST1 Test voice "])
def test_install_unknown_option_writes_nothing(pack, tls_files, tmp_path, option):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, _, _):
            await (await install(app, option))[1]
            await c.nothing(0.3)
    run(go())


def test_install_missing_catalogue_writes_nothing(pack, tls_files, tmp_path):
    (pack / "catalog.json").unlink()

    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, _, _):
            await (await install(app))[1]
            await c.nothing(0.3)
    run(go())


@pytest.mark.parametrize("value, code", [(5, 0), (9, 0), (None, -1)], ids=["returning", "washing", "read-failed"])
def test_install_robot_left_the_dock_while_hashing(pack, tls_files, tmp_path, value, code):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, _, _):
            _, task = await install(app)  # the cache still says docked: the fresh 2.1 read decides
            await answer_state(c, value, code)
            await task
            await c.nothing(0.3)
    run(go())


def test_route_serves_the_checked_file_even_if_swapped_after_the_check(pack, tmp_path, monkeypatch):
    outside = pack.parent / "outside-secret.pack"
    outside.write_bytes(b"outside secret bytes")  # same 20 bytes length as PACK
    real, swapped = hashlib.file_digest, []

    def swap(f, digest):  # the pack becomes a symlink out of the folder while it is being hashed
        if not swapped:
            (pack / "TEST1.pack").unlink()
            (pack / "TEST1.pack").symlink_to(outside)
            swapped.append(1)
        return real(f, digest)
    monkeypatch.setattr(hashlib, "file_digest", swap)

    async def go():
        server = await serve("127.0.0.1", 0, Uploads(Store(tmp_path), "127.0.0.1"))
        try:
            port = server.sockets[0].getsockname()[1]
            status, headers, body = await http_request(port, "GET", "/voice/TEST1.pack", tls=False)
            assert swapped and (status, headers["content-length"], body) == (200, "20", PACK)
        finally:
            from mova_local import httpd
            await httpd.stop(server)
    run(go())


def test_open_pack_refuses_a_directory_swapped_in_after_the_name_check(pack, monkeypatch):
    (pack / "TEST1.pack").unlink()
    (pack / "TEST1.pack").mkdir()
    monkeypatch.setattr(voices, "pack_file", lambda name: pack / name)  # the name check passed before the swap
    assert voices.open_pack({"key": "TEST1", "md5": MD5, "size": len(PACK)}) is None  # no raise, no fd left


def test_route_refuses_a_pack_that_is_a_symlink_inside_the_folder(pack, tmp_path):
    (pack / "REAL.bin").write_bytes(PACK)
    (pack / "TEST1.pack").unlink()
    (pack / "TEST1.pack").symlink_to(pack / "REAL.bin")  # stays in the folder, so pack_file() accepts it

    async def go():
        assert voices.pack_file("TEST1.pack") is not None
        assert (await Uploads(Store(tmp_path), DEVICE).handle(_Get("/voice/TEST1.pack")))[0] == 404
        (pack / "TEST1.pack").unlink()
        (pack / "TEST1.pack").write_bytes(PACK)  # positive control: the plain file is served
        status, stream, _ = await Uploads(Store(tmp_path), DEVICE).handle(_Get("/voice/TEST1.pack"))
        assert status == 200 and b"".join([p async for p in stream]) == PACK
        await stream.aclose()
    run(go())


def test_one_install_at_a_time(pack, tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, _, _):
            v, task = await install(app)
            await expect_change(c)
            await v.install("TEST1 Test voice")  # ignored at once while the first runs
            await read_back(c, "TEST1")
            await task
            await c.nothing()
    run(go())


def test_robot_refusal_stops_the_install(pack, tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, _, _):
            _, task = await install(app)
            await answer_state(c)
            cmd = await ctrl(c)
            await reply(c, cmd["id"], [{"siid": 7, "piid": 4, "code": -1}])
            await task
            await c.nothing(0.3)  # no read-back
    run(go())


# select (§4.4, §4.6)

SELECT_CFG = f"homeassistant/select/mova_local_{DID}_voice_pack/config"
SET, STATE = f"{BASE}/select/voice_pack/set", f"{BASE}/select/voice_pack/state"


def test_no_select_without_a_catalogue(tls_files, tmp_path):
    async def go():
        async with ha_ctx(tls_files, tmp_path) as (ha, (app, c, aport, bport)):
            await ha.until(lambda: ha.retained.get(f"{BASE}/availability") == b"online")
            app.robot.cache[(7, 2)] = ("TEST1", 0)
            await asyncio.sleep(0.2)
            assert not [t for t in ha.retained if "/select/" in t]
            assert len(ha.subs) == 1  # no select subscription
            ha.send(SET, b"TEST1 Test voice")
            await c.nothing(0.3)
    run(go())


def test_select_config_state_and_command(pack, tls_files, tmp_path):
    async def go():
        async with ha_ctx(tls_files, tmp_path, device_name="MOVA V50", advertise_host="ha.example.test") as (
                ha, (app, c, aport, bport)):
            await ha.until(lambda: SELECT_CFG in ha.retained and len(ha.subs) == 2)
            config = json.loads(ha.retained[SELECT_CFG])
            assert config["default_entity_id"] == "select.mova_v50_voice_pack"
            assert config["unique_id"] == f"mova_local_{DID}_voice_pack" and config["options"] == ["TEST1 Test voice"]
            assert (config["command_topic"], config["state_topic"]) == (SET, STATE)
            assert config["availability_topic"] == f"{BASE}/availability"
            assert ha.subs[1].topics == ((SET, 0),)
            assert STATE not in ha.retained  # 7.2 unknown: no state
            app.robot.cache[(7, 2)] = ("FR", 0)
            await ha.until(lambda: ha.retained.get(STATE) == b"None")
            app.robot.cache[(7, 2)] = ("test1", 0)
            await ha.until(lambda: ha.retained.get(STATE) == b"TEST1 Test voice")
            app.robot.cache[(2, 1)] = (6, 0)
            ha.send(SET, b"TEST1 Test voice", retain=True)  # replayed by the broker: never a robot command
            ha.send(SET, b"\xff")
            await c.nothing(0.3)
            app.robot.cache[(7, 2)] = ("FR", 0)
            await ha.until(lambda: ha.retained.get(STATE) == b"None")
            ha.send(SET, b"TEST1 Test voice")
            await answer_state(c)
            cmd = await ctrl(c)
            assert cmd["method"] == "set_properties" and cmd["params"][0]["value"] == (
                CHANGE.replace(":19980/", ":0/"))  # app_ctx sets upload_http_port 0
            await reply(c, cmd["id"], [{"siid": 7, "piid": 4, "code": 0}])
            await read_back(c, "TEST1")
            await ha.until(lambda: ha.retained.get(STATE) == b"TEST1 Test voice")
    run(go())
