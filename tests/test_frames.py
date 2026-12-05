import base64
import re
import struct
import zlib

import pytest

from mova_local import frames
from mova_local.frames import Frame

HEADER = "<HHBhhhhhhHHHhh"


def raw_frame(map_id=7, tail=b'{"tr" : "M1,2L3,4",  "timestamp_ms":1}', width=4, height=3, pixels=None):
    pixels = bytes(range(width * height)) if pixels is None else pixels
    header = struct.pack(HEADER, map_id, 513, ord("P"), -120, 340, -90, 10, -20, 180, 50, width, height, -400, 250)
    return header + pixels + tail


def to_text(raw, pad=False):
    """URL-safe base64 of the deflated frame, as the robot sends it. The text must hold - or _
    so the alphabet mapping is exercised; try compression levels until it does."""
    for level in range(1, 10):
        text = base64.urlsafe_b64encode(zlib.compress(raw, level)).decode()
        if "-" in text or "_" in text:
            return text if pad else text.rstrip("=")
    raise AssertionError("no URL-safe character in fixture text; change the fixture")


def inflate(text):
    return zlib.decompress(base64.b64decode(text.replace("-", "+").replace("_", "/") + "=" * (-len(text) % 4)))


def test_decode_fields():
    f = frames.decode(to_text(raw_frame()))
    assert (f.map_id, f.frame_id, f.frame_type) == (7, 513, ord("P"))
    assert (f.robot_x, f.robot_y, f.robot_angle) == (-120, 340, -90)
    assert (f.charger_x, f.charger_y, f.charger_angle) == (10, -20, 180)
    assert (f.grid_size, f.width, f.height, f.left, f.top) == (50, 4, 3, -400, 250)
    assert f.pixels == bytes(range(12))
    assert f.tail == b'{"tr" : "M1,2L3,4",  "timestamp_ms":1}'


@pytest.mark.parametrize("pad", [False, True])
def test_round_trip(pad):
    raw = raw_frame()
    f = frames.decode(to_text(raw, pad=pad))
    text = frames.encode(f)
    assert re.fullmatch(r"[A-Za-z0-9+/]*=*", text)  # standard base64 out (PROTOCOL §4.5)
    assert inflate(text) == raw
    assert frames.decode(text) == f


def test_with_map_id_changes_only_bytes_0_1():
    raw = raw_frame(map_id=7)
    out = inflate(frames.with_map_id(to_text(raw), 0x1234))
    assert out[:2] == b"\x34\x12"
    assert out[2:] == raw[2:]


def test_with_map_id_ignores_pixel_and_tail_mismatch():
    # Patch raw bytes only: a frame whose pixel block is short still gets its id patched.
    raw = raw_frame(width=100, height=100, pixels=b"\x01\x02", tail=b"not json")
    out = inflate(frames.with_map_id(to_text(raw), 9))
    assert out[:2] == b"\x09\x00" and out[2:] == raw[2:]


def test_with_map_id_leaves_short_and_encrypted_unchanged():
    short = base64.urlsafe_b64encode(zlib.compress(b"x" * 26)).decode()
    assert frames.with_map_id(short, 3) == short
    encrypted = to_text(raw_frame()) + ",somekey"
    assert frames.with_map_id(encrypted, 3) == encrypted


@pytest.mark.parametrize("text", ["!!!not base64!!!", base64.b64encode(b"not zlib data").decode()])
def test_with_map_id_rejects_garbage(text):
    with pytest.raises(ValueError):
        frames.with_map_id(text, 3)


@pytest.mark.parametrize("map_id", [-1, 65536])
def test_with_map_id_range(map_id):
    with pytest.raises(ValueError):
        frames.with_map_id(to_text(raw_frame()), map_id)


def test_decode_rejects_short_truncated_and_encrypted():
    with pytest.raises(ValueError):
        frames.decode(base64.b64encode(zlib.compress(b"x" * 26)).decode())
    with pytest.raises(ValueError):
        frames.decode(to_text(raw_frame(width=10, height=10, pixels=b"\x00" * 99, tail=b"")))
    with pytest.raises(ValueError):
        frames.decode(to_text(raw_frame()) + ",somekey")


def test_encode_frame_built_in_code():
    f = Frame(1, 2, ord("I"), 0, 0, 0, 0, 0, 0, 50, 2, 1, -1, -1, b"\x05\x06", b"{}")
    assert frames.decode(frames.encode(f)) == f
