"""Slice 8: event store, history (HA-INTEGRATION §3.7, §6) and the key-value store (§8)."""
import asyncio
import json

from conftest import DID
from test_cloud_api import ROBOT_STATUS, api, app_ctx, dumps, run

HISTORY = "/dreame-user-iot/iotstatus/history"
ALIAS = "/dreame-user-iot/iotstatus/getDeviceData"
KV_GET = "/dreame-user-iot/iotuserdata/getDeviceData"
KV_SET = "/dreame-user-iot/iotuserdata/setDeviceData"


def event(siid, eiid, arguments, eid=200):
    return dumps({"id": eid, "did": int(DID), "data": {"id": eid, "method": "event_occured",
                                                       "params": {"siid": siid, "eiid": eiid, "arguments": arguments}}})


def query(**kw):
    return {"uid": "", "did": DID, "region": "eu", "type": 3, **kw}


def test_event_push_is_stored_and_served_newest_first(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            args = [{"piid": 1, "value": 18}, {"piid": 2, "value": 1764000100}]
            await c.publish(ROBOT_STATUS, event(4, 1, args))
            await c.publish(ROBOT_STATUS, event(4, 5, [{"piid": 1, "value": 3}]))
            # malformed pushes are robot data and are dropped, never stored (R5)
            await c.publish(ROBOT_STATUS, event("4", 1, []))
            await c.publish(ROBOT_STATUS, event(4, 1, {"piid": 1}))
            await c.publish(ROBOT_STATUS, dumps({"data": {"method": "event_occured", "params": [1]}}))
            lines = [json.loads(x) for x in (tmp_path / "events.jsonl").read_text().splitlines()]
            assert [(e["siid"], e["eiid"], e["arguments"]) for e in lines] == [(4, 1, args), (4, 5, [{"piid": 1, "value": 3}])]
            assert isinstance(lines[0]["t"], int)
            _, body = await api(aport, HISTORY, query(siid="4", eiid="1", limit=50, **{"from": 0}))
            assert body["code"] == 0
            [item] = body["data"]["list"]
            assert item == {"siid": 4, "eiid": 1, "time": lines[0]["t"], "value": json.dumps(args, separators=(",", ":"))}
            assert json.loads(item["value"]) == args  # what the integration does with it
    run(go())


def test_history_filters_from_and_limit(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path, robot=False) as (app, c, aport, _):
            for t in (100, 200, 300, 400):
                app.store.append_event(4, 1, [{"piid": 1, "value": t}], t=t)
            app.store.append_event(4, 5, [], t=250)
            app.store.append_event(2, 1, [], t=260)
            for path in (HISTORY, ALIAS):
                _, body = await api(path=path, port=aport, body=query(siid="4", eiid="1", limit=50, **{"from": 200}))
                assert [i["time"] for i in body["data"]["list"]] == [400, 300, 200]  # from is a lower bound
                _, body = await api(aport, path, query(siid=4, eiid=1, limit=2, **{"from": 0}))
                assert [i["time"] for i in body["data"]["list"]] == [400, 300]  # newest first, limit kept
            _, body = await api(aport, HISTORY, query(siid="4", eiid="5", limit="10", **{"from": "240"}))
            assert [i["time"] for i in body["data"]["list"]] == [250]  # numeric strings accepted
            _, body = await api(aport, HISTORY, query(siid="4", eiid="1", limit="x", **{"from": "x"}))
            assert len(body["data"]["list"]) == 4  # junk from/limit: no bound, default limit
            _, body = await api(aport, HISTORY, query(siid="4", eiid="1", limit=0, **{"from": 401}))
            assert body["data"]["list"] == []
    run(go())


def test_property_and_action_history(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path, robot=False) as (app, c, aport, _):
            app.store.append_event(6, 1, [], t=5)
            _, body = await api(aport, HISTORY, query(siid="6", piid="1", limit=1))
            assert body["data"] == {"list": []}  # synthetic_iframe off: nothing, events never leak in
            app.api.synthetic = lambda: "BLOB"
            _, body = await api(aport, HISTORY, query(siid="6", piid="1", limit=1))
            [item] = body["data"]["list"]
            assert (item["siid"], item["piid"], item["value"]) == (6, 1, '["BLOB"]')
            _, body = await api(aport, HISTORY, query(siid="6", piid="3", limit=1))
            assert body["data"] == {"list": []}
            _, body = await api(aport, HISTORY, query(siid="6", aiid="1", limit=1))
            assert body["data"] == {"list": []}
    run(go())


def test_key_value_store(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path, robot=False) as (app, c, aport, _):
            _, body = await api(aport, KV_GET, {"did": DID, "model": ["prop.s_ai_config", "prop.s_missing"]})
            assert body["data"] == {"prop.s_ai_config": '{"privacyAuthed": true}'}  # default, only existing keys
            _, body = await api(aport, KV_SET, {"did": DID, "model": {"prop.s_x": "1", "prop.s_ai_config": '{"privacyAuthed": false}'}})
            assert body == {"code": 0, "success": True, "msg": None, "result": True, "data": True}
            assert json.loads((tmp_path / "kv.json").read_text()) == {"prop.s_x": "1", "prop.s_ai_config": '{"privacyAuthed": false}'}
            _, body = await api(aport, KV_GET, {"did": DID, "model": ["prop.s_ai_config", "prop.s_x"]})
            assert body["data"] == {"prop.s_ai_config": '{"privacyAuthed": false}', "prop.s_x": "1"}  # stored wins
            _, body = await api(aport, KV_GET, {"did": DID, "model": "prop.s_x"})
            assert body["data"] == {"prop.s_x": "1"}
            for bad in ({"model": {"k": 1}}, {"model": ["k"]}, {}):
                _, body = await api(aport, KV_SET, bad)
                assert body["code"] == -1 and "result" not in body
            _, body = await api(aport, KV_SET, {"model": {f"k{i}": "v" for i in range(1001)}})
            assert body["code"] == -1  # bounded file
            assert len(json.loads((tmp_path / "kv.json").read_text())) == 2
    run(go())


def test_event_store_survives_a_bad_callback_and_disk_error(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            def boom(*a):
                raise OSError("disk full")
            app.robot._event_cbs.insert(0, boom)
            await c.publish(ROBOT_STATUS, event(4, 1, []))
            assert len((tmp_path / "events.jsonl").read_text().splitlines()) == 1  # later callbacks still ran
            await asyncio.sleep(0)
    run(go())


def test_event_is_acked_and_resends_are_stored_once(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            args = [{"piid": 1, "value": 18}, {"piid": 2, "value": 1764000100}]
            for _ in range(3):  # the robot resends until it gets the ack
                await c.publish(ROBOT_STATUS, event(4, 1, args, eid=300))
                pkt = await c.recv()
                assert pkt.topic.startswith("/result/") and json.loads(pkt.payload) == {"id": 300, "result": "ok"}
            await c.publish(ROBOT_STATUS, event(4, 1, [{"piid": 1, "value": 19}], eid=301))  # a new record
            assert json.loads((await c.recv()).payload) == {"id": 301, "result": "ok"}
            lines = (tmp_path / "events.jsonl").read_text().splitlines()
            assert len(lines) == 2
    run(go())
