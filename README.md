# mova-local

A local stand-in for the MOVA cloud, so a MOVA V50 Ultra robot vacuum works in Home Assistant with its internet access blocked. The robot is not rooted and keeps its stock firmware.

Local DNS points the robot's cloud names at your Home Assistant host. This add-on answers in place of the vendor servers and publishes the robot to Home Assistant over MQTT discovery, so no custom integration is needed.

This project is not affiliated with MOVA or Dreame. Use it at your own risk.

## Status

Version 0.3.8. Tested on one robot: MOVA V50 Ultra (`mova.vacuum.r2582a`), firmware 4.3.9.

Checked on the real robot through the add-on's own entities (versions 0.1.9 and 0.2.0), with its internet access blocked:

- It connects over TLS about 30 seconds after the add-on starts. Its entities appear in Home Assistant over MQTT discovery (about 150 on this robot).
- Status, battery and consumables reach Home Assistant. Switches, selects, numbers and the Do Not Disturb times change on the robot and read back.
- A room clean, a zone clean and "go to point" run from Home Assistant, and stop and return to base work after each. A spot clean starts; the station washes the mops first, and the test stopped it before it left the dock.
- Remote control moves the robot off the dock, and it returns to base afterwards.
- All five consumable resets (main brush, side brush, filter, sensors, wheel). The buttons are disabled by default, and each part takes one press per minute.
- Station: auto-empty and dust bag drying.
- Schedules: create, enable, disable and delete. The robot stores the entry exactly as written and keeps the others.
- The map page shows the live map. Room rename and no-go zones work, and so does undo.
- Map backup and restore: the add-on keeps the robot's map archives. In the test a room was renamed, then the backup taken before the rename was restored. The room got its old name back, and nothing else in the map changed (rooms, zones, dock position and image all the same).
- Gallery: saved maps, cleaning history maps and the Wi-Fi map.
- Real-time video plays through the built-in hub.
- The setup page checks the certificate, ports, DNS names, the MQTT broker, the robot and real-time video. All 19 checks pass on this install.

Checked with version 0.1 through the Tasshack integration, and not run again since: obstacle photos (uploaded once, later views from the add-on's copy).

Tested on the real robot with versions 0.3.0 to 0.3.6 (06/12/2026). Every map edit ran on the saved map with a backup taken first, and was undone or restored afterwards:

- Map edits: no-go zones, thresholds, impassable thresholds and ramps, curtains, low-lying areas, carpets (add), furniture (add, move, remove), room type and floor material. Each one was read back from the map the robot uploaded, then undone.
- Walls: one wall moved by 10 cm, read back from the robot's map in both rooms that share it, then undone. A wall with a door on it was moved too: the door moved with it, and undo put both back. The reset button put a moved wall back.
- Map merge, split and restore, behind `map_destructive`. After the restore, the rooms, zones, thresholds, carpets and furniture matched the backup.
- Mapping again and map delete, behind `map_destructive` with multi-floor on: a fast mapping run made a second map in 11 minutes, the first map stayed identical (image and data compared from backups), the saved-map select switched between the two, the new map was deleted and the robot went back to the first one. Per-room settings, cleaning order, floors and schedules of the first map were unchanged afterwards.
- Per-room settings and the cleaning order, read back from the robot's own map frames.
- Shortcuts: create, rename, pin, edit, run (from the map page's Run button and from Home Assistant) and delete.
- Schedules that run rooms or a shortcut, and cruise schedules (create, enable, disable, delete). A shortcut used by a schedule cannot be deleted.
- Settings: dust bag drying time, high-frequency auto-empty and its area, detergents, obstacle crossing mode, carpet cleaning, stain and dynamic obstacle cleaning, video prompt level, extra Do Not Disturb periods, the time zone, and the multi-floor setting.
- Camera PIN change (old to new and back). Real-time video worked after each change.
- Camera PIN removal and a first PIN set, behind `camera_pin_remove`, run once: the PIN state read, the removal (the robot answered "ok" and then reported no PIN), arming the button reset, three taps on the robot's Dock button (the robot's reset state went from 2 to 1), the first PIN set and its check, and disarming. Real-time video stayed without a picture until the add-on was restarted, then worked.
- Carpet removal by id, the voice assistant language (changed and changed back), and "skip current area" during a room clean (the robot went back to the dock).
- Carpet settings on an added carpet (set and read back from the robot), a carpet mask (stored in the robot's saved map, then cleared), and find pet started from the dock (the robot went searching and came back when stopped).
- A CleanGenius schedule (created disabled, read back from the robot, deleted), mop drying start and stop, and mop wash start, pause and resume from the dock.
- Near-live camera clips (one 8.9 s segment: H.264, 864x480, 15 fps), a voice pack install from `/share` (English, then French again), and text spoken through the robot's speaker.
- The push-to-talk assistant: the recording, speech-to-text and the agent answered in one run, and a later run after a fix answered correctly on a silent room. A spoken reply at the end of one run was not heard.
- The add-on's own DNS server (option `dns`): it answered a required name with the Home Assistant address and refused another name.
- The "clean and map" mode with multi-floor on: it started and ran for 20 minutes (13 m²), then was stopped. The robot kept the partial map as its working map; selecting the saved map again saved the partial one as a second map, which was then deleted. The first map and its room settings were identical afterwards. A completed run was not done.
- The five pet sounds: the robot answered each one with code 0.
- Video fill light: automatic off, a manual level, automatic on again, each read back from the robot.

Not tested live:

- Mapping again with multi-floor off, which replaces the saved map. The add-on refuses it while a saved map exists.
- Saving or discarding a temporary map. The robot never reported one, not even after a stopped mapping run, and the add-on refuses the action without it.
- Mop again: after a full sweep-and-mop run of one room the robot reported no dirty areas, so there was nothing to send. The button reads the map the robot sent last, because a docked robot does not answer a map request.
- Finding the Mosquitto broker add-on by itself. The test install uses its own broker, set in `mqtt_host`.

Known limits:

- The robot sends no real-time video while Do Not Disturb is on.
- After an add-on restart, real-time video comes back in two to six minutes, once the robot's video service reconnects. The setup page's video check stays red until then.
- Real-time video sometimes opens with no picture: the robot accepts the request and sends no frames. It happened several times on the test day and worked again later without any change. The cause is not known.
- Per-room settings and the cleaning order disappeared once during these tests. Merge, split, restore and a stopped mapping run all happened in that window, and which one cleared them is not known. Write them down before any `map_destructive` edit and set them again afterwards. A completed mapping run with multi-floor on, and a map delete, did not clear them.
- Removing the camera PIN stops real-time video and the robot deletes its pictures. Setting a PIN again needs someone at the robot (on the test robot: three taps on its Dock button after arming), and an add-on restart afterwards before video works. If setting a PIN fails, the way back is the vendor app through the cloud.
- Changing a room's type clears that room's floor material on the robot. Set the floor again afterwards.
- Undoing a room type on a room that had none does not last: the saved map shows the room without a type, but the robot brings the type back after the next completed clean. The way back is restoring a map backup taken before the change.
- About two minutes after each add-on restart the robot drops its connection for about a minute, then comes back by itself. Commands sent in that minute time out.
- The robot keeps tassels off carpets, sets the room of new furniture itself and snaps furniture to its grid.
- After an add-on restart, merge, split, delete and restore answer "temporary map state unknown" until the robot sends a map. A small edit (add a no-go zone and undo it) or the start of a clean makes it send one.

## Added in 0.3.0

Map page: no-go zones, no-mop zones and virtual walls, thresholds and ramps, curtains, low-lying areas, carpets, furniture, room type and floor material, per-room settings and cleaning order, merge of up to 20 rooms, and the multi-floor setting (6.7). Remapping needs multi-floor on while a saved map exists, so a new map cannot replace the saved one.

Cleaning: shortcuts (create, edit, rename, pin, run, delete; delete answers only through Home Assistant ingress, asks for the shortcut's name and saves its tasks first), schedules that run a shortcut or a CleanGenius clean, and cruise schedules (timed camera patrols through up to 20 points).

Settings and camera: extra Do Not Disturb periods, high-frequency auto-empty with its area, detergent settings, obstacle crossing mode, video prompt level, voice language from the robot's list, the robot's time zone set to Home Assistant's, video fill light (only while a viewer is open), five sounds to tease a pet, and the camera PIN change on the setup page behind the `camera_pin_change` option (off by default).

Added in 0.3.2: moving walls on the map page, as the vendor app's wall editor does (the app has no separate door edit: a door moves with its wall), and camera PIN removal with a first PIN set on the setup page, behind `camera_pin_remove`.

Added in 0.3.3: the wall editor's reset (every moved wall back where the robot drew it), and carpet settings now work while the robot is docked.

Added in 0.3.4: a control on the map page to select one of the saved maps. A map can only be edited or deleted while it is the selected one.

Added in 0.3.5: mop again falls back to the map the robot sent last.

Added in 0.3.6: the assistant asks the speech engine for a language only when the request names one, and two read-only album calls on the debug route (the storage figure and the list request).

Added in 0.3.7: photo export (below). New obstacle and pet photos from each clean are saved to a folder under `/media`, with a "Last photo" image entity and a "Photo" event entity.

Added in 0.3.8: album export (below): the robot's own album (cruise photos, "Take photo" shots, pet GIFs) copied to the same folder, and a "Take photo" button.

The device album (photos the robot takes on cruises and with "take photo", and pet GIFs) can be exported: option `album_export`, below. It was run on the test robot on 08/12: two "Take photo" shots were fetched, decrypted and saved as JPEGs. The vendor app's own album route can't work locally on stock firmware (the robot sends the list and each file by HTTPS to a vendor hostname and checks that server's certificate against the public certificate authorities), so the add-on uses the local photo upload instead. The automation page is not built either: the vendor app opens it only from a debug page, or for accounts on a vendor list, so it is not a feature of this robot. The vendor app's pet monitoring cruise is the cruise schedule feature above; the robot has no separate setting for it.

## Photo export (option `photo_export`, not tested on the robot yet)

With `photo_export` on, the add-on saves every new photo the robot took during a clean (obstacles, and pets when the robot's pet picture setting is on) to a folder, and shows it in Home Assistant. It runs once after the add-on starts (as soon as it has a live map: a docked robot may not send one until its next clean) and once after each task, when the robot is back on the dock and has stayed there a minute; never while it cleans, returns, washes its mops or is remote controlled. It takes up to 30 photos per run, one at a time.

- Files: `<photo_export_dir>/<YYYY-MM-DD>/<HHMMSS>_<type>_<n>.jpg` (default folder `/media/mova/photos`), each with a `.json` beside it: obstacle type id and name (`pet` for a pet), room, position, confidence, the robot's path and the export time. The time in the name is the export time: the map gives no capture time per photo. Nothing is overwritten and nothing is exported twice.
- Home Assistant: an image entity "Last photo" with the newest photo, and an event entity "Photo" that fires `pet` or `obstacle` with the same fields as attributes, so an automation can notify you of a pet photo. Both need `discovery_set: all`. The folder also shows under Media > My media.
- The robot uploads each photo only once ever (RULES R3). A photo that was asked for before and never arrived is skipped. If a request brings no photo, the run stops, `/api/state` shows it as `photo_export.last_upload_failed`, and no new photo is asked for during 6 hours (unless that photo arrives late); photos already on disk are still exported. With `obstacle_photos` off, only photos the add-on already has are exported, and the robot is asked for none.

To keep the photos on a NAS: in Home Assistant, Settings > System > Storage > Add network storage, usage "Media", for example with the name `nas`. Then set `photo_export_dir` to `/media/nas/mova` (any folder under `/media/<share name>/`). The add-on creates folders below the first one under `/media` but never that first one (`nas` here, `mova` in the default): if the share is not mounted, nothing is written to the local disk. With the default folder, create `/media/mova` once (for example with the Samba or File editor add-on). If the folder cannot be written, the add-on logs it once, shows it as `photo_export.error` in `/api/state`, and exports nothing until it can.

## Album export (option `album_export`)

With `album_export` on (it needs `photo_export` on too, and `album_iv`), the add-on copies the robot's own album into `<photo_export_dir>/album/<YYYY-MM-DD>/<name>`, each file with a `.json` beside it (album module `cruise` or `pet`, size, the robot's timestamp, the export time). Cruise photos are named by the robot's local time, so they land in the day they were taken. Pet GIFs are saved as GIFs.

- `album_iv`: the robot encrypts its album files with an IV that is a constant of its firmware. This repository does not include it and does not say how to get it. Set it as 32 hex characters; while it is empty, the album export does nothing and asks the robot for nothing.
- Tested on the robot (08/12, firmware 4.3.9): the obstacle photo test below passed, the album key came back, and two "Take photo" shots were saved as 864×480 JPEGs, the second one through the normal check (album index, then the file). Taken on the dock, both photos are almost black (the camera faces the inside of the station). Not tried yet: cruise photos, pet GIFs, more than one file in a run.
- `robot_firmware`: the album proof below holds for one firmware version. The robot reports its version only now and then (on 08/12, not once in the 30 minutes after a reconnect). The add-on keeps the last one it saw in `/data/last_firmware`; until it has one, set this option to the version from the vendor app or the device page in Home Assistant (for example `4.3.9_4676`). The robot's own report wins once it arrives. Empty: no proof can be recorded until the robot reports.
- When: every 15 minutes while the robot is finished and on the dock, the add-on reads the album's storage figure (`get_file_memory`). If the album is empty, nothing else happens. When the figure changed, it fetches the album index, then each file not exported yet, one at a time, at most 20 per run, and stops at the first failure.
- How: the robot's local photo upload, with a random password each time, so the robot uploads an encrypted copy and keeps its own file (read in the firmware). The add-on never sends an empty password for an album file (that would delete it), never deletes anything on the robot, asks for the index at most once per 10 minutes and for each file at most 3 times a day (guard rule R22). Files the robot encrypted at rest are decrypted with the album key, which the add-on asks the robot for once (action 14/1) and keeps in `/data`. The add-on image ships `openssl` for this; without it the feature only reports that.
- First, a test on one photo the robot deletes anyway: the add-on fetches one obstacle photo (gallery or `photo_export`) with a random password, once per robot firmware; all other photos are fetched as before. The album export asks the robot for nothing, not even the storage figure, until that photo has come back encrypted and opened as a JPEG (`/data/pwd_proven`). If it comes back unreadable, that photo is lost, `/data/pwd_canary_failed` is written and the album export stops; delete both that file and `/data/album_halted` by hand to try again. `/api/state` shows `album_export.pwd_proven` and the reason in `album_export.error`.
- Or, the photo canary: press "Take photo" while the proof is missing. About 15 s later the add-on asks for that one album file, once ever, with a random password. If it comes back as a password-encrypted copy, the proof is written, the photo is decrypted and exported, and the normal album export starts. If it comes back plain or unreadable, `/data/pwd_canary_failed` and `/data/album_halted` are written (that test photo may be gone from the robot). `/api/state` shows it under `album_export.photo_canary`.
- Safety stop: if an upload ever comes back without the password's encryption (an obstacle photo fetched with a password that arrives plain, an album index that reads as JSON as it arrives, an album photo with its JPEG/GIF bytes as it arrives, or one its password does not open), the robot may have deleted its copy. The add-on then writes `/data/album_halted` before anything else, saves what came, keeps the upload in `/data/album_quarantine/`, and sends no album request again. `/api/state` shows the reason in `album_export.halted`. Check the album in the vendor app, then delete `/data/album_halted` by hand to start it again (nothing else clears it). A `/data/album_export.json` that no longer parses counts as a stop too, and if `/data/album_halted` cannot be written the reason goes into that file under `"halted"` (remove that key by hand).
- Uploads are deleted only once decrypted and saved; any other one stays in `/data/album_quarantine/` (newest 50 files / 200 MB). A file that fails on 3 runs in a row waits until the album changes; after failed checks the next one waits longer, up to 6 hours. The album key is asked for at most once a day and 3 times in all; delete `/data/album_key_requests.jsonl` by hand to allow more.
- Home Assistant: each file fires the "Photo" event with type `album`; JPEGs also become the "Last photo" image.
- To put a photo into the robot's album: the "Take photo" button (or `vacuum.send_command` `take_photo`) opens the camera, takes one photo as the vendor app does, closes the camera and runs an album check a minute later (or, before the proof above, the photo canary); only while the robot is finished on the dock, outside its Do Not Disturb hours, with a camera PIN set. Pressed once on the robot (08/12): code 0 and a photo path.
- To test right after taking a photo: `POST /debug/album` with the JSON body `{}`, through the add-on's ingress URL only (for example `fetch` from the browser console on the add-on's page), runs one check now, even if the storage figure did not change. The robot must be finished on the dock. `/api/state` shows `album_export`: the last storage figure, check and run times, counts and the last error.

## What you need

1. A chain and key the robot accepts. The robot only accepts a chain under the vendor's own root, and a certificate authority of your own is refused. This repository does not include one and does not say how to get one.
2. Local DNS overrides for the robot's cloud names, or the add-on's own DNS server (option `dns`). See [addon/README.md](addon/README.md).
3. The robot's internet access blocked in your router.
4. Home Assistant OS or Supervised, and an MQTT broker. With `mqtt_host` empty the add-on asks the Supervisor for the Mosquitto broker add-on.

## Install

See [addon/README.md](addon/README.md). The add-on's setup page (Open Web UI) checks each step and says what is missing.

## Safety

Some robot commands cannot be undone, so everything sent to the robot goes through one guard (`mova_local/guard.py`, rules in `docs/RULES.md`):

- No factory reset or unbind (`miIO.restore`).
- No writes or actions on the factory and test service (siid 99). One of these tests put the robot into factory test mode, and only a power cycle got it out.
- A file upload request deletes the robot's own copy, so each robot path is requested once, ever. A ledger on disk records it before the request goes out.
- No licence push with missing fields.
- Map edits that replace a map (merge, split, delete, restore, remapping) are off until you turn on `map_destructive`. Each one asks you to type the map or room name, and takes a backup of the map first.
- Deleting a shortcut, changing the multi-floor setting and changing the camera PIN answer only through Home Assistant ingress (the PIN change is on the setup page), each with a one-time guard ticket. PIN removal and forgot-PIN are blocked. A PIN change stops after at most two failed checks (the robot locks the camera after five).

The debug endpoint has no password. It answers only through Home Assistant ingress and is not published on the network.

## Real-time video

Near-live clips need only `ffmpeg`. Real-time video also needs the hub: turn on the `hub` option, or run it alone with `python -m mova_local.hub`. The hub has its own client for the robot's peer-to-peer video (`mova_local/hub/xnet`, no vendor library).

The hub listens on port 8883. If another add-on already uses that port, move it to another host port and set `hub_passthrough` to `host:port`; the hub then forwards that add-on's clients to it.

## The Tasshack integration

Version 0.1 used the [Tasshack dreame-vacuum](https://github.com/Tasshack/dreame-vacuum) integration. It still works: turn on `integration_api` and set `discovery_set` to `extras`. See `docs/HA-INTEGRATION.md`.

## Documentation

- `docs/PROTOCOL.md`: what the robot sends and expects
- `docs/ENTITIES.md`: the Home Assistant entities
- `docs/EXTRAS.md`: schedules, voice packs, speech and the other extras
- `docs/RULES.md`: safety rules and config options
- `docs/VIDEO.md`: clips and real-time video
- `docs/HA-INTEGRATION.md`: what the Tasshack integration calls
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
