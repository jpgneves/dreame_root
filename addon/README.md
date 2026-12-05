# MOVA Local (Home Assistant add-on)

MOVA Local stands in for the MOVA cloud on your own network. It runs the MQTT broker your robot connects to, the HTTPS API the Home Assistant integration logs in to, and the plain HTTP server that takes the robot's map and photo uploads.

## Before you install

1. Copy the `mova_local/` folder from the repository root into this `addon/` folder, next to the Dockerfile. Home Assistant builds the add-on from this folder only, and cannot see files outside it.
2. Copy the `addon/` folder to your Home Assistant `/addons` share, then install it from the local add-ons section.

## TLS certificate and key

The robot only accepts a certificate chain that leads to the vendor's root, so a certificate authority of your own will not work. This add-on does not include a chain or a key. You have to supply a chain and key your robot accepts.

1. Put the PEM chain and the private key under `/ssl/mova_local/` (for example `/ssl/mova_local/chain.pem` and `/ssl/mova_local/key.pem`).
2. Set `tls_cert_file` and `tls_key_file` to those paths.

The add-on mounts `/ssl` read-only.

## Voice packs (optional)

Put the pack files (`<ID>.pack`) and the vendor's sound-package list as `catalog.json` in `/share/mova-voices/`. The add-on mounts `/share` read-only. The "Voice pack" select appears when the catalogue lists at least one pack whose file is there, and installs only while the robot is docked. The robot downloads the pack from the upload port, so `device_ip` must be set.

## Speaking through the robot (optional)

`POST /api/say` with `{"message": "..."}` (optional `engine`, a `tts.*` entity, default `tts.piper`, and `language`) has Home Assistant speak the text through the robot's speaker. The add-on gets the audio from Home Assistant through its API access. Playing it needs real-time video (`rt_url`, `camera_pin`) and a hub that serves `POST /talk` next to `/live.flv`. The hub in this repository does not serve `/talk` yet. A say is refused while a live viewer or the near-live clips are running.

`POST /api/assistant` with `{"stt": "stt.x", "agent": "conversation.x", "tts": "tts.x"}` (optional `seconds`, `language` and `voice`) records a few seconds from the robot's microphone, sends them to the speech-to-text engine and the conversation agent, and speaks the reply the same way. It needs the same hub.

## Required options

- `advertise_host`: the IP address of your Home Assistant host (`<HA_IP>`), as the robot sees it.
- `tls_cert_file`, `tls_key_file`: see above.
- `device_id`: the robot's DID. If you leave it empty, the add-on learns it the first time the robot connects and keeps it.

Leave the port options at their defaults. The port map and the ingress port are fixed in the add-on, so a changed port option will not be reachable.

## DNS overrides

Point these two names at `<HA_IP>` in your local DNS, exact names only:

- `<SHARD>.mt.<REGION>.iot.mova-tech.com` (robot MQTT, port 19974)
- `<REGION>.iot.mova-tech.com` (integration API, port 13267)

Do not rewrite `*.dreame.tech`. Other Dreame devices in the house may still need the real Dreame cloud. To go back to the vendor cloud (firmware update, re-pairing), turn the overrides off and power-cycle the robot.

## Stopped by default

The add-on does not start on boot. Once it runs, the robot talks to it instead of the vendor cloud, so start it yourself when you are ready. Never run it next to another add-on that uses the same ports.

## Ports

| Port | Use |
|---|---|
| 19974/tcp | robot MQTT (TLS); keep it on 19974, the robot dials this port |
| 13267/tcp | integration API (HTTPS) |
| 19980/tcp | robot uploads (plain HTTP) |

Port 8099 (web UI, camera streams, diagnostics) is reachable through Home Assistant ingress only. It is deliberately not published on the host: its debug endpoint has no authentication and must stay off the LAN.
