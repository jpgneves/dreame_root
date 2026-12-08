"""Slice 4: cloud API (login, device, OTC, sendCommand relay with dedup) and the uid rewrite."""
import asyncio
import contextlib
import json

from conftest import DID, MODEL, UID, Client, client_ssl, http_request

from mova_local import mqtt_codec as m
from mova_local.__main__ import start, stop
from mova_local.config import Config

CTRL, RESULT = f"/ctrl/{DID}/", f"/result/{DID}/"
ROBOT_STATUS = f"/status/{DID}/{UID}/{MODEL}/eu/"  # the robot keeps its old uid
INTEGRATION = f"/status/{DID}//{MODEL}/eu/"  # masterUid empty by default
RECV = f"/recv/{DID}/{UID}/{MODEL}/eu/"
SEND = "/dreame-iot-com-192/device/sendCommand"


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 10))


def dumps(obj):
    return json.dumps(obj).encode()


def cfg(tls_files, **kw):
    # integration_api on: these tests drive the relay API and its broker clients (off by default since PHASE2 C3)
    base = dict(advertise_host="192.0.2.10", tls_cert_file=tls_files[0], tls_key_file=tls_files[1],
                device_id=DID, broker_port=0, web_port=0, api_port=0, upload_http_port=0, integration_api=True)
    return Config(**{**base, **kw})


@contextlib.asynccontextmanager
async def app_ctx(tls_files, tmp_path, robot=True, **kw):
    app = await start(cfg(tls_files, **kw), tmp_path, "127.0.0.1")
    app.robot._poll_delay = 60  # keep the core poll out of the way
    try:
        bport = app.broker._server.sockets[0].getsockname()[1]
        aport = app.api_server.sockets[0].getsockname()[1]
        c = None
        if robot:
            c = await Client.open(bport, f"device_{DID}")
            await c.subscribe(CTRL, RESULT)
        yield app, c, aport, bport
    finally:
        await stop(app)


async def api(port, path, body=None, form=None):
    raw = form.encode() if form is not None else dumps(body if body is not None else {})
    status, _, data = await http_request(port, "POST", path, raw)
    return status, json.loads(data)


async def ctrl(c, timeout=2.0):
    while True:
        pkt = await c.recv(timeout)
        if isinstance(pkt, m.Publish) and pkt.topic == CTRL:
            return json.loads(pkt.payload)


async def reply(c, rid, result):
    await c.publish(RECV, dumps({"id": rid, "did": int(DID), "data": {"id": rid, "result": result}}))


def command(cid, method, params, sign="s1"):
    return {"did": DID, "id": cid, "data": {"did": DID, "id": cid, "method": method, "params": params},
            "sign": sign, "timestamp": 0}


def test_503_until_the_did_is_known(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path, robot=False, device_id="") as (app, c, aport, bport):
            status, body = await api(aport, "/dreame-user-iot/iotuserbind/device/info", {"did": DID})
            assert status == 503 and body["code"] != 0
            robot = await Client.open(bport, f"device_{DID}")  # learned from the CONNECT
            status, body = await api(aport, "/dreame-user-iot/iotuserbind/device/info", {"did": DID})
            assert status == 200 and body["data"]["did"] == int(DID)
            robot.close()
    run(go())


def test_login_and_refresh(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path, robot=False) as (app, c, aport, _):
            form = "grant_type=password&scope=all&platform=ANDROID&type=account&username=u&password=x&country=be&lang=fr"
            for path in ("/dreame-auth/oauth/token", "/dreame-auth/oauth/refresh"):
                status, body = await api(aport, path, form=form)
                assert status == 200 and "data" not in body  # fields at the top level
                assert body["expires_in"] == 86400 and body["access_token"] and body["uid"]
                assert (body["region"], body["country"], body["lang"]) == ("eu", "be", "fr")
            _, body = await api(aport, "/dreame-auth/oauth/token", form="grant_type=refresh_token&country=<x>")
            assert (body["country"], body["lang"]) == ("eu", "en")
    run(go())


def test_device_list_info_and_otc(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path, mac="02:00:00:00:00:01") as (app, c, aport, _):
            # dev_start with the robot's old uid must not move masterUid (R7)
            await c.publish(f"/pair/{DID}/{UID}/{MODEL}/",
                            dumps({"id": 1, "data": {"method": "dev_start", "params": {"ver": "4.3.9_1", "uid": UID}}}))
            assert (await c.recv()).topic == RESULT
            await ctrl(c)  # the core read that follows dev_start; left unanswered
            for path in ("/dreame-user-iot/iotuserbind/device/listV2",
                         "/dreame-user-iot/iotuserbind/device/getDeviceListByHomeV2"):
                _, body = await api(aport, path)
                page = body["data"]["page"]
                assert body["code"] == 0 and page["total"] == 1
                rec = page["records"][0]
                assert rec["did"] == int(DID) and rec["model"] == MODEL and rec["customName"]
                assert rec["mac"] == "02:00:00:00:00:01"
            _, body = await api(aport, "/dreame-user-iot/iotuserbind/device/info", {"did": DID})
            rec = body["data"]
            assert rec["masterUid"] == "" and UID not in json.dumps(rec)
            assert rec["bindDomain"] == "192.0.2.10:0"  # advertise_host:broker_port (0 in tests)
            assert json.loads(rec["property"]) == {"iotId": f"{DID}-local"} and rec["ver"] == "4.3.9_1"
            _, body = await api(aport, "/dreame-user-iot/iotstatus/devOTCInfo", {"did": DID})
            assert body["data"]["otcInfo"]["params"] == {"model": MODEL, "fw_ver": "4.3.9_1"}
            otc = {"fw_ver": "4.3.9_2", "hw_ver": "Linux"}
            await c.publish(ROBOT_STATUS, dumps({"id": 3, "data": {"method": "_otc.info", "params": {"params": otc}}}))
            _, body = await api(aport, "/dreame-user-iot/iotstatus/devOTCInfo", {"did": DID})
            assert body["data"]["otcInfo"]["params"] == {"model": MODEL, **otc}
            assert app.robot.firmware == "4.3.9_2"
            # the same fields one level up (live 07/12: the nested form never set the firmware)
            flat = {"fw_ver": "4.3.9_3", "hw_ver": "Linux"}
            await c.publish(ROBOT_STATUS, dumps({"id": 4, "data": {"method": "_otc.info", "params": flat}}))
            _, body = await api(aport, "/dreame-user-iot/iotstatus/devOTCInfo", {"did": DID})
            assert body["data"]["otcInfo"]["params"] == {"model": MODEL, **flat}
            assert app.robot.firmware == "4.3.9_3"
    run(go())


def test_configured_uid_is_master_uid(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path, robot=False, device_uid="cfg-uid") as (app, c, aport, _):
            _, body = await api(aport, "/dreame-user-iot/iotuserbind/device/info")
            assert body["data"]["masterUid"] == "cfg-uid"
    run(go())


def test_unknown_paths_and_methods(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path, robot=False) as (app, c, aport, _):
            status, body = await api(aport, "/dreame-user-iot/whatever")
            assert status == 200 and body == {"code": 0, "success": True, "msg": None, "data": {}}
            status, _, _ = await http_request(aport, "GET", "/dreame-auth/oauth/token")
            assert status == 404
    run(go())


def test_keep_alive_two_requests_one_connection(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path, robot=False) as (app, c, aport, _):
            r, w = await asyncio.open_connection("127.0.0.1", aport, ssl=client_ssl())
            for _ in range(2):
                w.write(b"POST /dreame-user-iot/iotuserbind/device/info HTTP/1.1\r\nContent-Length: 2\r\n\r\n{}")
                head = await r.readuntil(b"\r\n\r\n")
                length = int([h for h in head.split(b"\r\n") if h.lower().startswith(b"content-length")][0].split(b":")[1])
                assert head.startswith(b"HTTP/1.1 200") and json.loads(await r.readexactly(length))["code"] == 0
            w.close()
    run(go())


def test_send_command_relays_action(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            for i, path in enumerate((SEND, "/dreame-iot-com/device/sendCommand")):
                task = asyncio.create_task(api(aport, path, command(57 + i, "action", {"did": DID, "siid": 7, "aiid": 1, "in": []})))
                cmd = await ctrl(c)
                assert cmd["method"] == "action" and cmd["params"] == {"did": DID, "siid": 7, "aiid": 1, "in": []}
                await reply(c, cmd["id"], {"did": DID, "siid": 7, "aiid": 1, "out": [], "code": 0})
                status, body = await task
                assert status == 200 and body == {"code": 0, "success": True,
                                                  "data": {"id": 57 + i, "result": {"did": DID, "siid": 7, "aiid": 1, "out": [], "code": 0}}}
    run(go())


def test_send_command_duplicates_reach_the_robot_once(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            params = {"did": DID, "siid": 2, "aiid": 2, "in": []}
            tasks = [asyncio.create_task(api(aport, SEND, command(9, "action", params, sign=f"s{i}"))) for i in range(3)]
            cmd = await ctrl(c)
            await asyncio.sleep(0.1)
            await reply(c, cmd["id"], {"code": 0, "out": []})
            results = [await t for t in tasks]
            assert all(r == results[0] for r in results) and results[0][1]["code"] == 0
            # a retry after the first finished is answered from the kept result
            assert await api(aport, SEND, command(9, "action", params)) == results[0]
            await c.nothing()  # one robot publish only
            # a new id is a new command (positive control)
            task = asyncio.create_task(api(aport, SEND, command(10, "action", params)))
            await reply(c, (await ctrl(c))["id"], {"code": 0, "out": []})
            assert (await task)[1]["code"] == 0
    run(go())


def test_send_command_timeout_is_kept_too(tls_files, tmp_path, monkeypatch):
    from mova_local import cloud_api
    monkeypatch.setattr(cloud_api, "RELAY_TIMEOUT", 0.1)

    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            params = {"did": DID, "siid": 2, "aiid": 1, "in": []}
            _, body = await api(aport, SEND, command(11, "action", params))
            assert body["code"] == -1 and body["success"] is False
            await ctrl(c)
            assert (await api(aport, SEND, command(11, "action", params)))[1] == body  # not re-sent
            await c.nothing()
    run(go())


def test_send_command_guard_and_offline(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            _, body = await api(aport, SEND, command(1, "miIO.restore", {}))
            assert body["code"] == -1 and body["msg"].startswith("R1")
            value = json.dumps({"name": "/data/config/region", "object": "x.jpg", "pwd": ""})
            _, body = await api(aport, SEND, command(2, "action", {"siid": 4, "aiid": 6, "in": [{"piid": 10, "value": value}]}))
            assert body["code"] == -1 and body["msg"].startswith("R2")
            _, body = await api(aport, SEND, command(3, "vendor_lic", {"vendor": "tx"}))
            assert body["msg"].startswith("R4")
            _, body = await api(aport, SEND, {"data": "x"})
            assert body["code"] == -1
            await c.nothing()  # zero bytes reached the robot
            c.close()
            await asyncio.sleep(0.1)
            _, body = await api(aport, SEND, command(4, "action", {"siid": 7, "aiid": 1, "in": []}))
            assert body == {"code": -1, "success": False, "msg": "robot offline"}
    run(go())


def test_upload_action_relayed_once_per_path(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            value = json.dumps({"name": "/data/record/ai_image/5.jpg", "object": "aiimg_5.jpg", "pwd": ""})
            params = {"siid": 4, "aiid": 6, "in": [{"piid": 10, "value": value}]}
            task = asyncio.create_task(api(aport, SEND, command(20, "action", params)))
            await reply(c, (await ctrl(c))["id"], {"code": 0, "out": []})
            assert (await task)[1]["code"] == 0
            _, body = await api(aport, SEND, command(21, "action", params))  # other id, same path
            assert body["code"] == -1 and body["msg"].startswith("R3")
            await c.nothing()
    run(go())


def test_get_properties_fills_from_cache_and_pushes(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            ha = await Client.open(bport, "p_" + "0" * 32)
            await ha.subscribe(INTEGRATION)
            app.robot.cache[(2, 1)] = (13, 0)
            params = [{"did": DID, "siid": 3, "piid": 1}, {"did": DID, "siid": 2, "piid": 1},
                      {"did": DID, "siid": 6, "piid": 3}, {"did": DID, "siid": 4, "piid": 7}]
            task = asyncio.create_task(api(aport, SEND, command(30, "get_properties", params)))
            cmd = await ctrl(c)
            # the robot answers only part: 3.1 and 6.3 valid, 2.1 missing, 4.7 code -1
            await reply(c, cmd["id"], [{"did": DID, "siid": 3, "piid": 1, "value": 80, "code": 0},
                                       {"did": DID, "siid": 6, "piid": 3, "value": "obj", "code": 0},
                                       {"did": DID, "siid": 4, "piid": 7, "code": -1}])
            _, body = await task
            result = body["data"]["result"]
            assert {(i["siid"], i["piid"]): i.get("value") for i in result} == {(3, 1): 80, (6, 3): "obj", (4, 7): None, (2, 1): 13}
            assert [i for i in result if i["siid"] == 2] == [{"did": DID, "siid": 2, "piid": 1, "value": 13, "code": 0}]
            # PROTOCOL §4.4 step 6: valid values, siid 6 left out, as properties_changed on the integration topic
            pkt = await ha.recv()
            assert pkt.topic == INTEGRATION
            msg = json.loads(pkt.payload)
            assert msg["data"]["method"] == "properties_changed"
            assert msg["data"]["params"] == [{"did": DID, "siid": 3, "piid": 1, "value": 80}]
            ha.close()
    run(go())


def test_get_properties_drops_robot_items_without_ids(tls_files, tmp_path):
    # observed live: an item without piid in the relayed result crashed the integration's start (KeyError)
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            params = [{"did": DID, "siid": 3, "piid": 1}, {"did": DID, "siid": 4, "piid": 7}]
            task = asyncio.create_task(api(aport, SEND, command(31, "get_properties", params)))
            cmd = await ctrl(c)
            await reply(c, cmd["id"], [{"did": DID, "siid": 3, "piid": 1, "value": 80, "code": 0},
                                       {"did": DID, "siid": 4, "code": -704}, {"code": -1}, "x",
                                       {"did": DID, "siid": 4, "piid": "7", "value": 1, "code": 0}])
            _, body = await task
            assert body["data"]["result"] == [{"did": DID, "siid": 3, "piid": 1, "value": 80, "code": 0}]
    run(go())


def test_core_poll_pushes_to_the_integration(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            ha = await Client.open(bport, "p_" + "1" * 32)
            await ha.subscribe(INTEGRATION)
            task = asyncio.create_task(app.robot.get_properties([(3, 1)]))
            cmd = await ctrl(c)
            await reply(c, cmd["id"], [{"did": DID, "siid": 3, "piid": 1, "value": 55, "code": 0}])
            await task
            msg = json.loads((await ha.recv()).payload)
            assert msg["did"] == int(DID) and msg["data"]["params"][0]["value"] == 55
            ha.close()
    run(go())


# uid rewrite (PROTOCOL §4.5 step 2) with no generic fan-out


def test_foreign_uid_push_is_copied_to_the_integration_topic(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            ha = await Client.open(bport, "p_" + "2" * 32)
            await ha.subscribe(INTEGRATION)
            push = dumps({"id": 101, "did": int(DID), "data": {"id": 101, "method": "properties_changed",
                                                               "params": [{"did": DID, "siid": 2, "piid": 1, "value": 4}]}})
            await c.publish(ROBOT_STATUS, push)
            pkt = await ha.recv()
            assert pkt.topic == INTEGRATION and pkt.payload == push
            await c.publish(INTEGRATION, push)  # robot topic equal to the integration's: still delivered, once
            pkt = await ha.recv()
            assert pkt.topic == INTEGRATION and pkt.payload == push
            await ha.nothing()
            # not forwarded: other DID, non-status topic, a non-robot client's publish
            await c.publish(f"/status/2000000002/{UID}/{MODEL}/eu/", push)
            await c.publish(f"/query/{DID}/{UID}/{MODEL}/eu/", push)
            other = await Client.open(bport, "p_" + "3" * 32)
            await other.publish(ROBOT_STATUS, push)
            await ha.nothing()
            ha.close()
            other.close()
    run(go())


def test_without_the_forwarder_the_integration_gets_nothing(tls_files, tmp_path):
    """Negative control: with no generic fan-out, an unwired rewrite delivers nothing."""
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, bport):
            app.broker._publish_cbs.remove(app.forward._on_publish)
            ha = await Client.open(bport, "p_" + "4" * 32)
            await ha.subscribe(INTEGRATION)
            await c.publish(ROBOT_STATUS, b'{"data":{"method":"properties_changed","params":[]}}')
            await ha.nothing()
            ha.close()
    run(go())


def test_send_command_relays_set_properties_and_wifi_info(tls_files, tmp_path):
    async def go():
        async with app_ctx(tls_files, tmp_path) as (app, c, aport, _):
            params = [{"did": DID, "siid": 4, "piid": 4, "value": 2}]
            task = asyncio.create_task(api(aport, SEND, command(90, "set_properties", params)))
            cmd = await ctrl(c)
            assert cmd["method"] == "set_properties" and cmd["params"] == params
            robot_result = [{"did": DID, "siid": 4, "piid": 4, "code": 0}]
            await reply(c, cmd["id"], robot_result)
            status, body = await task
            assert status == 200 and body["code"] == 0 and body["data"]["result"] == robot_result
            task = asyncio.create_task(api(aport, SEND, command(91, "wifi.info", [])))
            await reply(c, (await ctrl(c))["id"], {"ssid": "x"})
            status, body = await task
            assert status == 200 and body["data"]["result"] == {"ssid": "x"}
    run(go())
