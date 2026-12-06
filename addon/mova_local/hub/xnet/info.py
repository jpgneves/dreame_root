"""The robot's `_sys_xp2p_info` and the per-request auth values (our implementation of the observed scheme).

xp2p_info = "XP2P" + base64(ct) + "%" + device SDK version, where ct is the peer name encrypted with
AES-128-CTR (key and initial counter from hex(HMAC-MD5(key=<DN>, msg=<PK>))) and then byte-pair swapped.
The peer name is base62 of 12 bytes: the robot's agent (STUN) address and its outer address, each
u16 port + IPv4, big-endian. It is also the robot's virtual host name (`<peer>.xnet`).
"""
import base64
import hashlib
import hmac
import secrets
import socket
import struct

B62 = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


# --- AES-128 forward cipher, enough for CTR mode ---
def _xt(a):
    return ((a << 1) ^ 0x1B) & 0xFF if a & 0x80 else a << 1


def _make_sbox():
    exp, log, x = [0] * 255, [0] * 256, 1
    for i in range(255):
        exp[i], log[x] = x, i
        x ^= _xt(x)  # times 3, a generator of GF(2^8)*
    box = []
    for a in range(256):
        b = exp[(255 - log[a]) % 255] if a else 0
        box.append(b ^ _rotl(b, 1) ^ _rotl(b, 2) ^ _rotl(b, 3) ^ _rotl(b, 4) ^ 0x63)  # inverse, then affine map
    return bytes(box)


def _rotl(b, n):
    return ((b << n) | (b >> (8 - n))) & 0xFF


SBOX = _make_sbox()


def _round_keys(key):
    w = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    rcon = 1
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = [SBOX[b] for b in t[1:] + t[:1]]
            t[0] ^= rcon
            rcon = _xt(rcon)
        w.append([a ^ b for a, b in zip(w[i - 4], t)])
    return [sum(w[4 * r:4 * r + 4], []) for r in range(11)]


def aes128_block(rk, block):
    s = [b ^ k for b, k in zip(block, rk[0])]
    for r in range(1, 11):
        s = [SBOX[b] for b in s]
        s = [s[(i + 4 * (i % 4)) % 16] for i in range(16)]  # ShiftRows on the column-major state
        if r < 10:
            m = []
            for c in range(0, 16, 4):
                a = s[c:c + 4]
                t = a[0] ^ a[1] ^ a[2] ^ a[3]
                m += [a[i] ^ t ^ _xt(a[i] ^ a[(i + 1) % 4]) for i in range(4)]
            s = m
        s = [b ^ k for b, k in zip(s, rk[r])]
    return bytes(s)


def aes128_ctr(key, counter, data):
    rk, ctr, out = _round_keys(key), int.from_bytes(counter, "big"), bytearray()
    for i in range(0, len(data), 16):
        ks = aes128_block(rk, ctr.to_bytes(16, "big"))
        ctr = (ctr + 1) % (1 << 128)
        out += bytes(a ^ b for a, b in zip(data[i:i + 16], ks))
    return bytes(out)


# --- the xp2p scheme ---
def _key(product_id, device_name):
    h = hmac.new(device_name.encode(), product_id.encode(), hashlib.md5).hexdigest().encode()
    return h[:16], h[16:32]


def _swap(b):
    b = bytearray(b)
    for i in range(0, len(b) - 1, 2):
        b[i], b[i + 1] = b[i + 1], b[i]
    return bytes(b)


def decrypt_info(info, product_id, device_name):
    """xp2p_info -> peer name. Raises ValueError on a malformed value."""
    if not info.startswith("XP2P") or "%" not in info:
        raise ValueError("not an xp2p_info value")
    ct = base64.b64decode(info[4:].partition("%")[0], validate=True)
    pt = aes128_ctr(*_key(product_id, device_name), _swap(ct))
    peer = pt.split(b"\0")[0].decode("latin1")
    if not peer or any(c not in B62 for c in peer):
        raise ValueError("xp2p_info does not decrypt to a peer name (wrong product id or device name?)")
    return peer


def encrypt_info(peer, product_id, device_name, version="2.4.50"):
    """Inverse of decrypt_info, for tests and the device emulator."""
    ct = _swap(aes128_ctr(*_key(product_id, device_name), peer.encode()))
    return "XP2P" + base64.b64encode(ct).decode() + "%" + version


def _addr(b):
    port, ip = struct.unpack(">H4s", b)
    return socket.inet_ntoa(ip), port


def pack_addr(addr):
    return struct.pack(">H", addr[1]) + socket.inet_aton(addr[0])


def peer_addrs(peer):
    """Peer name -> (robot's agent address, robot's outer address), each (ip, port)."""
    n = 0
    for c in peer:
        n = n * 62 + B62.index(c)
    raw = n.to_bytes(12, "big")  # raises OverflowError on a name that is not 12 bytes
    return _addr(raw[:6]), _addr(raw[6:])


def peer_name(agent, outer):
    n, s = int.from_bytes(pack_addr(agent) + pack_addr(outer), "big"), ""
    while n:
        n, r = divmod(n, 62)
        s = B62[r] + s
    return s


def sig(product_id, device_name):
    """_sig query value."""
    return hashlib.md5(f"{product_id}/{device_name}".encode()).hexdigest()


def client_name(peer):
    """_peername / X-Forwarded-For: the peer's first 8 characters and 8 random ones."""
    return peer[:8] + "".join(secrets.choice(B62) for _ in range(8))
