"""Optional HA MQTT discovery (RULES §3): the `extras` set, i.e. the antiscalant sensor (31.2) and its
reset button (31/1). Nothing else: no self-test, factory-test or "water check" entity, ever (R12).

A small stdlib MQTT 3.1.1 client to HA's broker (not the robot broker). It connects only once the DID is
known from config or the persisted file (§3.1), so no topic or unique id is built from a placeholder.
The reset goes through robot.call, so the guard sees it like every other robot command.
"""
import asyncio
import json
import logging

from . import mqtt_codec as m
from .broker import RobotOffline
from .guard import INTERNAL, Denied
from .robot import RobotError
from .tables import ACTIONS, PROPERTIES

log = logging.getLogger(__name__)

BASE = "mova_local"  # inferred: RULES §3 gives mova_local/<DID> as the example base topic; also the client id stem
DID_FILE = "discovery_did"  # inferred: last DID configs were published for, so a change can clear them (§3.1)
TICK = 2.0  # inferred: seconds between availability/sensor checks and the longest wait for a packet
KEEPALIVE = 60  # inferred
CONNECT_TIMEOUT = 10.0  # inferred
BACKOFF_MAX = 30.0  # inferred: reconnect backoff 1, 2, 4 ... 30 s
ANTISCALANT = PROPERTIES["scale_inhibitor_left"]  # 31.2
RESET = ACTIONS["reset_scale_inhibitor"]  # 31/1


class Discovery:
    def __init__(self, cfg, broker, robot, store):
        self.cfg, self.broker, self.robot, self.store = cfg, broker, robot, store
        self._task = None
        self._tasks = set()
        self._connected = False
        if cfg.discovery_set != "extras":
            # inferred: PLAN §1 skips `all` in release 1; extras only, said once
            log.warning("discovery_set %r is not built yet; publishing the extras only", cfg.discovery_set)

    def start(self):
        self._task = asyncio.get_running_loop().create_task(self._run())

    async def stop(self):
        for t in [self._task, *self._tasks]:
            if t is not None:
                t.cancel()
        await asyncio.gather(*[t for t in [self._task, *self._tasks] if t is not None], return_exceptions=True)

    # topics and payloads

    def configs(self, did):
        """Retained discovery configs: {topic: payload dict}. Exactly the two extras entities."""
        base, prefix = f"{BASE}/{did}", self.cfg.discovery_prefix
        # inferred: entity names, manufacturer and icon; RULES §3 lists only the device block's fields
        device = {"identifiers": [f"{BASE}_{did}"], "name": self.cfg.device_name, "manufacturer": "MOVA",
                  "model": self.cfg.device_model}
        if self.robot.firmware:
            device["sw_version"] = self.robot.firmware
        common = {"availability_topic": f"{base}/availability", "device": device}
        return {
            f"{prefix}/sensor/{BASE}_{did}_antiscalant/config": {
                "name": "Antiscalant", "unique_id": f"{BASE}_{did}_antiscalant",
                "state_topic": f"{base}/sensor/antiscalant/state", "unit_of_measurement": "%",
                "state_class": "measurement", "icon": "mdi:water-opacity", **common},
            f"{prefix}/button/{BASE}_{did}_reset_antiscalant/config": {
                "name": "Reset antiscalant", "unique_id": f"{BASE}_{did}_reset_antiscalant",
                "command_topic": f"{base}/button/reset_antiscalant/press", "payload_press": "press", **common},
        }

    def states(self, did):
        """Retained state values to publish now: {topic: bytes}."""
        base = f"{BASE}/{did}"
        out = {f"{base}/availability": b"online" if self.broker.robot_online else b"offline"}
        value = self.robot.cache.get(ANTISCALANT)
        if value is not None and type(value[0]) is int:  # robot data: only a plain number is shown (R5)
            out[f"{base}/sensor/antiscalant/state"] = str(value[0]).encode()
        return out

    # connection

    async def _run(self):
        delay = 1.0
        while True:
            did = self.broker.did
            if did is None:  # §3.1: never build discovery before the DID is known
                await asyncio.sleep(TICK)
                continue
            self._connected = False
            try:
                await self._session(did)
            except (OSError, EOFError, ValueError, TimeoutError) as e:  # ProtocolError is a ValueError
                log.warning("HA MQTT connection failed (%s); retry in %.0f s", type(e).__name__, delay)
            delay = 1.0 if self._connected else delay  # a session that got in starts the backoff over
            await asyncio.sleep(delay)
            delay = min(delay * 2, BACKOFF_MAX)

    async def _session(self, did):
        c = self.cfg
        # inferred: plain TCP; RULES §2 has no TLS option for HA's broker (port 1883 default)
        r, w = await asyncio.wait_for(asyncio.open_connection(c.mqtt_host, c.mqtt_port), CONNECT_TIMEOUT)
        conn = _Conn(r, w)
        try:
            base = f"{BASE}/{did}"
            w.write(m.build_connect(f"{BASE}_{did}", c.mqtt_username or None, c.mqtt_password or None, KEEPALIVE,
                                    will_topic=f"{base}/availability", will_message=b"offline", will_retain=True))
            ack = await conn.recv(CONNECT_TIMEOUT)
            if not isinstance(ack, m.Connack) or ack.return_code != 0:
                raise ConnectionError("HA MQTT broker refused the connection")  # never log the credentials (R6)
            self._connected = True
            self._clear_old(conn, did)
            press = f"{base}/button/reset_antiscalant/press"
            conn.send(m.build_subscribe(1, [(press, 0)]))  # QoS 0: a redelivered press must not reset twice
            sent, firmware = {}, object()
            loop = asyncio.get_running_loop()
            last_out = loop.time()
            while True:
                if firmware != self.robot.firmware:  # the device block carries the firmware version
                    firmware = self.robot.firmware
                    for topic, payload in self.configs(did).items():
                        conn.publish(topic, json.dumps(payload, separators=(",", ":")).encode())
                    self.store.write_atomic(DID_FILE, did.encode())
                    last_out = loop.time()
                for topic, payload in self.states(did).items():
                    if sent.get(topic) != payload:
                        conn.publish(topic, payload)
                        sent[topic] = payload
                        last_out = loop.time()
                if loop.time() - last_out > KEEPALIVE / 2:
                    conn.send(m.build_pingreq())
                    last_out = loop.time()
                await w.drain()
                try:
                    pkt = await conn.recv(TICK)
                except TimeoutError:
                    continue
                if isinstance(pkt, m.Publish) and pkt.topic == press and not pkt.retain and pkt.payload == b"press":
                    self._spawn(self._reset())  # a retained "press" is stale and ignored
        finally:
            w.close()

    def _clear_old(self, conn, did):
        """§3.1: if the DID changed, empty the old retained configs before publishing new ones."""
        file = self.store.root / DID_FILE
        old = file.read_text().strip() if file.exists() else ""
        if old and old != did and old.isdigit():
            for topic in self.configs(old):
                conn.publish(topic, b"")
            log.info("discovery configs of the previous device id cleared")

    def _spawn(self, coro):
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _reset(self):
        try:
            result = await self.robot.call("action", {"siid": RESET[0], "aiid": RESET[1], "in": []}, origin=INTERNAL)
            if isinstance(result, dict) and result.get("code", 0) != 0:
                log.warning("antiscalant reset refused by the robot, code %.16r", result.get("code"))
                return
            await self.robot.get_properties([PROPERTIES["scale_inhibitor_time_left"], ANTISCALANT])  # inferred: refresh
        except (Denied, RobotOffline, RobotError, TimeoutError) as e:
            log.warning("antiscalant reset failed: %s", type(e).__name__)


class _Conn:
    def __init__(self, reader, writer):
        self.reader, self.writer, self.buf, self.queue = reader, writer, b"", []

    def send(self, data):
        self.writer.write(data)

    def publish(self, topic, payload):
        # RULES §3: retained. inferred: QoS 0; every value is republished after a reconnect anyway
        self.writer.write(m.build_publish(topic, payload, 0, None, retain=True))

    async def recv(self, timeout):
        while not self.queue:
            data = await asyncio.wait_for(self.reader.read(65536), timeout)
            if not data:
                raise EOFError("HA MQTT broker closed the connection")
            packets, self.buf = m.parse(self.buf + data)
            self.queue.extend(packets)
        return self.queue.pop(0)
