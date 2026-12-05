# mova-local: robot-side protocol (clean-room spec)

Target robot: MOVA V50 Ultra, model `mova.vacuum.r2582a`, firmware `4.3.9_4676`.
Goal: a Home Assistant add-on that stands in for the MOV vendor cloud. This file covers the robot side: DNS, MQTT broker, robot queries, the upload server and map files.
Companion files: `HA-INTEGRATION.md` (cloud API for the HA integration), `VIDEO.md` (camera), `RULES.md` (hard rules, config options, entities).

## 0. How to read this spec

### Clean-room rule
- The implementer works from the spec files in this folder only.
- Vendor protocol facts (topic names, JSON keys, ports, ids) are stated as facts. Everything else is described as behaviour, not code.

### Evidence tags
- `[observed]`: seen on a real robot, in a capture, or in a working implementation.
- `[Tasshack: file:line]`: in the MIT-licensed `dreame_vacuum` integration v2.0.3 (`custom_components/dreame_vacuum/dreame/`). Line numbers are approximate.
- `[unverified]`: from field notes, not checked against a capture.
- `[inferred]`: reasoning, not observed.
- "The reference": an earlier local-cloud implementation this spec was checked against. Its behaviour is described where it matters; its code is not used.

### Placeholders
`<DID>` robot device id (decimal). `<OLD_UID>` the account uid the robot was bound to in the vendor cloud. `<UID>` the uid the add-on presents to the integration (default empty). `<MODEL>` = `mova.vacuum.r2582a`. `<REGION>` = `eu`. `<HA_IP>` the IP of the HA host reachable by the robot. `<HUB_IP>` the host of the local Tencent hub (VIDEO.md). `<SHARD>` the numeric MQTT shard in the robot's broker name.

## 1. DNS names to point at the add-on

Local DNS overrides (exact names, no wildcards needed). Only rewrite the MOVA names below. Never rewrite `eu.iot.dreame.tech` when another Dreame device in the house still uses the real Dreame cloud [unverified].

| Name | Points to | Used by | Port | Evidence |
|---|---|---|---|---|
| `<SHARD>.mt.<REGION>.iot.mova-tech.com` (seen: shard `20000`) | `<HA_IP>` | robot MQTT | 19974 (TLS) | [unverified] |
| `<REGION>.iot.mova-tech.com` | `<HA_IP>` | HA integration HTTP API (account type MOVA) | 13267 (TLS) | [observed] |
| Tencent names (only for real-time video) | `<HUB_IP>` | robot's Tencent SDK | 8883, UDP 20002, 443 | see VIDEO.md §4 |

Notes:
- The robot learned its broker name and port (`bindDomain`) when it was paired with the vendor app. It keeps them. MOVA uses port 19974, Dreame uses 19973 [unverified].
- Upload URLs given to the robot carry `<HA_IP>` directly, so they need no DNS [observed].
- The robot's internet access should be blocked at the firewall once it is local, so it cannot reach the real cloud [unverified].
- To return to the vendor cloud (firmware update, re-pair): disable the DNS overrides and power-cycle the robot. A Wi-Fi kick does not break an open TCP session to the real cloud [unverified].

## 2. Ports

| Port | Proto | Who connects | Purpose |
|---|---|---|---|
| 19974 | TCP, TLS | robot and HA integration | robot MQTT broker (§4). The reference listens on 19973 inside the container (its `config.yaml` declares 19973:19973 [observed]); host port 19974 was mapped to it by hand through the Supervisor [unverified]. A plain 19974 listener is simpler. |
| 13267 | TCP, TLS (HTTPS) | HA integration | cloud HTTP API (HA-INTEGRATION.md) |
| 19980 | TCP, plain HTTP | robot | upload server (§6), default |
| 8443 | TCP, TLS | robot | upload server, HTTPS variant (robot rejects our cert there, §3) |
| 8099 | TCP, HTTP | HA (generic camera), ingress | web UI, camera streams (VIDEO.md) |
| 8883 | TCP, TLS-PSK | robot's Tencent SDK | optional Tencent hub stand-in (VIDEO.md) |

None of these may be exposed to the internet.

## 3. TLS and certificates (blocking open question)

- Robot to MQTT broker: the robot verifies the server chain against a private vendor root and does not check hostname or EKU [unverified].
- The robot pins that vendor root: a chain under any other CA, even with the same subject names, is refused [observed fw 4.3.9, PLAN §4 slice 0]. This repo does not contain, name or describe the vendor chain.
- The HA integration's own TLS client accepts either a chain to that same embedded private root (when `private_ca=True`) or a public chain with a matching hostname [Tasshack: protocol.py:162-206]. It uses `private_ca=True` for MQTT [Tasshack: protocol.py:691-696], and for HTTP only with our local patch [observed].
- Robot to HTTPS upload: the robot checks the upload certificate against its public CA bundle and aborts with TLS alert 48 (unknown_ca). Hence the plain-HTTP upload port [unverified].

Consequence for a publishable product: the vendor-derived key cannot ship in our repo. The add-on must load its broker and API certificate and key from user-supplied files (config option, see RULES.md). Users supply a chain their robot accepts; this repo does not say how to obtain one (PLAN.md §4).

## 4. Robot MQTT broker

### 4.1 Transport
- MQTT 3.1.1 over TLS 1.2+. QoS 0, 1 and 2 must work (robot heartbeat uses QoS 2) [observed].
- No client certificate is requested [observed].
- Authentication is not checked. The robot connects with client id `device_<DID>`, username `<DID>` and a 16-character per-device password, keepalive 30 s [unverified]. Do not log or store that password.
- The HA integration connects to the same broker with client id `p_<32 hex>`, username = the `uid` from the login reply and password = the access token [Tasshack: protocol.py:1034-1039, 1138, 1228].
- Tolerate a non-conforming CONNECT from the integration: it sets bit 3 of the connect-flags byte (Will QoS = 2) while the Will flag is 0 [Tasshack: protocol.py:698-705]. MQTT 3.1.1 says a server should treat that as a protocol error, so a strict broker (for example mosquitto) will likely refuse it [inferred]. Either write a lenient broker or clear the bit before parsing.
- Optional robot IP filter: when configured, a `device_*` CONNECT from another IP gets CONNACK return code 5 and is closed [observed].
- A second CONNECT with an existing client id replaces the old session (close the old socket). Only the current session's disconnect marks the robot offline [observed].

### 4.2 Topics

Robot subscribes to [unverified]:
- `/ctrl/<DID>/`: commands from the cloud.
- `/result/<DID>/`: replies to the robot's own requests (queries, `dev_start`).

Robot publishes on [unverified]:
| Topic | Content |
|---|---|
| `/w/<DID>/` | heartbeat, QoS 2. Only updates "last seen". |
| `/pair/<DID>/<uid>/<MODEL>/` | `dev_start` after connecting |
| `/status/<DID>/<OLD_UID>/<MODEL>/<REGION>/` | pushes: `properties_changed`, `event_occured`, `props`, `_otc.info`, `_sync.update_vacuum_mapinfo` |
| `/query/<DID>/<OLD_UID>/<MODEL>/<REGION>/` | requests to the cloud (`_sync.*`, `local.query_time`, `oss_upload_url`, `ai_file_upload`) |
| `/recv/<DID>/<OLD_UID>/<MODEL>/<REGION>/` | replies to commands sent on `/ctrl/` |

The robot keeps the uid of its old account binding (`<OLD_UID>`) in these topics, even though the add-on presents an empty uid [unverified]. Match robot topics by prefix and `<DID>`, never by uid.

HA integration subscribes to exactly one filter: `/status/<DID>/<UID>/<MODEL>/<REGION>/`, where `<UID>` is the `masterUid` from the device record the add-on serves (empty by default) and `<REGION>` is the country chosen in the integration [Tasshack: protocol.py:1066-1070, 1110-1114]. With an empty uid that is `/status/<DID>//<MODEL>/eu/`.

### 4.3 Message envelopes

Command, cloud to robot, on `/ctrl/<DID>/` [observed]:
```json
{"mid": 41234, "did": "<DID>", "id": 1001, "method": "action", "from": "userIot",
 "params": {"did": "<DID>", "siid": 7, "aiid": 1, "in": []}}
```
- `method` is one of `get_properties`, `set_properties`, `action`; the app also uses `wifi.info` [unverified]. Raw methods such as `vendor_lic` (VIDEO.md) use the same envelope.
- `get_properties` params: list of `{"did","siid","piid"}`. `set_properties` params: list of `{"did","siid","piid","value"}`. `action` params: `{"did","siid","aiid","in":[{"piid","value"}]}`.
- `id`: integer, unique per in-flight request. `mid`: a separate increasing integer. The reference starts `id` at 1001 and `mid` at a time-derived number [observed]. Any unique scheme works [inferred].

Reply, robot to cloud, on `/recv/...` [observed]:
```json
{"id": 1001, "did": 1234567890, "data": {"id": 1001,
 "result": {"did": "<DID>", "siid": 7, "aiid": 1, "out": [], "code": 0}}}
```
- Match on top-level `id`. Resolve the waiting request with `data.result`.
- `get_properties` result is a list of `{"did","siid","piid","value","code"}`; `code` 0 means valid.
- `action` result is a dict with `code` and `out` (list of `{"piid","value"}`).
- Some methods get no reply at all (`vendor_lic`) [unverified]. Use a timeout (the reference uses 8 s for its own calls, 10 s for camera calls, 15 s when relaying the integration) [observed].
- If publishing fails because the robot is not connected, fail the request at once instead of waiting [observed].

Push, robot to cloud, on `/status/...` [observed]:
```json
{"id": 101, "did": 1234567890, "data": {"id": 101, "method": "properties_changed",
 "params": [{"did": "<DID>", "siid": 3, "piid": 1, "value": 80}]}}
```
- `properties_changed`: list of `{siid, piid, value}`. Update the property cache.
- `event_occured` (vendor spelling): `params = {"siid", "eiid", "arguments": [{"piid","value"}, ...]}`. Persist it (HA-INTEGRATION.md §6). Ack it on `/result/<DID>/` with `{"id": N, "result": "ok"}`: without an ack the robot resends every pending event every 30 s [observed fw 4.3.9]. Store a resend only once.
- The robot holds its events back while a `_sync.gen_presigned_url` log-pack request goes unanswered [observed: events arrived seconds after the first log pack upload succeeded].
- `props`: dict of extra values such as `ota_state`.
- `_otc.info`: dict, firmware version at `params.params.fw_ver`.
- `_sync.update_vacuum_mapinfo`: `params.map_info`. The reference stores it and sends no reply [observed]. Whether the real cloud replies is unknown.

### 4.4 Connection sequence
1. Robot connects as `device_<DID>`. Mark it online. Learn `<DID>` from the client id only if no DID is configured [observed].
2. Robot publishes `dev_start` on `/pair/...`: `{"id": N, "data": {"method": "dev_start", "params": {"ver", "uid", "model", "did", "domain", ...}}}` [observed].
3. Reply on `/result/<DID>/` with `{"id": N}` (empty result) [observed].
4. Keep `ver` (firmware). Do not adopt `params.uid` as the uid presented to the integration: that uid must stay the configured value, or the integration's topic changes under it [inferred from ].
5. About 4 s after connect, and again after `dev_start`, read the core properties with `get_properties` in blocks of at most 12 [observed]. Which properties: state, error, battery, charging, task status, cleaning time/area/progress, suction, water, mode, consumables (main brush, side brush, filter, sensor, antiscalant), totals, and station status. Take their siid/piid from the property table (§8).
6. Relay every valid `get_properties` reply value (code 0, siid not 6) to the integration as a synthetic `properties_changed` push on the integration's status topic, even if the cache already had that value. The integration listens only on `/status/`, so this lets a subscriber that missed pushes catch up [observed].

### 4.5 Forwarding robot pushes to the integration
1. Fan-out: every PUBLISH from any client goes to every other client whose filter matches, as QoS 1, after the map transform below [observed].
2. Uid rewrite (required): when a robot push arrives on a `/status/` topic that differs from the integration's topic (§4.2), publish a copy of the payload on the integration's topic, after the map transform [observed]. Without this the integration receives no pushes and its live map freezes [unverified].
3. Map-id rewrite of live frames (`properties_changed` with siid 6, piid 1):
   - Decode the value: map the URL-safe base64 alphabet back (`-`→`+`, `_`→`/`), pad, base64-decode, zlib-inflate (format in §7).
   - Skip if shorter than 27 bytes.
   - Overwrite bytes 0-1 (map id, little-endian) with the saved map's id.
   - Re-encode: zlib (level 9) then standard base64. Leave every other byte alone [observed].
   - Why: live P-frames carry a temporary map id, and the integration drops frames whose map id differs from the map it holds [observed].
   - Saved map id = bytes 0-1 of the first decodable `mapstr[].map` blob in upload file `/9` (§7). If there is no saved map yet, forward unchanged. Re-read lazily until found [observed].
   - No `9.frame` file is needed [observed].
4. Path collection (optional, feeds the synthetic I-frame in HA-INTEGRATION.md §5): from each live frame, read the JSON tail (after the pixel block) and its `tr` string. Append it to a persisted path string unless the string already ends with it. Keep the last 30,000 characters. Clear it when a new clean starts (siid 2 aiid 1) [observed].

## 5. Robot queries (`/query/...`) and replies

Request: `{"id": N, "data": {"method": "...", "params": {...}}}`. The id may sit at `data.id` instead of the top level [observed].
Reply: publish on `/result/<DID>/` as `{"id": N, "result": ...}`.
`oss_upload_url` may arrive on a topic other than `/query/`. Detect it by method name on any robot topic [observed].

| Method | Params | Reply | Evidence |
|---|---|---|---|
| `local.query_time` | none | `{"id":N,"method":"local.time","params":<unix seconds>}` | [observed] |
| `_sync.gen_tmp_presigned_url` | `{"indexes":[0,1]}` or `[8,9]` | `{"id":N,"result":{"urls":[<entry with index>, ...]}}`, one entry per index, same order | [observed] |
| `_sync.gen_presigned_url` | `{"suffix":"<ext>"}` (log pack) | `{"id":N,"result":{"<suffix>": <entry>}}` | [observed] |
| `oss_upload_url` | `{"filename": "...", "key": "...", ...}` (camera/photo file) | `{"id":N,"result":{...,"urlMsg":{...}}}`, see below | [observed] |
| `ai_file_upload` | perfdata / aivideofile | none, on purpose (vendor telemetry) | [unverified] |
| anything else | | none; log it | [observed] |

Upload entry (used by both presigned methods) [observed]:
```json
{"url": "http://<HA_IP>:19980/iot/tmp/000000/ali_dreame/<UID>/<DID>/9?Expires=<t>&OSSAccessKeyId=local&Signature=local",
 "method": "PUT", "ok": true, "obj_name": "ali_dreame/<UID>/<DID>/9",
 "expires_time": <now+3600>, "pwd": "<random url-safe token>", "index": 9}
```
- `index` is required for map uploads. Without it the robot drops the URL and never uploads [unverified].
- The query string imitates an object-store presigned URL. The upload server ignores it [observed].
- Object name for map files: `ali_dreame/<UID>/<DID>/<index>`. With the default empty `<UID>` this is `ali_dreame//<DID>/<index>` (double slash). Keep the double slash in names you hand out and accept it in requests. Normalise it only when mapping to a disk path [observed].
- Log pack: prefix `device-log/pack/000000`, object name `ali_dreame/<YYYY>/<MM>/<DD>/<UID>/<DID>_<HHMMSS>.<suffix>` [observed].
- If no upload host is configured, reply `{"ok": false, "obj_name": ...}` and warn: the robot then cannot upload maps [observed].

`oss_upload_url` reply (camera files and photos) [observed]:
```json
{"id": N, "result": {
  "filename": "<as requested>", "expires_time": <t>,
  "url": "http://<HA_IP>:19980/upload/camera/<basename>?Expires=...",
  "obj_name": "<basename>", "key": "<as requested or empty>", "ossId": 1,
  "urlMsg": {"filename": "...", "expires_time": <t>, "url": "...", "obj_name": "...", "key": "...", "ossId": 1}}}
```
- The firmware reads `url`, `obj_name` and `ossId` from inside `urlMsg`. The key `urlMsg` is required [unverified].
- `<basename>` = last path segment of the requested filename. The firmware may match it against the request [observed].
- After the request, the robot PUTs the file to `url` (§6).

## 6. Upload server

- Plain HTTP on 19980 (default) and optional HTTPS on 8443 with the same handlers [observed].
- Path prefixes [observed]:
  - `/iot/tmp/000000/<object>`: map files
  - `/device-log/pack/000000/<object>`: log packs
  - `/upload/<object>`: camera files, photos and clips
- Store at `<data>/uploads/<object>`, where `<object>` is the path after the prefix. Exception: under `/upload/` the reference keeps `camera/...` as given.
  - Reject or neutralise `..` [observed].
  - Resolve the final path and check it stays under `uploads/`. The reference only replaces `..`; doing the resolve check is better [inferred].
- PUT or POST:
  1. Stream the body to `<target>.part` in 64 KiB chunks.
  2. When the body is complete, rename `.part` to the target (atomic).
  3. Reply `200 "ok"`.
  Readers never see half a file, and the camera pipeline watches the `.part` size to see a slow upload still growing [observed].
- Any other method (GET, HEAD, OPTIONS): reply `200 "ok"` with `Allow: PUT, POST, GET, HEAD, OPTIONS`. The robot seems to probe the URL first and abandons the upload on 405 [observed].
- Request body limit: at least 1 GiB [observed]. A clip PUT has been seen crawling (1.1 MB in 40 s) [observed].
- Self-test at start (optional): PUT `__selftest` to itself and to `<HA_IP>`. Never store or serve that name [observed].

## 7. Map files and frame format

Files the robot uploads under `ali_dreame/<UID>/<DID>/` [unverified]:
| Index | Content |
|---|---|
| `0`, `1` | live map frames (single frame blobs) after a map request (siid 6 aiid 1) [inferred from ] |
| `8` | backup / recovery map info: a JSON list, each item has `id` and `info: [{time, thb, rismobj, objname, first}]` [observed] |
| `9` | multi-map list: JSON object with `curr_id` and `mapstr: [{map, name, angle, mapobj, rismobj, ...}]`; `map` is one encoded frame [observed] |

The robot announces the object names through properties: 6.3 OBJECT_NAME (live frame file), 6.8 MAP_LIST (JSON with `object_name` or `obj_name`, plus `md5`), 6.9 RECOVERY_MAP_LIST [Tasshack: types.py:1674-1685; device.py:956-989].

Frame encoding (live frames, `mapstr[].map`, property 6.1) [Tasshack: map.py:4198-4252]:
1. Text, URL-safe base64. A trailing `,<key>` means AES-encrypted. Not seen on this robot's local uploads, but handle the case [inferred].
2. base64-decode, then zlib-inflate.
3. 27-byte little-endian header:

| Bytes | Field |
|---|---|
| 0-1 | map id |
| 2-3 | frame id |
| 4 | frame type (`I`, `P`, `W`... as ASCII/enum) |
| 5-6, 7-8 | robot x, y |
| 9-10 | robot angle (signed) |
| 11-16 | charger x, y, angle |
| 17-18 | grid size (mm per pixel, default 50) |
| 19-20 | width |
| 21-22 | height |
| 23-24, 25-26 | origin left, top (signed) |

Offsets 0-4 and 19-22 are [Tasshack: map.py:4241-4247]. 5-11 are [observed]. 17-18 and 23-26 are [observed]. 11-16 is [inferred] from the gap.
4. `width*height` pixel bytes.
5. A UTF-8 JSON tail: `timestamp_ms`, `tr` (path), `ris` (saved-map status), `fsm`, `rpur`, `origin` and more [Tasshack: map.py:4250-4262, 4370-4374].

Saved map pixel bytes: the low 6 bits are the room id [unverified]. The integration's decoder for saved and frame maps is the reference (Tasshack `map.py`:4600-4640, MIT).

## 8. Property and action table

The add-on needs a table from names to `siid/piid` (properties) and `siid/aiid` (actions), plus enum tables (state, error, suction, water, mode). Do not copy the reference's `mapping.json`. Regenerate the same facts from:
- Tasshack `types.py` (MIT): `DreameVacuumPropertyMapping` at Tasshack `types.py`:1596 and `DreameVacuumActionMapping` at Tasshack `types.py`:1973. Enum classes are in the same file. The reference's table uses exactly these names [observed].
- Our app RE:  (siid, piid, name for every app property) and  (actions).
- The MiOT spec for `mova.vacuum.r2582a`.

Ids this spec relies on:
| Name | Id |
|---|---|
| state, error | 2.1, 2.2 |
| battery, charging | 3.1, 3.2 |
| status (cleaning-record event key) | 4.1 |
| water volume (cruise-record event key) | 4.5 |
| map data, frame info, object name | 6.1, 6.2, 6.3 |
| map list, recovery map list, old map data | 6.8, 6.9, 6.13 |
| antiscalant time left, life left | 31.1, 31.2 |
| totals | 12.1 to 12.5 |
| video stream status, video vendor | 10001.1, 10001.11 |

Actions:
| Action | Id |
|---|---|
| start | 2/1 |
| pause | 2/2 |
| return to dock | 3/1 |
| start custom (room = mode 18, zone = mode 19) | 4/1 |
| stop | 4/2 |
| upload a robot file ("get photo info") | 4/6 |
| request map | 6/1 |
| update map data | 6/2 |
| locate | 7/1 |
| reset antiscalant | 31/1 |
| key exchange | 14/1 |
| camera | 10001/1 |
| camera access code | 10001/4 |
| video vendor init | 10001/7 |

Sources: [observed].

## 9. Commands with side effects worth knowing

- Saved-map selection before room or zone clean (optional, carried over from a Dreame model): before relaying 4/1 with mode 18 or 19, send 6/2 with `in:[{"piid":4,"value":"{\"sm\":{},\"mapid\":<saved id>}"}]` and wait 1.5 s. Upstream found that robot sometimes lost the selected map and room cleans then failed [observed]. Not verified as needed on MOVA. Make it a config switch, default off [inferred].
- Obstacle photo upload, 4/6: see HA-INTEGRATION.md §7 and RULES.md. It deletes the robot's copy.
- Never send `miIO.restore` (RULES.md).
