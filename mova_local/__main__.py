"""Add-on entry point: python -m mova_local [options.json] [data dir]."""
import asyncio
import logging
import signal
import sys
from types import SimpleNamespace

from . import cloud_api, config, extras, httpd, say, uploads, voices, web
from .camera import Camera
from .discovery import Discovery
from .broker import Broker, tls_context
from .forward import Forward
from .guard import DEBUG, Guard
from .robot import Robot
from .store import Store


async def start(cfg, root, host=None):
    """Build and start every listener. Returns a namespace of the parts. TLS files are required (PLAN §4)."""
    # inferred: host None listens on every interface; keeping the ports inside the LAN is the add-on's port map.
    ctx = tls_context(cfg.tls_cert_file, cfg.tls_key_file)  # raises before anything listens
    store = Store(root)
    if cfg.ledger_import_file:  # before anything listens, so no 4/6 can precede it (R3)
        added = store.ledger_import(cfg.ledger_import_file)
        logging.getLogger(__name__).info("ledger import: %d new paths", added)
    did = cfg.device_id or store.did()  # R7: configured, else persisted on first sight
    broker = Broker(did, cfg.device_ip, learn_did=None if cfg.device_id else store.set_did)
    robot = Robot(broker, Guard(store), cfg)
    camera = Camera(robot, store, cfg.camera_pin, cfg.rt_url)  # checks rt_url before anything listens
    forward = Forward(broker, store, cfg.device_uid, cfg.device_model, cfg.region)
    robot.on_properties(forward.push_properties)
    robot.on_event(store.append_event)  # the one place events are persisted (HA-INTEGRATION §6)
    api = cloud_api.CloudApi(cfg, broker, robot, forward, store)
    await broker.start(host, cfg.broker_port, ctx)  # R11: listen on the robot's port directly
    app = SimpleNamespace(store=store, broker=broker, robot=robot, forward=forward, api=api, camera=camera)
    app.api_server = await cloud_api.serve(host, cfg.api_port, api, ctx)
    app.uploads = await uploads.serve(host, cfg.upload_http_port, uploads.Uploads(store, cfg.device_ip))  # plain HTTP (PROTOCOL §6)
    # the debug endpoint gets robot.call with the DEBUG origin fixed here, never the broker (RULES §4).
    # inferred: a debug get is one raw call (no blocks of 12, no cache update, no push to the integration)
    app.extras = extras.Extras(robot, store)
    app.say = say.Say(camera)
    app.web = await web.serve(host, cfg.web_port, robot.state,
                              lambda method, params: robot.call(method, params, web.COMMAND_TIMEOUT, DEBUG),
                              camera, app.extras, app.say)
    app.discovery = None
    if cfg.mqtt_host:  # RULES §2: empty = no discovery entities
        app.discovery = Discovery(cfg, broker, robot, store, app.extras, voices.Voices(robot, cfg))
        app.discovery.start()
    return app


async def stop(app):
    await app.say.stop()  # its shielded intercom end and viewer close run before the camera stops
    await app.camera.stop()  # before the broker: its final interupt must still reach the robot (R8)
    if app.discovery is not None:
        await app.discovery.stop()
    for server in (app.web, app.uploads, app.api_server):
        await httpd.stop(server)
    await app.broker.stop()


async def main(options="/data/options.json", root="/data"):
    cfg = config.load(options)
    logging.basicConfig(level=cfg.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    app = await start(cfg, root)
    done = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):  # Supervisor stops add-ons with SIGTERM
        loop.add_signal_handler(sig, done.set)
    await done.wait()
    await stop(app)


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:3]))
