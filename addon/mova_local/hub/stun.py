"""STUN / agent server on UDP 20002 (VIDEO §5.5): classic RFC 3489 answers and the `06 fc` forward.

Only datagrams from LAN addresses, the host itself and the robot (`device_ip`) are handled (PHASE2 §C3)."""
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
LOOPBACK = ipaddress.ip_network("127.0.0.0/8")  # our own p2p client on this host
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


def _ip(text):
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


class Agent:
    def __init__(self, device_ip=None):
        self.routes = {}  # peer address -> transport that peer last used for STUN
        self.robot = _ip(device_ip) if device_ip else None

    def allowed(self, src):
        ip = _ip(src)
        return ip is not None and (ip == self.robot or ip in LOOPBACK or any(ip in net for net in LAN))

    def datagram(self, transport, local, data, addr):
        addr = addr[:2]
        if not self.allowed(addr[0]):
            log.debug("dropped a datagram from a non-LAN, non-robot source")
            return
        answer = reply(data, addr, local)
        if answer is not None:
            self.routes.pop(addr, None)  # re-insert: the dict's order is oldest STUN use first
            self.routes[addr] = transport
            if len(self.routes) > MAX_ROUTES:
                del self.routes[next(iter(self.routes))]
            transport.sendto(answer, addr)
            log.debug("stun %s -> %s %d bytes", addr, local, len(data))
            return
        fwd = forward(data)
        if fwd is None:
            log.debug("ignored a datagram that is neither STUN nor forward (%s, %d bytes, from %s)",
                      data[:4].hex(), len(data), addr)
            return
        dest, out = fwd
        if not any(ipaddress.ip_address(dest[0]) in net for net in LAN):
            log.debug("dropped a forward to a non-LAN address")  # never an open UDP relay
            return
        log.debug("fwd %s -> %s type %s %d", addr, dest, data[28:30].hex(), len(data))
        self.routes.get(dest, transport).sendto(out, dest)


class _Socket(asyncio.DatagramProtocol):
    def __init__(self, agent, on_lost):
        self.agent, self.on_lost = agent, on_lost

    def connection_made(self, transport):
        self.transport = transport
        self.local = transport.get_extra_info("sockname")[:2]

    def datagram_received(self, data, addr):
        try:
            self.agent.datagram(self.transport, self.local, data, addr)
        except OSError as e:
            log.info("STUN send failed: %s", e)

    def connection_lost(self, exc):
        if self.on_lost is not None:
            self.on_lost(exc)


async def start(ips, port, device_ip=None, on_lost=None, transports=None):
    """One socket per local IP, so replies leave from the IP the peer sent to. Returns (agent, transports).
    on_lost(exc) runs when a socket closes. transports: a list to fill, so a caller can close the sockets
    already open when a later bind fails."""
    agent = Agent(device_ip)
    loop = asyncio.get_running_loop()
    transports = [] if transports is None else transports
    for ip in ips:
        transport, _ = await loop.create_datagram_endpoint(lambda: _Socket(agent, on_lost), local_addr=(ip, port))
        transports.append(transport)
    return agent, transports
