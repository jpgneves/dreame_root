# mova-local: cloud API for the Home Assistant integration (clean-room spec)

This file describes what the Tasshack `dreame_vacuum` integration (v2.0.3, MIT) expects from the vendor cloud when it runs with account type "MOVA" (Dreame-cloud mode), and how the add-on must answer.
Conventions, evidence tags and placeholders: see `PROTOCOL.md` §0.

The integration's side is documented from Tasshack `dreame_vacuum` itself.

## 1. Integration setup the add-on assumes

- Account type: MOVA. Country/region: `eu`. Username and password: anything; the add-on accepts every login [unverified].
- DNS: `eu.iot.mova-tech.com` → `<HA_IP>`; the integration calls `https://eu.iot.mova-tech.com:13267/...` [observed].
- The integration connects its own MQTT client to the `bindDomain` (`host:port`) from the device record (§3.3) [Tasshack: protocol.py:1114, 1135-1160].
- Two local patches to the integration are currently needed (§9).

## 2. HTTP conventions

### 2.1 Transport
- HTTPS on 13267, HTTP/1.1 with keep-alive. The integration's own TLS client checks the server chain (PROTOCOL.md §3) [Tasshack: protocol.py:763-876, 162-206].
- Responses may be plain, gzip or deflate, and may be chunked or use Content-Length. Send a Content-Length or chunked encoding: without either the client reads until the connection closes [Tasshack: protocol.py:835-858].

### 2.2 What the integration sends
All API calls are POST. Ignore all of the following; never validate them [inferred: the fake cloud has no secrets to check against].
- Headers: `User-Agent`, `authorization: Basic <vendor app constant>`, `tenant-id`, `dreame-auth: <access_token>` (after login), `dreame-meta`, `dreame-rlc` (encrypted region/lang/country), `dreame-psd: new` (MOVA only), `content-type`, `accept-encoding: gzip` [observed].
- JSON body: the call's fields plus `sign` (an MD5 signature) and `timestamp` (ms) [Tasshack: protocol.py:988-994, 909-917].

### 2.3 Response envelope
`{"code": 0, "success": true, "msg": null, "data": <payload>}`. The integration checks `code == 0` and/or the presence of `data` (or `result` for one call, §8.2) [Tasshack: protocol.py:1311, 1320, 1417-1429, 1498-1501].

### 2.4 Status codes and auth
- Never answer 401.
  - On 401 the integration re-logs in and retries once, but only if the body has no `code` or `code` 401.
  - Any other code puts the integration into "session invalid / re-authenticate".
  [Tasshack: protocol.py:955-960, 1619-1625]
- 429, 502, 503, 504 are retried with backoff. Other non-200 statuses count as a failure; after 5 failures in a row the integration marks the cloud disconnected [Tasshack: protocol.py:1602-1633].
- The integration re-logs in when the token has 600 s or less left [Tasshack: protocol.py:949-953]. Return a long `expires_in` (the reference uses 86400) [observed].

## 3. Endpoints

Paths below are under `https://<REGION>.iot.mova-tech.com:13267`. Field names come from the decoded string table in Tasshack `protocol.py`:42 (decoded at :1178).

### 3.1 Login: `POST /dreame-auth/oauth/token`
- Content-Type `application/x-www-form-urlencoded`. Body is either:
  - `grant_type=password&scope=all&platform=ANDROID&type=account&username=<u>&password=<md5>[&country=..&lang=..]`, or
  - `grant_type=refresh_token&scope=all&platform=ANDROID&type=account&refresh_token=<t>`
  [Tasshack: protocol.py:1211-1221].
- Reply 200 with the fields at the top level, not under `data` [Tasshack: protocol.py:1222-1234]:
```json
{"access_token": "<any>", "refresh_token": "<any>", "expires_in": 86400, "token_type": "bearer",
 "scope": "all", "uid": "<any>", "region": "eu", "country": "<cc>", "lang": "<ll>", "tenant_id": "<any>"}
```
- `uid` here becomes the integration's MQTT username only. The topic uid comes from `masterUid` (§3.3) [Tasshack: protocol.py:1037, 1111, 1228].
- Optional: `domain`. Also accept `POST /dreame-auth/oauth/refresh` with the same reply (the reference does) [observed].

### 3.2 Device list: `POST /dreame-user-iot/iotuserbind/device/listV2`
- Also accept `.../device/getDeviceListByHomeV2` [observed].
- Reply `data = {"page": {"records": [<device record>], "total": 1, "size": 20, "current": 1}}` [Tasshack: protocol.py:1268, 1309-1313].
- Each record needs `model`, `did`, `mac`, and a non-empty `customName` or `deviceInfo.displayName` [Tasshack: protocol.py:1270-1279].

### 3.3 Device info: `POST /dreame-user-iot/iotuserbind/device/info`
Body `{"did": "<DID>"}`. Reply `data` = the device record [Tasshack: protocol.py:1315-1322, 1110-1119]:
```json
{"did": 1234567890, "model": "mova.vacuum.r2582a", "subModel": "mova.vacuum.r2582a",
 "masterUid": "<UID>", "bindDomain": "<HA_IP>:19974",
 "property": "{\"iotId\":\"<DID>-local\"}", "mac": "<MAC or 00:00:00:00:00:00>",
 "ver": "<firmware from dev_start / _otc.info>", "name": "<name>", "customName": "<name>",
 "deviceInfo": {"model": "mova.vacuum.r2582a", "displayName": "<name>"}}
```
- `masterUid` is the uid in the integration's MQTT subscription (PROTOCOL.md §4.2). Keep it at the configured value (default empty). Do not change it when the robot reports another uid [inferred from ].
- `bindDomain` = `<host>:<port>` of our MQTT broker. The integration connects there [Tasshack: protocol.py:1135-1160]. The reference hard-codes port 19974 [observed]. Make it a config value.
- `property` is a JSON string. The integration reads `iotId` from it [Tasshack: protocol.py:1115-1119].
- `did`: the reference sends an integer when numeric [observed]. The integration compares `str(d["did"])` in one place [Tasshack: protocol.py:1339].

### 3.4 OTC info: `POST /dreame-user-iot/iotstatus/devOTCInfo`
- Body `{"did"}`. Reply `data = {"otcInfo": {"params": {...}}}`. The `params` are merged over the device record [Tasshack: protocol.py:1323-1332].
- The reference sends `hw_ver`, `fw_ver`, `model`, `netif {localIp, mask, gw}`, `ap {siid, bssid, rssi}` [observed].
- If `otcInfo` is missing, the integration falls back to the device list [Tasshack: protocol.py:1333-1347].

### 3.5 Send command: `POST /dreame-iot-com<suffix>/device/sendCommand`
- `<suffix>` is `-` plus the first dot-separated label of the `bindDomain` host. With `bindDomain = 203.0.113.10:19974` (documentation IP) the path becomes `/dreame-iot-com-203/device/sendCommand`. With an empty host the suffix is empty [Tasshack: protocol.py:1396-1403]. Route any suffix to one handler.
- Body [Tasshack: protocol.py:1404-1413]:
```json
{"did": "<DID>", "id": 57, "data": {"did": "<DID>", "id": 57, "method": "action",
 "params": {"did": "<DID>", "siid": 6, "aiid": 1, "in": [...]}}, "sign": "...", "timestamp": 0}
```
- Behaviour: relay `method`/`params` to the robot (PROTOCOL.md §4.3), wait up to 15 s, and reply [observed]:
```json
{"code": 0, "success": true, "data": {"id": 57, "result": <robot data.result>}}
```
- On failure (robot offline, timeout): `{"code": -1, "success": false, "msg": "<reason>"}` [observed]. If `success` is true but `result` is missing, the integration retries once [Tasshack: protocol.py:1423-1426].
- Duplicate requests (required): the integration's HTTP client times out after 6 s by default and re-POSTs the identical body, same `id`, up to twice [Tasshack: protocol.py:1574-1606]. The relay waits up to 15 s, so a slow robot reply produces duplicates. Key in-flight and recently finished relays by the integration's `id` (keep results about 60 s). A repeated `id` waits for, or returns, the first result and is never sent to the robot again. This matters most for 4/6 (RULES.md R3).
- Safety (required): the relay enforces RULES.md R1-R4 like every other path. A denied call returns `{"code": -1, "success": false, "msg": "<rule>"}`. Stock Tasshack never sends 4/6 itself (the action is only defined, Tasshack `types.py`:1981), but a user can call arbitrary actions through it [inferred].
- Extra handling while relaying:
  - `get_properties`: if the robot answered only part of the requested list, append the missing items from the property cache (`code` 0). The integration keeps exactly what it gets back [observed].
  - Action 2/1 (start): clear the collected path (PROTOCOL.md §4.5) [observed].
  - Action 6/1 (request map): if a synthetic I-frame is available (§5), put it into `result.out` as `{"piid":1,"value":<blob>}`, replacing an existing piid 1 item [observed].
  - Optional saved-map selection before room/zone clean (PROTOCOL.md §9).

### 3.6 Last property values: `POST /dreame-user-iot/iotstatus/props`
- Body `{"did", "keys": "<siid>.<piid>"}`. `keys` may be one string or a list [Tasshack: protocol.py:1518-1524; map.py:565, 1473].
- Reply `data` = list of `{"siid": 6, "piid": 3, "value": <cached>, "code": 0, "did": "<DID>", "updateDate": <ms>}` [observed].
- Special cases [observed]:
  - 6.1 returns the synthetic I-frame (§5), or `{"value": null, "code": -1}` when there is none.
  - 6.2 always returns `code -1`.
- The integration reads 6.3 two ways (open question):
  - `Tasshack `map.py`:1473-1476` uses `data[0].value` as the object name and `updateDate` as its time.
  - `Tasshack `map.py`:565-568` takes `data[0].value[0]`, i.e. it expects the value to be a list.
  Return the value exactly as the robot reported it.

### 3.7 History (events and property history): `POST /dreame-user-iot/iotstatus/history`
- This is the path Tasshack uses for `get_device_data` [Tasshack: protocol.py:1532-1554]. The reference instead serves events on `/iotstatus/getDeviceData` and answers `/history` with an empty list [observed]. So with the reference the integration's cleaning history most likely never sees stored events (unproven;  lists it under "To verify"). Serve §6 on `/history`. Also route `/iotstatus/getDeviceData` to the same handler for other clients [inferred].
- Body [Tasshack: protocol.py:1532-1549]:
```json
{"uid": "<UID>", "did": "<DID>", "from": 1764000000, "limit": 50, "siid": "4",
 "eiid": "1", "region": "eu", "type": 3}
```
  `eiid` for events; `piid` for property history; `aiid` for action history.
- `from` is a lower bound (oldest time wanted). Results are newest first [inferred from integration usage]:
  - the cleaning history passes `from = FIRST_CLEANING_DATE` (12.1), or now when there is no clean yet [Tasshack: device.py:1908-1928];
  - the map code sets its next `from` to `list[0].time + 1` [Tasshack: map.py:229-255].
  The reference treats `from` as an upper bound [observed]. Do not copy that.
- Reply `data = {"list": [{"siid": 4, "eiid": 1, "time": <unix s>, "value": "<JSON string>"}, ...]}`. The integration reads `item["history"]` if present, else `item["value"]`, then `json.loads` it [Tasshack: device.py:1932-1936].
- For property history (`piid`): return `{"list": []}`, except 6.1, which may return the synthetic I-frame as `value = JSON array [<blob>]` [observed]. In Dreame-cloud mode the map code does not use property history: `_request_map_from_cloud` returns early [Tasshack: map.py:207-209].

### 3.8 Key-value store: `POST /dreame-user-iot/iotuserdata/getDeviceData` and `/setDeviceData`
See §8.

### 3.9 File download URL: `POST /dreame-user-iot/iotfile/getDownloadUrl` and `/getOss1dDownloadUrl`
- Request bodies [Tasshack: protocol.py:1487-1516]:
  - `getDownloadUrl`: `{"did","model","filename":<object name>,"region"}`. Note the key `model` is sent too.
  - `getOss1dDownloadUrl`: `{"did","uid","model","filename":<object name minus its first character>,"region"}`.
- Resolve the object name to a stored upload. Strip a leading `/`. Tolerate the `ali_dreame//<DID>/` double slash. If nothing matches, reply `data: ""`. Never fall back to "newest file": that once served a wrong blob as the map [observed].
- Reply `data` = an https URL string on the same host and port the integration used for the API. That host's certificate passes the same TLS check (§2.1) [Tasshack: protocol.py:1467-1485]. The URL must already contain a `?`, because the integration appends `&current=<ts>` when it reuses a cached URL (cache 30 min) [Tasshack: map.py:590-610]. Example: `https://eu.iot.mova-tech.com:13267/files/ali_dreame//<DID>/9?Expires=<t>&obj=<name>`. The reference takes the host from the request `Host` header [observed].

### 3.10 File fetch: `GET /files/<object name>`
- Serves the stored upload. Strip anything from `&current=` onward if it landed in the path, and strip a leading `iot/tmp/000000/` [observed].
- Contain the path under `uploads/` (resolve and compare). 404 if missing.
- The integration accepts only HTTP 200 [Tasshack: protocol.py:1479-1481].

### 3.11 Device file (obstacle photos): `POST /file-bridge/user/getDeiviceFile`
- The vendor's spelling, "Deivice", is part of the path [observed].
- Body `{"did","uid","fileinfo":"{\"filename\":\"data/record/ai_image/<id>.jpg\",\"type\":\"obstacle\"}","sign","timestamp"}` [Tasshack: protocol.py:1431-1448]. On fw 4.3.9 the integration sends the name with a leading slash, `/data/record/ai_image/<id>.jpg` [observed]; accept both forms.
- Reply 200 with the raw file bytes, or 404. See §7.

### 3.12 Unknown endpoints
Any other POST: `200 {"code":0,"success":true,"msg":null,"data":{}}`. Log the path [observed]. Calls known from the app that land here are listed in  ("Cloud HTTP endpoints the plugin calls"); none are needed by the integration.

## 4. Integration MQTT behaviour

- Connect: see PROTOCOL.md §4.1, including the Will-QoS CONNECT quirk. Reconnect delay 1-15 s, keepalive 60 [Tasshack: protocol.py:1155-1160].
- Subscribe: one topic, `/status/<DID>/<masterUid>/<MODEL>/<REGION>/` (for country `kr` also `/sg/`) [Tasshack: protocol.py:1066-1070].
- Payload: JSON whose `data` is non-empty and has `method` and `params` [Tasshack: protocol.py:1102-1108; device.py:553-557].
- Handled methods [Tasshack: device.py:558-590]:
  - `properties_changed`: known properties update entities; 6.3, 6.1, 6.5 and 6.13 go to the map manager.
  - `_otc.info`.
  Other methods, including `event_occured`, are ignored by the integration.
- Any received message also flips the integration's "connected" state on [Tasshack: protocol.py:1096-1100].

## 5. Maps (Dreame-cloud mode)

### 5.1 Flow
1. Live frames: robot pushes 6.1 (raw frame) or 6.3 (object name). After the uid rewrite and the map-id rewrite (PROTOCOL.md §4.5) the integration decodes the frame. For an object name it calls getDownloadUrl, then GET [Tasshack: map.py:1133-1170, 551-589, 627-675].
2. Map request: the integration sends action 6/1 with `in:[{"piid":2,"value":"{\"req_type\":1,\"frame_type\":\"I\",\"force_type\":1[,\"time\":t]}"}]`, or with `{"frame_type":"I"}` only. In the reply's `out` it reads piid 3 (object name), 1 (raw frame), 5 (robot time) and 13 (old format `"0,<raw>"` or `"1,<obj>[,<key>]"`) [Tasshack: map.py:281-357; const.py:694-696].
3. Saved maps: when 6.8 changes, the integration reads its `object_name`/`obj_name` and `md5`, then fetches the map list (upload `/9`) and decodes each `mapstr[].map`. If `map_info.server == 1`, it fetches `rismobj` objects instead [Tasshack: device.py:956-968; map.py:1612-1684].
4. Recovery list: 6.9 → upload `/8` → JSON list (PROTOCOL.md §7) [Tasshack: map.py:1623-1629, 1767-1800].
5. Polling: while the robot runs and the map is older than 60 s, or there is no map, the integration requests a map again. On the 2nd try with still no map, it calls `props` for 6.3 [Tasshack: map.py:1458-1516].
6. A P-frame is used only if its map id equals the latest map id and its frame id is the next one [Tasshack: map.py:476-489, 510-530].

### 5.2 Synthetic I-frame (carried over; verify it is still needed)
Why the reference added it: when the robot is docked it answers a 6/1 request with nothing, so the integration had no I-frame and the map camera stayed unavailable [observed].

What the integration needs to accept a saved map as the current map:
- JSON tail `ris = 2`: saved-map status 2 enables room actions [Tasshack: map.py:4373-4374].
- JSON tail `fsm = 1` (frame-map pixel encoding) and `rpur = 1` (restored) [Tasshack: map.py:4370-4371].
- Frame-map pixel encoding:

| Pixel | Meaning |
|---|---|
| `p >> 2` in 1..60 | room id |
| 61 | unknown |
| 62 | floor |
| 63 | wall |
| `p & 3 == 3` | carpet |

  [Tasshack: map.py:4619-4636]
- Header frame id and robot pose taken from the latest live frame, so the next P-frame (frame id + 1) fits. Keep the saved map id. `timestamp_ms` from the live frame [observed].
- `tr` = collected path (PROTOCOL.md §4.5).

Building it: decode the saved map pixels the way the integration decodes saved maps (the saved-map branch of the pixel decoder just above Tasshack `map.py`:4619, MIT; not read line by line for this spec), then re-encode to the table above.

Known defect in the reference: it re-encodes only room ids 1-6, so rooms 7 and up become wall [observed]. This robot's saved map has more than 6 rooms [unverified].

Serve the synthetic frame on `props` 6.1, on `history` 6.1, and inside the 6/1 action reply. Make the whole feature switchable: after the uid-rewrite fix the live path may be enough (open question).

## 6. Event store (cleaning and cruise history)

- Capture: every robot `event_occured` push (PROTOCOL.md §4.3). Append one line per event to `<data>/events.jsonl`: `{"t": <unix s at receipt>, "siid": 4, "eiid": 1, "arguments": [{"piid": 1, "value": ...}, ...]}` [observed].
- Events seen or expected:
  - 4.1 cleaning record [unverified]
  - 4.4 (recorded live) [unverified]
  - 4.5 cruise record
- The integration reads cleaning history from event key `<STATUS>` = 4.1 and cruise history from `<WATER_VOLUME>` = 4.5 [Tasshack: device.py:1924-1964; types.py:1602, 1606].
- Serve on `/iotstatus/history` (§3.7):
  - filter by `siid` and `eiid` (compare as strings);
  - keep events with `t >= from` when `from` is given;
  - newest first, at most `limit` items;
  - `value` = compact JSON of `arguments`, `time` = `t`.
- The integration parses `value` as a list of `{"piid", "value"}` (or `"val"`) [Tasshack: types.py]. Argument meanings (work mode, time, area, ...) are listed in  "History".
- Size: about 1 KB per clean. A full-file read is fine, but cap the file (for example keep the last 2,000 events) [inferred].

## 7. Obstacle photos

The integration asks for a photo when it runs in Dreame-cloud mode, the robot has local storage, the obstacle has a file name and its picture status is 2 [Tasshack: map.py:1226-1241].

Add-on behaviour for `getDeiviceFile` with a filename matching `^/?data/record/ai_image/[A-Za-z0-9_.-]+\.jpg$` (one optional leading slash) [observed]:
1. If `<data>/uploads/data/record/ai_image/<id>.jpg` exists, return its bytes.
2. Otherwise, under a lock:
   - If the path is already in the ledger `<data>/ai_image_requests.txt`, return 404. Never ask again.
   - Append the path to the ledger and flush it before sending anything. A crash then cannot cause a second request [observed].
   - Send action siid 4, aiid 6: `in:[{"piid":10,"value":"{\"name\":\"/data/record/ai_image/<id>.jpg\",\"object\":\"aiimg_<id>.jpg\",\"pwd\":\"\"}"}]`, timeout 10 s [observed].
   - The robot then sends `oss_upload_url` and PUTs a plain JPEG to `/upload/camera/aiimg_<id>.jpg`, in about 2 s [unverified].
   - Poll for that file, but answer within about 12 s: the integration's `getDeiviceFile` call times out after 15 s [Tasshack: protocol.py:1442-1448]. The reference polls up to 30 s [observed]. If the file has arrived, move it into the cache path and return it.
   - If it has not arrived, return 404. On every later call, check the upload path `/upload/camera/aiimg_<id>.jpg` for a late arrival and move it to the cache before answering. The ledger blocks a second request, so without this check a late photo is lost for good. The reference only watches during its own wait [observed].
3. Otherwise return 404.

Robot result codes for 4/6 (results, not HTTP statuses) [unverified]:
| Code | Meaning |
|---|---|
| 0 | accepted |
| -2 | source file missing |
| -3 | upload queue full: no upload and no delete |

The robot deletes its copy after a successful upload (RULES.md).

Without the integration the same flow (`photos.Photos`) serves the add-on's gallery page and the `photo_export` option (ENTITIES.md §5.10): after each task, with the robot back on the dock, it asks for each new photo of the live map one at a time and copies it to `photo_export_dir`. A path already in the ledger and not on disk is skipped there without a call, and a pass stops at the first photo that does not arrive.

Integration side: stock Tasshack treats the bytes as AES-CBC ciphertext. The key comes from its own RSA exchange with the robot (action 14/1 piid 5) and the IV from its resources [Tasshack: map.py:1179-1224, 1244-1259]. Our 2-line patch returns the bytes as-is when they start with `FF D8 FF` (a JPEG) [observed]. An option that needs no patch: the add-on encrypts the JPEG the way the integration expects. That needs the robot's key, from the add-on's own 14/1 exchange (open question).

## 8. Key-value store (`prop.s_*`)

The app keeps consent and UI flags server-side [unverified]. The integration reads `prop.s_ai_config` to decide whether the AI-photo policy was accepted [Tasshack: device.py:2554-2566].

### 8.1 Get: `POST /dreame-user-iot/iotuserdata/getDeviceData`
- Body `{"did": "<DID>", "model": ["prop.s_ai_config", ...]}`. The key list travels under the field name `model` [observed].
- Reply `data = {"prop.s_ai_config": "{\"privacyAuthed\": true}", ...}`, only for keys that exist. Values are strings, usually JSON text [observed].
- Defaults merged under the stored values: `prop.s_ai_config = "{\"privacyAuthed\": true}"` [observed].

### 8.2 Set: `POST /dreame-user-iot/iotuserdata/setDeviceData`
- Body `{"did", "model": {"<key>": "<value>", ...}}` [Tasshack: protocol.py:1565-1569].
- Merge into `<data>/kv.json` and write it atomically (temp file, then rename) [inferred; the reference writes in place, ].
- Reply must carry a top-level `result`: `{"code":0,"success":true,"msg":null,"result":true,"data":true}` [observed].

## 9. Integration patches (published separately, MIT)

Stock Tasshack does not work against a local cloud without changes. Publish only our patch, never the integration itself. Both patches are lost on every integration update [unverified].

1. HTTP TLS: the HTTP client must accept the private root, like the MQTT client already does. Today: `private_ca=True` on the HTTP socket at Tasshack `protocol.py`:781 [observed]. Without it login fails with "leaf server certificate has no subjectAltName" [unverified]. If the product moves to its own CA (open question 1), this patch becomes "trust this extra CA file" for both MQTT and HTTP.
2. Obstacle JPEG: return the device file as-is when it starts with `FF D8 FF` (Tasshack `map.py`, `get_obstacle_image`, 2 lines after the `get_device_file` call) [observed]. Not needed if the add-on encrypts (§7).

## 10. Other integration facts the add-on must respect

- After an add-on restart the integration can reconnect before the robot. If the add-on did not know the DID yet, the integration subscribed to `/status/unknown/...` and needed a config-entry reload. A configured or persisted DID fixes it [unverified].
- The integration hides the antiscalant consumable (siid 31) behind a capability flag. The add-on publishes its own sensor and reset button for it (RULES.md) [unverified].
- Firmware OTA (`checkDeviceVersion`, `manualFirmwareUpdate`) and the voice-pack catalogue stay with the vendor cloud by choice. Answer them with the generic fallback [unverified].
