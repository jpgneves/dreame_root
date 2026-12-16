"""Slice 6: map-id rewrite of live frames and path collection (PROTOCOL §4.5 steps 3-4)."""
import asyncio
import json
import os

from conftest import DID, Client
from test_cloud_api import INTEGRATION, ROBOT_STATUS, SEND, api, app_ctx, command, ctrl, dumps, reply, run
from test_frames import inflate, raw_frame, to_text

from mova_local.forward import PATH_FILE, PATH_MAX


def saved_list(*maps):
    return json.dumps({"curr_id": 1, "mapstr": [{"map": m, "name": "m", "angle": 0} for m in maps]}).encode()


def write_saved(tmp_path, body):
    d = tmp_path / "uploads" / "ali_dreame" / DID
    d.mkdir(parents=True, exist_ok=True)
    (d / "9").write_bytes(body)
    return d / "9"


def push(*values, siid=6, piid=1):
    params = [{"did": DID, "siid": siid, "piid": piid, "value": v} for v in values]
    return dumps({"id": 1, "did": int(DID), "data": {"id": 1, "method": "properties_changed", "params": params}})


async def integration(bport, n):
    ha = await Client.open(bport, "p_" + str(n) * 32)
    await ha.subscribe(INTEGRATION)
    return ha


def values(pkt):
    return [p["value"] for p in json.loads(pkt.payload)["data"]["params"]]


def test_only_map_id_bytes_change(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            ha = await integration(bport, 5)
            live_raw = raw_frame(map_id=5)
            live = to_text(live_raw)
            # no saved map yet: forwarded byte for byte
            await c.publish(ROBOT_STATUS, push(live))
            assert (await ha.recv()).payload == push(live)
            # saved map: an undecodable entry first, then map id 0x1234
            write_saved(tmp_path, saved_list("!!", "ab,key", to_text(raw_frame(map_id=0x1234))))
            await c.publish(ROBOT_STATUS, push(live, "short-not-a-frame"))
            got = values(await ha.recv())
            assert inflate(got[0]) == (0x1234).to_bytes(2, "little") + live_raw[2:]
            assert got[1] == "short-not-a-frame"  # undecodable: unchanged, not dropped
            # encrypted frames and other properties pass unchanged
            for payload in (push(live + ",k"), push(live, siid=6, piid=3), b'{"data":{"method":"event_occured"}}', b"\xff"):
                await c.publish(ROBOT_STATUS, payload)
                assert (await ha.recv()).payload == payload
            # a new /9 (other map id) is picked up
            f = write_saved(tmp_path, saved_list(to_text(raw_frame(map_id=9))))
            os.utime(f, ns=(1, 1))
            await c.publish(ROBOT_STATUS, push(live))
            assert inflate(values(await ha.recv())[0])[:2] == (9).to_bytes(2, "little")
            ha.close()
    run(go())


def test_saved_map_needs_a_full_frame(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path, robot=False) as (app, c, aport, bport):
            for body in (b"not json", b"[]", json.dumps({"mapstr": "x"}).encode(), saved_list("!!")):
                write_saved(tmp_path, body)
                os.utime(tmp_path / "uploads" / "ali_dreame" / DID / "9", ns=(len(body), len(body)))
                assert app.forward.saved_map() is None
            write_saved(tmp_path, saved_list(to_text(raw_frame(map_id=3))))
            assert app.forward.saved_map().map_id == 3  # positive control
    run(go())


def test_saved_map_follows_curr_id_and_instant_floor_override(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path, robot=False) as (app, c, aport, bport):
            doc = json.dumps({
                "curr_id": 8,
                "mapstr": [
                    {"map": to_text(raw_frame(map_id=7)), "name": "Ground Floor", "angle": 0},
                    {"map": to_text(raw_frame(map_id=8)), "name": "Upstairs", "angle": 0},
                ],
            }).encode()
            f = write_saved(tmp_path, doc)
            os.utime(f, ns=(10, 10))
            assert app.forward.saved_map().map_id == 8
            assert app.forward.saved_map_list() == [
                {"map_id": 7, "name": "Ground Floor", "selected": False},
                {"map_id": 8, "name": "Upstairs", "selected": True},
            ]
            # Instant floor switch before /9 re-uploads
            app.forward.select_map_id(7)
            assert app.forward.saved_map().map_id == 7
            assert app.forward.saved_map_list()[0]["selected"] is True
            # When a fresh /9 arrives from the robot with mapstr rotated (newly selected map at index 0),
            # saved_map_list() keeps a consistent button order sorted by map_id
            rotated = json.dumps({
                "curr_id": 8,
                "mapstr": [
                    {"map": to_text(raw_frame(map_id=8)), "name": "Upstairs", "angle": 0},
                    {"map": to_text(raw_frame(map_id=7)), "name": "Ground Floor", "angle": 0},
                ],
            }).encode()
            write_saved(tmp_path, rotated)
            os.utime(f, ns=(20, 20))
            assert app.forward.saved_map().map_id == 8
            assert app.forward.saved_map_list() == [
                {"map_id": 7, "name": "Ground Floor", "selected": False},
                {"map_id": 8, "name": "Upstairs", "selected": True},
            ]
    run(go())


def test_path_collected_deduplicated_capped_and_cleared(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            ha = await integration(bport, 6)
            for tr in ("M1,2", "M1,2", "L3,4"):
                await c.publish(ROBOT_STATUS, push(to_text(raw_frame(tail=json.dumps({"tr": tr}).encode()))))
                await ha.recv()
            assert app.forward.path == "M1,2L3,4"
            assert (tmp_path / PATH_FILE).read_text() == "M1,2L3,4"
            big = "x" * (PATH_MAX - 2)
            await c.publish(ROBOT_STATUS, push(to_text(raw_frame(tail=json.dumps({"tr": big}).encode()))))
            await ha.recv()
            assert len(app.forward.path) == PATH_MAX and app.forward.path.startswith("L3,4"[2:] + "x")
            # a relayed 2/1 (start) clears it
            task = asyncio.create_task(api(aport, SEND, command(70, "action", {"did": DID, "siid": 2, "aiid": 1, "in": []})))
            await reply(c, (await ctrl(c))["id"], {"code": 0, "out": []})
            assert (await task)[1]["code"] == 0
            assert app.forward.path == "" and (tmp_path / PATH_FILE).read_text() == ""
            ha.close()
    run(go())


def test_path_survives_a_restart(tls_files, tmp_path):
    (tmp_path / PATH_FILE).write_text("M9,9")

    async def go():
        async with app_ctx(tls_files, tmp_path, robot=False) as (app, c, aport, bport):
            assert app.forward.path == "M9,9"
    run(go())


def test_other_action_keeps_the_path(tls_files, tmp_path):
    (tmp_path / PATH_FILE).write_text("M9,9")

    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            task = asyncio.create_task(api(aport, SEND, command(71, "action", {"did": DID, "siid": 2, "aiid": 2, "in": []})))
            await reply(c, (await ctrl(c))["id"], {"code": 0, "out": []})
            await task
            assert app.forward.path == "M9,9"
    run(go())


def test_merge_and_trim_path_prevent_iframe_duplication_and_preserve_relative_anchor():
    from mova_local import mapimg
    from mova_local.forward import merge_path, trim_path

    # 1. Incremental P-frames followed by a full-snapshot I-frame do not double-concatenate
    p = ""
    p = merge_path(p, "S100,200L50,0", is_iframe=False)
    p = merge_path(p, "L0,80", is_iframe=False)
    assert p == "S100,200L50,0L0,80"
    p = merge_path(p, "S100,200L50,0L0,80L-30,10", is_iframe=True)
    assert p == "S100,200L50,0L0,80L-30,10"

    # 2. When a long relative-L trajectory exceeds cap, trimming synthesizes an exact absolute anchor
    # so decode_path never loses `have_pos` and never drops to []!
    long_tr = "S100,200" + "".join("L10,5" for _ in range(12))
    trimmed = trim_path(long_tr, cap=28)
    assert len(trimmed) <= 28
    decoded = mapimg.decode_path(trimmed)
    assert decoded and decoded[0][0] == "S"
    # Final coordinate of S100,200 + 12 * (10, 5) is (220, 260)
    assert (decoded[0][-2], decoded[0][-1]) == (220, 260)
