"""Cloud HTTP API for the HA integration (HA-INTEGRATION §2-§3), HTTPS on api_port.

The integration's headers, `sign` and `timestamp` are never validated (§2.2). Never 401 (§2.4).
503 until the DID is known (PLAN §1), so `unknown` never reaches the integration.
"""
import asyncio
import hashlib
import json
import logging
import re
import secrets
import time

from . import httpd
from .broker import RobotOffline
from .guard import RELAY, Denied
from .photos import Photos
from .robot import RobotError

log = logging.getLogger(__name__)

RELAY_TIMEOUT = 15.0  # HA-INTEGRATION §3.5
DEDUP_TTL = 60.0  # HA-INTEGRATION §3.5: keep finished relay results about 60 s
TOKEN_TTL = 86400  # HA-INTEGRATION §2.4: a long expires_in, as the reference
LOGIN_UID = "local"  # inferred: the login uid is only the integration's MQTT username, which the broker ignores
TENANT_ID = "000000"  # inferred: "<any>" in the spec
DOWNLOAD_TTL = 3600  # inferred: Expires in the download URL; the integration caches it 30 min
_SEND = re.compile(r"/dreame-iot-com(-[^/]*)?/device/sendCommand")
_CC = re.compile(r"[a-z]{2}")
_KEY = re.compile(r"([0-9]{1,5})\.([0-9]{1,5})")
_HOST = re.compile(r"[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?")
MAP_PREFIX = "iot/tmp/000000/"
HISTORY_LIMIT = 50  # inferred: used when limit is missing or invalid; the integration sends 50 (§3.7)
KV_DEFAULTS = {"prop.s_ai_config": "{\"privacyAuthed\": true}"}  # HA-INTEGRATION §8.1
KV_MAX_KEYS = 1000  # inferred: keeps kv.json bounded; the app and integration use a handful of keys


def _int(v):
    """An int from a JSON int or a decimal string, else None (body fields are data, R5)."""
    # inferred: the integration's from/limit types are not fixed by §3.7, so decimal strings are accepted too
    if type(v) is int:
        return v
    return int(v) if isinstance(v, str) and v.isascii() and v.isdigit() and len(v) <= 15 else None


def ok(data):
    return {"code": 0, "success": True, "msg": None, "data": data}


def fail(msg):
    return {"code": -1, "success": False, "msg": msg}


class CloudApi:
    def __init__(self, cfg, broker, robot, forward, store, monotonic=time.monotonic, clock=time.time):
        self.cfg, self.broker, self.robot, self.forward, self.store = cfg, broker, robot, forward, store
        self._mono, self._clock = monotonic, clock
        self.photos = Photos(robot, store, cfg.obstacle_photos)
        self._relays = {}  # (integration id, data hash) -> [task, finished at]
        self._routes = {
            "/dreame-auth/oauth/token": self._login,
            "/dreame-auth/oauth/refresh": self._login,
            "/dreame-user-iot/iotuserbind/device/listV2": self._device_list,
            "/dreame-user-iot/iotuserbind/device/getDeviceListByHomeV2": self._device_list,
            "/dreame-user-iot/iotuserbind/device/info": self._device_info,
            "/dreame-user-iot/iotstatus/devOTCInfo": self._otc,
            "/dreame-user-iot/iotstatus/props": self._props,
            "/dreame-user-iot/iotfile/getDownloadUrl": self._download_url,
            "/dreame-user-iot/iotfile/getOss1dDownloadUrl": self._download_url,
            "/dreame-user-iot/iotstatus/history": self._history,
            "/dreame-user-iot/iotstatus/getDeviceData": self._history,  # §3.7: same handler for other clients
            "/dreame-user-iot/iotuserdata/getDeviceData": self._kv_get,
            "/dreame-user-iot/iotuserdata/setDeviceData": self._kv_set,
        }

    async def handle(self, req):
        if self.broker.did is None:  # inferred: every route, login included
            return 503, fail("robot not seen yet"), {"Retry-After": "30"}  # retried by the integration (§2.4)
        if req.method == "GET" and req.path.startswith("/files/"):
            return self._file(req.path[len("/files/"):])
        if req.method == "POST" and req.path == "/file-bridge/user/getDeiviceFile":  # vendor spelling (§3.11)
            return await self._device_file(req)
        if req.method != "POST":
            return 404, {"error": "not found"}, {}
        fn = self._routes.get(req.path) or (self._send_command if _SEND.fullmatch(req.path) else None)
        if fn is None:
            await req.body()
            log.info("unknown API path %.80r", req.path)
            return 200, ok({}), {}  # HA-INTEGRATION §3.12
        return 200, await fn(req), {}

    # §3.1
    async def _login(self, req):
        form = await req.form()
        country, lang = form.get("country", ""), form.get("lang", "")
        return {"access_token": secrets.token_hex(16), "refresh_token": secrets.token_hex(16),
                "expires_in": TOKEN_TTL, "token_type": "bearer", "scope": "all", "uid": LOGIN_UID,
                "region": self.cfg.region,
                # inferred: echo a valid two-letter country/lang from the form, else region / "en"
                "country": country if _CC.fullmatch(country) else self.cfg.region,
                "lang": lang if _CC.fullmatch(lang) else "en", "tenant_id": TENANT_ID}

    def device_record(self):
        """HA-INTEGRATION §3.3. masterUid from config only (R7)."""
        did, c = self.broker.did, self.cfg
        return {"did": int(did), "model": c.device_model, "subModel": c.device_model, "masterUid": c.device_uid,
                "bindDomain": f"{c.advertise_host}:{c.broker_port}",
                "property": json.dumps({"iotId": f"{did}-local"}), "mac": c.mac or "00:00:00:00:00:00",
                "ver": self.robot.firmware or "", "name": c.device_name, "customName": c.device_name,
                "deviceInfo": {"model": c.device_model, "displayName": c.device_name}}

    # §3.2
    async def _device_list(self, req):
        await req.body()
        return ok({"page": {"records": [self.device_record()], "total": 1, "size": 20, "current": 1}})

    async def _device_info(self, req):
        await req.body()
        return ok(self.device_record())

    # §3.4
    async def _otc(self, req):
        await req.body()
        # inferred: the robot's own last _otc.info params; nothing invented (no netif/ap of our own).
        params = {"model": self.cfg.device_model, **({"fw_ver": self.robot.firmware} if self.robot.firmware else {}),
                  **self.robot.otc}
        return ok({"otcInfo": {"params": params}})

    # §3.6
    async def _props(self, req):
        keys = (await req.json()).get("keys")
        keys = [keys] if isinstance(keys, str) else keys if isinstance(keys, list) else []
        out = []
        for key in keys:
            m = _KEY.fullmatch(key) if isinstance(key, str) else None
            if m is None:
                continue  # inferred: a malformed key is skipped
            pair = int(m[1]), int(m[2])
            item = {"siid": pair[0], "piid": pair[1], "did": self.broker.did}
            value = self.props_value(pair)
            if value is None:
                out.append({**item, "value": None, "code": -1})  # inferred: no value known reads as code -1
            else:
                out.append({**item, "value": value[0], "code": 0, "updateDate": value[1]})
        return ok(out)

    def synthetic(self):
        """The synthetic I-frame when the switch is on and a saved map exists (HA-INTEGRATION §5.2), else None."""
        return self.forward.synthetic_iframe() if self.cfg.synthetic_iframe else None

    def props_value(self, pair):
        """(value, updateDate ms) for props, or None. 6.2 never; 6.1 only as the synthetic I-frame (§3.6)."""
        if pair == (6, 1):
            blob = self.synthetic()
            return None if blob is None else (blob, int(self._clock() * 1000))
        if pair == (6, 2):
            return None
        return self.robot.cache.get(pair)  # exactly as the robot reported it (6.3 may be a str or a list)

    # §3.7, §6
    async def _history(self, req):
        body = await req.json()
        since, limit = _int(body.get("from")), _int(body.get("limit"))
        limit = limit if limit is not None and limit > 0 else HISTORY_LIMIT
        if "piid" in body:  # property history: empty, except 6.1 as the synthetic I-frame
            blob = self.synthetic() if (str(body.get("siid")), str(body.get("piid"))) == ("6", "1") else None
            return ok({"list": [] if blob is None else
                       # inferred: time = now, the synthetic frame has no robot time of its own
                       [{"siid": 6, "piid": 1, "time": int(self._clock()), "value": json.dumps([blob])}]})
        if "aiid" in body:
            return ok({"list": []})  # inferred: no action history is kept
        # inferred: siid/eiid filter only when given; from <= 0 or missing means no lower bound
        events = self.store.read_events(limit, body.get("siid"), body.get("eiid"), since if since else None)
        log.info("history request siid %.8r eiid %.8r from %r: %d events", body.get("siid"), body.get("eiid"), since, len(events))
        return ok({"list": [{"siid": ev.get("siid"), "eiid": ev.get("eiid"), "time": ev.get("t"),
                             "value": json.dumps(ev.get("arguments"), separators=(",", ":"))} for ev in events]})

    # §8.1
    async def _kv_get(self, req):
        keys = (await req.json()).get("model")
        keys = [keys] if isinstance(keys, str) else keys if isinstance(keys, list) else []  # inferred: one str = one key
        data = {**KV_DEFAULTS, **self.store.kv_all()}
        return ok({k: data[k] for k in keys if isinstance(k, str) and k in data})

    # §8.2
    async def _kv_set(self, req):
        updates = (await req.json()).get("model")
        # inferred: values are strings (§8.1); anything else is refused rather than stored in another type
        if not (isinstance(updates, dict) and all(isinstance(v, str) for v in updates.values())):
            return fail("malformed key-value update")
        if not self.store.kv_set(updates, max_keys=KV_MAX_KEYS):
            return fail("key-value store full")
        return {"code": 0, "success": True, "msg": None, "result": True, "data": True}  # top-level result (§8.2)

    # §3.9
    def stored(self, name):
        """The stored upload for an object name, or None. Exact lookup only, never a fallback (R9)."""
        if not isinstance(name, str):
            return None
        try:
            path = self.store.resolve_upload(name.lstrip("/"))
        except ValueError:
            return None
        return path if path.is_file() and not path.name.endswith(".part") else None

    async def _download_url(self, req):
        # inferred: getOss1dDownloadUrl's name ("minus its first character") gets the same exact lookup;
        # a name that then no longer resolves gets "" (no guessing at the missing character, R9).
        body = await req.json()
        name = body.get("filename")
        if self.stored(name) is None:
            log.info("download URL asked for an object that is not stored")
            return ok("")
        name = name.lstrip("/")
        host = req.headers.get("host", "")
        if not _HOST.fullmatch(host):  # inferred: a bad Host header falls back to the integration's API name
            host = f"{self.cfg.region}.{self.cfg.iot_domain}:{self.cfg.api_port}"
        t = int(self._clock()) + DOWNLOAD_TTL
        # the URL must already hold a "?": the integration appends &current=<ts> (§3.9)
        return ok(f"https://{host}/files/{name}?Expires={t}&obj={name}")

    # §3.10
    def _file(self, name):
        name = name.split("&current=", 1)[0]
        if name.startswith(MAP_PREFIX):
            name = name[len(MAP_PREFIX):]
        path = self.stored(name)
        if path is None:
            return 404, {"error": "not found"}, {}
        # shortcut: whole file in memory; map files are small, stream it if large files are ever served here
        return 200, path.read_bytes(), {}

    # §3.11, §7
    async def _device_file(self, req):
        info = (await req.json()).get("fileinfo")  # inferred: a dict is accepted as well as the JSON string
        try:
            info = json.loads(info) if isinstance(info, str) else info
        except ValueError:
            info = None
        data = await self.photos.get(info.get("filename") if isinstance(info, dict) else None)
        if data is None:
            return 404, {"error": "not found"}, {}
        return 200, data, {"Content-Type": "image/jpeg"}  # inferred: §3.11 says only "raw file bytes"

    # §3.5
    async def _send_command(self, req):
        body = await req.json()
        data = body.get("data")
        if not isinstance(data, dict):
            return fail("malformed command")
        # PLAN §3 R3: integration id + hash of data; sign/timestamp sit outside data and may change on retry.
        # inferred: failures and denials are kept for the same 60 s, so a retry after a timeout is not re-sent.
        key = (str(data.get("id")), hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest())
        now = self._mono()
        for k, (_, done) in list(self._relays.items()):
            if done is not None and now - done > DEDUP_TTL:
                del self._relays[k]
        entry = self._relays.get(key)
        if entry is None:
            entry = self._relays[key] = [asyncio.get_running_loop().create_task(self._relay(data)), None]
            entry[0].add_done_callback(lambda _t, e=entry: e.__setitem__(1, self._mono()))
        else:
            log.info("repeated sendCommand: answered from the first relay, nothing sent again")
        # shield: an integration that gives up at 6 s must not cancel the relay its retry waits for
        return await asyncio.shield(entry[0])

    async def _relay(self, data):
        method, params = data.get("method"), data.get("params")
        try:
            if method == "get_properties":
                async with asyncio.timeout(RELAY_TIMEOUT):  # 15 s for the whole relay, however many blocks
                    result = await self._get_properties(params)
            else:
                result = await self.robot.call(method, params, RELAY_TIMEOUT, RELAY)
                if method == "action":  # set_properties and wifi.info params are lists, not one action
                    result = self.after_action(params, result)
        except Denied as e:
            return fail(str(e))
        except RobotOffline:
            return fail("robot offline")
        except TimeoutError:
            return fail("robot did not answer in time")
        except RobotError:
            return fail("robot returned an error")
        return {"code": 0, "success": True, "data": {"id": data.get("id"), "result": result}}

    def after_action(self, params, result):
        """Hooks on a relayed action the robot answered (HA-INTEGRATION §3.5)."""
        action = params.get("siid"), params.get("aiid")
        if action == (2, 1):
            # inferred: cleared once the robot answered the start, not when the request arrives
            self.forward.clear_path()  # a new clean starts (PROTOCOL §4.5 step 4)
        elif action == (6, 1):
            blob = self.synthetic()
            if blob is not None and (result is None or isinstance(result, dict)):
                # inferred: a reply with no result (docked robot "answers with nothing") gets a fresh one
                result = result if result is not None else {"code": 0}
                out = result.get("out") if isinstance(result.get("out"), list) else []
                out = [i for i in out if not (isinstance(i, dict) and i.get("piid") == 1)]
                result = {**result, "out": out + [{"piid": 1, "value": blob}]}
        return result

    async def _get_properties(self, params):
        try:
            pairs = [(p["siid"], p["piid"]) for p in params]
        except (TypeError, KeyError):
            raise Denied("R1", "malformed property list") from None
        if not pairs:
            raise Denied("R1", "malformed property list")
        raw = await self.robot.get_properties(pairs, RELAY_TIMEOUT, RELAY)
        # robot data (R5): an item without int siid and piid crashes the integration's start (KeyError 'piid',
        # observed live on fw 4.3.9), so it is dropped here
        items = [it for it in raw if isinstance(it, dict) and type(it.get("siid")) is int and type(it.get("piid")) is int]
        if len(items) < len(raw):
            log.info("get_properties: dropped %d robot items without siid/piid, first %.200r",
                     len(raw) - len(items), next(it for it in raw if not any(it is i for i in items)))
        # §3.5: fill what the robot left out from the cache (code 0); the integration keeps what it gets.
        got = {(it["siid"], it["piid"]) for it in items}
        for pair in pairs:
            if pair not in got and pair in self.robot.cache:
                got.add(pair)
                items.append({"did": self.broker.did, "siid": pair[0], "piid": pair[1],
                              "value": self.robot.cache[pair][0], "code": 0})
        return items


async def serve(host, port, api, ssl_context):
    return await httpd.serve(host, port, api.handle, ssl=ssl_context)
