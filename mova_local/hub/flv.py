"""FLV server (VIDEO §5.6): GET /live.flv runs the user's rt_pull and streams its stdout; GET /status.

rt_pull contract (ours): rt_pull <xp2p_info> <stun_ip> <PK> <DN>, FLV on stdout, stops on SIGTERM.
It is started with an argument list, never a shell (R5), with the library folder as its library path.
inferred: PK and DN as arguments 3 and 4 (VIDEO §5.6 only says to parametrise them); the library folder as
LD_LIBRARY_PATH; the source-IP allowlist covers /status as well as /live.flv.
"""
import asyncio
import logging
import os

from .. import httpd
from ..broker import _peer_ip

log = logging.getLogger(__name__)

FIRST_CHUNK = 18.0  # inferred: rt_pull gives up after 15 s; answer before the add-on's 20 s read timeout
READ_TIMEOUT = 20.0  # inferred: rt_pull stops itself after 15 s without data
KILL_AFTER = 5.0  # §5.6: terminate, kill after 5 s


async def end(proc):
    if proc.returncode is None:
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), KILL_AFTER)
        except TimeoutError:
            proc.kill()
            await proc.wait()


class Flv:
    def __init__(self, cfg, broker):
        self.cfg, self.broker = cfg, broker
        self.allow = {_peer_ip(ip) for ip in cfg.flv_allow}

    async def handle(self, req):
        if _peer_ip(req.peer or "") not in self.allow:
            return 403, {"error": "forbidden"}, {}
        if req.method != "GET":
            return 405, {"error": "method not allowed"}, {"Allow": "GET"}
        if req.path == "/status":
            age = self.broker.age()
            return 200, {"xp2p_info": self.broker.xp2p_info is not None,
                         "age_s": None if age is None else round(age, 1)}, {}
        if req.path == "/live.flv":
            return await self._live()
        return 404, {"error": "not found"}, {}

    async def _live(self):
        info = self.broker.xp2p_info
        if info is None:
            return 503, {"error": "no xp2p info from the robot yet"}, {}
        cfg = self.cfg
        env = {"PATH": os.defpath, "LD_LIBRARY_PATH": os.path.dirname(os.path.abspath(cfg.xp2p_lib))}
        proc = await asyncio.create_subprocess_exec(cfg.rt_pull, info, cfg.stun_ips[0], cfg.product_key,
                                                    cfg.device_name, stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, env=env)
        try:
            first = await asyncio.wait_for(proc.stdout.read(httpd.CHUNK), FIRST_CHUNK)
        except TimeoutError:
            first = b""
        if not first:
            await end(proc)
            log.warning("rt_pull gave no data (exit %s)", proc.returncode)
            return 502, {"error": "no video from rt_pull"}, {}

        async def read():
            try:
                return await asyncio.wait_for(proc.stdout.read(httpd.CHUNK), READ_TIMEOUT)
            except TimeoutError:
                return b""
        return 200, httpd.Stream(read, lambda: end(proc), first), \
            {"Content-Type": "video/x-flv", "Cache-Control": "no-cache"}
