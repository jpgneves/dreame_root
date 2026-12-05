"""STUN / agent server on UDP 20002 (VIDEO §5.5): classic RFC 3489 answers and the `06 fc` forward."""
import asyncio
import ipaddress
import logging
import socket
import struct

log = logging.getLogger(__name__)

BINDING_REQUEST, BINDING_RESPONSE = 0x0001, 0x0101
MAPPED, SOURCE, CHANGED = 1, 4, 5
FORWARD = b"\x06\xfc"
# inferred: robot and client share a LAN agent IP (§5.5), so a forward only ever goes to a LAN peer
LAN = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16"))
MAX_ROUTES = 256  # inferred: far more peers than one robot and its clients use


def _attr(kind, addr):
    ip, port = addr
    return struct.pack(">HHBBH", kind, 8, 0, 1, port) + socket.inet_aton(ip)


def reply(request, peer, local):
    """56-byte binding response, or None when request is not a binding request."""
    # inferred: any 0x0001 of 20+ bytes is answered; the 0x12213443 transaction-id prefix is not required
    if len(request) < 20 or struct.unpack(">H", request[:2])[0] != BINDING_REQUEST:
        return None
    attrs = _attr(MAPPED, peer) + _attr(SOURCE, local) + _attr(CHANGED, local)  # both peers see "full cone"
    return struct.pack(">HH", BINDING_RESPONSE, len(attrs)) + request[4:20] + attrs


def forward(pkt):
    """(destination, datagram to send) for a forward packet, else None."""
    if len(pkt) < 28 or pkt[:2] != FORWARD:
        return None
    port = struct.unpack(">H", pkt[2:4])[0]
    return (socket.inet_ntoa(pkt[4:8]), port), pkt[:2] + pkt[8:]


class Agent:
    def __init__(self):
        self.routes = {}  # peer address -> transport that peer last used for STUN

    def datagram(self, transport, local, data, addr):
        addr = addr[:2]
        answer = reply(data, addr, local)
        if answer is not None:
            self.routes.pop(addr, None)  # re-insert: the dict's order is oldest STUN use first
            self.routes[addr] = transport
            if len(self.routes) > MAX_ROUTES:
                del self.routes[next(iter(self.routes))]
            transport.sendto(answer, addr)
            return
        fwd = forward(data)
        if fwd is None:
            log.debug("ignored a datagram that is neither STUN nor forward")
            return
        dest, out = fwd
        if not any(ipaddress.ip_address(dest[0]) in net for net in LAN):
            log.debug("dropped a forward to a non-LAN address")  # never an open UDP relay
            return
        self.routes.get(dest, transport).sendto(out, dest)


class _Socket(asyncio.DatagramProtocol):
    def __init__(self, agent):
        self.agent = agent

    def connection_made(self, transport):
        self.transport = transport
        self.local = transport.get_extra_info("sockname")[:2]

    def datagram_received(self, data, addr):
        try:
            self.agent.datagram(self.transport, self.local, data, addr)
        except OSError as e:
            log.info("STUN send failed: %s", e)


async def start(ips, port):
    """One socket per local IP, so replies leave from the IP the peer sent to. Returns (agent, transports)."""
    agent = Agent()
    loop = asyncio.get_running_loop()
    transports = []
    for ip in ips:
        transport, _ = await loop.create_datagram_endpoint(lambda: _Socket(agent), local_addr=(ip, port))
        transports.append(transport)
    return agent, transports
