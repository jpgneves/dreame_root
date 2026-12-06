# mova-local: implementation plan (clean-room, MIT)

Source: the four spec files in this folder only. Items marked *inferred* are reasoning, not spec text.

Blockers before product code:
1. Does the robot accept a certificate not derived from the vendor root (slice 0)?
2. Property/action/enum table source (PROTOCOL §8 is a subset). Decision: one-off extraction from Tasshack `types.py` (MIT, with attribution) into `docs/TABLES.md`.

## 1. Module layout

Python 3.12+, asyncio. Deps: stdlib only (own HTTP server `httpd.py`, own MQTT client for discovery). Image binaries: `openssl` (only if own-CA mode survives slice 0), `ffmpeg` (clips only). Own minimal broker (the integration's CONNECT sets Will QoS with the Will flag clear, robot uses QoS 2, guard must sit in the publish path).

| Module | Responsibility | Interface |
|---|---|---|
| `config.py` | Read `/data/options.json` into a frozen dataclass, validate | `load() -> Config` |
| `store.py` | All `/data` files, atomic writes, contained paths | `resolve_upload(obj)`, `append_event()`, `kv_get/set()`, `ledger_add(path) -> bool`, `did()` |
| `mqtt_codec.py` | Pure MQTT 3.1.1 parse/build, lenient CONNECT flags, size cap | `parse(buf)`, `build_*()` |
| `broker.py` | TLS listener, sessions, takeover, IP filter, topic ACL | `on_robot_publish(cb)`, `send_to_robot()`, `send_to_subscribers()`, `robot_online` |
| `guard.py` | The only gate before any robot publish (R1-R4) | `check(method, params, origin)` raises `Denied`; `issue(path)` |
| `robot.py` | Request/reply matching, property cache, `dev_start`, core poll | `call(method, params, timeout, origin)`; calls `guard.check` itself |
| `queries.py` | Pure builders for replies to robot queries | `reply_for(method, params, cfg)` |
| `frames.py` | Pure frame codec | `decode`, `encode`, `with_map_id(text, id)` |
| `forward.py` | Robot `/status` → integration topic: uid rewrite, map-id rewrite, path collection | `handle_status(topic, payload)` |
| `uploads.py` | Plain-HTTP upload server on 19980 | stdlib `httpd` app |
| `cloud_api.py` | HTTPS API 13267: login, device, OTC, sendCommand with dedup, props, history, KV, download URL, files, device file | stdlib `httpd` app |
| `photos.py` | Obstacle photo flow, late-arrival check | `get(filename)` |
| `discovery.py` | Optional HA MQTT entities (`extras` first) | `start(cfg, robot)` |
| `web.py` | 8099 state, diagnostics, guarded debug command, ingress prefix strip | stdlib `httpd` app |
| `camera.py` (release 2) | Session, PIN, clip loop → HLS, real-time viewer counting | `clip_loop`, `open_viewer/close_viewer` |
| `tables.py` | Property, action, enum ids | data only |
| `hub/` (release 3) | Optional: in-process TLS-PSK broker (Python 3.13+), responder, STUN, FLV server, own xp2p client (`hub/xnet`, no vendor library) | own entry point |

Design decisions vs the reference behaviour:
- No generic fan-out: non-robot clients are receive-only; only `robot.py` writes `/ctrl/` and `/result/`; only the `device_<DID>` session feeds `forward.py` (*inferred*).
- Method allowlist: `get_properties`, `set_properties`, `action`, `wifi.info`, `vendor_lic`; everything else denied (*inferred*).
- API answers 503 until the DID is known, so `unknown` never reaches a topic or entity id (*inferred*).
- Skipped: HTTPS upload listener 8443, `upload_scheme`, upload self-test, `9.frame`, room editor, `discovery_set: all` in release 1.

## 2. Implementation order (each check must be able to fail)

| # | Slice | Acceptance check |
|---|---|---|
| 0 | TLS probe, no product code (§4) | Robot handshakes and sends `0x10` (CONNECT). Fail = TLS alert or no data in 3 min |
| 1 | `config`, `store`, `guard`, `tables` skeleton | Unit: every §3 rule test red before, green after |
| 2 | `mqtt_codec`, `broker`, read-only `/api/state`; on robot log only + `dev_start`, `local.query_time` replies | `device_<DID>` CONNECT, SUBSCRIBE filters, `/w/` heartbeat, `/pair/` `dev_start` within 2 min; mismatch with PROTOCOL §4.2 stops the plan |
| 3 | `robot.call`, core `get_properties` in blocks of 12, cache | Battery matches old add-on ±2. Unit: offline robot fails at once |
| 4 | `cloud_api` login, device list/info, OTC, sendCommand relay with dedup; uid rewrite | Integration loads; `locate` sounds; pausing at the robot's button changes HA within 5 s. Unit: foreign-uid topic copied; rewrite off = nothing |
| 5 | `queries`, `uploads`, download URL, `/files/` | `uploads/.../9` parses with `mapstr`; integration lists saved maps. Unit: `..` rejected; unknown object → `data: ""` |
| 6 | Map-id rewrite, path collection | Two snapshots 30 s apart differ during a clean. Unit: only bytes 0-1 of inflated frame change |
| 7 | Docked map with `synthetic_iframe` off | Map camera available = drop feature; else build it and repeat |
| 8 | Event store, history, KV | One 4.1 line after a clean and one new history entry in HA. Unit: newest first, `limit` respected |
| 9 | `photos` with ledger | Photo shows; second request served from cache, robot-publish counter unchanged. Unit: ledger line on disk before publish |
| 10 | `discovery` extras | Antiscalant sensor/reset with real DID; 0 retained topics containing `unknown` after a positive control |
| 11 | Guarded debug command | `miIO.restore`, 4/6 `/data/config/x`, `vendor_lic` with empty field: denied, counter unchanged |
| 12 | Release 2: near-live clips | 5 clips → 5 segments; stop leaves last command `interupt` |
| 13 | Release 3: hub + real-time | `xp2p_info: true` age < 60 s; `rt.flv` plays 60 s; `monitor end` on last viewer leave |
| 14 | Publication checklist (RULES §5) | Secret scan 0; id grep 0 after positive control |

## 3. Rules → mechanisms

| Rule | Mechanism | Failing test without it |
|---|---|---|
| R1 no `miIO.restore` | Guard allowlist inside `robot.call`; broker drops client publishes to `/ctrl/`, `/result/` | Each origin + raw client PUBLISH: zero bytes reach the fake robot |
| R2 4/6 allowlist | Parse `in[piid 10].value` JSON, fail closed; `name` matches `ai_image` pattern or was `guard.issue()`d by `camera.py` | `/data/config/region`, `/tmp/x`, un-issued `.h264`, bad JSON: denied |
| R3 never twice | Persisted ledger for every 4/6 `name`, append+fsync under lock before publish, no retry; sendCommand dedup on integration `id` + hash of `data`, 60 s | Same path twice → denied; same body ×3 → one robot publish |
| R4 licence | `vendor` ∈ {tx, ali}; tx: three fields non-empty, secret valid base64; refused from relay, debug endpoint only | Each missing field, bad base64, relay origin: denied |
| R5 data only | No shell; ffmpeg arg list; names by pattern then `resolve()` under data root, only in `store.resolve_upload` | `..`, absolute, encoded slash, `&current=` |
| R6 no secrets | `password` option types; log filter masks secrets; CONNECT passwords discarded at parse; fixtures built by code; CI id/secret grep | Log capture has neither PIN nor CONNECT password |
| R7 ids fixed | `masterUid` from config only; DID from config or persisted; 503 + no discovery until known; DID change clears retained configs first | `dev_start` with other uid leaves device record unchanged |
| R8 camera timing | Constants in one place; `interupt`, 6 s gap, `finally` `interupt`; one lock makes clips and real-time exclusive; keep-alive tied to viewer count | Cancel mid-clip → last command `interupt`; real-time during clips refused |
| R9 wrong map | Exact object name lookup, no fallback | Unknown name returns `""` |
| R10 DNS scope | README lists exact names; add-on does no DNS | Review item |
| R11 packaging | Listen on 19974 directly; every optional string `str?` | All optionals empty still starts |

## 4. TLS and certificates

- Integration side: host name fixed (`<REGION>.iot.mova-tech.com`) → a small Tasshack patch is always needed.
- Robot side: cannot be patched.

Options:
1. Own CA generated at first start + Tasshack patch "trust this extra CA file". Publishable. Works only if the robot does not pin the vendor root.
2. User-supplied chain/key the robot accepts + existing `private_ca` patch. Works today; README can only say "supply a chain your robot accepts".

Slice 0 test (throwaway `openssl s_server` on 19974, current add-on stopped, robot docked and idle):
1. Positive control: current working chain → handshake + CONNECT. Fail = setup wrong.
2. Own-CA chain, neutral names. CONNECT = option 1 open. Alert 48 = robot pins the root.
3. Only if 2 passes: bare self-signed leaf.
4. Restart current add-on; confirm robot back.

If step 2 fails: option 2 only, and the README says plainly most users cannot finish setup without a certificate we cannot provide.

**Slice 0 result (2026-12-04, fw 4.3.9):** step 1 passed (vendor-accepted chain: robot CONNECT 1.7 s after broker start). Step 2 failed: own CA with neutral names, same leaf CN, no robot CONNECT in 180 s while it reconnects within seconds otherwise. The robot pins the vendor root. Decision: option 2 only. `tls_cert_file`/`tls_key_file` are required options; the README explains that users must supply a chain their robot accepts, and the repo never contains or names one.

## 5. Config surface

RULES §2 minus `upload_https_port`, `upload_scheme`. Add `tls_mode: generate|files` only if slice 0 step 2 passes, else `tls_cert_file`/`tls_key_file` required. `synthetic_iframe` only if slice 7 needs it. Camera/hub options in their releases.
User supplies: `advertise_host`, `device_id` (or learned + persisted), cert files or generated CA installed in the integration, DNS overrides for the two MOVA names, robot firewall block, camera PIN. No DID, uid, MAC, IP or product key in code; tests use placeholders and documentation IPs.

## 6. Out of the repo

| Item | README |
|---|---|
| TLS key and chain | "Place your files under `/ssl/...`", no source named |
| Tencent xp2p library | Download instruction + version, build recipe using the user's copy |
| Tencent licence values, Ali backup, PIN | `password` options; backup shown once, never stored or logged |
| Vendor AES IV, Basic auth constant | Never (obstacle patch stays a patch) |
| Firmware, app extracts, reference `mapping.json` | Never |
| Maps, photos, events, DID, uid, MAC | Only in `/data` |
| Tasshack | Two patch files with its MIT notice |

Spec files: source legend, private citations and paths already stripped (originals kept outside the repo).

## 7. Tests

CI (no hardware): code-built fixtures (frame builder, envelope builders); `FakeRobot` (connect, `dev_start`, answers `get_properties`, pushes on foreign-uid topic, requests upload URLs, PUTs a file); `FakeIntegration` (non-conforming CONNECT, subscribes, calls API incl. duplicate sendCommand). One test per §3 row + codec tests (QoS 2, takeover, oversize).

On-robot runbook (~30 s dropout per swap):
1. Install new add-on under a different slug, start on boot off; old add-on untouched.
2. Copy the old `ai_image_requests.txt` into the new `/data` before the first start with `obstacle_photos` on; until then `obstacle_photos: false`.
3. Note battery, state, saved-map count from the old add-on.
4. Stop old, start new; never both (same ports).
5. Run the slice check; reload the integration if entities stay unavailable.
6. Rollback on any failure: stop new, start old, wait for reconnect, reload integration, confirm battery and map.
7. Slices 12-13 only docked and idle; licence switch only after the Ali licence values are backed up somewhere safe (password manager).

## 8. Open questions by risk

1. Robot accepts a non-vendor chain? (slice 0)
2. Property/action/enum table (→ Tasshack `types.py` extraction, MIT).
3. Robot topics, SUBSCRIBE filters, `index` unverified on this model (slice 2).
4. 4/6 result -3 / -2: ledger blocks a file that may still exist; default never retry.
5. Licence 1151 reply shape, `ali` rollback fields.
6. Saved-map pixel encoding beyond low 6 bits (only if slice 7 fails).
7. 6.3 value shape: string or list.
8. History: running add-on ignores `from` and returns newest first; integration populating is proven only after a real clean.
9. Encrypted frames (`,<key>` suffix) forwarded unchanged.
10. Own-CA mode: IP SAN for `bindDomain` accepted by the integration?
11. Obstacle encryption without patch 2 needs a vendor IV → keep patch.
12. Minor: `_sync.update_vacuum_mapinfo` reply; wash-mop payload; integration retries regenerate `sign`/`timestamp`?
13. Clean-room hygiene: pick our own names/constants wherever robot or Tasshack does not dictate them.

## 9. Voice assistant (release 4, optional)

Replaces the vendor's cloud chat assistant. The robot only provides a microphone and a speaker; the brain is whatever the user picks.

Path: robot mic (intercom audio, VIDEO.md) → speech-to-text → conversation agent → text-to-speech → robot speaker (talk-back, VIDEO.md).

- Default and recommended: hand the audio to a Home Assistant Assist pipeline. The add-on does not pick an AI; the pipeline does. Any conversation agent HA supports then works with no extra code: HA's built-in local agent, a local LLM (Ollama, llama.cpp/OpenAI-compatible server), or a third-party API (OpenAI, Anthropic, Google) configured in HA.
- Option `assistant_pipeline` (str?): Assist pipeline id; empty = HA's preferred pipeline. Option `assistant: off|push_to_talk|wake_word` (default off).
- Optional direct mode for users without Assist: `assistant_llm_url` (OpenAI-compatible `/v1/chat/completions`), `assistant_llm_model`, `assistant_llm_key` (password type). STT/TTS still come from HA (`stt.*`, `tts.*` entities).
- Triggers: a HA button/service `assistant_listen` (push-to-talk), and later the robot's own wake word if its voice-assistant property can be reused locally (open question).
- Privacy: audio only leaves the house if the user picks a cloud agent; say so in the README.
- Never stored by default; `assistant_keep_audio: false`.

## 10. App extras and voice (EXTRAS.md)

`docs/EXTRAS.md` specifies the features users of the reference add-on rely on: the `/api/extras/*` endpoints (extra zone, obstacle ignore, schedules), extra discovery entities (mop again, skip area, find pet, test sound, schedules, extra-zone and second-clean status, voice-pack select), local voice packs, `/api/say` and the push-to-talk `/api/assistant`. Build it after slice 13, in the five slices listed at its end; slices 4 and 5 are live-tested only against an external hub, because the in-repo hub has no `POST /talk`. For the assistant it specifies the request-driven design the current HA consumer uses (STT, agent and TTS entity ids in each request); the pipeline options of §9 stay future work. Not ported: everything on siid 99 in the reference (pair station, self-checks, log upload; R12) and reading the robot's Wi-Fi list (it would make the add-on request saved Wi-Fi passwords).

## 11. Own entities (ENTITIES.md)

`docs/ENTITIES.md` specifies the `discovery_set: all` entities that replace the Tasshack integration (vacuum, sensors, selects, buttons, the map camera), the cut-over and rollback, and the build order in its §11. It supersedes RULES §3.3.
