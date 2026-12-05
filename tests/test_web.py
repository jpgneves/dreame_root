import asyncio
import dataclasses
import json

import pytest
from conftest import DID, Client

from mova_local import httpd, web
from mova_local.__main__ import start, stop
from mova_local.config import Config


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 10))


def state():
    return {"online": False}


@pytest.mark.parametrize("method, target, status", [
    ("GET", "/api/state", 200),
    ("GET", "/api/state?x=1", 200),
    ("GET", "/api/hassio_ingress/abc123/api/state", 200),
    ("POST", "/api/state", 405),
    ("PUT", "/api/hassio_ingress/abc123/api/state", 405),
    ("GET", "/api/command", 404),
    ("GET", "/api/hassio_ingress/abc123", 404),
    ("GET", "/api/statex", 404),
])
def test_route(method, target, status):
    code, body, headers = web.route(method, target, state)
    assert code == status
    assert (body == {"online": False}) is (status == 200)
    assert (headers.get("Allow") == "GET") is (status == 405)


async def http(port, request):
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(request)
    data = await r.read()
    w.close()
    head, _, body = data.partition(b"\r\n\r\n")
    return head.split(b"\r\n")[0], body


def test_server_answers_and_rejects_garbage():
    async def go():
        server = await web.serve("127.0.0.1", 0, lambda: {"online": True})
        port = server.sockets[0].getsockname()[1]
        try:
            line, body = await http(port, b"GET /api/state HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
            assert line == b"HTTP/1.1 200 OK" and json.loads(body) == {"online": True}
            line, _ = await http(port, b"\xff\xff\r\n\r\n")
            assert line == b"HTTP/1.1 400 Bad Request"
            line, _ = await http(port, b"GET /" + b"a" * 20000 + b" HTTP/1.1\r\n\r\n")
            assert line == b"HTTP/1.1 400 Bad Request"
        finally:
            await httpd.stop(server)
    run(go())


def _cfg(tls_files, tmp_path):
    return Config(advertise_host="192.0.2.10", tls_cert_file=tls_files[0], tls_key_file=tls_files[1],
                  broker_port=0, web_port=0, api_port=0)


def test_start_needs_the_tls_files(tls_files, tmp_path):
    cfg = dataclasses.replace(_cfg(tls_files, tmp_path), tls_cert_file=str(tmp_path / "none.pem"))
    with pytest.raises(OSError):
        run(start(cfg, tmp_path, "127.0.0.1"))


def test_start_wires_broker_robot_and_state(tls_files, tmp_path):
    async def go():
        app = await start(_cfg(tls_files, tmp_path), tmp_path, "127.0.0.1")
        try:
            port = app.broker._server.sockets[0].getsockname()[1]
            client = await Client.open(port, f"device_{DID}")
            assert client.connack.return_code == 0
            assert (tmp_path / "device_id").read_text() == DID  # learned and persisted (R7)
            line, body = await http(app.web.sockets[0].getsockname()[1],
                                    b"GET /api/state HTTP/1.1\r\nConnection: close\r\n\r\n")
            assert json.loads(body)["online"] is True
        finally:
            await stop(app)
    run(go())
