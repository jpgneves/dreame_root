"""Built-in DNS responder (PHASE2 §D3, slice O2). Code-built queries only; placeholder names, RFC 5737 answer address."""
import asyncio
import inspect
import logging
import socket
import struct

import pytest

from mova_local import dnsd

LISTED = ("mqtt.example.invalid", "Stun.Example.Invalid.")  # mixed case and trailing dot on purpose
ANSWER = "192.0.2.10"  # RFC 5737
CLIENT = ("10.0.0.77", 40123)  # a LAN client; distinct from the bind and answer addresses
A, AAAA, MX = 1, 28, 15
OPT = b"\x00" + struct.pack(">HHLH", 41, 1232, 0, 0)  # EDNS record, as dig and routers send


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 10))


def qname(name):
    return b"".join(bytes([len(label)]) + label.encode() for label in name.split(".")) + b"\0"


def query(name, qtype=A, qid=0x1234, flags=0x0100, qd=1, qclass=1, edns=False):
    head = struct.pack(">HHHHHH", qid, flags, qd, 0, 0, 1 if edns else 0)
    return head + qname(name) + struct.pack(">HH", qtype, qclass) + (OPT if edns else b"")


def parse(reply):
    qid, flags, qd, an, ns, ar = struct.unpack(">HHHHHH", reply[:12])
    pos = 12
    while reply[pos]:
        pos += reply[pos] + 1
    question = reply[12:pos + 5]
    pos += 5
    answers = []
    for _ in range(an):
        ptr, rtype, rclass, ttl, rdlen = struct.unpack(">HHHLH", reply[pos:pos + 12])
        answers.append((ptr, rtype, rclass, ttl, reply[pos + 12:pos + 12 + rdlen]))
        pos += 12 + rdlen
    return {"id": qid, "rcode": flags & 0xF, "qr": bool(flags & 0x8000), "aa": bool(flags & 0x0400),
            "rd": bool(flags & 0x0100), "ra": bool(flags & 0x0080), "qd": qd, "ns": ns, "ar": ar,
            "question": question, "answers": answers}


class Wire:
    def __init__(self):
        self.sent = []

    def sendto(self, data, addr):
        self.sent.append((data, addr))


def make(clock=None):
    server = dnsd.Server(LISTED, ANSWER, **({"clock": clock} if clock else {}))
    server.connection_made(Wire())
    return server


def ask(server, data, addr=CLIENT):
    server.transport.sent.clear()
    server.datagram_received(data, addr)
    assert all(len(d) <= 512 for d, _ in server.transport.sent)
    return [d for d, _ in server.transport.sent]


def udp_exchange(port, datagrams):
    """Send each datagram to the responder, return the first reply (or None after 2 s)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(2)
        for d in datagrams:
            s.sendto(d, ("127.0.0.1", port))
        try:
            return s.recvfrom(4096)[0]
        except socket.timeout:
            return None


def test_a_for_listed_name_over_a_real_socket():
    async def go():
        server = await dnsd.start(LISTED, ANSWER, "127.0.0.1", 0)
        try:
            q = query("MQTT.Example.INVALID", edns=True)  # case-randomised, with EDNS
            return q, await asyncio.to_thread(udp_exchange, server.port, [q])
        finally:
            server.stop()

    q, reply = run(go())
    assert reply is not None
    r = parse(reply)
    assert r["id"] == 0x1234 and r["qr"] and r["aa"] and r["rd"] and not r["ra"]
    assert r["rcode"] == 0 and r["qd"] == 1 and r["ns"] == 0 and r["ar"] == 0
    assert r["question"] == q[12:12 + len(qname("MQTT.Example.INVALID")) + 4]  # echoed verbatim, case kept
    assert r["answers"] == [(0xC00C, A, 1, 60, socket.inet_aton(ANSWER))]


def test_listed_name_matches_without_case_or_trailing_dot_in_the_list():
    server = make()
    [reply] = ask(server, query("stun.example.invalid"))
    assert parse(reply)["answers"][0][4] == socket.inet_aton(ANSWER)


def test_aaaa_for_listed_name_is_noerror_with_no_data():
    server = make()
    [control] = ask(server, query("mqtt.example.invalid", A))
    assert parse(control)["answers"]  # positive control
    [reply] = ask(server, query("mqtt.example.invalid", AAAA, qid=7))
    r = parse(reply)
    assert r["id"] == 7 and r["rcode"] == 0 and r["answers"] == []


@pytest.mark.parametrize("data", [
    query("other.example.invalid"),
    query("x.mqtt.example.invalid"),  # exact names only (R10), no subdomains
    query("example.invalid"),  # nor parents
    query("mqtt.example.invalid", MX),
    query("mqtt.example.invalid", qclass=3),  # CHAOS
])
def test_anything_else_is_refused(data):
    server = make()
    [control] = ask(server, query("mqtt.example.invalid"))
    assert parse(control)["rcode"] == 0 and parse(control)["answers"]
    [reply] = ask(server, data)
    r = parse(reply)
    assert r["rcode"] == dnsd.REFUSED and r["answers"] == [] and not r["aa"]
    assert r["question"] == data[12:12 + len(r["question"])]


def test_label_holding_a_dot_is_not_joined_into_a_listed_name():
    server = make()
    assert ask(server, query("mqtt.example.invalid"))  # positive control
    head = query("mqtt.example.invalid")[:12]
    tricky = head + b"\x0cmqtt.example\x07invalid\x00" + struct.pack(">HH", A, 1)
    assert ask(server, tricky) == []


def _malformed():
    good = query("mqtt.example.invalid")
    head = good[:12]
    tail = struct.pack(">HH", A, 1)
    return {
        "empty": b"",
        "short header": good[:11],
        "header only": head,
        "truncated name": good[:20],
        "no type and class": good[:-4],
        "oversized": good + b"\0" * (513 - len(good)),
        "two questions": query("mqtt.example.invalid", qd=2),
        "no question": query("mqtt.example.invalid", qd=0),
        "a response": query("mqtt.example.invalid", flags=0x8100),
        "opcode status": query("mqtt.example.invalid", flags=0x1100),
        "pointer to itself": head + b"\xc0\x0c" + tail,
        "pointer forward": head + b"\x04mqtt\xc0\x20" + b"\0" * 16 + tail,
        "pointer into the header": struct.pack(">HHHHHH", 0, 0x0100, 1, 0, 0, 0) + b"\x04mqtt\xc0\x00" + tail,
        "label type 0x40": head + b"\x41" + b"a" * 65 + b"\0" + tail,
        "label over 63": head + b"\x40" + b"a" * 64 + b"\0" + tail,
        "name over 255": head + b"".join(b"\x3f" + b"a" * 63 for _ in range(4)) + b"\x03aaa\x00" + tail,
        "control byte in label": head + b"\x04mq\nt\x07example\x07invalid\x00" + tail,
    }


@pytest.mark.parametrize("case", sorted(_malformed()))
def test_malformed_packets_are_dropped(case):
    server = make()
    assert ask(server, query("mqtt.example.invalid"))  # positive control
    assert ask(server, _malformed()[case]) == []
    assert server.seen() == ["mqtt.example.invalid"]


def test_every_prefix_and_byte_flip_of_a_query_never_raises():
    server = make()
    good = query("mqtt.example.invalid", edns=True)
    assert ask(server, good)  # positive control
    for n in range(len(good)):
        ask(server, good[:n])
    for i in range(len(good)):
        for bit in range(8):
            flipped = bytearray(good)
            flipped[i] ^= 1 << bit
            for reply in ask(server, bytes(flipped)):
                assert parse(reply)["rcode"] in (0, dnsd.REFUSED)


def test_junk_is_dropped_over_a_real_socket_and_the_server_keeps_answering():
    async def go():
        server = await dnsd.start(LISTED, ANSWER, "127.0.0.1", 0)
        try:
            junk = [b"\x00" * 600, b"\x01\x02\x03", query("mqtt.example.invalid", qid=1, flags=0x8100)]
            return await asyncio.to_thread(udp_exchange, server.port, junk + [query("mqtt.example.invalid", qid=99)])
        finally:
            server.stop()

    reply = run(go())
    assert reply is not None and parse(reply)["id"] == 99


def test_non_lan_source_is_dropped_and_not_recorded():
    server = make()
    assert ask(server, query("mqtt.example.invalid"), ("192.168.1.5", 5353))  # positive control
    assert ask(server, query("other.example.invalid"), ("192.0.2.50", 5353)) == []
    assert server.seen() == ["mqtt.example.invalid"]


def test_names_are_logged_and_clients_are_not(caplog):
    server = make()
    with caplog.at_level(logging.DEBUG, logger="mova_local.dnsd"):
        ask(server, query("mqtt.example.invalid"))
        ask(server, query("20000.shard.example.invalid"))
        ask(server, b"\x00" * 3)
        ask(server, query("stun.example.invalid", MX))
    assert "mqtt.example.invalid" in caplog.text and "20000.shard.example.invalid" in caplog.text  # control
    assert "stun.example.invalid (refused)" in caplog.text  # listed name, other type: the log says what was sent
    assert CLIENT[0] not in caplog.text and str(CLIENT[1]) not in caplog.text


def test_seen_keeps_refused_names_lowercase_and_stays_bounded():
    server = make()
    ask(server, query("Shard.Example.Invalid"))
    assert server.seen() == ["shard.example.invalid"]  # refused, still recorded: how the page learns the shard name
    for i in range(500):
        ask(server, query(f"n{i}.example.invalid"))
    seen = server.seen()
    assert len(seen) == dnsd.MAX_SEEN and seen[-1] == "n499.example.invalid"
    ask(server, query(seen[0]))  # asked again: moves to the newest end
    assert server.seen()[-1] == seen[0]


def test_new_name_logs_are_rate_limited(caplog):
    now = [1000.0]
    server = make(clock=lambda: now[0])
    with caplog.at_level(logging.INFO, logger="mova_local.dnsd"):
        for i in range(100):
            ask(server, query(f"a{i}.example.invalid"))
        first = len(caplog.records)
        now[0] += 61
        ask(server, query("late.example.invalid"))
    assert 1 <= first <= dnsd.LOG_PER_MINUTE
    assert "late.example.invalid" in caplog.records[-1].getMessage()


def test_default_port_is_53_and_a_512_byte_query_is_still_answered():
    assert inspect.signature(dnsd.start).parameters["port"].default == 53
    server = make()
    good = query("mqtt.example.invalid")
    assert ask(server, good + b"\0" * (512 - len(good)))  # trailing bytes ignored, like an EDNS record
    assert ask(server, good + b"\0" * (513 - len(good))) == []


def test_start_rejects_a_bad_answer_address():
    with pytest.raises(ValueError):
        run(dnsd.start(LISTED, "not-an-ip", "127.0.0.1", 0))
    with pytest.raises(ValueError):
        run(dnsd.start(LISTED, "2001:db8::1", "127.0.0.1", 0))


def test_stop_is_idempotent_and_frees_the_port():
    async def go():
        server = await dnsd.start(LISTED, ANSWER, "127.0.0.1", 0)
        port = server.port
        server.stop()
        server.stop()
        await asyncio.sleep(0)  # let the transport close
        again = await dnsd.start(LISTED, ANSWER, "127.0.0.1", port)
        again.stop()
        return port

    assert run(go()) > 0
