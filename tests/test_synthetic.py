"""Slice 7: synthetic saved-map I-frame (HA-INTEGRATION §5.2) behind synthetic_iframe."""
import asyncio
import json

from conftest import DID
from test_cloud_api import ROBOT_STATUS, SEND, api, app_ctx, command, ctrl, reply, run
from test_forward import integration, push, write_saved, saved_list
from test_frames import raw_frame, to_text

from mova_local import frames

PROPS = "/dreame-user-iot/iotstatus/props"
SAVED_PIXELS = bytes([0, 1, 6, 7, 60, 63, 0x47, 0])  # 4 x 2; 0x47: upper bits set, room 7
MAP6_1 = {"did": DID, "siid": 6, "aiid": 1, "in": [{"piid": 2, "value": '{"frame_type":"I"}'}]}


def saved_frame():
    # header values differ from raw_frame's live fixture (frame id 513, pose -120/340/-90)
    return frames.encode(frames.Frame(0x0102, 7, ord("I"), 1, 2, 3, 10, -20, 180, 50, 4, 2, -400, 250, SAVED_PIXELS,
                                      b'{"seg_inf":{"7":{}},"ris":1,"tr":"old","timestamp_ms":5}'))


async def relay_map_request(aport, c, cid, robot_result):
    task = asyncio.create_task(api(aport, SEND, command(cid, "action", MAP6_1)))
    await reply(c, (await ctrl(c))["id"], robot_result)
    return (await task)[1]


def test_switch_off_serves_nothing_synthetic(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path, synthetic_iframe=False) as (app, c, aport, bport):
            write_saved(tmp_path, saved_list(saved_frame()))
            assert app.forward.saved_map() is not None  # a saved map exists
            _, res = await api(aport, PROPS, {"keys": "6.1"})
            assert res["data"][0]["code"] == -1 and res["data"][0]["value"] is None
            robot_out = {"code": 0, "out": [{"piid": 1, "value": "robot-frame"}]}
            body = await relay_map_request(aport, c, 80, robot_out)
            assert body["data"]["result"] == robot_out
            assert app.api.synthetic() is None
    run(go())


def test_switch_on_without_saved_map_serves_nothing(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path, synthetic_iframe=True) as (app, c, aport, bport):
            _, res = await api(aport, PROPS, {"keys": "6.1"})
            assert res["data"][0]["code"] == -1
            body = await relay_map_request(aport, c, 81, {"code": 0, "out": []})
            assert body["data"]["result"] == {"code": 0, "out": []}
    run(go())


def test_synthetic_frame_header_tail_and_pixels(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path, synthetic_iframe=True) as (app, c, aport, bport):
            ha = await integration(bport, 7)
            write_saved(tmp_path, saved_list(saved_frame()))
            live = raw_frame(map_id=5, tail=b'{"tr":"M1,2","timestamp_ms":1700000000123}')  # frame id 513, P
            await c.publish(ROBOT_STATUS, push(to_text(live)))
            await ha.recv()
            _, res = await api(aport, PROPS, {"keys": ["6.1"]})
            item = res["data"][0]
            assert item["code"] == 0 and isinstance(item["updateDate"], int)
            f = frames.decode(item["value"])
            assert f.map_id == 0x0102 and f.frame_type == ord("I")  # saved map id kept
            assert (f.frame_id, f.robot_x, f.robot_y, f.robot_angle) == (513, -120, 340, -90)  # from the live frame
            assert (f.width, f.height, f.grid_size, f.left, f.top) == (4, 2, 50, -400, 250)  # saved geometry
            assert list(f.pixels) == [0, 4, 24, 28, 240, 252, 28, 0]  # rooms 7 and 60 survive (not only 1-6)
            tail = json.loads(f.tail)
            assert (tail["ris"], tail["fsm"], tail["rpur"], tail["tr"]) == (2, 1, 1, "M1,2")
            assert tail["timestamp_ms"] == 1700000000123 and tail["seg_inf"] == {"7": {}}
            # the 6/1 reply: robot piid 1 replaced, other items kept
            body = await relay_map_request(aport, c, 82, {"code": 0, "out": [{"piid": 1, "value": "robot"},
                                                                              {"piid": 3, "value": "obj"}]})
            out = body["data"]["result"]["out"]
            assert out[0] == {"piid": 3, "value": "obj"} and out[1]["piid"] == 1 and len(out) == 2
            assert frames.decode(out[1]["value"]).map_id == 0x0102
            # a reply with no result at all still gets the frame
            body = await relay_map_request(aport, c, 83, None)
            assert body["data"]["result"]["out"][0]["piid"] == 1
            ha.close()
    run(go())


def test_no_live_frame_keeps_saved_header(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path, robot=False) as (app, c, aport, bport):
            write_saved(tmp_path, saved_list(saved_frame()))
            f = frames.decode(app.forward.synthetic_iframe(now=1.5))
            assert (f.frame_id, f.robot_x, f.robot_y, f.robot_angle) == (7, 1, 2, 3)  # the saved frame's own values
            assert json.loads(f.tail)["timestamp_ms"] == 1500
    run(go())
