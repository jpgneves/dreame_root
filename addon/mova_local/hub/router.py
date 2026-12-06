"""Port 8883 shared with another add-on (PHASE2 §C4).

Plain TCP is accepted. The robot (`device_ip`, or any peer while it is unset) is upgraded in place with the
TLS-PSK context and served by the hub broker. Any other peer is piped byte for byte to `passthrough`
(`host:port`) when set, else closed. Nothing about the other add-on is assumed beyond TCP.
"""
import asyncio
import logging
import re
import ssl

from ..broker import _peer_ip

log = logging.getLogger(__name__)

CONNECT_TIMEOUT = 5.0  # inferred: as the private router's upstream connect
HANDSHAKE_TIMEOUT = 10.0  # inferred: the broker's CONNECT timeout
PASSTHROUGH = re.compile(r"(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+):([0-9]{1,5})")


def parse_passthrough(text):
    """(host, port) from `host:port` (IPv6 in brackets); ValueError otherwise."""
    m = PASSTHROUGH.fullmatch(text)
    if m is None or not 1 <= int(m[2]) <= 65535:
        raise ValueError("passthrough must be host:port")
    return m[1].strip("[]"), int(m[2])


async def _copy(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        writer.close()


class Router:
    def __init__(self, ctx, broker, device_ip="", passthrough=""):
        self.ctx, self.broker = ctx, broker
        self.robot = _peer_ip(device_ip) if device_ip else None
        self.upstream = parse_passthrough(passthrough) if passthrough else None
        self.writers = set()  # every open connection, so close() can end the pipes

    async def handle(self, reader, writer):
        self.writers.add(writer)
        try:
            peer = _peer_ip((writer.get_extra_info("peername") or ("",))[0])
            if self.robot is None or peer == self.robot:
                # no await before this: the ClientHello must still be unread when TLS takes the socket
                try:
                    await writer.start_tls(self.ctx, ssl_handshake_timeout=HANDSHAKE_TIMEOUT)
                except (ssl.SSLError, ConnectionError, TimeoutError, OSError) as e:
                    log.info("hub TLS handshake failed: %s", type(e).__name__)
                    return
                await self.broker.handle(reader, writer)
            elif self.upstream is not None:
                await self._pipe(reader, writer)
            else:
                log.info("closed a non-robot connection on the hub port (no passthrough set)")
        finally:
            self.writers.discard(writer)
            writer.close()

    async def _pipe(self, reader, writer):
        try:
            r2, w2 = await asyncio.wait_for(asyncio.open_connection(*self.upstream), CONNECT_TIMEOUT)
        except (OSError, TimeoutError) as e:
            log.warning("hub passthrough not reachable: %s", type(e).__name__)
            return
        self.writers.add(w2)
        try:
            await asyncio.gather(_copy(reader, w2), _copy(r2, writer))
        finally:
            self.writers.discard(w2)
            w2.close()

    def close(self):
        for w in list(self.writers):
            w.close()
