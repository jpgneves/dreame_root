"""One request over Home Assistant's WebSocket API (RFC 6455 client, stdlib only), for the E13 id check.

Connect, authenticate with the given token, send one message, return its result message, close. The token is
sent only in the auth message and never logged. Plain ws:// only: the Supervisor proxy is on the internal network.
"""
import asyncio
import base64
import hashlib
import json
import os
from urllib.parse import urlsplit

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MESSAGE_MAX = 1 << 20  # inferred: a registry entry is a few kB


def frame(data, opcode=0x1):
    """A masked client frame (RFC 6455 §5.2)."""
    mask, n = os.urandom(4), len(data)
    size = bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + n.to_bytes(2, "big") if n < 65536 else \
        bytes([0x80 | 127]) + n.to_bytes(8, "big")
    return bytes([0x80 | opcode]) + size + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data))


async def recv(reader, writer):
    """The next text message as a JSON object. Answers pings; a close frame raises EOFError."""
    buf = b""
    while True:
        b0, b1 = await reader.readexactly(2)
        n = b1 & 0x7F
        if n == 126:
            n = int.from_bytes(await reader.readexactly(2), "big")
        elif n == 127:
            n = int.from_bytes(await reader.readexactly(8), "big")
        if len(buf) + n > MESSAGE_MAX:
            raise ValueError("WebSocket message too large")
        mask = await reader.readexactly(4) if b1 & 0x80 else None
        data = await reader.readexactly(n)
        if mask:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        opcode = b0 & 0x0F
        if opcode == 0x8:
            raise EOFError("WebSocket closed")
        if opcode == 0x9:
            writer.write(frame(data, 0xA))
            continue
        if opcode == 0xA:
            continue
        buf += data
        if b0 & 0x80:
            msg = json.loads(buf)
            if not isinstance(msg, dict):
                raise ValueError("WebSocket message is not an object")
            return msg


async def call(url, token, message):
    """Auth with token, send message with id 1, return the result message (a dict). Raises OSError, ValueError,
    EOFError or PermissionError; the caller bounds the time."""
    u = urlsplit(url)
    reader, writer = await asyncio.open_connection(u.hostname, u.port or 80)
    try:
        key = base64.b64encode(os.urandom(16)).decode()
        writer.write((f"GET {u.path or '/'} HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\n"
                      f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        lines = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").split("\r\n")
        hdrs = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:] if ln)}
        accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        if lines[0].split(" ")[1:2] != ["101"] or hdrs.get("sec-websocket-accept") != accept:
            raise ConnectionError("WebSocket upgrade refused")
        if (await recv(reader, writer)).get("type") != "auth_required":
            raise ValueError("unexpected first WebSocket message")
        writer.write(frame(json.dumps({"type": "auth", "access_token": token}).encode()))
        if (await recv(reader, writer)).get("type") != "auth_ok":
            raise PermissionError("WebSocket auth refused")
        writer.write(frame(json.dumps({"id": 1, **message}).encode()))
        while True:
            msg = await recv(reader, writer)
            if msg.get("id") == 1 and msg.get("type") == "result":
                return msg
    finally:
        writer.close()
