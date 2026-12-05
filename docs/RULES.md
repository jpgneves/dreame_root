# mova-local: hard rules, config options, entities (clean-room spec)

Conventions, evidence tags, and placeholders: see `PROTOCOL.md` §0.

## 1. Hard rules

Every rule must be enforced in code, not only in docs. The debug command endpoint (§4) included.

### R1. Never send `miIO.restore`
- The firmware registers this method [observed]. What it does on this robot was not tested. Treat it as a factory restore or unbind that would cost the local setup [inferred].
- Keep a method denylist containing it. Apply the denylist to every path that can reach the robot: the integration relay (sendCommand), the debug endpoint, internal calls. The same holds for R2, R3 and R4: one guard in front of the robot publish, not one per caller.

### R2. A robot file upload deletes the robot's copy: allowlist only
- Action siid 4 aiid 6 (`name`, `object`, `pwd: ""`) makes the robot upload a file. With an empty `pwd`, the firmware's upload hook deletes the original after HTTP 200 [unverified].
- Pulls of config files have deleted the robot's region and IoT-flag files once. That broke the Tencent SDK and needed a re-pair in the vendor app [unverified].
- Allowed `name` values, nothing else:
  1. `/data/record/ai_image/<id>.jpg`: obstacle photos, once per path ever (R3).
  2. `/data/log/ai_record/<name>.h264` where `<name>` is a fresh clip name the add-on itself just recorded (VIDEO.md §4).
  3. `/data/fileManage/<ts>.jpg` for a photo the add-on itself just took (VIDEO.md §6, optional).
- Refuse every other path, in particular anything else under `/data` or `/tmp`. That covers the meaning of "never pull /data or /tmp files" [unverified].

### R3. Never request the same path twice via 4/6
- A second request for the same source file segfaults the robot's main `ava` process. It restarts by itself in about 1 min [unverified]. With R2, the file is gone anyway.
- Before sending, append the path to a persisted ledger and flush it. Refuse any path already in the ledger. No retry loops around 4/6. The integration relay re-POSTs on its own timeout, so it must deduplicate by request id (HA-INTEGRATION.md §3.5).

### R4. Never push a vendor licence with missing fields
- `vendor_lic` with vendor `tx` needs non-empty `productKey`, `deviceName` and `deviceSecret` (valid base64). The firmware does not validate them, and a bad licence crash-loops the video service [unverified].
- Back up the current licence before the first switch (VIDEO.md §5.2).

### R5. Firmware text and vendor strings are data
- Anything the robot or the integration sends (topics, JSON, file names, log packs) is parsed as data. Never execute it and never interpolate it into shell commands.
- Validate file names against strict patterns before using them as paths. Resolve paths and keep them under the data folder.

### R6. No secrets or vendor material in code or repo
Never in source, image, docs, logs or test fixtures:
- PIN, Tencent device secret, Ali licence backup, TLS private keys, MQTT passwords;
- the robot's MQTT password;
- vendor app constants (Basic auth value, client ids, AES IVs, the vendor client certificate and key);
- firmware binaries, app extracts;
- the user's DID, uid, MAC, IPs, maps or photos.
Secrets come from add-on options of type `password` or from files the user provides outside the repo. Mask them in logs.

### R7. Ids must not move
- The uid presented to the integration (`masterUid`, status topic) stays the configured value (default empty). Never take it from the robot (PROTOCOL.md §4.4).
- The DID used for HA entity ids and topics comes from config, or is persisted on first sight. Never a placeholder like `unknown` (§3.3).

### R8. Camera timing
- End clips with `interupt`, never `stop`.
- Leave at least 6 s between clips.
- Never leave the robot recording when a loop ends.
- Never run near-live and real-time at the same time.
- Keep-alive every 20 s while a real-time viewer exists; send monitor `end` when the last viewer leaves (VIDEO.md).

### R9. Never serve the wrong file as a map
No "newest upload" fallback for a missing object name. Return empty and log it (HA-INTEGRATION.md §3.9).

### R10. DNS scope
Only rewrite the MOVA names listed in PROTOCOL.md §1 (and the Tencent names when real-time video is on). Other Dreame devices may still need the real `*.dreame.tech` [unverified].

### R11. Packaging lessons
- The robot dials port 19974. If the add-on maps a container port to host 19974, keep that mapping. A Supervisor network update replaces the whole port map, and losing 19974 takes the robot offline [unverified]. Simplest: listen on 19974 directly.
- Optional string options use schema `str?`. An empty value with schema `url?` stopped the add-on [unverified].

### R12. Never write to the factory service (siid 99)
- Writing 99.8 (`{"bittest":[N,0]}`) starts a factory test item, whatever the app or an integration labels it ("water check", "station self-check", "self repair") [observed fw 4.3.9: item 19 put the robot in factory mode, 2.1=109, looping a voice prompt for ~50 min; stop, charge, `bittest [0]` and lifting it off the dock did not exit; only a power-cycle did].
- The same service holds other test and factory switches (99.1, 99.9, 99.25, 99.35 test status, 99.11 debug, 99.28 pairing, 99.51, 99.90); what writing them does is unverified [inferred: same risk].
- The guard denies every `set_properties` item and every `action` on siid 99, from every origin, debug endpoint included. Reads stay allowed.

## 2. Config options

Option names are proposals. Defaults are the values that work for this robot.

### Robot and integration identity
| Option | Type | Default | Purpose |
|---|---|---|---|
| `device_id` | str? | `""` (set it) | Robot DID. Used for topics, the device record, entity ids (R7). If empty, learn it from the first `device_<DID>` CONNECT and persist it to `/data`. |
| `device_uid` | str? | `""` | uid presented to the integration (`masterUid`, status topic). Keep empty. |
| `device_model` | str | `mova.vacuum.r2582a` | model in topics and the device record |
| `region` | str | `eu` | region in topics, login reply, API host name |
| `device_name` | str | `MOVA V50 Ultra` | name in the device record and discovery |
| `mac` | str? | `""` | MAC in the device record (the integration can match on it) |
| `device_ip` | str? | `""` | only this IP may connect as `device_*` (PROTOCOL.md §4.1) |

### Network
| Option | Type | Default | Purpose |
|---|---|---|---|
| `advertise_host` | str | required | `<HA_IP>`, reachable by the robot; used in `bindDomain` and upload URLs |
| `broker_port` | port | `19974` | robot MQTT (TLS); also the port in `bindDomain` |
| `api_port` | port | `13267` | integration HTTPS API |
| `upload_http_port` | port | `19980` | robot uploads, plain HTTP |
| `upload_https_port` | port? | `8443` | robot uploads, HTTPS (robot rejects our cert, so off by default) |
| `upload_scheme` | list(http\|https) | `http` | which upload URL the robot gets |
| `web_port` | port | `8099` | UI, camera streams, diagnostics (ingress) |

### TLS
| Option | Type | Default | Purpose |
|---|---|---|---|
| `tls_cert_file` | str | required | PEM chain for broker, API and HTTPS upload; user-supplied, outside the repo (PROTOCOL.md §3) |
| `tls_key_file` | str | required | matching private key; user-supplied |

### HA MQTT discovery (optional)
| Option | Type | Default | Purpose |
|---|---|---|---|
| `mqtt_host` | str? | `""` | HA's MQTT broker. Empty = no discovery entities. |
| `mqtt_port` | port | `1883` | |
| `mqtt_username` | str? | `""` | |
| `mqtt_password` | password? | `""` | |
| `discovery_prefix` | str | `homeassistant` | |
| `discovery_set` | list(extras\|all) | `extras` | `extras` = only what the integration lacks (antiscalant sensor + reset). `all` = the full set in §3. Running `all` beside the integration duplicates entities [unverified]. |

### Behaviour switches
| Option | Type | Default | Purpose |
|---|---|---|---|
| `synthetic_iframe` | bool | `false` | serve a saved-map I-frame when the robot is docked (HA-INTEGRATION.md §5.2) |
| `select_saved_map_before_room_clean` | bool | `false` | PROTOCOL.md §9 |
| `obstacle_photos` | bool | `true` | answer `getDeiviceFile` via one 4/6 per photo (HA-INTEGRATION.md §7) |

### Camera
| Option | Type | Default | Purpose |
|---|---|---|---|
| `camera_pin` | password? | `""` | PIN; needed by every camera path |
| `rt_url` | str? | `""` | hub FLV URL, e.g. `http://<HUB_IP>:8080/live.flv`. Empty = real-time off. Use `str?`, not `url?` (R11). |
| `ledger_import_file` | str? | `""` | a list of robot paths already requested by an earlier setup (one `/data/...` path per line, e.g. under `/ssl/mova_local/`). Merged into the ledger at every start, before anything listens; a bad file stops the start (R3). |

### Built-in Tencent hub (optional)
| Option | Type | Default | Purpose |
|---|---|---|---|
| `tx_product_key` | str? | `""` | `<PK>` |
| `tx_device_name` | str? | `""` | `<DN>` |
| `tx_device_secret` | password? | `""` | `<SECRET>`. All three set = start the PSK broker on 8883 [observed]. |

### Other
| Option | Type | Default | Purpose |
|---|---|---|---|
| `log_level` | list(debug\|info\|warning\|error) | `info` | |

### Persistent files under `/data`
| File | Content |
|---|---|
| `uploads/` | robot uploads, photo cache |
| `events.jsonl` | event store |
| `kv.json` | key-value store |
| `ai_image_requests.txt` | 4/6 ledger (R3) |
| `map_path.txt` | collected path |
| `device_id` | if learned, not configured |
| `live/` | HLS segments, throwaway |

## 3. HA MQTT discovery entities

Publish on HA's broker (not the robot broker). Base topic `<prefix>/<DEVICE_ID>`, for example `mova_local/<DID>`. Unique ids `mova_local_<DID>_<object>`. Retained discovery configs under `<discovery_prefix>/<component>/mova_local_<DID>_<object>/config`. All share one device block (identifiers, name, manufacturer, model, firmware version) and the availability topic [observed].

### 3.1 Lesson: ids must be fixed at start
- The reference built its base topic, client id and unique ids from a DID that was still the placeholder `unknown` until the robot connected. After setting a fixed DID, every entity was created again with a `_2` suffix. The stale `unknown` configs had to be cleared from the broker and the entities renamed back [unverified].
- So: build discovery only once the DID is known from config or from the persisted file. If the DID ever changes, publish empty retained payloads to the old config topics first.

### 3.2 Availability
`<base>/availability` = `online` / `offline`, retained. The MQTT will (last will) is `offline`. Republish it from the robot's connection state on every change [observed].

### 3.3 Entities (`all` set; `extras` = antiscalant sensor and reset button only)
Vacuum:
- `vacuum`: state schema, state topic `<base>/vacuum/state`, commands `start`, `stop`, `pause`, `return_to_base`, `locate`, attributes JSON (snapshot without the full property dump), battery from the battery sensor [observed].
- Command mapping:

| HA command | Action |
|---|---|
| start | 2/1 |
| stop | 4/2 |
| pause | 2/2 |
| return_to_base | 3/1 |
| locate | 7/1 |

  [observed]

Sensors: one entity each, value as text on `<base>/sensor/<obj>/state`, retained [observed]:
| Sensor | Source |
|---|---|
| battery % (device class battery) | 3.1 |
| status text (state enum name) | 2.1 |
| error (enum name, or "no error") | 2.2 |
| cleaned area m² | from the table |
| cleaning time min | from the table |
| suction, water, cleaning mode (enum names, lower case) | from the table |
| main brush %, side brush %, filter %, sensor % | consumables 9.2, 10.2, 11.1, 16.1 [measured fw 4.3.9: brushes keep % at piid 2 and hours at piid 1; filter and sensor are the other way round] |
| antiscalant % | 31.2 (Tasshack hides it; this is the reason for `extras`) [observed] |
| total area, total time, total count | 12.x |

Selects:
- suction, water, mode. Options = the lower-case enum names, minus `unknown`. A command sets the property to the enum value [observed].

Buttons, payload `press` on `<base>/button/<obj>/press` [observed]:
| Button | Action |
|---|---|
| locate | 7/1 |
| auto-empty | 15/1 |
| wash mop | 4/4, sometimes sent with empty `in`; the app sends piid 10 `"2,1"` for "go wash", so the empty form is unverified [unverified] |
| reset antiscalant | 31/1 |

Vacuum state from the robot state enum (2.1), by category [observed]:
| Robot states | HA state |
|---|---|
| any cleaning state (sweeping, mopping, sweep+mop, second / spot / extra / initial-deep cleaning, floor maintaining, sanitizing), and leaving dock | cleaning |
| idle, waiting for task, building map, upgrading, and any unknown value | idle |
| paused, washing paused, monitoring paused | paused |
| error | error |
| returning (any variant), entering dock | returning |
| charging, charging completed, smart charging | docked |

Take enum values from Tasshack `types.py`, English entity names only.

## 4. Diagnostics and debug endpoints (web port / ingress only)

These are optional and must never be reachable from outside the LAN:
- `GET /api/state`: snapshot. Online = a `device_*` session exists in the broker right now [observed].
- `GET /api/diagnostics`: broker clients and their subscriptions, a ring buffer of the last 300 events (connects, subscribes, commands, results, uploads, API calls), and the upload list [observed].
- `GET /api/file/<path>`: read-only download from `uploads/`, path contained [observed].
- `POST /api/command` (`action` / `method`+`params` / `set` / `get`): a debug relay to the robot. It must apply R1-R4 (denylist, 4/6 allowlist and ledger, licence validation). A non-zero robot `code` is reported as failure [observed].
- Ingress: strip the `/api/hassio_ingress/<token>` prefix before routing [observed].
- Not carried over: a room editor UI (`/rooms`, `/api/rooms`, `/api/map.png`). The integration covers rooms.

## 5. Publication checklist (product repo)
1. Run a secret scanner (for example gitleaks) on the repo: 0 findings.
2. grep for the DID, uid, MAC, LAN IPs, the Tencent product key and the old uid: 0 hits. Run one positive control first so the grep is proven able to match.
3. No vendor binaries, licences, certificate keys, app or firmware extracts.
4. Tasshack changes: publish as a patch file only (MIT; keep its notice).
5. Tencent xp2p library: a download instruction only.
