"""Shared fixtures: a throwaway TLS key pair made at test time, and a small MQTT test client.

The key pair lives in pytest's tmp dir only; no certificate or key is ever committed.
"""
import asyncio
import contextlib
import shutil
import ssl
import subprocess

import pytest

from mova_local import mqtt_codec as m
from mova_local.broker import Broker, tls_context

DID = "1000000001"  # placeholder
UID = "uid-placeholder-77"  # placeholder for the robot's old account uid
MODEL = "mova.vacuum.r2582a"


@pytest.fixture(autouse=True)
def voice_folder(tmp_path_factory, monkeypatch):
    """Every test gets its own empty voice folder: no test reads the real /share."""
    from mova_local import voices
    folder = tmp_path_factory.mktemp("voices")
    monkeypatch.setattr(voices, "FOLDER", folder)
    return folder


@pytest.fixture(scope="session")
def tls_files(tmp_path_factory):
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("openssl CLI not available to make a throwaway test certificate")
    d = tmp_path_factory.mktemp("tls")
    cert, key = d / "test-cert.pem", d / "test-key.pem"
    subprocess.run([openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-nodes", "-keyout", str(key), "-out", str(cert), "-days", "1", "-subj", "/CN=test-only"],
                   check=True, capture_output=True)
    return str(cert), str(key)


def client_ssl():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # test client only
    return ctx


@contextlib.asynccontextmanager
async def running(tls_files, broker=None, **kw):
    b = broker or Broker(DID, **kw)
    server = await b.start("127.0.0.1", 0, tls_context(*tls_files))
    try:
        yield b, server.sockets[0].getsockname()[1]
    finally:
        await b.stop()


class Client:
    def __init__(self, reader, writer):
        self.reader, self.writer, self.buf, self.queue = reader, writer, b"", []
        self.connack = None

    @classmethod
    async def open(cls, port, client_id, raw_connect=None, keepalive=30, username="user-placeholder",
                   password="pw-placeholder"):
        r, w = await asyncio.open_connection("127.0.0.1", port, ssl=client_ssl())
        c = cls(r, w)
        w.write(raw_connect or m.build_connect(client_id, username, password, keepalive))
        c.connack = await c.recv()
        return c

    async def recv(self, timeout=2.0):
        while not self.queue:
            data = await asyncio.wait_for(self.reader.read(65536), timeout)
            if not data:
                raise EOFError("connection closed")
            packets, self.buf = m.parse(self.buf + data)
            self.queue.extend(packets)
        return self.queue.pop(0)

    async def nothing(self, timeout=0.15):
        """Assert that no packet arrives within timeout (the connection may stay open)."""
        try:
            pkt = await self.recv(timeout)
        except TimeoutError:
            return
        raise AssertionError(f"unexpected packet {pkt!r}")

    async def closed(self, timeout=2.0):
        """True when the server closes the connection."""
        try:
            while True:
                await self.recv(timeout)
        except (EOFError, ConnectionError, ssl.SSLError):
            return True

    async def subscribe(self, *filters, qos=1, pid=1):
        self.writer.write(m.build_subscribe(pid, [(f, qos) for f in filters]))
        ack = await self.recv()
        assert isinstance(ack, m.Suback) and ack.packet_id == pid
        return ack

    async def publish(self, topic, payload, qos=1, pid=7):
        """Publish and, for QoS 1, wait for PUBACK (the broker ran its handlers by then)."""
        self.writer.write(m.build_publish(topic, payload, qos, pid if qos else None))
        if qos == 1:  # other packets (e.g. a /result/ reply sent by the handler) are kept for recv()
            other = []
            while (pkt := await self.recv()) != m.Ack(m.PUBACK, pid):
                other.append(pkt)
            self.queue[:0] = other

    def close(self):
        self.writer.close()


async def http_request(port, method, path, body=b"", headers=None, tls=True):
    """One request on a fresh connection (Connection: close). Returns (status, headers dict, body bytes)."""
    r, w = await asyncio.open_connection("127.0.0.1", port, ssl=client_ssl() if tls else None)
    head = [f"{method} {path} HTTP/1.1", "Host: eu.iot.example.test:13267", "Connection: close",
            f"Content-Length: {len(body)}"] + [f"{k}: {v}" for k, v in (headers or {}).items()]
    w.write(("\r\n".join(head) + "\r\n\r\n").encode() + body)
    data = await r.read()
    w.close()
    raw_head, _, rest = data.partition(b"\r\n\r\n")
    lines = raw_head.decode().split("\r\n")
    hdrs = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:])}
    return int(lines[0].split(" ")[1]), hdrs, rest
