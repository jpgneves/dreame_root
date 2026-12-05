# mova-local

A local stand-in for the MOVA cloud, so a MOVA V50 Ultra robot vacuum works in Home Assistant with its internet access blocked. The robot is not rooted and keeps its stock firmware.

Local DNS points the robot's cloud names at Home Assistant, and this add-on answers in place of the vendor servers. The [Tasshack dreame-vacuum](https://github.com/Tasshack/dreame-vacuum) integration logs in to it as if it were the cloud.

This project is not affiliated with MOVA or Dreame. Use it at your own risk.

## Status

Version 0.1.7. Tested on one robot: MOVA V50 Ultra (`mova.vacuum.r2582a`), firmware 4.3.9.

Checked on the real robot, with its internet access blocked:

- It connects over TLS about 30 seconds after the add-on starts, and the integration starts cleanly against it.
- Status, battery, consumables and settings reach Home Assistant. Setting changes (child lock, volume) are confirmed by the robot.
- A room clean and return to base run from Home Assistant, and the live map updates while it cleans.
- Room rename, cleaning history, history maps, the Wi-Fi map and the recovery map work.
- Obstacle photos: the robot uploads each photo once, and later views come from the add-on's copy.
- Near-live camera clips play (H.264, 864x480, 15 fps).
- Real-time video plays through the add-on's proxy, with an external hub (see "Real-time video" below).
- Station commands: auto-empty, mop wash pause and resume, mop drying start and stop, dust bag drying stop.
- Remote control moves the robot off the dock, and it returns to base afterwards.
- Stopping the add-on and going back to another setup works.
- Schedules: create, edit, enable and delete from Home Assistant. The robot merges one written entry by id and keeps the others.
- Extra buttons and sensors: voice test sound, schedule list, extra zone and second clean status.
- Voice packs: the add-on serves a pack from `/share` and the robot installs it.
- The robot speaks a text sent from Home Assistant, and a push-to-talk assistant records from its microphone and answers through its speaker. Both need the external hub.

Not tested live: resetting a consumable, because it cannot be undone. It goes through the same command path as the settings above. Mop again, skip current area and find pet also wait for a live test: mop again needs a finished clean with dirty areas, and the other two move the robot.

## What you need

1. A chain and key the robot accepts. The robot only accepts a chain under the vendor's own root, and a certificate authority of your own is refused. This repository does not include one and does not say how to get one.
2. The Tasshack integration, with one local change: its HTTP client must trust the same private root its MQTT client already trusts (`private_ca=True`). See `docs/HA-INTEGRATION.md`.
3. Local DNS overrides for the robot's MQTT name and the API name (see `addon/README.md`).
4. Home Assistant OS or Supervised, to run the add-on.

## Install

See [addon/README.md](addon/README.md).

## Safety

Some robot commands cannot be undone, so everything sent to the robot goes through one guard (`mova_local/guard.py`, rules in `docs/RULES.md`):

- No factory reset or unbind (`miIO.restore`).
- No writes or actions on the factory and test service (siid 99). One of these tests put the robot into factory test mode, and only a power cycle got it out.
- A file upload request deletes the robot's own copy, so each robot path is requested once, ever. A ledger on disk records it before the request goes out.
- No licence push with missing fields.

The debug endpoint has no password. It answers only through Home Assistant ingress and is not published on the network.

## Real-time video

Near-live clips need only `ffmpeg`. Real-time video also needs a separate hub (`python -m mova_local.hub`, Python 3.13+), the camera vendor's own library, and a small wrapper program around it. None of these are included and the wrapper is not written yet, so real-time video does not work from this repository alone.

## Documentation

- `docs/PROTOCOL.md`: what the robot sends and expects
- `docs/HA-INTEGRATION.md`: what the integration calls
- `docs/RULES.md`: safety rules and config options
- `docs/VIDEO.md`: clips and real-time video
- `docs/PLAN.md`: design and build order

## Development

Python 3.12+, standard library only.

```
python -m venv .venv
.venv/bin/python -m pip install pytest
.venv/bin/python -m pytest -q
```

## Licence

MIT. The property and action tables come from Tasshack dreame-vacuum (MIT); see `THIRD_PARTY_NOTICES.md`.
