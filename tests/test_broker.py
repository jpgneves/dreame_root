import asyncio
import json
import logging
import ssl

import pytest
from conftest import DID, MODEL, UID, Client, client_ssl, running

from mova_local import mqtt_codec as m
from mova_local.broker import Broker, RobotOffline, _peer_ip, tls_context, topic_label, topic_matches

ROBOT = f"device_{DID}"
CTRL, RESULT = f"/ctrl/{DID}/", f"/result/{DID}/"
STATUS = f"/status/{DID}/{UID}/{MODEL}/eu/"
INTEGRATION = "p_" + "0" * 32


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 10))


def test_topic_matches():
    assert topic_matches("/ctrl/1/", "/ctrl/1/")
    assert topic_matches("/ctrl/+/", "/ctrl/1/")
    assert topic_matches("#", "/a/b")
    assert topic_matches("/status/#", "/status/1/u/m/eu/")
    assert not topic_matches("/ctrl/1/", "/ctrl/2/")
    assert not topic_matches("/ctrl/+/", "/ctrl/1/x")
    assert not topic_matches("/ctrl/1/x", "/ctrl/1/")


def test_peer_ip_reads_mapped_ipv4():
    assert _peer_ip("::ffff:192.0.2.7") == "192.0.2.7"
    assert _peer_ip("192.0.2.7") == "192.0.2.7"
    assert _peer_ip("") is None


def test_topic_label_hides_ids():
    assert topic_label(STATUS) == "/status/..."
    assert DID not in topic_label(CTRL) and UID not in topic_label(STATUS)


def test_tls_is_required(tls_files, tmp_path):
    with pytest.raises(OSError):
        tls_context(str(tmp_path / "missing.pem"), str(tmp_path / "missing.key"))
    with pytest.raises(ValueError):
        run(Broker(DID).start("127.0.0.1", 0, None))
    assert isinstance(tls_context(*tls_files), ssl.SSLContext)  # positive control


def test_plain_tcp_gets_no_connack(tls_files):
    async def go():
        async with running(tls_files) as (b, port):
            r, w = await asyncio.open_connection("127.0.0.1", port)
            w.write(m.build_connect(ROBOT))
            data = await asyncio.wait_for(r.read(4096), 2)
            assert not data.startswith(b"\x20")  # no CONNACK over plaintext
            w.close()
            assert not b.robot_online
    run(go())


def test_robot_connect_and_disconnect(tls_files):
    async def go():
        async with running(tls_files) as (b, port):
            states = []
            b.on_robot_state(states.append)
            robot = await Client.open(port, ROBOT)
            assert robot.connack == m.Connack(False, 0)
            assert b.robot_online and states == [True]
            robot.writer.write(m.build_disconnect())
            await robot.closed()
            await asyncio.sleep(0.05)
            assert not b.robot_online and states == [True, False]
    run(go())


def test_integration_nonconforming_connect_accepted(tls_files):
    # Will QoS bit 3 set with the Will flag clear (PROTOCOL §4.1), username + password.
    def s(t):
        return len(t).to_bytes(2, "big") + t
    body = s(b"MQTT") + bytes([4, 0x02 | 0x08 | 0x80 | 0x40]) + (30).to_bytes(2, "big") \
        + s(INTEGRATION.encode()) + s(b"user-placeholder") + s(b"token-placeholder")
    raw = bytes([0x10, len(body)]) + body

    async def go():
        async with running(tls_files) as (b, port):
            c = await Client.open(port, INTEGRATION, raw_connect=raw)
            assert c.connack == m.Connack(False, 0)
            assert INTEGRATION in b.sessions and not b.robot_online
    run(go())


@pytest.mark.parametrize("device_ip, ok", [("192.0.2.1", False), ("127.0.0.1", True), ("::ffff:127.0.0.1", True)])
def test_device_ip_filter(tls_files, device_ip, ok):
    async def go():
        async with running(tls_files, device_ip=device_ip) as (b, port):
            robot = await Client.open(port, ROBOT)
            assert robot.connack.return_code == (0 if ok else 5)
            assert b.robot_online is ok
            if not ok:
                assert await robot.closed()
    run(go())


def test_device_ip_does_not_filter_other_clients(tls_files):
    async def go():
        async with running(tls_files, device_ip="192.0.2.1") as (b, port):
            c = await Client.open(port, INTEGRATION)
            assert c.connack.return_code == 0
    run(go())


def test_other_did_refused(tls_files):
    async def go():
        async with running(tls_files) as (b, port):
            other = await Client.open(port, "device_2000000002")
            assert other.connack.return_code == 5 and await other.closed()
            bad = await Client.open(port, "device_unknown")
            assert bad.connack.return_code == 5
            assert not b.robot_online
            robot = await Client.open(port, ROBOT)  # positive control
            assert robot.connack.return_code == 0 and b.robot_online
    run(go())


def test_did_learned_once_from_connect(tls_files):
    async def go():
        learned = []
        async with running(tls_files, broker=Broker(None, learn_did=learned.append)) as (b, port):
            robot = await Client.open(port, ROBOT)
            assert robot.connack.return_code == 0 and b.did == DID and learned == [DID]
            other = await Client.open(port, "device_2000000002")
            assert other.connack.return_code == 5 and b.did == DID and learned == [DID]
    run(go())


def test_negative_did_learned_and_accepted(tls_files):
    # issue #1: some robots connect as device_-<digits>
    async def go():
        learned = []
        async with running(tls_files, broker=Broker(None, learn_did=learned.append)) as (b, port):
            for junk in ("device_-", "device_--1", "device_-1a", "device_1-2"):
                bad = await Client.open(port, junk)
                assert bad.connack.return_code == 5
            assert b.did is None and learned == []
            robot = await Client.open(port, "device_-1234567890")
            assert robot.connack.return_code == 0 and b.did == "-1234567890" and learned == ["-1234567890"]
            other = await Client.open(port, "device_1234567890")  # same digits, other sign: another robot
            assert other.connack.return_code == 5 and b.did == "-1234567890"
    run(go())


def test_takeover_keeps_robot_online(tls_files):
    async def go():
        async with running(tls_files) as (b, port):
            states = []
            b.on_robot_state(states.append)
            first = await Client.open(port, ROBOT)
            second = await Client.open(port, ROBOT)
            assert await first.closed()
            await asyncio.sleep(0.05)
            assert b.robot_online and states == [True, True]  # old session's close is not "offline"
            await second.subscribe(CTRL)
            b.send_to_robot(CTRL, b"x")
            assert (await second.recv()).payload == b"x"
    run(go())


def test_no_fan_out_and_no_client_writes_to_robot(tls_files):
    async def go():
        async with running(tls_files) as (b, port):
            got = []
            b.on_robot_publish(lambda t, p: got.append((t, p)))
            robot = await Client.open(port, ROBOT)
            await robot.subscribe(CTRL, RESULT)
            other = await Client.open(port, INTEGRATION)
            await other.subscribe("#")
            # A non-robot client cannot reach the robot on /ctrl/ or /result/.
            await other.publish(CTRL, b'{"method":"miIO.restore"}')
            await other.publish(RESULT, b"{}")
            await robot.nothing()
            assert got == []
            # Robot publishes reach the handler only, never another client.
            await robot.publish(STATUS, b"{}")
            await other.nothing()
            assert got == [(STATUS, b"{}")]
            # Positive controls: the explicit paths do deliver.
            b.send_to_robot(CTRL, b"ok")
            assert (await robot.recv()).payload == b"ok"
            assert b.send_to_subscribers(STATUS, b"push") == 1
            pkt = await other.recv()
            assert (pkt.topic, pkt.payload, pkt.qos) == (STATUS, b"push", 1)
    run(go())


def test_send_to_robot_refusals(tls_files):
    async def go():
        async with running(tls_files) as (b, port):
            with pytest.raises(RobotOffline):
                b.send_to_robot(CTRL, b"x")
            robot = await Client.open(port, ROBOT)
            with pytest.raises(RobotOffline):  # connected but not subscribed
                b.send_to_robot(CTRL, b"x")
            await robot.subscribe(CTRL)
            with pytest.raises(ValueError):
                b.send_to_robot("/status/x/", b"x")
            b.send_to_robot(CTRL, b"x")  # positive control
            assert (await robot.recv()).payload == b"x"
    run(go())


def test_qos2_heartbeat_handled_once(tls_files):
    async def go():
        async with running(tls_files) as (b, port):
            got = []
            b.on_robot_publish(lambda t, p: got.append(t))
            robot = await Client.open(port, ROBOT)
            hb = f"/w/{DID}/"
            robot.writer.write(m.build_publish(hb, b"{}", 2, 9))
            assert await robot.recv() == m.Ack(m.PUBREC, 9)
            robot.writer.write(m.build_publish(hb, b"{}", 2, 9, dup=True))  # redelivery before PUBREL
            assert await robot.recv() == m.Ack(m.PUBREC, 9)
            robot.writer.write(m.build_pubrel(9))
            assert await robot.recv() == m.Ack(m.PUBCOMP, 9)
            assert got == [hb]
    run(go())


def test_ping_unsubscribe_and_keepalive(tls_files):
    async def go():
        async with running(tls_files, broker=Broker(DID, keepalive_factor=0.2)) as (b, port):
            c = await Client.open(port, INTEGRATION, keepalive=1)
            c.writer.write(m.build_pingreq())
            assert await c.recv() == m.Simple(m.PINGRESP)
            await c.subscribe(STATUS)
            c.writer.write(m.build_unsubscribe(3, [STATUS]))
            assert await c.recv() == m.Ack(m.UNSUBACK, 3)
            assert b.send_to_subscribers(STATUS, b"x") == 0
            assert await c.closed()  # silent past 1 s * 0.2
    run(go())


def test_logs_hide_did_and_uid(tls_files, caplog):
    async def go():
        async with running(tls_files) as (b, port):
            robot = await Client.open(port, ROBOT)
            await robot.subscribe(CTRL, RESULT)
            await robot.publish(f"/pair/{DID}/{UID}/{MODEL}/",
                                json.dumps({"id": 1, "data": {"method": "dev_start", "params": {"uid": UID}}}).encode())
            await robot.publish(STATUS, b"{}")
            assert b.clients()[0]["subscriptions"] == ["/ctrl/...", "/result/..."]
            assert DID not in json.dumps(b.clients())
    with caplog.at_level(logging.DEBUG, logger="mova_local"):
        run(go())
    text = caplog.text
    assert "robot online" in text  # positive control: the log was captured
    assert DID not in text and UID not in text


def test_stop_closes_sessions(tls_files):
    async def go():
        b = Broker(DID)
        await b.start("127.0.0.1", 0, tls_context(*tls_files))
        port = b._server.sockets[0].getsockname()[1]
        robot = await Client.open(port, ROBOT)
        r, w = await asyncio.open_connection("127.0.0.1", port, ssl=client_ssl())  # no CONNECT sent yet
        await asyncio.sleep(0.05)
        t0 = asyncio.get_running_loop().time()
        await b.stop()
        assert asyncio.get_running_loop().time() - t0 < 1  # did not wait for the CONNECT timeout
        assert await robot.closed()
        assert await r.read() == b""
        w.close()
    run(go())


def test_client_ssl_helper_is_test_only():
    assert client_ssl().verify_mode == ssl.CERT_NONE


# PHASE2 §E S0: integration_api gate, per-peer counters (D2 step 3), first robot peer (D1)


def test_integration_api_off_refuses_other_clients(tls_files):
    async def go():
        async with running(tls_files, integration_api=False) as (b, port):
            c = await Client.open(port, INTEGRATION)
            assert c.connack.return_code == 5 and await c.closed()
            assert INTEGRATION not in b.sessions
            robot = await Client.open(port, ROBOT)  # the robot is not an integration client
            assert robot.connack.return_code == 0 and b.robot_online
        async with running(tls_files, integration_api=True) as (b, port):  # positive control
            c = await Client.open(port, INTEGRATION)
            assert c.connack.return_code == 0
    run(go())


def test_counts_tcp_accepted_and_failed_handshakes(tls_files):
    async def go():
        async with running(tls_files) as (b, port):
            assert b.peer_counters() == {}
            r, w = await asyncio.open_connection("127.0.0.1", port)
            w.write(m.build_connect(ROBOT))  # plain TCP: the TLS handshake fails
            await asyncio.wait_for(r.read(4096), 2)
            w.close()
            for _ in range(50):
                if b.peer_counters().get("127.0.0.1", {}).get("tls_failed"):
                    break
                await asyncio.sleep(0.02)
            assert b.peer_counters() == {"127.0.0.1": {"tcp_accepted": 1, "tls_failed": 1}}
            robot = await Client.open(port, ROBOT)  # a TLS client counts as accepted, not failed
            assert robot.connack.return_code == 0
            assert b.peer_counters() == {"127.0.0.1": {"tcp_accepted": 2, "tls_failed": 1}}
    run(go())


def test_handshake_timeout_counts_as_failed(tls_files, monkeypatch):
    from mova_local import broker as broker_mod
    monkeypatch.setattr(broker_mod, "HANDSHAKE_TIMEOUT", 0.2)

    async def go():
        async with running(tls_files) as (b, port):
            r, w = await asyncio.open_connection("127.0.0.1", port)  # sends nothing
            assert await asyncio.wait_for(r.read(), 2) == b""  # closed by the broker
            w.close()
            assert b.peer_counters()["127.0.0.1"]["tls_failed"] == 1
    run(go())


def test_peer_counters_are_capped():
    b = Broker(DID)
    for i in range(300):
        b._count(f"198.51.100.{i % 250}" if i < 250 else f"203.0.113.{i - 250}", "tcp_accepted")
    counters = b.peer_counters()
    assert len(counters) <= 65 and sum(c["tcp_accepted"] for c in counters.values()) == 300
    assert counters["other"]["tcp_accepted"] == 300 - 64


def test_first_robot_connect_reports_its_peer_once(tls_files):
    async def go():
        async with running(tls_files) as (b, port):
            seen = []
            b.on_robot_peer(seen.append)
            c = await Client.open(port, INTEGRATION)
            assert c.connack.return_code == 0 and seen == []  # not a robot
            other = await Client.open(port, "device_2000000002")
            assert other.connack.return_code == 5 and seen == []  # refused robot ids do not count
            robot = await Client.open(port, ROBOT)
            assert robot.connack.return_code == 0 and seen == ["127.0.0.1"]
            again = await Client.open(port, ROBOT)  # takeover
            assert again.connack.return_code == 0 and seen == ["127.0.0.1"]
    run(go())
