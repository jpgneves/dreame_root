"""Robot upload server, plain HTTP on upload_http_port (PROTOCOL §6).

PUT/POST under a known prefix streams to `<target>.part` in 64 KiB pieces, then renames it (atomic).
Every other method gets 200 "ok" with Allow: the robot probes first and gives up on a 405.
GET and HEAD under /voice/ are the voice-pack file route (EXTRAS §5.1), matched before that answer.
"""
import asyncio
import logging
import os

from . import httpd, voices
from .broker import _peer_ip

log = logging.getLogger(__name__)

PREFIXES = ("/iot/tmp/000000/", "/device-log/pack/000000/", "/upload/")
MAX_UPLOAD = 1 << 30  # PROTOCOL §6: at least 1 GiB
ALLOW = "PUT, POST, GET, HEAD, OPTIONS"


class Uploads:
    def __init__(self, store, device_ip=""):
        self.store = store
        self.device_ip = device_ip
        self._warned = self._voice_warned = False

    async def handle(self, req):
        if req.method in ("GET", "HEAD") and (req.path + "/").startswith("/voice/"):
            return await self._voice(req)
        if req.method not in ("PUT", "POST"):
            return 200, "ok", {"Allow": ALLOW}
        if self.device_ip:
            peer = _peer_ip(req.peer or "")
            if peer is None or peer != _peer_ip(self.device_ip):  # an unparseable device_ip refuses all, as broker
                return 403, "forbidden", {}  # inferred: only the robot writes uploads
        elif not self._warned:
            self._warned = True
            log.warning("device_ip not set: accepting uploads from any address")
        prefix = next((p for p in PREFIXES if req.path.startswith(p)), None)
        if prefix is None:
            return 404, "not found", {}
        try:
            # under /upload/ the object keeps its camera/... part, as given (PROTOCOL §6)
            target = self.store.resolve_upload(req.path[len(prefix):])
        except ValueError:
            return 400, "bad object name", {}
        if target.name.endswith(".part"):
            return 400, "bad object name", {}  # inferred: never let an upload pose as another one's partial file
        part = target.with_name(target.name + ".part")
        target.parent.mkdir(parents=True, exist_ok=True)
        size = 0
        try:
            # shortcut: blocking writes of 64 KiB pieces in the event loop; move to a thread if uploads stall the API
            with open(part, "wb") as f:
                async for piece in req.chunks(MAX_UPLOAD):
                    f.write(piece)
                    size += len(piece)
            os.replace(part, target)
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        log.info("upload stored under %s (%d bytes)", prefix, size)  # R6: the object name carries the DID
        return 200, "ok", {}

    async def _voice(self, req):
        """EXTRAS §5.1/§2.2: one pack file, to device_ip only. Off (403) while device_ip is empty.
        Only a pack the catalogue lists and whose size and MD5 match it is served."""
        if not self.device_ip and not self._voice_warned:
            self._voice_warned = True
            log.warning("device_ip not set: voice pack files are not served")
        device = _peer_ip(self.device_ip) if self.device_ip else None  # an unparseable device_ip refuses all
        if device is None or _peer_ip(req.peer or "") != device:
            return 403, "forbidden", {}
        name = req.path[len("/voice/"):]
        entry = voices.pack_file(name) and next((e for e in voices.catalogue() if f"{e['key']}.pack" == name), None)
        opened = entry and await asyncio.to_thread(voices.open_pack, entry)  # the checked descriptor is the one served
        if not opened:
            return 404, "not found", {}
        f, size = opened
        left = size

        async def read():
            nonlocal left
            piece = await asyncio.to_thread(f.read, min(httpd.CHUNK, left)) if left else b""
            left -= len(piece)
            return piece

        async def close():
            f.close()
        log.info("voice pack %s served (%d bytes)", name, size)  # R6: never the peer address
        # httpd.Stream sends no length and ends the body by closing, so the route sets Content-Length itself
        return 200, httpd.Stream(read, close), {"Content-Type": "application/octet-stream", "Content-Length": str(size)}


async def serve(host, port, uploads):
    return await httpd.serve(host, port, uploads.handle)
