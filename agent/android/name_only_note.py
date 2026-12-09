"""The restart note of the sticky name-only rule (orchestrator 2026-12-10, decision 1; android.move.bar_glyph).

A walk that ends with name-only established on this run's own clean frames (move.established_on_clean: at least
move.STICKY_CLEAN_FRAMES frames whose name pixels matched the run's glyph reference, no OCR row at the distance place,
the edge ratio at most move.DISTANCE_EDGE_MAX) leaves a note for its game account: the map, the time, that it was
established on clean evidence, and the glyph reference. A run that starts within NOTE_VALID_S on the same map
(move.restart_note: the walk's map; the walk's first trusted minimap fix follows before anything is sent) starts on the
sticky rule when at least move.START_EXACT of its start frames match the note's glyph by that rule; otherwise it needs
clean evidence as before. A note started from never writes a note of its own until the run has its own clean frames.

The files: config/android/accounts/<key>/name_only_note.json and name_only_note_glyph.png in the data directory
(android.account.record_path; the account from the run's own identification, android.far_bar.set_account). Without an
account nothing is written or read. A note dated more than FUTURE_SLACK_S ahead is ignored.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

NOTE_NAME = "name_only_note.json"
NOTE_IMAGE = "name_only_note_glyph.png"
NOTE_SCHEMA = 1
NOTE_VALID_S = 15 * 60
FUTURE_SLACK_S = 60
MASK_COLOUR = (0, 255, 0)  # pixels outside the glyph's mask in the stored image (as android.far_bar's glyph)


def _now():
    return datetime.now(timezone.utc)


def _path(rt):
    key = getattr(rt, "android_account_key", None) if rt is not None else None
    if not isinstance(key, str):
        return None, None
    from android.account import record_path
    from android.paths import DATA_ROOT
    try:
        return key, record_path(DATA_ROOT, key, NOTE_NAME)
    except ValueError:
        return None, None


def write(rt, now=None) -> bool:
    """The note of the run's established name-only state (its glyph reference, the walk's map), when established on
    the run's own clean frames and the account is known. True when written."""
    from android import move
    ref = getattr(rt, "android_bar_glyph", None)
    state = getattr(rt, "android_name_only_sticky", None)
    walk_map = getattr(rt, "android_walk_map", None)
    if ref is None or walk_map is None or not move.established_on_clean(rt, ref):
        return False
    key, path = _path(rt)
    if path is None:
        return False
    import cv2
    import numpy as np
    image = ref.median.copy()
    image[~ref.mask] = MASK_COLOUR
    clash = ref.mask & np.all(image == np.array(MASK_COLOUR, np.uint8), axis=2)
    image[clash, 1] = 254
    ok, data = cv2.imencode(".png", image)
    if not ok:
        return False
    now = now or _now()
    from file_io import write_json
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        (path.parent / NOTE_IMAGE).write_bytes(data.tobytes())
        write_json(path, {"schema_version": NOTE_SCHEMA, "scope": "android_game_account", "account": key,
                          "map": walk_map, "at": now.isoformat(timespec="seconds"), "established": "clean",
                          "clean_frames": int(state["clean"]), "name": ref.name, "lines": list(ref.lines),
                          "origin": [int(v) for v in ref.origin], "last": [int(v) for v in ref.last]})
    except OSError:
        return False
    return True


def read(rt, map_id, now=None):
    """The note's glyph (move.BarGlyph, source "note") when the account's note is for ``map_id``, established on clean
    evidence, at most NOTE_VALID_S old and not dated ahead; None otherwise (anything missing or unreadable)."""
    if map_id is None:
        return None
    key, path = _path(rt)
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        at = datetime.fromisoformat(data["at"])
        name, lines, origin, last = data["name"], data["lines"], data["origin"], data["last"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    now = now or _now()
    if not (isinstance(data, dict) and data.get("schema_version") == NOTE_SCHEMA and data.get("account") == key
            and data.get("map") == map_id and data.get("established") == "clean" and isinstance(name, str)
            and isinstance(lines, list) and lines and "".join(map(str, lines)) == name
            and isinstance(origin, list) and len(origin) == 2 and isinstance(last, list) and len(last) == 4
            and at.tzinfo is not None) \
            or at > now + timedelta(seconds=FUTURE_SLACK_S) or now - at > timedelta(seconds=NOTE_VALID_S):
        return None
    import cv2
    import numpy as np
    try:
        raw = np.fromfile(str(path.parent / NOTE_IMAGE), dtype=np.uint8)
    except OSError:
        return None
    image = cv2.imdecode(raw, cv2.IMREAD_COLOR) if raw.size else None
    if image is None:
        return None
    mask = ~np.all(image == np.array(MASK_COLOUR, np.uint8), axis=2)
    from android.move import GLYPH_MIN_PX, BarGlyph
    if int(mask.sum()) < GLYPH_MIN_PX:
        return None
    try:
        return BarGlyph(name, tuple(map(str, lines)), (int(origin[0]), int(origin[1])), image, mask,
                        tuple(int(v) for v in last), "note")
    except (TypeError, ValueError):
        return None
