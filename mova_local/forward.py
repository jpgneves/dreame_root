"""Robot `/status/` pushes to the integration's status topic (PROTOCOL §4.4 step 6, §4.5): uid rewrite,
map-id rewrite of live frames (6.1), and path collection for the synthetic I-frame.

No generic fan-out (PLAN §1), so this is the only path a robot push takes to the integration: every
`/status/<DID>/...` publish from the robot session is copied to `/status/<DID>/<UID>/<MODEL>/<REGION>/`,
also when the robot's own topic already equals it (§4.5 step 2 assumed fan-out covered that case).
"""
import dataclasses
import itertools
import json
import logging
import re
import time

from . import frames

log = logging.getLogger(__name__)

PATH_FILE = "map_path.txt"  # RULES §2
PATH_MAX = 30000  # PROTOCOL §4.5 step 4: keep the last 30,000 characters
_TR_TOKEN = re.compile(r"([MWSLl])(-?\d+),(-?\d+)")


def trim_path(text, cap=PATH_MAX):
    """Trims `text` to at most `cap` chars while preserving an absolute `[SWM]x,y` anchor at the front
    whenever relative `L` tokens are trimmed, so `mapimg.decode_path` never loses `(cx, cy)` and drops to `[]`."""
    if len(text) <= cap:
        return text
    cur_mode = "S"
    cx = cy = 0
    have_pos = False
    for m in _TR_TOKEN.finditer(text):
        op, x, y = m.group(1), int(m.group(2)), int(m.group(3))
        start = m.start()
        rem = len(text) - start
        if op in ("S", "W", "M") and rem <= cap:
            return text[start:]
        if op in ("L", "l") and have_pos:
            nx, ny = (cx + x, cy + y) if op == "L" else (x, y)
            anchor = f"{cur_mode}{nx},{ny}"
            after = m.end()
            if len(anchor) + (len(text) - after) <= cap:
                return anchor + text[after:]
        if op in ("S", "W", "M"):
            cur_mode, cx, cy, have_pos = op, x, y, True
        elif op == "l":
            cx, cy, have_pos = x, y, True
        elif op == "L" and have_pos:
            cx += x
            cy += y
    return text[-cap:]


def merge_path(existing, incoming, is_iframe=False, cap=PATH_MAX):
    """Merges incoming `tr` frame data with `existing` without duplicating full `I`-frame snapshots."""
    if not incoming:
        return existing
    if not existing:
        return trim_path(incoming, cap)
    if existing.endswith(incoming):
        return existing
    if incoming.startswith(existing):
        return trim_path(incoming, cap)
    if is_iframe and incoming[:1] in ("S", "W", "M"):
        if existing.startswith(incoming):
            return existing
        m_in = _TR_TOKEN.match(incoming)
        m_ex = _TR_TOKEN.match(existing)
        if m_in and m_ex and m_in.group(0) == m_ex.group(0):
            return trim_path(incoming, cap)
    return trim_path(existing + incoming, cap)

# inferred (stub): saved-map pixel -> frame-map pixel. The spec gives only "the low 6 bits are the room id"
# for saved maps [unverified] (PROTOCOL §7) and p >> 2 = room 1..60, 61 unknown, 62 floor, 63 wall for frame
# maps (HA-INTEGRATION §5.2). So room ids 1..60 move to p >> 2 (rooms 7 and up included); the low-6-bit values
# 0 and 61..63 are carried over the same way, which is right only if saved maps use the same codes there;
# carpet and any upper-bit meaning are dropped. Replace once the saved-map encoding is known (PLAN §8 item 6).
_SAVED_TO_FRAME = bytes((p & 0x3F) << 2 for p in range(256))


class Forward:
    def __init__(self, broker, store, uid, model, region):
        self.broker, self.store, self.uid, self.model, self.region = broker, store, uid, model, region
        self._ids = itertools.count(1)  # inferred: ids of synthetic pushes; the integration does not match them
        self._saved = (None, ())  # (stat key of upload /9, tuple of (Frame, name, matches_curr_id))
        self._override_map_id = None  # immediate floor switch until the robot uploads a new /9
        self.live = None  # latest decodable live frame (header source for the synthetic I-frame)
        file = store.root / PATH_FILE
        self.path = file.read_text(errors="replace")[-PATH_MAX:] if file.exists() else ""
        broker.on_robot_publish(self._on_publish)

    def topic(self):
        """The integration's one subscription (PROTOCOL §4.2). uid from config only (R7)."""
        did = self.broker.did
        return None if did is None else f"/status/{did}/{self.uid}/{self.model}/{self.region}/"

    def _on_publish(self, topic, payload):
        parts = topic.split("/")
        # Match by prefix and DID, never by uid (PROTOCOL §4.2).
        if len(parts) < 3 or parts[0] or parts[1] != "status" or parts[2] != self.broker.did:
            return
        # inferred: copied even when the robot's topic equals the integration's (no fan-out delivers it otherwise)
        self.broker.send_to_subscribers(self.topic(), self.transform(payload))

    def transform(self, payload):
        """Map-id rewrite of every 6.1 value in a properties_changed push; anything else passes as it came."""
        try:
            msg = json.loads(payload)
        except (ValueError, UnicodeDecodeError):
            return payload
        data = msg.get("data") if isinstance(msg, dict) else None
        params = data.get("params") if isinstance(data, dict) else None
        if data is None or data.get("method") != "properties_changed" or not isinstance(params, list):
            return payload
        changed = False
        for it in params:
            if not (isinstance(it, dict) and it.get("siid") == 6 and it.get("piid") == 1
                    and isinstance(it.get("value"), str)):
                continue
            self._collect(it["value"])
            saved = self.saved_map()
            if saved is None:
                continue  # PROTOCOL §4.5 step 3: no saved map yet, forward unchanged
            try:
                new = frames.with_map_id(it["value"], saved.map_id)
            except ValueError:
                continue  # undecodable: forwarded unchanged, never dropped
            if new != it["value"]:
                it["value"], changed = new, True
        return json.dumps(msg, separators=(",", ":")).encode() if changed else payload

    def saved_map_file(self):
        """Path of the stored upload /9, or None while the DID is unknown."""
        if self.broker.did is None:
            return None
        try:
            return self.store.resolve_upload(f"ali_dreame/{self.uid}/{self.broker.did}/9")
        except ValueError:
            return None

    def select_map_id(self, map_id):
        """Immediately switches the active saved map to `map_id` until a fresh /9 upload arrives."""
        if type(map_id) is int:
            self._override_map_id = map_id

    def _entries(self):
        """Cached tuple of `(Frame, display_name, matches_curr_id)` from upload /9."""
        file = self.saved_map_file()
        try:
            st = file.stat() if file else None
        except OSError:
            st = None
        if st is None:
            return ()
        key = (st.st_mtime_ns, st.st_size)
        if self._saved[0] != key:
            if self._saved[0] is not None:
                self._override_map_id = None  # fresh /9 uploaded: trust its curr_id
            try:
                doc = json.loads(file.read_bytes())
            except (OSError, ValueError):
                doc = None
            has_curr = isinstance(doc, dict) and "curr_id" in doc and doc.get("curr_id") is not None
            curr_str = str(doc.get("curr_id")) if has_curr else None
            maps = doc.get("mapstr") if isinstance(doc, dict) else None
            raw_items = []
            for entry in (maps if isinstance(maps, list) else []):
                if not isinstance(entry, dict):
                    continue
                blob = entry.get("map")
                try:
                    frame = frames.decode(blob) if isinstance(blob, str) else None
                except ValueError:
                    continue
                if frame is None:
                    continue
                raw_name = entry.get("name")
                custom = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else None
                raw_items.append((frame, custom, has_curr and str(frame.map_id) == curr_str))
            ranks = {f.map_id: rank + 1 for rank, (f, _, _) in enumerate(sorted(raw_items, key=lambda x: x[0].map_id))}
            items = [(f, custom or f"Floor {ranks[f.map_id]}", sel) for f, custom, sel in raw_items]
            self._saved = (key, tuple(items))
            log.info("saved map %s", "found" if items else "not found in upload /9")
        return self._saved[1]

    def _active_index(self, entries):
        if not entries:
            return None
        if self._override_map_id is not None:
            idx = next((i for i, (f, _, _) in enumerate(entries) if f.map_id == self._override_map_id), None)
            if idx is not None:
                return idx
        idx = next((i for i, (_, _, sel) in enumerate(entries) if sel), None)
        return 0 if idx is None else idx

    def saved_map(self):
        """The active saved map Frame of upload /9 (`curr_id`, else first decodable `mapstr[].map`), or None."""
        entries = self._entries()
        idx = self._active_index(entries)
        return None if idx is None else entries[idx][0]

    def saved_map_list(self):
        """`[{"map_id": int, "name": str, "selected": bool}, ...]` sorted consistently by `map_id`."""
        entries = self._entries()
        active = self._active_index(entries)
        out = [{"map_id": f.map_id, "name": name, "selected": i == active}
               for i, (f, name, _) in enumerate(entries)]
        return sorted(out, key=lambda m: m["map_id"])

    def _collect(self, text):
        """PROTOCOL §4.5 step 4: merge the frame tail's `tr` into the persisted path without duplicating I-frames."""
        try:
            frame = frames.decode(text)
        except ValueError:
            return
        self.live = frame
        tr = _tail(frame).get("tr")  # inferred: padding around the JSON tail is tolerated
        if isinstance(tr, str) and tr:
            merged = merge_path(self.path, tr, is_iframe=(frame.frame_type == ord("I")), cap=PATH_MAX)
            if merged != self.path:
                self._set_path(merged)

    def synthetic_iframe(self, now=None):
        """A saved-map I-frame the integration accepts as the current map (HA-INTEGRATION §5.2), or None.

        Saved map id and geometry kept; frame id and robot pose from the latest live frame, so the next
        P-frame (frame id + 1) fits; tail ris=2, fsm=1, rpur=1, tr = collected path.
        """
        saved = self.saved_map()
        if saved is None:
            return None
        live = self.live
        tail = _tail(saved)
        tail.update({"ris": 2, "fsm": 1, "rpur": 1, "tr": self.path})
        stamp = _tail(live).get("timestamp_ms") if live else None
        # inferred: with no live frame since start (the usual docked case) the header keeps the saved map's
        # own frame id and pose, and timestamp_ms is now; the spec names no source for that case.
        tail["timestamp_ms"] = stamp if type(stamp) is int else int((time.time() if now is None else now) * 1000)
        src = live or saved
        frame = dataclasses.replace(saved, frame_id=src.frame_id, frame_type=ord("I"), robot_x=src.robot_x,
                                    robot_y=src.robot_y, robot_angle=src.robot_angle,
                                    pixels=saved.pixels.translate(_SAVED_TO_FRAME),
                                    tail=json.dumps(tail, separators=(",", ":")).encode())
        return frames.encode(frame)

    def clear_path(self):
        """A new clean starts (action 2/1)."""
        self._set_path("")

    def _set_path(self, path):
        self.path = path
        # shortcut: one atomic write per live frame; batch it if frame rates ever make the disk busy
        try:
            self.store.write_atomic(PATH_FILE, path.encode())
        except OSError as e:  # never let a disk error stop the push itself
            log.warning("map path not saved: %s", type(e).__name__)

    def push_properties(self, items):
        """PROTOCOL §4.4 step 6: valid get_properties values (code 0, siid not 6) as one properties_changed push."""
        did = self.broker.did
        params = [{"did": did, "siid": it["siid"], "piid": it["piid"], "value": it["value"]}
                  for it in items if isinstance(it, dict) and it.get("code") == 0 and "value" in it
                  and type(it.get("siid")) is int and type(it.get("piid")) is int and it["siid"] != 6]
        if did is None or not params:
            return
        n = next(self._ids)
        # Envelope as the robot's own pushes (PROTOCOL §4.3): numeric did at the top, string did in params.
        msg = {"id": n, "did": int(did), "data": {"id": n, "method": "properties_changed", "params": params}}
        self.broker.send_to_subscribers(self.topic(), json.dumps(msg, separators=(",", ":")).encode())


def _tail(frame):
    try:
        tail = json.loads(frame.tail.decode("utf-8").strip(" \t\r\n\x00"))
    except (ValueError, UnicodeDecodeError):
        return {}
    return tail if isinstance(tail, dict) else {}
