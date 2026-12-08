import fcntl
import json
import os
import stat
import threading
import time

import pytest

from mova_local.store import Store

DID = "1000000001"  # placeholder


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path)


# R5: upload paths are contained


@pytest.mark.parametrize("obj", [
    "../options.json",
    "camera/../../kv.json",
    "/etc/passwd",
    "camera%2F..%2F..%2Fkv.json",
    "camera%2fx.jpg",
    "camera/x.jpg&current=1",
    "camera\\..\\kv.json",
    "",
    ".",
    "a/\x00b",
])
def test_r5_resolve_upload_rejects(store, obj):
    with pytest.raises(ValueError):
        store.resolve_upload(obj)


def test_r5_resolve_upload_rejects_symlink_escape(store, tmp_path):
    (tmp_path / "uploads").mkdir()
    os.symlink(tmp_path, tmp_path / "uploads" / "link")
    with pytest.raises(ValueError):
        store.resolve_upload("link/kv.json")


def test_r5_resolve_upload_accepts_double_slash_object(store, tmp_path):
    path = store.resolve_upload(f"ali_dreame//{DID}/9")
    assert path == (tmp_path / "uploads" / "ali_dreame" / DID / "9").resolve()


def test_resolve_upload_accepts_camera_and_photo_names(store, tmp_path):
    up = (tmp_path / "uploads").resolve()
    assert store.resolve_upload("camera/live_lv1700000000000.h264") == up / "camera" / "live_lv1700000000000.h264"
    assert store.resolve_upload("data/record/ai_image/12_a-b.jpg") == up / "data/record/ai_image/12_a-b.jpg"


# R3: ledger


def test_r3_ledger_never_true_twice(store):
    assert store.ledger_add("/data/record/ai_image/1.jpg") is True
    assert store.ledger_add("/data/record/ai_image/1.jpg") is False


def test_r3_ledger_on_disk_before_return(store, tmp_path):
    assert store.ledger_add("/data/record/ai_image/2.jpg")
    assert "/data/record/ai_image/2.jpg" in (tmp_path / "ai_image_requests.txt").read_text().splitlines()


def test_r3_ledger_survives_restart(tmp_path):
    assert Store(tmp_path).ledger_add("/data/record/ai_image/3.jpg")
    assert Store(tmp_path).ledger_add("/data/record/ai_image/3.jpg") is False


def test_r3_ledger_copied_file_without_slash_or_final_newline(tmp_path):
    # Runbook step 2 copies an older ledger in; its lines may lack the leading slash.
    (tmp_path / "ai_image_requests.txt").write_text("data/record/ai_image/4.jpg\n/data/record/ai_image/5.jpg")
    s = Store(tmp_path)
    assert s.ledger_add("/data/record/ai_image/4.jpg") is False
    assert s.ledger_add("/data/record/ai_image/6.jpg") is True
    assert s.ledger_add("data/record/ai_image/5.jpg") is False
    s2 = Store(tmp_path)  # the torn last line must not merge with the next entry
    assert s2.ledger_add("/data/record/ai_image/5.jpg") is False
    assert s2.ledger_add("/data/record/ai_image/6.jpg") is False


def test_r3_ledger_threads_one_winner(store):
    results = []
    barrier = threading.Barrier(16)

    def worker():
        barrier.wait()
        results.append(store.ledger_add("/data/record/ai_image/7.jpg"))

    threads = [threading.Thread(target=worker) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(True) == 1


def test_r3_ledger_two_live_stores_one_winner(tmp_path):
    a, b = Store(tmp_path), Store(tmp_path)
    assert b.ledger_add("/data/record/ai_image/prime.jpg") is True  # b has read the ledger already
    assert a.ledger_add("/data/record/ai_image/11.jpg") is True
    assert b.ledger_add("/data/record/ai_image/11.jpg") is False


@pytest.mark.parametrize("odd", ["/data/x.jpg ", "/data/x.jpg\x0c", "/data/x\u2028.jpg"])
def test_r3_ledger_odd_whitespace_survives_restart(tmp_path, odd):
    assert Store(tmp_path).ledger_add(odd) is True
    assert Store(tmp_path).ledger_add(odd) is False


def test_r3_ledger_fsynced_before_return(store, tmp_path, monkeypatch):
    seen = []
    real = os.fsync

    def spy(fd):
        seen.append((tmp_path / "ai_image_requests.txt").read_text())
        real(fd)

    monkeypatch.setattr(os, "fsync", spy)
    assert store.ledger_add("/data/record/ai_image/12.jpg")
    assert any("/data/record/ai_image/12.jpg" in text for text in seen)


def test_m3_ledger_dir_fsynced_on_create(store, tmp_path, monkeypatch):
    dirs = []
    real = os.fsync

    def spy(fd):
        dirs.append(stat.S_ISDIR(os.fstat(fd).st_mode))
        real(fd)

    monkeypatch.setattr(os, "fsync", spy)
    assert store.ledger_add("/data/record/ai_image/13.jpg")
    assert True in dirs


def test_m5_ledger_waits_for_file_lock(store, tmp_path):
    ledger = tmp_path / "ai_image_requests.txt"
    ledger.write_text("/data/record/ai_image/0.jpg\n")
    result = []
    with open(ledger, "a") as other:  # another process's open file description
        fcntl.flock(other, fcntl.LOCK_EX)
        t = threading.Thread(target=lambda: result.append(store.ledger_add("/data/record/ai_image/14.jpg")))
        t.start()
        time.sleep(0.3)
        assert t.is_alive() and result == []
        other.write("/data/record/ai_image/14.jpg\n")  # the other process wins the race
        other.flush()
        fcntl.flock(other, fcntl.LOCK_UN)
    t.join(5)
    assert result == [False]


@pytest.mark.parametrize("content", [b"hello\n", b"/data/x.jpg\n/etc/passwd\n", b"\xff\xfe\n"])
def test_low_bad_ledger_refused_at_startup(tmp_path, content):
    (tmp_path / "ai_image_requests.txt").write_bytes(content)
    with pytest.raises(ValueError, match="ledger"):
        Store(tmp_path)


@pytest.mark.parametrize("path", ["hello", "/etc/passwd", "  "])
def test_low_ledger_add_refuses_non_data_path(store, path):
    with pytest.raises(ValueError):
        store.ledger_add(path)


def test_r3_ledger_rejects_newline(store):
    with pytest.raises(ValueError):
        store.ledger_add("/data/record/ai_image/8.jpg\n/data/record/ai_image/9.jpg")


# events


def test_events_newest_first_with_limit_and_filters(store):
    store.append_event(4, 1, [{"piid": 1, "value": 1}], t=100)
    store.append_event(4, 5, [{"piid": 1, "value": 2}], t=200)
    store.append_event(4, 1, [{"piid": 1, "value": 3}], t=300)
    store.append_event(4, 1, [{"piid": 1, "value": 4}], t=400)
    assert [e["t"] for e in store.read_events()] == [400, 300, 200, 100]
    assert [e["t"] for e in store.read_events(limit=2)] == [400, 300]
    assert [e["t"] for e in store.read_events(limit=2, siid="4", eiid="1")] == [400, 300]
    assert [e["t"] for e in store.read_events(siid=4, eiid=1, since=300)] == [400, 300]
    assert store.read_events(eiid=5) == [{"t": 200, "siid": 4, "eiid": 5, "arguments": [{"piid": 1, "value": 2}]}]


def test_events_resends_count_once_and_keep_the_first_time(store):
    for t in (100, 130, 160):  # robot resend of one unacked event
        store.append_event(4, 1, [{"piid": 1, "value": 7}], t=t)
    store.append_event(4, 1, [{"piid": 1, "value": 8}], t=200)
    store.append_event(4, 4, [{"piid": 1, "value": 7}], t=210)  # other eiid, same arguments: a different event
    assert [e["t"] for e in store.read_events()] == [210, 200, 100]
    assert [e["t"] for e in store.read_events(siid=4, eiid=1)] == [200, 100]
    assert [e["t"] for e in store.read_events(limit=2)] == [210, 200]
    assert [e["t"] for e in store.read_events(since=120)] == [210, 200]  # the resends never stand in for it


def test_events_skip_torn_line(store, tmp_path):
    store.append_event(4, 1, [1], t=1)
    with open(tmp_path / "events.jsonl", "a") as f:
        f.write('{"t": 2, "si')
    store.append_event(4, 1, [3], t=3)
    assert [e["t"] for e in store.read_events()] == [3, 1]


# kv and did


def test_kv_set_merges_and_persists(store, tmp_path):
    store.kv_set({"prop.s_ai_config": '{"privacyAuthed": true}'})
    store.kv_set({"prop.s_other": "x"})
    again = Store(tmp_path)
    assert again.kv_get("prop.s_ai_config") == '{"privacyAuthed": true}'
    assert again.kv_get("prop.s_other") == "x"
    assert again.kv_get("missing", "d") == "d"
    assert json.loads((tmp_path / "kv.json").read_text())["prop.s_other"] == "x"
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".")]


def test_events_limit_zero(store):
    store.append_event(4, 1, [], t=1)
    assert store.read_events(limit=0) == []


def test_atomic_write_keeps_old_file_on_failure(store, tmp_path, monkeypatch):
    store.kv_set({"a": "1"})

    def boom(*args):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        store.kv_set({"a": "2"})
    assert json.loads((tmp_path / "kv.json").read_text()) == {"a": "1"}
    assert [p.name for p in tmp_path.iterdir()] == ["kv.json"]


def test_did_persisted(store, tmp_path):
    assert store.did() is None
    store.set_did(DID)
    assert Store(tmp_path).did() == DID


def test_negative_did_persisted(store, tmp_path):
    store.set_did("-1234567890")  # issue #1
    assert Store(tmp_path).did() == "-1234567890"


@pytest.mark.parametrize("bad", ["unknown", "", "12/3", "1#", "-", "--1", "1-2"])
def test_r7_did_rejects_placeholder_and_junk(store, bad):
    with pytest.raises(ValueError):
        store.set_did(bad)


def test_ledger_import_merges_and_blocks_reuse(tmp_path):
    src = tmp_path / "old.txt"
    src.write_text("data/record/ai_image/1_1.jpg\n/data/log/ai_record/a.h264\n\ndata/record/ai_image/1_1.jpg\n")
    s = Store(tmp_path / "root")
    assert s.ledger_add("/data/log/ai_record/a.h264") is True  # already ours
    assert s.ledger_import(src) == 1  # only the new path is added, duplicates folded
    assert s.ledger_add("/data/record/ai_image/1_1.jpg") is False  # imported path can never be requested
    assert s.ledger_add("/data/record/ai_image/2_2.jpg") is True  # positive control
    assert s.ledger_import(src) == 0  # idempotent across restarts


def test_ledger_import_refuses_a_bad_file_without_merging(tmp_path):
    src = tmp_path / "old.txt"
    src.write_text("data/record/ai_image/1_1.jpg\n/etc/passwd\n")
    s = Store(tmp_path / "root")
    with pytest.raises(ValueError):
        s.ledger_import(src)
    assert s.ledger_add("/data/record/ai_image/1_1.jpg") is True  # nothing was merged
    with pytest.raises(FileNotFoundError):
        s.ledger_import(tmp_path / "missing.txt")


def test_quarantine_keeps_uploads_0700_and_drops_the_oldest_beyond_the_cap(tmp_path, monkeypatch):
    import mova_local.store as store_mod
    monkeypatch.setattr(store_mod, "QUARANTINE_FILES", 3)
    monkeypatch.setattr(store_mod, "QUARANTINE_BYTES", 25)
    s = store_mod.Store(tmp_path)
    up = tmp_path / "uploads" / "camera"
    up.mkdir(parents=True)
    kept = []
    for i in range(5):
        f = up / f"album_{i}.jpg"
        f.write_bytes(b"x" * 10)
        kept.append(s.quarantine(f))
        assert not f.exists()
    folder = tmp_path / store_mod.QUARANTINE
    assert (folder.stat().st_mode & 0o777) == 0o700
    assert sorted(folder.iterdir()) == kept[-2:]  # 25 bytes: two of ten; the newest always stays
    big = up / "album_big.jpg"
    big.write_bytes(b"y" * 100)
    assert s.quarantine(big).read_bytes() == b"y" * 100  # over the cap alone: still kept
    assert s.quarantine(up / "missing.jpg") is None


def test_last_firmware_survives_a_restart(tmp_path):
    s = Store(tmp_path)
    assert s.last_firmware() is None
    s.remember_firmware("4.3.9_4676")
    s.remember_firmware(None)  # an unknown version never erases the last one
    s.remember_firmware("bad\nvalue")
    assert Store(tmp_path).last_firmware() == "4.3.9_4676"


def test_tracked_parts_survive_a_restart(tmp_path):
    s = Store(tmp_path)
    assert s.tracked_parts() == set()
    s.remember_tracked_parts({"wheel", "main_brush"})
    s.remember_tracked_parts({"bad name", "x\ny"})  # never written
    assert Store(tmp_path).tracked_parts() == {"wheel", "main_brush"}
