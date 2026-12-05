"""Optional HA MQTT discovery (RULES §3): the `extras` set, i.e. the antiscalant sensor (31.2) and its
reset button (31/1), plus the buttons, sensors and voice-pack select of EXTRAS §4. Nothing else: no
self-test, factory-test or "water check" entity, ever (R12).

A small stdlib MQTT 3.1.1 client to HA's broker (not the robot broker). It connects only once the DID is
known from config or the persisted file (§3.1), so no topic or unique id is built from a placeholder.
The reset goes through robot.call, so the guard sees it like every other robot command.
"""
import asyncio
import json
import logging
import re

from . import mqtt_codec as m
from . import extras as x
from . import voices as v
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
MAP_EDIT = ACTIONS["update_map_data"]  # 6/2 "ME"
# EXTRAS §4.2: suffix -> (name, (siid, aiid), in); mop again (in None) runs EXTRAS §4.3 instead
BUTTONS = {
    "voice_test_sound": ("Voice test sound", ACTIONS["play_sound"], []),
    "find_pet": ("Find pet", ACTIONS["start_custom"], [{"piid": 1, "value": 22}, {"piid": 10, "value": '{"findpet":""}'}]),
    "mop_again_dirty_areas": ("Mop again (dirty areas)", None, None),
    "cancel_mop_again": ("Cancel mop again", MAP_EDIT, [{"piid": 4, "value": '{"cr":0}'}]),
    "skip_current_area": ("Skip current area", MAP_EDIT, [{"piid": 4, "value": '{"skipclean":1}'}]),
}
SENSORS = {"schedules": "Schedules", "extra_zone_status": "Extra zone status",
           "second_clean_status": "Second clean status"}  # EXTRAS §4.5
SECOND_CLEAN = PROPERTIES["second_cleaning_status"]  # 27.8
AREA_STATUS = PROPERTIES["add_cleaning_area_status"]  # 27.10
AREA_RESULT = PROPERTIES["add_cleaning_area_result"]  # 27.11


class Discovery:
    def __init__(self, cfg, broker, robot, store, extras, voices=None):
        self.cfg, self.broker, self.robot, self.store, self.extras, self.voices = cfg, broker, robot, store, extras, voices
        self._packs = []  # voice catalogue as of the last configs(): the select's options
        self._resend = False  # republish the select state after an install (EXTRAS §5.2 step 6)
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
        """Retained discovery configs: {topic: payload dict}. Exactly the extras entities."""
        base, prefix = f"{BASE}/{did}", self.cfg.discovery_prefix
        # inferred: entity names, manufacturer and icon; RULES §3 lists only the device block's fields
        device = {"identifiers": [f"{BASE}_{did}"], "name": self.cfg.device_name, "manufacturer": "MOVA",
                  "model": self.cfg.device_model}
        if self.robot.firmware:
            device["sw_version"] = self.robot.firmware
        common = {"availability_topic": f"{base}/availability", "device": device}
        p = re.sub(r"[^a-z0-9]+", "_", self.cfg.device_name.lower()).strip("_")  # EXTRAS §4.1 <P>

        def pinned(component, suffix):  # EXTRAS §4.1: ids pinned with default_entity_id
            pin = {"default_entity_id": f"{component}.{p}_{suffix}"} if p else {}
            return {"unique_id": f"{BASE}_{did}_{suffix}", **pin}
        out = {
            f"{prefix}/sensor/{BASE}_{did}_antiscalant/config": {
                "name": "Antiscalant", "unique_id": f"{BASE}_{did}_antiscalant",
                "state_topic": f"{base}/sensor/antiscalant/state", "unit_of_measurement": "%",
                "state_class": "measurement", "icon": "mdi:water-opacity", **common},
            f"{prefix}/button/{BASE}_{did}_reset_antiscalant/config": {
                "name": "Reset antiscalant", "unique_id": f"{BASE}_{did}_reset_antiscalant",
                "command_topic": f"{base}/button/reset_antiscalant/press", "payload_press": "press", **common},
        }
        for suffix, (name, _, _) in BUTTONS.items():
            out[f"{prefix}/button/{BASE}_{did}_{suffix}/config"] = {
                "name": name, **pinned("button", suffix), "command_topic": f"{base}/button/{suffix}/press",
                "payload_press": "press", **common}
        for suffix, name in SENSORS.items():
            out[f"{prefix}/sensor/{BASE}_{did}_{suffix}/config"] = {
                "name": name, **pinned("sensor", suffix), "state_topic": f"{base}/sensor/{suffix}/state",
                "json_attributes_topic": f"{base}/sensor/{suffix}/attributes", **common}
        self._packs = v.catalogue() if self.voices is not None else []
        if self._packs:  # EXTRAS §4.6: only with at least one pack that has a file
            out[f"{prefix}/select/{BASE}_{did}_voice_pack/config"] = {
                "name": "Voice pack", **pinned("select", "voice_pack"), "command_topic": f"{base}/select/voice_pack/set",
                "state_topic": f"{base}/select/voice_pack/state", "options": [e["label"] for e in self._packs], **common}
        return out

    def states(self, did):
        """Retained state values to publish now: {topic: bytes}."""
        base = f"{BASE}/{did}"
        out = {f"{base}/availability": b"online" if self.broker.robot_online else b"offline"}
        value = self.robot.cache.get(ANTISCALANT)
        if value is not None and type(value[0]) is int:  # robot data: only a plain number is shown (R5)
            out[f"{base}/sensor/antiscalant/state"] = str(value[0]).encode()
        for suffix, (state, attributes) in self.sensors().items():
            if state is not None:  # EXTRAS §4.5: an unknown value publishes no state
                out[f"{base}/sensor/{suffix}/state"] = state.encode()
                out[f"{base}/sensor/{suffix}/attributes"] = json.dumps(attributes, separators=(",", ":")).encode()
        active = self.robot.cache.get(v.VOICE_ID, (None,))[0]
        if self._packs and isinstance(active, str):  # EXTRAS §5.2: 7.2 unknown publishes no state
            # "None" is HA's MQTT select payload for an unknown option
            label = next((e["label"] for e in self._packs if e["key"].upper() == active.upper()), "None")
            out[f"{base}/select/voice_pack/state"] = label.encode()
        return out

    def sensors(self):
        """EXTRAS §4.5: {suffix: (state or None, attributes)} from the cache. Never raises (decode does not)."""
        def number(key):  # robot data: only a plain int counts as known (R5)
            value = self.robot.cache.get(key, (None,))[0]
            return value if type(value) is int else None
        schedules = self.robot.cache.get(x.SCHEDULE, (None,))[0]
        rows = [x.decode(e) for e in x.entries(schedules)] if isinstance(schedules, str) else None
        second, status, result = number(SECOND_CLEAN), number(AREA_STATUS), number(AREA_RESULT)
        zone = ({1: "going to extra area", 2: "cleaning extra area"}.get(status)
                or {1: "extra area unreachable", 2: "extra cleaning completed"}.get(result)
                or ("idle" if status is not None or result is not None else None))
        return {
            "schedules": (None if rows is None else str(len(rows)), {"schedules": rows}),
            "extra_zone_status": (zone, {"status": status, "result": result}),
            "second_clean_status": (None if second is None else "running" if second == 1 else "idle", {"value": second}),
        }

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
            presses = {f"{base}/button/{s}/press": s for s in ("reset_antiscalant", *BUTTONS)}
            conn.send(m.build_subscribe(1, [(t, 0) for t in presses]))  # QoS 0: a redelivered press must not run twice
            select, selectable = f"{base}/select/voice_pack/set", False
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
                    if self._packs and not selectable:
                        conn.send(m.build_subscribe(2, [(select, 0)]))
                        selectable = True
                if self._resend:
                    self._resend = False
                    sent.pop(f"{base}/select/voice_pack/state", None)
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
                if isinstance(pkt, m.Publish) and pkt.topic in presses and not pkt.retain and pkt.payload == b"press":
                    self._spawn(self._press(presses[pkt.topic]))  # a retained "press" is stale and ignored
                elif isinstance(pkt, m.Publish) and pkt.topic == select and selectable and not pkt.retain:
                    self._spawn(self._select(pkt.payload))  # a retained selection is stale and ignored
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

    async def _press(self, suffix):
        if suffix == "reset_antiscalant":
            return await self._reset()
        if suffix == "mop_again_dirty_areas":
            return await self.extras.mop_again()
        _, (siid, aiid), ins = BUTTONS[suffix]
        try:
            result = await self.robot.call("action", {"siid": siid, "aiid": aiid, "in": ins}, origin=INTERNAL)
            code = result.get("code", 0) if isinstance(result, dict) else None
            log.info("button %s pressed, robot answered code %.16r", suffix, code)  # EXTRAS §4.2: code only
        except (Denied, RobotOffline, RobotError, TimeoutError) as e:
            log.warning("button %s failed: %s", suffix, type(e).__name__)

    async def _select(self, payload):
        try:
            await self.voices.install(payload.decode("utf-8"))
        except UnicodeDecodeError:
            log.info("voice pack select: payload is not UTF-8; ignored")
        finally:
            self._resend = True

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
