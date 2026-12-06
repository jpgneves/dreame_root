"""Hub alone: python -m mova_local.hub <hub.json>. Exits 1 when the hub fails, so a service manager restarts it."""
import asyncio
import logging
import sys

from . import load, read_secret, start_embedded


async def main(path):
    cfg = load(path)
    logging.basicConfig(level=cfg.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    hub = await start_embedded(cfg, read_secret(cfg.device_secret_file))
    await hub.wait()
    return 0 if hub.status.state == "stopped" else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m mova_local.hub <hub options .json>")
    sys.exit(asyncio.run(main(sys.argv[1])))
