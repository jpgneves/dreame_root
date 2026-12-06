"""Hub HTTP (VIDEO §5.6): GET /live.flv runs a puller and streams its stdout; GET /status; POST /talk and
POST /talk_live go to hub/talk.py when given.

Puller contract: <puller> <xp2p_info> <agent ip:port> <PK> <DN>, FLV on stdout, stops on SIGTERM. The puller is
our own client (`python -m mova_local.hub.xnet pull`). Always an argument list, never a shell (R5).
inferred: the source-IP allowlist covers /status as well as /live.flv.
"""
import asyncio
import logging
import os
import sys

from .. import httpd
from ..broker import _peer_ip

log = logging.getLogger(__name__)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # holds mova_local/

FIRST_CHUNK = 18.0  # inferred: the puller gives up after 15 s; answer before the add-on's 20 s read timeout
READ_TIMEOUT = 20.0  # inferred: the puller stops itself after 15 s without data
KILL_AFTER = 5.0  # §5.6: terminate, kill after 5 s


def puller(cfg, info, agent_port):
    return [sys.executable, "-m", "mova_local.hub.xnet", "pull", info, f"{cfg.stun_ips[0]}:{agent_port}",
            cfg.product_key, cfg.device_name]


async def end(proc):
    if proc.returncode is None:
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), KILL_AFTER)
        except TimeoutError:
            proc.kill()
            await proc.wait()


class Flv:
    def __init__(self, cfg, broker, agent_port=None, talk=None):
        self.cfg, self.broker, self.talk = cfg, broker, talk
        self.agent_port = agent_port or cfg.stun_port
        self.allow = {_peer_ip(ip) for ip in cfg.flv_allow}

    async def handle(self, req):
        if _peer_ip(req.peer or "") not in self.allow:
            return 403, {"error": "forbidden"}, {}
        if req.path in ("/talk", "/talk_live") and self.talk is not None:
            if req.method != "POST":
                return 405, {"error": "method not allowed"}, {"Allow": "POST"}
            return await self.talk.handle(req)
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
        proc = await asyncio.create_subprocess_exec(*puller(self.cfg, info, self.agent_port),
                                                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                                    env={"PATH": os.defpath, "PYTHONPATH": ROOT})
        try:
            first = await asyncio.wait_for(proc.stdout.read(httpd.CHUNK), FIRST_CHUNK)
        except TimeoutError:
            first = b""
        if not first:
            await end(proc)
            log.warning("the puller gave no data (exit %s)", proc.returncode)
            return 502, {"error": "no video from the robot"}, {}

        async def read():
            try:
                return await asyncio.wait_for(proc.stdout.read(httpd.CHUNK), READ_TIMEOUT)
            except TimeoutError:
                return b""
        return 200, httpd.Stream(read, lambda: end(proc), first), \
            {"Content-Type": "video/x-flv", "Cache-Control": "no-cache"}
