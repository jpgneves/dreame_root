"""Slice 13, hub side: TLS-PSK broker and responder, STUN agent, FLV server, hub options (VIDEO §5.4-§5.6)."""
import asyncio
import base64
import json
import socket
import ssl
import struct
import sys

import pytest

from mova_local import mqtt_codec as m
from mova_local.hub import HubConfig, HubConfigError, load, read_secret, stun
from mova_local.hub import __main__ as hubmain
from mova_local.hub.mqtt import find_xp2p

pytestmark = pytest.mark.skipif(not hasattr(ssl.SSLContext, "set_psk_server_callback"),
                                reason="TLS-PSK needs Python 3.13+")

PK, DN = "PK0placeholder", "DN0placeholder"
KEY = b"not-a-real-secret-0123"  # built here, never a real value (R6)
INFO = "XP2P" + base64.b64encode(b"placeholder-session").decode() + "%2.4.72"


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 10))


def psk_client(identity=PK + DN, key=KEY):
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    c.check_hostname, c.verify_mode = False, ssl.CERT_NONE  # PSK: no certificate (test client only)
    c.maximum_version = ssl.TLSVersion.TLSv1_2
    c.set_ciphers("PSK-AES128-CBC-SHA")  # the cipher the robot's SDK needs
    c.set_psk_client_callback(lambda hint: (identity, key))
    return c


@pytest.fixture
def hub_files(tmp_path):
    secret = tmp_path / "tx-secret"
    secret.write_text(base64.b64encode(KEY).decode() + "\n")
    lib = tmp_path / "libxp2p-placeholder.so"
    lib.write_bytes(b"")
    return secret, lib


def fake_rt_pull(tmp_path, body):
    """A stand-in for the user's wrapper: logs argv and env, runs body, notes SIGTERM."""
    script = tmp_path / "rt_pull"
    script.write_text(
        f"#!{sys.executable}\nimport json, os, signal, sys, time\n"
        f"log = {str(tmp_path / 'rt_pull.log')!r}\n"
        "open(log, 'a').write(json.dumps({'argv': sys.argv[1:], 'lib': os.environ.get('LD_LIBRARY_PATH')}) + '\\n')\n"
        "def bye(*_):\n    open(log, 'a').write('TERM\\n'); sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, bye)\n" + body)
    script.chmod(0o755)
    return script


def make_cfg(tmp_path, hub_files, rt_pull=None, **kw):
    secret, lib = hub_files
    base = dict(product_key=PK, device_name=DN, device_secret_file=str(secret),
                rt_pull=str(rt_pull or fake_rt_pull(tmp_path, "")), xp2p_lib=str(lib), stun_ips=["127.0.0.1"],
                mqtt_port=0, stun_port=0, flv_port=0)
    return HubConfig(**{**base, **kw})


class Hub:
    def __init__(self, hub):
        self.hub = hub
        self.mqtt_port = hub.mqtt.sockets[0].getsockname()[1]
        self.flv_port = hub.flv.sockets[0].getsockname()[1]


async def started(cfg):
    return Hub(await hubmain.start(cfg, read_secret(cfg.device_secret_file), "127.0.0.1"))


async def sdk(port, **kw):
    """Connect like the robot's SDK: TLS-PSK, CONNECT, subscribe to the reply topics."""
    r, w = await asyncio.open_connection("127.0.0.1", port, ssl=psk_client(**kw))
    w.write(m.build_connect(PK + DN, PK + DN, None, 60))
    w.write(m.build_subscribe(1, [(f"$thing/down/property/{PK}/{DN}", 1), (f"$sys/operation/result/{PK}/{DN}", 0)]))
    return r, w


async def packets(r, n, timeout=2.0):
    buf, out = b"", []
    while len(out) < n:
        data = await asyncio.wait_for(r.read(65536), timeout)
        assert data, "connection closed"
        got, buf = m.parse(buf + data)
        out += got
    return out


async def flv_get(port, path):
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(f"GET {path} HTTP/1.1\r\nHost: hub\r\nConnection: close\r\n\r\n".encode())
    head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 5)
    return int(head.split(b" ")[1]), head.decode(), r, w


def test_sdk_handshake_reports_and_replies(tmp_path, hub_files):
    async def go():
        h = await started(make_cfg(tmp_path, hub_files))
        try:
            status, _, r, w = await flv_get(h.flv_port, "/status")
            assert status == 200 and json.loads(await r.read()) == {"xp2p_info": False, "age_s": None}
            r, w = await sdk(h.mqtt_port)
            assert [type(p) for p in await packets(r, 2)] == [m.Connack, m.Suback]

            report = {"method": "report", "clientToken": "tok-1", "params": {"_sys_xp2p_info": INFO}}
            w.write(m.build_publish(f"$thing/up/property/{PK}/{DN}", json.dumps(report).encode(), 1, 5))
            ack, reply = await packets(r, 2)
            assert ack == m.Ack(m.PUBACK, 5)
            assert reply.topic == f"$thing/down/property/{PK}/{DN}"
            assert json.loads(reply.payload) == {"method": "report_reply", "clientToken": "tok-1", "code": 0,
                                                 "status": "success"}
            assert h.hub.broker.xp2p_info == INFO

            w.write(m.build_publish(f"$thing/up/property/{PK}/{DN}",
                                    json.dumps({"method": "get_status", "clientToken": 7}).encode()))
            (reply,) = await packets(r, 1)
            assert json.loads(reply.payload) == {"method": "get_status_reply", "clientToken": 7, "code": 0,
                                                 "status": "success", "data": {"reported": {}, "control": {}}}

            w.write(m.build_publish(f"$sys/operation/{PK}/{DN}", b'{"type":"get"}'))
            (reply,) = await packets(r, 1)
            body = json.loads(reply.payload)
            assert reply.topic == f"$sys/operation/result/{PK}/{DN}" and body["type"] == "get"
            assert body["ntptime1"] == body["ntptime2"] and abs(body["ntptime1"] / 1000 - body["time"]) < 1

            # another product's topic, bad JSON and a malformed xp2p value get no answer and change nothing
            w.write(m.build_publish(f"$thing/up/property/OTHER/{DN}", json.dumps(report).encode()))
            w.write(m.build_publish(f"$thing/up/property/{PK}/{DN}", b"not json"))
            w.write(m.build_publish(f"$thing/up/property/{PK}/{DN}",
                                    json.dumps({"params": {"_sys_xp2p_info": "-rf; x"}}).encode()))
            with pytest.raises(TimeoutError):
                await packets(r, 1, timeout=0.3)
            assert h.hub.broker.xp2p_info == INFO

            # acceptance: /status shows xp2p_info true with an age under 60 s
            status, _, r2, w2 = await flv_get(h.flv_port, "/status")
            body = json.loads(await r2.read())
            assert status == 200 and body["xp2p_info"] is True and 0 <= body["age_s"] < 60
            w.close()
        finally:
            await hubmain.stop(h.hub)
    run(go())


@pytest.mark.parametrize("identity, key", [(PK + DN, KEY), ("OTHER" + DN, KEY), (PK + DN, b"x" * 22)])
def test_only_the_licence_psk_completes_the_handshake(tmp_path, hub_files, identity, key):
    async def go():
        h = await started(make_cfg(tmp_path, hub_files))
        try:
            if (identity, key) == (PK + DN, KEY):  # positive control
                r, w = await sdk(h.mqtt_port)
                assert isinstance((await packets(r, 1))[0], m.Connack)
                w.close()
            else:
                with pytest.raises((ssl.SSLError, ConnectionError)):
                    r, w = await sdk(h.mqtt_port, identity=identity, key=key)
                    await packets(r, 1)
        finally:
            await hubmain.stop(h.hub)
    run(go())


def test_find_xp2p_nested_and_bounded():
    assert find_xp2p({"a": [{"b": {"_sys_xp2p_info": "v"}}]}) == "v"
    deep = {"_sys_xp2p_info": "v"}
    for _ in range(20):
        deep = {"x": deep}
    assert find_xp2p(deep) is None and find_xp2p("x") is None


def test_stun_reply_is_56_bytes_and_forward_rewrites():
    req = struct.pack(">HH", 1, 0) + bytes.fromhex("12213443") + bytes(range(12))
    out = stun.reply(req, ("198.51.100.7", 40000), ("192.0.2.5", 20002))
    assert len(out) == 56 and out[:4] == b"\x01\x01\x00\x24" and out[4:20] == req[4:20]
    assert out[20:32] == struct.pack(">HHBBH", 1, 8, 0, 1, 40000) + socket.inet_aton("198.51.100.7")
    assert out[32:44] == struct.pack(">HHBBH", 4, 8, 0, 1, 20002) + socket.inet_aton("192.0.2.5")
    assert out[44:56] == struct.pack(">HHBBH", 5, 8, 0, 1, 20002) + socket.inet_aton("192.0.2.5")
    assert stun.reply(b"\x01\x01" + bytes(18), ("198.51.100.7", 1), ("192.0.2.5", 2)) is None
    assert stun.reply(req[:19], ("198.51.100.7", 1), ("192.0.2.5", 2)) is None

    pkt = b"\x06\xfc" + struct.pack(">H", 5555) + socket.inet_aton("198.51.100.9") + b"payload-0123456789xyz"
    assert stun.forward(pkt) == (("198.51.100.9", 5555), b"\x06\xfc" + b"payload-0123456789xyz")
    assert stun.forward(pkt[:27]) is None and stun.forward(b"\x06\xfd" + pkt[2:]) is None


def test_forward_leaves_from_the_socket_the_destination_used():
    class T:
        def __init__(self):
            self.sent = []

        def sendto(self, data, addr):
            self.sent.append((data, addr))
    a, b = T(), T()
    agent = stun.Agent()
    req = struct.pack(">HH", 1, 0) + bytes(16)
    agent.datagram(b, ("192.0.2.6", 20002), req, ("192.168.50.9", 5555))  # peer used socket b for STUN
    pkt = b"\x06\xfc" + struct.pack(">H", 5555) + socket.inet_aton("192.168.50.9") + bytes(20)
    agent.datagram(a, ("192.0.2.5", 20002), pkt, ("198.51.100.1", 1))
    assert a.sent == [] and b.sent[-1] == (b"\x06\xfc" + bytes(20), ("192.168.50.9", 5555))
    pkt2 = pkt[:2] + struct.pack(">H", 6000) + pkt[4:]  # unknown destination: the receiving socket
    agent.datagram(a, ("192.0.2.5", 20002), pkt2, ("198.51.100.1", 1))
    assert a.sent == [(b"\x06\xfc" + bytes(20), ("192.168.50.9", 6000))]


def test_stun_over_udp(tmp_path, hub_files):
    async def go():
        h = await started(make_cfg(tmp_path, hub_files))
        try:
            port = h.hub.udp[0].get_extra_info("sockname")[1]
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(2)
            s.sendto(struct.pack(">HH", 1, 0) + bytes.fromhex("12213443") + bytes(12), ("127.0.0.1", port))
            data = await asyncio.to_thread(s.recv, 100)
            assert len(data) == 56 and data[26:28] == struct.pack(">H", s.getsockname()[1])
            s.close()
        finally:
            await hubmain.stop(h.hub)
    run(go())


def test_live_flv_streams_rt_pull_and_stops_it(tmp_path, hub_files):
    rt = fake_rt_pull(tmp_path, "sys.stdout.buffer.write(b'FLV\\x01' + b'x' * 70000); sys.stdout.flush()\n"
                                "while True:\n    time.sleep(0.05); sys.stdout.buffer.write(b'y'); sys.stdout.flush()\n")

    async def go():
        h = await started(make_cfg(tmp_path, hub_files, rt_pull=rt))
        try:
            status, head, _, _ = await flv_get(h.flv_port, "/live.flv")
            assert status == 503  # no xp2p info yet: rt_pull not started
            assert not (tmp_path / "rt_pull.log").exists()

            h.hub.broker.on_publish(f"$thing/up/property/{PK}/{DN}",
                                    json.dumps({"params": {"_sys_xp2p_info": INFO}}).encode())
            status, head, r, w = await flv_get(h.flv_port, "/live.flv")
            assert status == 200 and "Content-Type: video/x-flv" in head and "Cache-Control: no-cache" in head
            assert "Content-Length" not in head
            data = b""
            while len(data) < 70010:
                data += await asyncio.wait_for(r.read(65536), 5)
            assert data.startswith(b"FLV\x01")
            w.close()  # the viewer leaves
            log = tmp_path / "rt_pull.log"
            for _ in range(200):
                if "TERM" in log.read_text():
                    break
                await asyncio.sleep(0.02)
            first, term = log.read_text().splitlines()[:2]
            assert term == "TERM"
            assert json.loads(first) == {"argv": [INFO, "127.0.0.1", PK, DN], "lib": str(tmp_path)}
        finally:
            await hubmain.stop(h.hub)
    run(go())


def test_live_flv_502_when_rt_pull_gives_nothing(tmp_path, hub_files):
    rt = fake_rt_pull(tmp_path, "sys.exit(3)\n")

    async def go():
        h = await started(make_cfg(tmp_path, hub_files, rt_pull=rt))
        try:
            h.hub.broker.on_publish(f"$thing/up/property/{PK}/{DN}",
                                    json.dumps({"params": {"_sys_xp2p_info": INFO}}).encode())
            status, _, _, w = await flv_get(h.flv_port, "/live.flv")
            assert status == 502
            w.close()
        finally:
            await hubmain.stop(h.hub)
    run(go())


@pytest.mark.parametrize("allow, status", [(["127.0.0.1"], 200), (["192.0.2.1"], 403)])
def test_flv_source_allowlist(tmp_path, hub_files, allow, status):
    async def go():
        h = await started(make_cfg(tmp_path, hub_files, flv_allow=allow))
        try:
            assert (await flv_get(h.flv_port, "/status"))[0] == status
            assert (await flv_get(h.flv_port, "/live.flv"))[0] == (503 if status == 200 else 403)
        finally:
            await hubmain.stop(h.hub)
    run(go())


def write_opts(tmp_path, **opts):
    p = tmp_path / "hub.json"
    p.write_text(json.dumps(opts))
    return str(p)


def test_hub_options(tmp_path, hub_files):
    secret, lib = hub_files
    rt = fake_rt_pull(tmp_path, "")
    good = dict(product_key=PK, device_name=DN, device_secret_file=str(secret), rt_pull=str(rt),
                xp2p_lib=str(lib), stun_ips=["192.0.2.5"])
    cfg = load(write_opts(tmp_path, **good))
    assert (cfg.mqtt_port, cfg.stun_port, cfg.flv_port, cfg.flv_allow) == (8883, 20002, 8080, ["127.0.0.1"])
    assert read_secret(cfg.device_secret_file) == KEY

    with pytest.raises(HubConfigError) as e:
        load(write_opts(tmp_path, product_key=PK))
    for name in ("device_name", "device_secret_file", "rt_pull", "xp2p_lib", "stun_ips"):
        assert f"{name}: required" in str(e.value)
    plain = tmp_path / "not-executable"
    plain.write_text("")
    for bad in ({"rt_pull": str(plain)}, {"xp2p_lib": str(tmp_path / "missing.so")}, {"stun_ips": []},
                {"stun_ips": ["2001:db8::1"]}, {"product_key": "a b"}, {"flv_allow": ["x"]}, {"mqtt_port": 0},
                {"device_secret": "inline"}):
        with pytest.raises(HubConfigError) as e:
            load(write_opts(tmp_path, **{**good, **bad}))
        assert "inline" not in str(e.value) and str(tmp_path) not in str(e.value)  # never echoes values

    for content in ("not base64!", base64.b64encode(b"short").decode()):
        secret.write_text(content)
        with pytest.raises(HubConfigError):
            read_secret(str(secret))


def test_live_flv_only_on_get(tmp_path, hub_files):
    async def go():
        h = await started(make_cfg(tmp_path, hub_files))
        try:
            h.hub.broker.on_publish(f"$thing/up/property/{PK}/{DN}",
                                    json.dumps({"params": {"_sys_xp2p_info": INFO}}).encode())
            for method in ("POST", "HEAD", "PUT"):
                r, w = await asyncio.open_connection("127.0.0.1", h.flv_port)
                w.write(f"{method} /live.flv HTTP/1.1\r\nHost: hub\r\nConnection: close\r\n\r\n".encode())
                assert (await r.read()).startswith(b"HTTP/1.1 405")
                w.close()
            assert not (tmp_path / "rt_pull.log").exists()  # no rt_pull started
            status, _, _, w = await flv_get(h.flv_port, "/live.flv")  # positive control: GET runs it
            assert status == 502 and (tmp_path / "rt_pull.log").exists()  # the empty fake gives no data
            w.close()
        finally:
            await hubmain.stop(h.hub)
    run(go())


class _Sock:
    def __init__(self):
        self.sent = []

    def sendto(self, data, addr):
        self.sent.append((data, addr))


def _fwd(ip):
    return b"\x06\xfc" + struct.pack(">H", 7000) + socket.inet_aton(ip) + bytes(20)


def test_forward_goes_only_to_lan_addresses():
    agent, t = stun.Agent(), _Sock()
    for ip in ("8.8.8.8", "198.51.100.9", "127.0.0.1", "172.32.0.1", "224.0.0.1", "255.255.255.255"):
        agent.datagram(t, ("192.0.2.5", 20002), _fwd(ip), ("192.168.1.5", 1))
    assert t.sent == []  # not an open UDP relay
    lan = ("10.1.2.3", "172.16.0.1", "172.31.255.1", "192.168.1.2", "169.254.0.9")
    for ip in lan:
        agent.datagram(t, ("192.0.2.5", 20002), _fwd(ip), ("192.168.1.5", 1))
    assert [addr for _, addr in t.sent] == [(ip, 7000) for ip in lan]


def test_routes_are_capped_oldest_first():
    agent, t = stun.Agent(), _Sock()
    req = struct.pack(">HH", 1, 0) + bytes(16)
    peers = [(f"10.0.{i // 256}.{i % 256}", 1) for i in range(stun.MAX_ROUTES + 10)]
    agent.datagram(t, ("192.0.2.5", 20002), req, peers[0])
    for i, peer in enumerate(peers[1:], 1):
        agent.datagram(t, ("192.0.2.5", 20002), req, peer)
        if i == stun.MAX_ROUTES - 2:
            agent.datagram(t, ("192.0.2.5", 20002), req, peers[0])  # a fresh STUN keeps a peer's route
    assert len(agent.routes) == stun.MAX_ROUTES
    assert peers[0] in agent.routes and peers[-1] in agent.routes and peers[1] not in agent.routes
