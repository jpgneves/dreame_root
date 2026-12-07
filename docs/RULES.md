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

### R4a. Setup licence (the only widening, PHASE2 §B2)
- `vendor_lic` is also accepted from the internal origin when, and only when, the canonical params are byte-equal to (a) the generated `tx` licence in `/data/setup.json`, or (b) the stored backup of the robot's original licence (`/data/secrets/licence_backup.json`), and a backup file exists. R4's field checks still apply to (a). The debug path is unchanged.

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

### R13. Map edits: closed key table (PHASE2 §B2)
- Action 6/2 carries exactly one `in` item, piid 4, a string holding a JSON object without duplicate keys. Every top-level key is in a closed table (`guard.FREE_KEYS`, `guard.TICKET_KEYS`); any other key is denied. The guard publishes its own canonical re-serialisation, never the caller's string.
- Phase 3: `asa` and `hide_sneak` (low-lying areas) are free keys. `carpetmaterial` and `carpettassel` are denied: the app never sends them. `cm` passes only as an empty object with a plain integer `mapid` from 0 to 2^31 - 1, ticket or not: `mapid` -1 deletes the open temporary map.
- Phase 3 slice F: `mapfurniture_v2` (the full furniture list of a saved map that carries `funiture_info`) and `obstacleconfirm` (pet furniture confirmed from an obstacle photo) are free keys. The v1 `mapfurniture`/`mfet` form is denied: mova-local does not build it.
- A 6/2 reply counts as done only when no `out` item has piid 6 above 0 (the app's own check). Above 0 the edit is refused: the route answers 502 and the journal line is voided. No piid 6 item: accepted and logged "map edit reply unconfirmed" until live test T0 shows the shape [unverified].

### R14. Tickets for irreversible calls
- The ticket keys of a 6/2 edit (`msr`, `dsrid`, `cw`, `cm`), a write of 6.10 and a mapping start (4/1 with piid 1 = 21, or piid 1 = 2 and piid 10 = `"3"`) need a one-use ticket: `guard.issue_edit(kind, digest)`, sha256 of the canonical params, valid 120 s. Honoured from the internal origin only; from the relay and the debug endpoint these calls are denied. Tickets are issued only by ingress routes after a typed confirmation (PHASE2 §B4).
- Phase 3 adds three ticket kinds: `pin` (PIN change, R17), `shortcut` (shortcut delete, R17) and `multi_floor` (6.7 write, R18).

### R15. Map restore only from our own vault
- 6.10 passes only as the single item of its call, with exactly `map_id` (int) and `map_url`, and `map_url` equal to `http://<advertise_host>:<upload_http_port>/mapvault/<name>` for a name the vault issued under the same ticket. 6.16 (restore from data) is denied from every origin.

### R16. Engineering switches
- `set_properties` on siid 28 piids 23, 26, 31, 33, 34, 41, 79, 85, 93, 94, 103, 108 (health-check and alarm blocking, sensor shielding, test, demo, store and memory-reset switches) is denied from every origin [inferred from their names; on fw 4.3.9 the first six exist, the others answer code -1].
- Phase 3: 28.13 (obstacle video overlay) and 28.35 are debug-page writes in the app; they are denied too. Reads stay allowed.

### R17. Secrets and lock-outs stay internal
- Action 10001/5 (licence read: its reply holds the device secret), action 10001/4 (camera PIN: only the internal PIN verify is sent; setting a PIN can lock the camera) and action 4/8 (shortcuts) pass from the internal origin only, never from the relay or the debug endpoint. A debug `vendor_lic` push also needs the stored licence backup.
- On siid 10001 only actions 1 to 5 are sent (video, audio, fill light, PIN, licence read). Action 10001/7 is the vendor override on the app's debug page and is denied, and no 10001 property is ever written.
- 10001/4 is one item. Piid 1102 is the PIN verify (keys among `oldcode`, `lazymode`, `session`). Piid 1101 (PIN change) needs a ticket of kind `pin` and exactly `oldcode`, `newcode`, `session`. Since 0.3.2 four more forms pass, internal origin only, each with exact keys: 1100 `{session}` (PIN state read), 1103 `{session}` with a ticket of kind `pin_remove` (removes the PIN; the robot deletes its pictures), 1101 `{newcode, session}` with a ticket `pin_set` (first PIN), 1104 `{value 0|1, session}` with a ticket `pin_arm` (button reset). Every other piid or form is denied from every origin.
- 4/8 is one piid 10 item holding `{"cmd", "params"}`. `cmd` is one of `EDIT_COMMAND`, `GET_COMMANDS`, `GET_COMMAND_BY_ID`, `GET_COMMAND_AREA_IDS`; `params` is an object. `EDIT_COMMAND` needs `type` as an integer 1 to 4, and type 4 (delete a shortcut, class X) needs a ticket of kind `shortcut`.
- A wrong PIN answer (1102 reply `{"code": 1}`) or a locked camera (`{"code": 3}`) stops every further verify: the add-on keeps a latch in `pin_latch.json` until the PIN changes or the latch is cleared. Five wrong verifies lock the camera. An unknown reply shape is logged and video goes on as before [unverified until T0].

### R18. Multi-floor switch
- A write of 6.7 (multi-floor maps) goes alone in its call, value 0 or 1, with a ticket of kind `multi_floor`, so from the internal origin only. With it off, deleting one map deletes all of them.

### R19. No automation
- Action 4/1 with piid 1 = 28 (automation: the app reaches it only from its debug page and its AI chat) is denied from every origin. Piid 1 of 4/1 must be a plain integer from 0 to 65535: a string, a float or a larger number is denied, because the firmware may read `"0x1c"` or a 32-bit wrap as 28 or 21.

### R20. Camera fill light, tease sounds, time zone
- Action 10001/3 is one piid 9 item whose value is `{"value": "40"}` to `{"value": "101"}` (a string; 101 = auto), with an optional `session`. Anything else is denied.
- Action 7/2 takes no input (test sound) or one piid 4 item with a sound 684 to 688 (meow, woof, footsteps, purring, tick-tock).
- `miIO.config_tz` is sent from the internal origin only, with exactly `{"tz": <IANA zone name>}`.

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
| `advertise_host` | str? | `""` | `<HA_IP>`, reachable by the robot; used in `bindDomain`, upload URLs and the DNS answers. Empty = the primary address from the Supervisor's network info, else the default-route address (shown on the setup page) |
| `broker_port` | port | `19974` | robot MQTT (TLS); also the port in `bindDomain` |
| `api_port` | port | `13267` | integration HTTPS API |
| `upload_http_port` | port | `19980` | robot uploads, plain HTTP |
| `web_port` | port | `8099` | UI, camera streams, diagnostics (ingress). Binds 127.0.0.1 and the Supervisor network address only (PHASE2 §C3) |
| `integration_api` | bool | `false` | the Tasshack integration's HTTPS API on `api_port` and its broker clients. Off: 13267 does not listen and the broker refuses every client id but the robot's |
| `dns` | list(off\|on) | `off` | built-in DNS on `advertise_host`:53/udp for the robot's cloud names (PHASE2 §D3). Not a house resolver |

### TLS
| Option | Type | Default | Purpose |
|---|---|---|---|
| `tls_cert_file` | str? | `""` | PEM chain for the broker and the API; user-supplied, outside the repo (PROTOCOL.md §3) |
| `tls_key_file` | str? | `""` | matching private key; user-supplied. Both empty (and none uploaded on the setup page) = setup mode: only the web port, the checks and the DNS run |

### HA MQTT discovery (optional)
| Option | Type | Default | Purpose |
|---|---|---|---|
| `mqtt_host` | str? | `""` | HA's MQTT broker. Empty = the Supervisor's `mqtt` service (the Mosquitto add-on) with its port, user and password; a service name this container cannot resolve becomes 127.0.0.1. No service and no value = no discovery entities. |
| `mqtt_port` | port | `1883` | |
| `mqtt_username` | str? | `""` | |
| `mqtt_password` | password? | `""` | |
| `discovery_prefix` | str | `homeassistant` | |
| `discovery_set` | list(extras\|all) | `all` | `all` = the full set in §3 (the default since 0.2.0, when the integration API went off by default). `extras` = only what the Tasshack integration lacks (antiscalant sensor + reset), for setups that still run it with `integration_api` on. |

### Behaviour switches
| Option | Type | Default | Purpose |
|---|---|---|---|
| `synthetic_iframe` | bool | `false` | serve a saved-map I-frame when the robot is docked (HA-INTEGRATION.md §5.2) |
| `select_saved_map_before_room_clean` | bool | `false` | PROTOCOL.md §9 |
| `map_layout` | str? | `""` | saved-map pixel layout `A`, `B` or `C` (ENTITIES.md §6.3); empty = picked from the map's tail |
| `obstacle_photos` | bool | `true` | answer `getDeiviceFile` via one 4/6 per photo (HA-INTEGRATION.md §7) |
| `photo_export` | bool | `false` | after each task (robot finished and on the dock for 60 s) and once after start, copy the live map's new obstacle and pet photos to `photo_export_dir` with a JSON sidecar; HA image "Last photo" and event "Photo" (ENTITIES §5.10). Photos come through the gallery's `photos.Photos` (R2, R3 unchanged); a ledgered path not on disk is skipped without a call; with `obstacle_photos` off only cached photos are exported. At most 30 fresh requests per pass, 1 s apart; a fresh request that brings no JPEG ends the pass and holds fresh requests for 6 h unless that photo arrives late |
| `photo_export_dir` | str | `/media/mova/photos` | `/media` or a folder under it (no `..`), for `photo_export`; the add-on maps `/media` read-write and never creates the first folder under `/media` (a share's mount point). A network share added in HA with usage "Media" appears under `/media/<share name>` |
| `map_destructive` | bool | `false` | class X map edits (merge, split, delete, temporary map, restore, mapping) on the ingress page. Q1 passed live 06/12 (restore of a vault archive brought a renamed room back, map image byte-identical); merge and split passed live 06/12 (then a restore to the pre-test archive); delete, temporary map and mapping are not tested live. Per-room settings (cleanset) and the cleaning order were found cleared after the run that included them, and were written back by hand. Each one takes a vault backup first |

### Camera
| Option | Type | Default | Purpose |
|---|---|---|---|
| `camera_pin` | password? | `""` | PIN; needed by every camera path |
| `camera_pin_remove` | bool | `false` | PIN state read, PIN removal, button reset and first PIN set on the ingress page (EXTRAS §6.7). Run live once 06/12 |
| `camera_pin_change` | bool | `false` | the PIN change on the ingress page. The PIN must then live in `setup.json`, not in `camera_pin`. T5 passed live 06/12 (old to new and back, video after each) |
| `rt_url` | str? | `""` | hub FLV URL. Empty with `hub` on = the built-in hub, `http://127.0.0.1:18080/live.flv`; empty with `hub` off = real-time off. Use `str?`, not `url?` (R11). |
| `ledger_import_file` | str? | `""` | a list of robot paths already requested by an earlier setup (one `/data/...` path per line, e.g. under `/ssl/mova_local/`). Merged into the ledger at every start, before anything listens; a bad file stops the start (R3). |

### Built-in Tencent hub (optional)
| Option | Type | Default | Purpose |
|---|---|---|---|
| `tx_product_key` | str? | `""` | `<PK>` |
| `tx_device_name` | str? | `""` | `<DN>` |
| `tx_device_secret` | password? | `""` | `<SECRET>` (base64, 16 bytes or more) |
| `hub` | bool | `false` | run the built-in hub in this add-on: TLS-PSK broker on 8883, STUN on 20002/udp, hub HTTP on 127.0.0.1:18080 (PHASE2 §C) |
| `hub_passthrough` | str? | `""` | `host:port` for 8883 peers that are not the robot (another add-on moved off 8883); empty = they are closed |

The `tx_*` triple, `advertise_host`, `device_ip`, `camera_pin`, `dns` and the TLS pair may instead come from `/data/setup.json` (the setup page); a non-empty option wins, group by group.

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
| `photo_export.json` | robot paths of the photos `photo_export` already copied (newest 5000), so none is exported twice |
| `map_path.txt` | collected path |
| `device_id` | if learned, not configured |
| `live/` | HLS segments, throwaway |
| `setup.json` | values the setup page manages (0600) |
| `pin_latch.json` | the last wrong or locked PIN answer (code, failed tries, a hash that tells a changed PIN apart; never the PIN). While it holds, no PIN verify is sent |
| `secrets/licence_backup.json` | the robot's original camera licence, read once (0600, never served again) |
| `tls/` | an uploaded certificate pair (0600) |
| `map_edits.jsonl` | class R map edits with their inverse (undo list) |
| `room_edits.jsonl` | per-room settings, order and floor edits with their inverse |
| `mapvault/` | copies of the robot's recovery uploads (PHASE2 §B3) |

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
