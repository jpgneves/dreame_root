"""Pure map frame codec (PROTOCOL §7): URL-safe base64 -> zlib -> 27-byte header + pixels + JSON tail."""
import base64
import binascii
import struct
import zlib
from dataclasses import astuple, dataclass

HEADER_SIZE = 27
# map id, frame id, type, robot x/y/angle, charger x/y/angle, grid, width, height, left, top.
# Signedness of robot and charger x/y is not in the spec; signed like the origin fields.
_HEADER = struct.Struct("<HHBhhhhhhHHHhh")


@dataclass(frozen=True)
class Frame:
    map_id: int
    frame_id: int
    frame_type: int
    robot_x: int
    robot_y: int
    robot_angle: int
    charger_x: int
    charger_y: int
    charger_angle: int
    grid_size: int
    width: int
    height: int
    left: int
    top: int
    pixels: bytes
    tail: bytes  # raw UTF-8 JSON, kept as bytes so a round trip is exact


def _inflate(text):
    if not isinstance(text, str):
        raise ValueError("frame text must be str")
    text = text.strip().replace("-", "+").replace("_", "/")
    try:
        return zlib.decompress(base64.b64decode(text + "=" * (-len(text) % 4), validate=True))
    except (binascii.Error, zlib.error) as e:
        raise ValueError(f"undecodable frame: {e.__class__.__name__}") from None


def decode(text) -> Frame:
    if "," in text:
        raise ValueError("encrypted frame")
    raw = _inflate(text)
    if len(raw) < HEADER_SIZE:
        raise ValueError("frame shorter than its header")
    head = _HEADER.unpack_from(raw)
    width, height = head[10], head[11]
    end = HEADER_SIZE + width * height
    if len(raw) < end:
        raise ValueError("frame shorter than its pixel block")
    return Frame(*head, raw[HEADER_SIZE:end], raw[end:])


def encode(frame: Frame) -> str:
    raw = _HEADER.pack(*astuple(frame)[:14]) + frame.pixels + frame.tail
    return base64.b64encode(zlib.compress(raw, 9)).decode()


def with_map_id(text, map_id) -> str:
    """Set the map id (bytes 0-1, little-endian) of an encoded frame; every other byte is kept.

    Encrypted (`,<key>`) and short frames come back unchanged (PROTOCOL §4.5, PLAN §8 item 9).
    """
    if not 0 <= map_id <= 0xFFFF:
        raise ValueError("map id out of range")
    if "," in text:
        return text
    raw = _inflate(text)
    if len(raw) < HEADER_SIZE:
        return text
    return base64.b64encode(zlib.compress(map_id.to_bytes(2, "little") + raw[2:], 9)).decode()
