"""PHASE2 §B3, §E F5: the map vault (copies of recovery uploads, pruning, the /mapvault/ route, backup wait).

Every list, archive and map id is built here by code. The robot is a fake that answers ctx.call.
"""
import asyncio
import os
import json

import pytest
from conftest import DID

from mova_local import mapvault
from mova_local.mapvault import BackupFailed, Vault
from mova_local.store import Store
from mova_local.uploads import Uploads

DEVICE = "192.0.2.7"
MAP_PREFIX = "/iot/tmp/000000/"
LIST_OBJ = f"ali_dreame//{DID}/8"
ARCHIVE_OBJ = f"ali_dreame//{DID}/10"


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 10))


def recovery_list(map_id=7, objname=ARCHIVE_OBJ, time_=100):
    return json.dumps([{"id": map_id, "info": [{"time": time_, "thb": "", "rismobj": "", "objname": objname,
                                                  "first": 2}]}]).encode()


def put(store, vault, obj, data, prefix=MAP_PREFIX):
    path = store.resolve_upload(obj)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    vault.on_upload(prefix, obj, path)
    return path


def files(store, map_id=7):
    d = store.root / "mapvault" / str(map_id)
    return sorted(p.name for p in d.iterdir()) if d.exists() else []


# ---- copies --------------------------------------------------------------------------------------------------

def test_list_then_archive_both_copied_and_archive_is_an_arrival(tmp_path):
    store = Store(tmp_path)
    v = Vault(store)
    put(store, v, LIST_OBJ, recovery_list())
    assert [e["kind"] for e in v.entries()] == ["list"] and v.arrivals == []
    put(store, v, ARCHIVE_OBJ, b"archive-1")
    kinds = sorted(e["kind"] for e in v.entries(7))
    assert kinds == ["archive", "list"]
    (seq, map_id, name, _), = v.arrivals
    assert map_id == 7 and (store.root / "mapvault/7" / name).read_bytes() == b"archive-1"
    assert len(name) == len("20261205T223500Z-0123abcd") and name[8] == "T" and name[15] == "Z"


def test_archive_before_its_list_is_found_when_the_list_lands(tmp_path):
    store = Store(tmp_path)
    v = Vault(store)
    put(store, v, ARCHIVE_OBJ, b"archive-1")
    assert v.arrivals == [] and files(store) == []
    put(store, v, LIST_OBJ, recovery_list())
    assert len(v.arrivals) == 1 and sorted(e["kind"] for e in v.entries()) == ["archive", "list"]


def test_never_overwritten_and_identical_content_kept_once(tmp_path):
    store = Store(tmp_path)
    v = Vault(store)
    put(store, v, LIST_OBJ, recovery_list())
    put(store, v, LIST_OBJ, recovery_list())  # same bytes: one copy
    assert len(files(store)) == 1
    first = files(store)[0]
    put(store, v, LIST_OBJ, recovery_list(time_=200))
    assert len(files(store)) == 2 and first in files(store)
    assert json.loads((store.root / "mapvault/7" / first).read_bytes())[0]["info"][0]["time"] == 100
    # the same archive uploaded again is a new arrival (a backup that changed nothing still proves itself)
    path = put(store, v, ARCHIVE_OBJ, b"same")
    os.utime(path, ns=(1, 1))  # a second upload of the same bytes: same name, new file time
    v.on_upload(MAP_PREFIX, ARCHIVE_OBJ, path)
    assert len(v.arrivals) == 2 and v.arrivals[0][2] == v.arrivals[1][2]
    assert len([e for e in v.entries(7) if e["kind"] == "archive"]) == 1


def test_list_with_two_maps_copied_to_each_map(tmp_path):
    store = Store(tmp_path)
    v = Vault(store)
    doc = json.dumps([{"id": 3, "info": []}, {"id": 4, "info": []}, {"id": "x", "info": []}]).encode()
    put(store, v, LIST_OBJ, doc)
    assert len(files(store, 3)) == 1 and len(files(store, 4)) == 1
    assert sorted(p.name for p in (store.root / "mapvault").iterdir()) == ["3", "4"]


@pytest.mark.parametrize("objname", ["../../etc/passwd", "/abs/path", "a/../../b", "", 5, "a b"])
def test_bad_objnames_are_skipped(tmp_path, objname):
    store = Store(tmp_path)
    v = Vault(store)
    put(store, v, LIST_OBJ, json.dumps([{"id": 7, "info": [{"objname": objname, "time": 1}]}]).encode())
    assert v.arrivals == [] and [e["kind"] for e in v.entries()] == ["list"]


def test_junk_uploads_never_raise(tmp_path):
    store = Store(tmp_path)
    v = Vault(store)
    for data in (b"", b"not json", b"{}", b"[1, 2]", b'[{"id": 7, "info": "x"}]'):
        put(store, v, LIST_OBJ, data)
    put(store, v, "camera/x.jpg", b"jpg", prefix="/upload/")
    assert v.arrivals == []


def test_restart_does_not_count_old_archives_as_new(tmp_path):
    store = Store(tmp_path)
    v = Vault(store)
    put(store, v, LIST_OBJ, recovery_list())
    put(store, v, ARCHIVE_OBJ, b"archive-1")
    again = Vault(store)  # add-on restart
    put(store, again, f"ali_dreame//{DID}/9", b"{}")  # any later upload runs the sync
    assert again.arrivals == []


def test_prune_keeps_newest_20_per_kind_and_every_kept_backup(tmp_path, monkeypatch):
    store = Store(tmp_path)
    t = [1_800_000_000]
    v = Vault(store, now=lambda: t[0])
    put(store, v, LIST_OBJ, recovery_list())
    names = []
    for i in range(25):
        t[0] += 1
        put(store, v, ARCHIVE_OBJ, f"archive-{i}".encode())
        names.append(v.arrivals[-1][2])
        if i == 0:
            v.pin(7, names[0], b'{"mapstr": []}')
    archives = [e["name"] for e in v.entries(7) if e["kind"] == "archive"]
    assert len(archives) == 21 and names[0] in archives and set(names[-20:]) <= set(archives)
    assert [e["kept"] for e in v.entries(7) if e["name"] == names[0]] == [True]
    assert (store.root / "mapvault/7" / (names[0] + ".saved9")).read_bytes() == b'{"mapstr": []}'
    assert [e["kind"] for e in v.entries(7)].count("list") == 1  # lists never push archives out


# ---- the /mapvault/ route --------------------------------------------------------------------------------------

class Req:
    def __init__(self, path, peer=DEVICE, method="GET", body=b""):
        self.method, self.path, self.peer, self.query, self._body = method, path, peer, "", body

    async def chunks(self, limit):
        yield self._body


async def body_of(resp):
    status, stream, headers = resp
    out = b"".join([p async for p in stream])
    await stream.aclose()
    return status, out, headers


def vault_with_archive(tmp_path, clock=None):
    store = Store(tmp_path)
    v = Vault(store, clock=clock) if clock else Vault(store)
    put(store, v, LIST_OBJ, recovery_list())
    put(store, v, ARCHIVE_OBJ, b"archive-bytes")
    return store, v, v.arrivals[-1][2]


def test_route_serves_only_issued_archives_to_device_ip(tmp_path):
    t = [0.0]
    store, v, name = vault_with_archive(tmp_path, clock=lambda: t[0])
    u = Uploads(store, DEVICE, vault=v)

    async def go():
        assert (await u.handle(Req(f"/mapvault/7-{name}")))[0] == 404  # not issued
        served = v.issue(7, name)
        assert served == f"7-{name}"
        status, data, headers = await body_of(await u.handle(Req(f"/mapvault/{served}")))
        assert status == 200 and data == b"archive-bytes" and headers["Content-Length"] == str(len(data))
        assert (await u.handle(Req(f"/mapvault/{served}", method="HEAD")))[0] == 200
        for peer in ("192.0.2.8", "127.0.0.1", None):
            assert (await u.handle(Req(f"/mapvault/{served}", peer=peer)))[0] == 403
        for bad in (f"/mapvault/{served}x", f"/mapvault/{name}", "/mapvault/", "/mapvault/../kv.json",
                    f"/mapvault/7/{name}"):
            assert (await u.handle(Req(bad)))[0] == 404
        assert (await Uploads(store, "", vault=v).handle(Req(f"/mapvault/{served}")))[0] == 403
        assert (await Uploads(store, DEVICE).handle(Req(f"/mapvault/{served}")))[0] == 404  # no vault wired
        t[0] += mapvault.ISSUE_TTL + 1
        assert (await u.handle(Req(f"/mapvault/{served}")))[0] == 404  # expired
        assert (await u.handle(Req("/upload/x")))[0] == 200  # the generic probe answer is unchanged
    run(go())


def test_only_existing_archives_can_be_issued(tmp_path):
    store, v, name = vault_with_archive(tmp_path)
    list_name = next(e["name"] for e in v.entries(7) if e["kind"] == "list")
    for map_id, n in ((7, list_name), (8, name), (7, "nope"), (7, "../x"), ("7", name), (True, name)):
        with pytest.raises(ValueError):
            v.issue(map_id, n)


def test_upload_put_feeds_the_vault_and_a_vault_error_never_fails_the_put(tmp_path):
    store = Store(tmp_path)
    v = Vault(store)

    async def go():
        u = Uploads(store, DEVICE, vault=v)
        assert (await u.handle(Req(MAP_PREFIX + LIST_OBJ, method="PUT", body=recovery_list())))[0] == 200
        assert (await u.handle(Req(MAP_PREFIX + ARCHIVE_OBJ, method="PUT", body=b"arch")))[0] == 200
        assert len(v.arrivals) == 1

        class Broken:
            def on_upload(self, *a):
                raise OSError("disk full")
        bad = Uploads(store, DEVICE, vault=Broken())
        assert (await bad.handle(Req("/upload/camera/y.jpg", method="PUT", body=b"y")))[0] == 200
        assert store.resolve_upload("camera/y.jpg").read_bytes() == b"y"
    run(go())


# ---- backup wait -----------------------------------------------------------------------------------------------

class Robot:
    """ctx stand-in: answers 6/3 by uploading (or not) an archive, and 6.14 with a set status."""

    def __init__(self, store, vault, status=3, upload=True, code=0):
        self.store, self.vault, self.status, self.upload, self.code = store, vault, status, upload, code
        self.calls = []

    async def call(self, method, params, key=None, period=1.0):
        self.calls.append((method, params))
        if method == "action":
            if self.upload:
                put(self.store, self.vault, ARCHIVE_OBJ, b"fresh-archive")
                put(self.store, self.vault, LIST_OBJ, recovery_list(time_=999))
            return {"code": self.code}
        return [{"siid": 6, "piid": 14, "code": 0, "value": self.status}]


def clocked(v):
    t = [0.0]

    async def sleep(s):
        t[0] += s
    v._clock = lambda: t[0]
    return sleep


def test_backup_success_pins_the_new_archive_with_a_snapshot(tmp_path):
    store, v, old = vault_with_archive(tmp_path)
    robot = Robot(store, v)
    name = run(v.backup(robot, 7, b'{"curr_id": 7}', sleep=clocked(v)))
    assert robot.calls[0] == ("action", {"siid": 6, "aiid": 3, "in": [{"piid": 4, "value": "7"}]})
    assert name != old and (store.root / "mapvault/7" / name).read_bytes() == b"fresh-archive"
    assert (store.root / "mapvault/7" / (name + ".saved9")).read_bytes() == b'{"curr_id": 7}'
    assert [m for m, _ in robot.calls].count("get_properties") == 1


def test_backup_timeout_when_no_archive_lands(tmp_path):
    store, v, _ = vault_with_archive(tmp_path)
    robot = Robot(store, v, upload=False)
    with pytest.raises(BackupFailed, match="no new archive"):
        run(v.backup(robot, 7, None, sleep=clocked(v)))
    assert [m for m, _ in robot.calls] == ["action"]  # no read loop while nothing landed


def test_backup_status_error_or_refused_action(tmp_path):
    store, v, _ = vault_with_archive(tmp_path)
    with pytest.raises(BackupFailed, match="status"):
        run(v.backup(Robot(store, v, status=4), 7, None, sleep=clocked(v)))
    with pytest.raises(BackupFailed, match="refused"):
        run(v.backup(Robot(store, v, code=-1), 7, None, sleep=clocked(v)))
    assert not any(p.name.endswith(".saved9") for p in (store.root / "mapvault/7").iterdir())


def test_backup_still_running_then_timeout(tmp_path):
    store, v, _ = vault_with_archive(tmp_path)
    robot = Robot(store, v, status=2)
    with pytest.raises(BackupFailed, match="no new archive|did not finish"):
        run(v.backup(robot, 7, None, sleep=clocked(v)))
    reads = [m for m, _ in robot.calls].count("get_properties")
    assert 1 <= reads <= mapvault.BACKUP_WAIT / mapvault.STEP + 1


def test_backup_ignores_old_archives_a_fresh_vault_sees_for_the_first_time(tmp_path):
    store = Store(tmp_path)
    old = store.resolve_upload(f"ali_dreame//{DID}/11")
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(b"old-archive")
    os.utime(old, (1_000_000, 1_000_000))  # uploaded long before this add-on start (the Q2 state)
    v = Vault(store)

    class Both(Robot):
        async def call(self, method, params, key=None, period=1.0):
            if method == "action":  # the new list names the old archive first, then the fresh one
                put(self.store, self.vault, ARCHIVE_OBJ, b"fresh-archive")
                put(self.store, self.vault, LIST_OBJ, json.dumps([{"id": 7, "info": [
                    {"objname": f"ali_dreame//{DID}/11"}, {"objname": ARCHIVE_OBJ}]}]).encode())
                return {"code": 0}
            return await super().call(method, params)
    name = run(v.backup(Both(store, v), 7, None, sleep=clocked(v)))
    assert (store.root / "mapvault/7" / name).read_bytes() == b"fresh-archive"


def test_an_issued_archive_is_never_pruned(tmp_path):
    store = Store(tmp_path)
    t = [1_800_000_000]
    v = Vault(store, now=lambda: t[0])
    put(store, v, LIST_OBJ, recovery_list())
    put(store, v, ARCHIVE_OBJ, b"chosen")
    chosen = v.arrivals[-1][2]
    served = v.issue(7, chosen)
    for i in range(25):
        t[0] += 1
        put(store, v, ARCHIVE_OBJ, f"newer-{i}".encode())
    assert v.served_file(served) is not None


def test_no_vault_copy_while_device_ip_is_empty(tmp_path):
    store = Store(tmp_path)
    v = Vault(store)

    async def go():
        u = Uploads(store, "", vault=v)  # any LAN host may upload: it must not reach the vault (audit 05/12)
        assert (await u.handle(Req(MAP_PREFIX + LIST_OBJ, method="PUT", body=recovery_list())))[0] == 200
        assert (await u.handle(Req(MAP_PREFIX + ARCHIVE_OBJ, method="PUT", body=b"arch")))[0] == 200
        assert v.arrivals == [] and not (store.root / "mapvault").exists()
    run(go())


def test_live_map_upload_becomes_the_live_frame(tmp_path):
    """Live 06/12: a docked robot uploads /1 by itself after a map edit; its I-frame feeds on_frame (robot only)."""
    from mova_local import frames
    from test_mapedit import frame
    got = []
    store = Store(tmp_path)
    live = frames.encode(frame(7, {"suw": 0}))
    p_frame = frames.encode(frames.Frame(**{**frame(7, {}).__dict__, "frame_type": ord("P")}))

    async def go():
        u = Uploads(store, DEVICE, on_frame=got.append)
        for obj, body in ((f"ali_dreame//{DID}/1", live), (f"ali_dreame//{DID}/0", live)):
            assert (await u.handle(Req(MAP_PREFIX + obj, method="PUT", body=body.encode())))[0] == 200
        assert [f.map_id for f in got] == [7, 7]
        for obj, body in ((f"ali_dreame//{DID}/9", live), (f"ali_dreame//{DID}/1", p_frame), (f"ali_dreame//{DID}/1", "x")):
            assert (await u.handle(Req(MAP_PREFIX + obj, method="PUT", body=body.encode())))[0] == 200
        assert len(got) == 2  # saved list, P-frame and junk are not live I-frames
        anyone = Uploads(store, "", on_frame=got.append)  # no device_ip: any LAN host could upload
        assert (await anyone.handle(Req(MAP_PREFIX + f"ali_dreame//{DID}/1", method="PUT", body=live.encode())))[0] == 200
        assert len(got) == 2
    run(go())
