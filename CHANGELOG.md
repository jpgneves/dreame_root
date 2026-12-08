# Changelog

Earlier versions, from 0.1.6 (public on 5 December 2026), are in the git history.

## 0.3.9

Robots whose DID is negative can connect. They log in as `device_-<digits>`, and the add-on refused them with "CONNECT refused (device client id does not match the DID)" ([#1](https://github.com/JustAnotherPU/mova-local-ha/issues/1)). The `device_id` option accepts a negative DID too.

## 0.3.8

Album export ([docs/PHOTOS.md](docs/PHOTOS.md#album-export-option-album_export)): the robot's own album (cruise photos, "Take photo" shots, pet GIFs) copied to the same folder, and a "Take photo" button.

The device album (photos the robot takes on cruises and with "take photo", and pet GIFs) can be exported: option `album_export`, see [docs/PHOTOS.md](docs/PHOTOS.md). It was run on the test robot on 08/12: two "Take photo" shots were fetched, decrypted and saved as JPEGs. The vendor app's own album route can't work locally on stock firmware (the robot sends the list and each file by HTTPS to a vendor hostname and checks that server's certificate against the public certificate authorities), so the add-on uses the local photo upload instead. The automation page is not built either: the vendor app opens it only from a debug page, or for accounts on a vendor list, so it is not a feature of this robot. The vendor app's pet monitoring cruise is the cruise schedule feature above; the robot has no separate setting for it.

## 0.3.7

Photo export ([docs/PHOTOS.md](docs/PHOTOS.md)). New obstacle and pet photos from each clean are saved to a folder under `/media`, with a "Last photo" image entity and a "Photo" event entity.

## 0.3.6

The assistant asks the speech engine for a language only when the request names one, and two read-only album calls on the debug route (the storage figure and the list request).

## 0.3.5

Mop again falls back to the map the robot sent last.

## 0.3.4

A control on the map page to select one of the saved maps. A map can only be edited or deleted while it is the selected one.

## 0.3.3

The wall editor's reset (every moved wall back where the robot drew it), and carpet settings now work while the robot is docked.

## 0.3.2

Moving walls on the map page, as the vendor app's wall editor does (the app has no separate door edit: a door moves with its wall), and camera PIN removal with a first PIN set on the setup page, behind `camera_pin_remove`.

## 0.3.0

Map page: no-go zones, no-mop zones and virtual walls, thresholds and ramps, curtains, low-lying areas, carpets, furniture, room type and floor material, per-room settings and cleaning order, merge of up to 20 rooms, and the multi-floor setting (6.7). Remapping needs multi-floor on while a saved map exists, so a new map cannot replace the saved one.

Cleaning: shortcuts (create, edit, rename, pin, run, delete; delete answers only through Home Assistant ingress, asks for the shortcut's name and saves its tasks first), schedules that run a shortcut or a CleanGenius clean, and cruise schedules (timed camera patrols through up to 20 points).

Settings and camera: extra Do Not Disturb periods, high-frequency auto-empty with its area, detergent settings, obstacle crossing mode, video prompt level, voice language from the robot's list, the robot's time zone set to Home Assistant's, video fill light (only while a viewer is open), five sounds to tease a pet, and the camera PIN change on the setup page behind the `camera_pin_change` option (off by default).
