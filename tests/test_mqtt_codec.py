import pytest

from mova_local import mqtt_codec as m

PASSWORD = "CONNECT-PW-PLACEHOLDER"


def s(text):
    raw = text.encode()
    return len(raw).to_bytes(2, "big") + raw


def connect_bytes(flags, client_id="p_" + "0" * 32, will=b"", username="placeholder-user", password=PASSWORD):
    body = s("MQTT") + bytes([4, flags]) + (30).to_bytes(2, "big") + s(client_id) + will
    if username is not None:
        body += s(username)
    if password is not None:
        body += s(password)
    assert len(body) < 128
    return bytes([0x10, len(body)]) + body


def parse_one(data, **kw):
    packets, rest = m.parse(data, **kw)
    assert rest == b"" and len(packets) == 1
    return packets[0]


# CONNECT


@pytest.mark.parametrize("will_bits", [0x08, 0x10, 0x18, 0x20, 0x38])
def test_lenient_connect_will_bits_without_will_flag(will_bits):
    # The integration sets Will QoS bits with the Will flag clear (PROTOCOL §4.1).
    pkt = parse_one(connect_bytes(0x80 | 0x40 | 0x02 | will_bits))
    assert isinstance(pkt, m.Connect)
    assert pkt.client_id == "p_" + "0" * 32
    assert pkt.username == "placeholder-user"
    assert pkt.keepalive == 30 and pkt.clean_session
    assert pkt.will_qos == 0 and pkt.will_retain is False and pkt.will_topic is None
    assert pkt.has_password


def test_connect_with_will():
    will = s("w/t") + s("gone")
    pkt = parse_one(connect_bytes(0x80 | 0x40 | 0x04 | 0x08 | 0x20, client_id="device_1000000001", will=will))
    assert (pkt.will_topic, pkt.will_message, pkt.will_qos, pkt.will_retain) == ("w/t", b"gone", 1, True)


def test_r6_connect_password_discarded():
    pkt = parse_one(connect_bytes(0xC2))
    assert PASSWORD not in repr(pkt)
    assert all(PASSWORD not in str(getattr(pkt, f)) for f in vars(pkt))


def test_r6_protocol_error_does_not_echo_bytes():
    bad = bytearray(connect_bytes(0xC2))
    at = len(bad) - len(PASSWORD) - 2
    bad[at:at + 2] = b"\x00\xff"  # password length runs past the packet
    with pytest.raises(m.ProtocolError) as e:
        m.parse(bytes(bad))
    assert "PLACEHOLDER" not in str(e.value)


@pytest.mark.parametrize("flags", [
    0xC3,                 # reserved bit 0 set
    0xC2 | 0x04 | 0x18,   # Will flag with QoS 3
    0x42,                 # password without username
])
def test_connect_bad_flags(flags):
    with pytest.raises(m.ProtocolError):
        m.parse(connect_bytes(flags))


def test_connect_trailing_bytes_rejected():
    data = connect_bytes(0xC2)
    data = bytes([0x10, data[1] + 1]) + data[2:] + b"x"
    with pytest.raises(m.ProtocolError):
        m.parse(data)


def test_build_connect_round_trip():
    data = m.build_connect("device_1000000001", username="1000000001", password="pw", keepalive=30)
    pkt = parse_one(data)
    assert (pkt.client_id, pkt.username, pkt.keepalive, pkt.has_password) == ("device_1000000001", "1000000001", 30, True)
    assert pkt.will_topic is None


def test_build_connect_with_will_round_trip():
    data = m.build_connect("c", "u", "pw", will_topic="a/availability", will_message=b"offline", will_retain=True)
    pkt = parse_one(data)
    assert (pkt.will_topic, pkt.will_message, pkt.will_qos, pkt.will_retain) == ("a/availability", b"offline", 0, True)
    assert (pkt.username, pkt.has_password) == ("u", True)


def test_connack_bytes():
    assert m.build_connack() == b"\x20\x02\x00\x00"
    assert m.build_connack(5) == b"\x20\x02\x00\x05"
    assert parse_one(b"\x20\x02\x01\x00") == m.Connack(True, 0)


# PUBLISH and QoS flows


def test_qos2_flow_bytes():
    topic = "/w/1000000001/"
    publish = bytes([0x34, 2 + len(topic) + 2 + 2]) + s(topic) + b"\x00\x07" + b"{}"
    pkt = parse_one(publish)
    assert pkt == m.Publish(topic, b"{}", qos=2, packet_id=7)
    assert m.build_pubrec(7) == b"\x50\x02\x00\x07"
    assert parse_one(b"\x62\x02\x00\x07") == m.Ack(m.PUBREL, 7)
    assert m.build_pubcomp(7) == b"\x70\x02\x00\x07"
    assert m.build_pubrel(7) == b"\x62\x02\x00\x07"
    assert parse_one(b"\x50\x02\x00\x07") == m.Ack(m.PUBREC, 7)
    assert parse_one(b"\x70\x02\x00\x07") == m.Ack(m.PUBCOMP, 7)


def test_qos1_puback():
    assert m.build_puback(258) == b"\x40\x02\x01\x02"
    assert parse_one(b"\x40\x02\x01\x02") == m.Ack(m.PUBACK, 258)


def test_publish_round_trip_flags():
    data = m.build_publish("/status/1000000001//mova.vacuum.r2582a/eu/", b'{"a":1}', qos=1, packet_id=9, retain=True, dup=True)
    assert data[0] == 0x3B
    assert parse_one(data) == m.Publish("/status/1000000001//mova.vacuum.r2582a/eu/", b'{"a":1}', 1, True, True, 9)


def test_publish_qos0_has_no_packet_id():
    assert m.build_publish("t", b"x") == b"\x30\x04\x00\x01tx"
    assert parse_one(b"\x30\x04\x00\x01tx") == m.Publish("t", b"x")


@pytest.mark.parametrize("data", [
    b"\x36\x05\x00\x01t\x00\x01",   # QoS 3
    b"\x32\x05\x00\x01t\x00\x00",   # QoS 1 with packet id 0
    b"\x60\x02\x00\x07",            # PUBREL with wrong flags
    b"\x30\x04\x00\x01#x",          # wildcard in a PUBLISH topic
    b"\x30\x03\x00\x02t",           # topic longer than the packet
])
def test_publish_malformed(data):
    with pytest.raises(m.ProtocolError):
        m.parse(data)


# remaining length and size cap


@pytest.mark.parametrize("size, header", [(127, b"\x30\x7f"), (128, b"\x30\x80\x01"), (16383, b"\x30\xff\x7f"),
                                          (16384, b"\x30\x80\x80\x01")])
def test_remaining_length_boundaries(size, header):
    payload = b"p" * (size - 3)
    data = m.build_publish("t", payload)
    assert data.startswith(header) and len(data) == len(header) + size
    assert parse_one(data).payload == payload


def test_oversize_rejected_before_body():
    with pytest.raises(m.ProtocolError):
        m.parse(b"\x30\xff\xff\xff\x7f")
    with pytest.raises(m.ProtocolError):
        m.parse(b"\x30\x0b", max_size=10)
    assert m.parse(b"\x30\x0a", max_size=10) == ([], b"\x30\x0a")


def test_varint_too_long():
    with pytest.raises(m.ProtocolError):
        m.parse(b"\x30\x80\x80\x80\x80\x01")


def test_unknown_packet_types():
    for first in (b"\x00", b"\xf0"):
        with pytest.raises(m.ProtocolError):
            m.parse(first + b"\x00")


# partial buffers


def test_incremental_parse_byte_by_byte():
    stream = (connect_bytes(0xD2) + m.build_publish("a/b", b"x" * 300, qos=2, packet_id=1)
              + b"\x62\x02\x00\x01" + b"\xc0\x00" + b"\xe0\x00")
    buf, got = b"", []
    for i in range(len(stream)):
        buf += stream[i:i + 1]
        packets, buf = m.parse(buf)
        got += packets
    assert buf == b""
    assert [type(p) for p in got] == [m.Connect, m.Publish, m.Ack, m.Simple, m.Simple]
    assert got[3] == m.Simple(m.PINGREQ) and got[4] == m.Simple(m.DISCONNECT)


def test_parse_returns_leftover():
    packets, rest = m.parse(b"\xc0\x00\x30\x04\x00\x01")
    assert packets == [m.Simple(m.PINGREQ)] and rest == b"\x30\x04\x00\x01"


def test_parse_empty_and_header_only():
    assert m.parse(b"") == ([], b"")
    assert m.parse(b"\x30") == ([], b"\x30")


# SUBSCRIBE, ping, disconnect


def test_subscribe_and_suback():
    data = b"\x82" + bytes([2 + 2 + 3 + 1 + 2 + 1 + 1]) + b"\x00\x01" + s("a/b") + b"\x01" + s("#") + b"\x02"
    assert parse_one(data) == m.Subscribe(1, (("a/b", 1), ("#", 2)))
    assert m.build_subscribe(1, [("a/b", 1), ("#", 2)]) == data
    assert m.build_suback(1, [1, 0x80]) == b"\x90\x04\x00\x01\x01\x80"
    assert parse_one(b"\x90\x04\x00\x01\x01\x80") == m.Suback(1, (1, 0x80))


@pytest.mark.parametrize("data", [
    b"\x80\x06\x00\x01\x00\x01a\x01",   # wrong fixed-header flags
    b"\x82\x02\x00\x01",                # no topic filters
    b"\x82\x06\x00\x01\x00\x01a\x03",   # requested QoS 3
    b"\x82\x06\x00\x01\x00\x01a\x41",   # reserved bits set
])
def test_subscribe_malformed(data):
    with pytest.raises(m.ProtocolError):
        m.parse(data)


def test_ping_and_disconnect_bytes():
    assert m.build_pingreq() == b"\xc0\x00"
    assert m.build_pingresp() == b"\xd0\x00"
    assert m.build_disconnect() == b"\xe0\x00"
    assert parse_one(b"\xd0\x00") == m.Simple(m.PINGRESP)
    with pytest.raises(m.ProtocolError):
        m.parse(b"\xc0\x01\x00")


# UNSUBSCRIBE


def test_unsubscribe_and_unsuback():
    data = b"\xa2" + bytes([2 + 2 + 3]) + b"\x00\x07" + s("a/b")
    assert parse_one(data) == m.Unsubscribe(7, ("a/b",))
    assert m.build_unsubscribe(7, ["a/b"]) == data
    assert m.build_unsuback(7) == b"\xb0\x02\x00\x07"
    assert parse_one(b"\xb0\x02\x00\x07") == m.Ack(m.UNSUBACK, 7)


@pytest.mark.parametrize("data", [
    b"\xa0\x05\x00\x01\x00\x01a",   # wrong fixed-header flags
    b"\xa2\x02\x00\x01",            # no topic filters
    b"\xa2\x04\x00\x01\x00\x00",    # empty filter
])
def test_unsubscribe_malformed(data):
    with pytest.raises(m.ProtocolError):
        m.parse(data)
