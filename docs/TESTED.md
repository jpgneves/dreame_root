# What was tested on the robot

Version 0.3.12. Tested on one robot: MOVA V50 Ultra (`mova.vacuum.r2582a`), firmware 4.3.9.

## Versions 0.1.9 and 0.2.0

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

## Versions 0.3.0 to 0.3.6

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

## Versions 0.3.10 and 0.3.11

- Listen in live video (`/api/listen`, 08/12): the robot's microphone reaches the playing video when switched on, is silent when off, and the video keeps playing across both.
- Talk in live video (0.3.11, `/api/talk`, 08/12): recordings from Chrome (`audio/webm`) and from Safari on an iPhone (`audio/mp4`) played on the robot's speaker (hub `status=200`, `fails=0`) while the video kept playing, with listen off and with listen on. A microphone in the living room picked up the test phrase as the robot spoke it.

## Not tested live

- Mapping again with multi-floor off, which replaces the saved map. The add-on refuses it while a saved map exists.
- Saving or discarding a temporary map. The robot never reported one, not even after a stopped mapping run, and the add-on refuses the action without it.
- Mop again: after a full sweep-and-mop run of one room the robot reported no dirty areas, so there was nothing to send. The button reads the map the robot sent last, because a docked robot does not answer a map request.
- Finding the Mosquitto broker add-on by itself. The test install uses its own broker, set in `mqtt_host`.

## Known limits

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
