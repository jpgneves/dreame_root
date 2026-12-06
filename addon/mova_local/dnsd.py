"""Optional built-in DNS responder (PHASE2 §D3, option `dns`). Not a resolver: it never forwards or recurses.

API for the wiring slice (W):

    server = await dnsd.start(names, answer_ip, bind, port=53)
        names      iterable of exact host names (case and a trailing dot ignored; no wildcards, R10)
        answer_ip  IPv4 string put in every A answer (`<HA_IP>`); ValueError if it is not IPv4
        bind       the one address to listen on (`advertise_host`); an OSError from the bind propagates
        port       53 by default; 0 picks a free port (tests), read it back from `server.port`
    server.seen()  names asked for, newest last, lowercase, at most MAX_SEEN, refused names included
                   (that is how the setup page learns the robot's shard name: "the robot asks for these")
    server.stop()  closes the socket; safe to call twice

Answers, for one-question standard queries from LAN sources (RFC 1918, link-local, loopback):
A for a listed name -> `answer_ip`, TTL 60. AAAA for a listed name -> NOERROR, no data.
Anything else (other names, other types, other classes) -> REFUSED.
Dropped without a reply: other sources, responses, non-QUERY opcodes, not exactly one question, packets
shorter than a header or over 512 bytes, truncated questions, compression pointers or reserved label types
in the question (the only question has nothing legitimate to point at), labels outside [a-z0-9_-].
Each new name is logged at INFO (rate-limited); the client address is never logged.
"""
import asyncio
import ipaddress
import logging
import re
import struct
import time

log = logging.getLogger(__name__)

A, AAAA, IN = 1, 28, 1
REFUSED = 5
TTL = 60
MAX_QUERY = 512
MAX_SEEN = 64
LOG_PER_MINUTE = 10
LAN = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16"))
LABEL = re.compile(rb"[a-z0-9_-]{1,63}\Z")  # also keeps log lines and the setup page free of odd bytes


def _lan(host):
    ip = ipaddress.ip_address(host)
    return ip.is_loopback or any(ip in net for net in LAN)


def _question(data):
    """(flags, name, qtype, qclass, end of question) for a one-question standard query, else None."""
    if not 12 <= len(data) <= MAX_QUERY:
        return None
    flags, qd = struct.unpack(">HH", data[2:6])
    if flags & 0xF800 or qd != 1:  # QR set or opcode not QUERY
        return None
    labels, pos = [], 12
    while True:
        if pos >= len(data) or data[pos] > 63:  # truncated, pointer, or reserved label type
            return None
        n = data[pos]
        if n == 0:
            break
        label = data[pos + 1:pos + 1 + n].lower()
        if len(label) != n or not LABEL.match(label):
            return None
        labels.append(label.decode())
        pos += 1 + n
    pos += 1
    if pos > 255 + 12 or pos + 4 > len(data):  # wire name over 255 bytes, or no type and class
        return None
    qtype, qclass = struct.unpack(">HH", data[pos:pos + 4])
    return flags, ".".join(labels), qtype, qclass, pos + 4


def answer(data, names, ip):
    """(name, reply) for a query, or None to drop it. `names`: set of lowercase names; `ip`: 4 bytes."""
    q = _question(data)
    if q is None:
        return None
    flags, name, qtype, qclass, end = q
    listed = name in names and qclass == IN and qtype in (A, AAAA)
    with_a = listed and qtype == A
    out_flags = 0x8000 | (flags & 0x0100) | (0x0400 if listed else REFUSED)  # QR, RD copied, AA or REFUSED
    reply = struct.pack(">HHHHHH", struct.unpack(">H", data[:2])[0], out_flags, 1, int(with_a), 0, 0) + data[12:end]
    if with_a:
        reply += struct.pack(">HHHLH", 0xC00C, A, IN, TTL, 4) + ip
    return name, reply


class Server(asyncio.DatagramProtocol):
    def __init__(self, names, answer_ip, clock=time.monotonic):
        self.ip = ipaddress.IPv4Address(answer_ip).packed
        self.names = frozenset(n.lower().rstrip(".") for n in names)
        self.transport = None
        self._seen = {}  # name -> None, oldest first
        self._clock = clock
        self._window, self._logged = None, 0

    def connection_made(self, transport):
        self.transport = transport

    @property
    def port(self):
        return self.transport.get_extra_info("sockname")[1]

    def datagram_received(self, data, addr):
        try:
            if not _lan(addr[0]):
                return
            result = answer(data, self.names, self.ip)
            if result is None:
                return
            name, reply = result
            self._note(name, reply[3] & 0xF == 0)  # rcode NOERROR
            self.transport.sendto(reply, addr)
        except (OSError, ValueError) as e:
            log.debug("DNS datagram not handled: %s", type(e).__name__)  # never the message: it can carry the peer

    def _note(self, name, answered):
        if not name:
            return
        new = name not in self._seen
        self._seen.pop(name, None)  # re-insert: asked again means newest
        self._seen[name] = None
        if len(self._seen) > MAX_SEEN:
            del self._seen[next(iter(self._seen))]
        if not new:
            return
        now = self._clock()
        if self._window is None or now - self._window >= 60:
            self._window, self._logged = now, 0
        if self._logged < LOG_PER_MINUTE:
            self._logged += 1
            log.info("DNS asked for %s (%s)", name, "answered" if answered else "refused")

    def seen(self):
        return list(self._seen)

    def stop(self):
        if self.transport is not None:
            self.transport.close()


async def start(names, answer_ip, bind, port=53):
    server = Server(names, answer_ip)  # validates answer_ip before anything binds
    await asyncio.get_running_loop().create_datagram_endpoint(lambda: server, local_addr=(bind, port))
    log.info("built-in DNS on port %d for %d names", server.port, len(server.names))
    return server
