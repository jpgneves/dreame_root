# Dreame Local (Home Assistant App)

Dreame Local stands in for the Dreame / MOVA cloud on your own network. It runs the TLS MQTT broker your robot connects to, the plain HTTP server that receives the robot's map and photo uploads, the Ingress **Map Studio** and setup checks, automatic **Lovelace Card** provisioning (`custom:dreame-local-card`), and (optionally) the built-in P2P hub for real-time video. Home Assistant entities are published automatically over MQTT discovery.

## Install

1. In Home Assistant, open Settings > Apps (Add-ons) > App Store.
2. Open the menu (three dots), choose Repositories, and add `https://github.com/jpgneves/dreame_root`.
3. Find **Dreame Local** in the store and install it. Home Assistant builds it on your machine, which takes a few minutes.

## What you must bring

A TLS certificate chain and private key that your robot accepts. The robot only trusts a chain that leads to the vendor's root, so a certificate authority of your own will not work. This project does not include a chain or a key and cannot supply one. Without one the add-on cannot work.

1. Put the PEM chain and the private key under `/ssl/mova_local/` (for example `/ssl/mova_local/chain.pem` and `/ssl/mova_local/key.pem`).
2. Set `tls_cert_file` and `tls_key_file` to those paths, or give the two files on the add-on's setup page.

The add-on mounts `/ssl` read-only. Without the two files it starts in setup mode: only its page, the checks and (if on) the built-in DNS run, and nothing the robot talks to listens.

## DNS

Point these names at your Home Assistant host's IP address (`<HA_IP>`) in your local DNS, exact names only:

- `<SHARD>.mt.<REGION>.<iot_domain>` — e.g. `1000.mt.eu.iot.dreame.tech`, `10000.mt.eu.iot.dreame.tech`, `90000.mt.eu.iot.dreame.tech` for Dreame (`broker_port: 19973`), or `<SHARD>.mt.<REGION>.iot.mova-tech.com` for MOVA (`broker_port: 19974`)
- `<REGION>.<iot_domain>` (integration API, port 13267; only with `integration_api` on)
- for real-time video: the names in VIDEO.md §5.3 (the SDK's MQTT name holds your `tx_product_key` in lower case, three STUN names, one gateway name)

Then make the robot use that DNS server (a router or DHCP setting). With `dns: on` the app answers these names itself on `<HA_IP>` port 53 (UDP) and refuses every other name; send only the robot, or only these names, to it. It is not a resolver for the house.

Rewrite only the exact MQTT shard hostnames (never a blanket `*.dreame.tech` wildcard if other Dreame devices in the house still use the vendor cloud). To go back to the vendor cloud (firmware update, re-pairing), turn the overrides off and power-cycle the robot.

## Block the robot's internet access

Block the robot from the internet in your router. Real-time video needs this: when DNS fails, the robot falls back to built-in addresses on the internet. The block also keeps the robot away from the vendor cloud.

## Options

- `advertise_host`: the IP address of your Home Assistant host (`<HA_IP>`), as the robot sees it. Empty = the host's primary address, shown on the setup page.
- `tls_cert_file`, `tls_key_file`: see above.
- `device_id`: the robot's DID. If you leave it empty, the add-on learns it the first time the robot connects and keeps it.

- `device_name`: default `MOVA V50 Ultra`. Home Assistant builds the entity IDs from it when the entities are first published, so set it to your model before the first start.
- `mqtt_host`, `mqtt_port`, `mqtt_username`, `mqtt_password`: Home Assistant's MQTT broker, where the entities are published. Leave `mqtt_host` empty to use the Mosquitto broker add-on: the add-on asks the Supervisor for it at start. With no broker the add-on publishes no entities.
- `hub`: run the real-time video hub inside the add-on (needs `tx_product_key`, `tx_device_name`, `tx_device_secret` and `camera_pin`). `rt_url` can then stay empty. The robot sends no real-time video while Do Not Disturb is on, and after a restart of this add-on video comes back in two to six minutes.
- `map_destructive`: off by default. It turns on map merge, split, delete, restore and remapping on the map page. Each one takes a backup of the map first. Restore, merge, split, remapping (with multi-floor on) and map delete were tested on a real robot. Write down the per-room settings and the cleaning order first: they were cleared once during these tests and had to be set again.
- `camera_pin_remove`: off by default. It adds PIN removal and setting a first PIN to the setup page. Run once on a real robot. Removing the PIN stops real-time video until a PIN is set again, and the robot deletes its pictures. To set a PIN again: read the PIN state, switch the button reset on, do the step the page names on the robot itself (on the test robot: tap its Dock button three times), set the PIN, switch the button reset off, then restart the add-on. If setting a PIN fails, the way back is the vendor app through the cloud.
- `camera_pin_change`: off by default. It turns on the camera PIN change on the setup page. Leave `camera_pin` empty and save the current PIN on the setup page first: the change is refused while `camera_pin` is set. Store the new PIN in your password manager before you change it. Tested on a real robot (a change and the change back), with real-time video working after each.
- `photo_export`: off by default. Saves each new obstacle and pet photo to `photo_export_dir` with a `.json` beside it, after each task once the robot is back on the dock, and publishes the "Last photo" image and the "Photo" event (`pet` or `obstacle`). With `obstacle_photos` off it exports only photos the add-on already has. See the repository README.
- `photo_export_dir`: default `/media/mova/photos`. To use a NAS, add it in Home Assistant under Settings > System > Storage > Add network storage with usage "Media", then point this at `/media/<share name>/...`. The first folder under `/media` must already exist (a share's mount point is never created); with the default, create `/media/mova` once.
- `album_export`: off by default; needs `photo_export` and `album_iv`. Copies the robot's own album (cruise and "take photo" pictures, pet GIFs) to `photo_export_dir/album/<date>/` with a `.json` beside each file, and fires the "Photo" event with type `album`. Checks every 15 minutes while the robot is finished on the dock; asks the robot for nothing more while the album is empty or unchanged. Never deletes anything on the robot. Waits until one obstacle photo fetched with a password (once per firmware) has come back encrypted; stops for good (`/data/album_halted`, removed by hand) if an upload ever comes back without that encryption. Built from firmware reading only, not tested on the robot yet. See the repository README.
- `album_iv`: empty by default. The album IV, a constant of the robot's firmware, as 32 hex characters. This repository does not include it and does not say how to get it. While it is empty, the album export does nothing.

Leave the port options at their defaults.

## The add-on's pages

Open Web UI on the add-on shows the setup page. It checks the certificate, ports, DNS names, the MQTT broker, the robot and real-time video, and says what to fix. From there, the map page shows the live map and the saved maps, and handles room names, no-go zones, cleaning order, undo, map backups and (with `map_destructive` on) the edits that replace a map. With `camera_pin_change` on, the setup page also changes the camera PIN.

Version 0.3.0 added the other map edits (thresholds, curtains, low-lying areas, carpets, furniture, room type, floor material, the multi-floor setting), per-room settings, shortcuts, cruise schedules and extra Do Not Disturb periods; see `docs/EXTRAS.md` and `docs/PHASE2.md` §A. What was tested on a real robot, and what was not, is listed in the repository README.

## Stopped by default

The add-on does not start on boot. Once it runs, the robot talks to it instead of the vendor cloud, so start it yourself when you are ready.

The add-on uses the host's network. These ports must be free on the host: 19974 and 19980 (TCP), 8099 (TCP, the page, loopback and the Supervisor network only), 13267 (TCP) with `integration_api` on, 8883 (TCP), 20002 (UDP) and 18080 (TCP, loopback) with `hub` on, and 53 (UDP) with `dns` on. If another add-on uses 8883, move its host port and set `hub_passthrough` to `host:port` so its clients still reach it.

## Voice packs (optional)

Put the pack files (`<ID>.pack`) and the vendor's sound-package list as `catalog.json` in `/share/mova-voices/`. The add-on mounts `/share` read-only. The "Voice pack" select appears when the catalogue lists at least one pack whose file is there, and installs only while the robot is docked. The robot downloads the pack from the upload port, so `device_ip` must be set.

## Speaking through the robot (optional)

`POST /api/say` with `{"message": "..."}` (optional `engine`, a `tts.*` entity, default `tts.piper`, and `language`) has Home Assistant speak the text through the robot's speaker. The add-on gets the audio from Home Assistant through its API access. Playing it needs real-time video (`hub` on, or `rt_url` to an external hub that serves `POST /talk` next to `/live.flv`) and `camera_pin`. A say is refused while a live viewer or the near-live clips are running.

`POST /api/assistant` with `{"stt": "stt.x", "agent": "conversation.x", "tts": "tts.x"}` (optional `seconds`, `language` and `voice`) records a few seconds from the robot's microphone, sends them to the speech-to-text engine and the conversation agent, and speaks the reply the same way. It needs the same hub.

## For maintainers

Home Assistant builds the add-on from the `addon/` folder only, so `addon/mova_local/` is a committed copy of `mova_local/`. After changing the code, run `tools/release.sh` from the repository root and commit the copy with the change. `tests/test_addon_packaging.py` fails while the two differ.
