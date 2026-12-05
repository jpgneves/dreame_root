"""Hub entry point: python -m mova_local.hub <hub.json>."""
import asyncio
import logging
import sys
from types import SimpleNamespace

from .. import httpd
from . import load, read_secret, stun
from .flv import Flv
from .mqtt import TxBroker, psk_context


async def start(cfg, secret, host=None):
    """Start the broker, STUN agent and FLV server. Any failure raises before the hub reports ready."""
    # inferred: one process instead of the reference's four, so a dead part cannot be left running alone
    broker = TxBroker(cfg.product_key, cfg.device_name)
    ctx = psk_context(cfg.product_key + cfg.device_name, secret)  # identity = <PK><DN> (VIDEO §5.4)
    hub = SimpleNamespace(broker=broker)
    hub.mqtt = await asyncio.start_server(broker.handle, host, cfg.mqtt_port, ssl=ctx)
    hub.stun, hub.udp = await stun.start(cfg.stun_ips, cfg.stun_port)
    hub.flv = await httpd.serve(host, cfg.flv_port, Flv(cfg, broker).handle)
    return hub


async def stop(hub):
    for t in hub.udp:
        t.close()
    await httpd.stop(hub.flv)
    hub.mqtt.close()
    for s in list(hub.broker._sessions):
        s.close()
    await hub.mqtt.wait_closed()


async def main(path):
    cfg = load(path)
    logging.basicConfig(level=cfg.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    await start(cfg, read_secret(cfg.device_secret_file))
    await asyncio.Event().wait()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m mova_local.hub <hub options .json>")
    asyncio.run(main(sys.argv[1]))
