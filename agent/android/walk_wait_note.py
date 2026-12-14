"""The walker's wait record (walking risk 562; the orchestrator 2026-12-14 16:34): what held up a frame in a HUD wait,
for the detailed log, never the text read.

Two waits are recorded on every frame of their run (move.Walker._look): the joystick text wait (move.JOYSTICK_TEXT:
something readable within the joystick's clearance, walk_contacts.contacts_clear) and the jump key missing
(move.HUD_HIDDEN with "jump" among the missing elements). On 2026-12-14 both fired on frames that read clean offline
(the saved frames have the UID corner masked, and that corner lies partly inside the joystick's clearance): the record
says where the blocking group lies and what kind of characters it holds, so the next device run can tell.

Per blocking group: its kind (a dropped text group, an interaction prompt, a world label), its box, its glyph count and
counts by class (ASCII digits, ASCII letters, CJK, other), whether the box overlaps the UID corner (UID_CORNER) and the
latency indicator's place (LATENCY_PLACE), for a text group whether it has the night ping's icon form (ping_icon_form,
risk 562: walk_contacts.ping_icon_piece, a boolean); per frame the mean luminance of the UID corner (dark ground or
not). For the jump key: its match score and tint against walk_hud's thresholds. The text itself, any digit sequence or
a name never reaches the record: only counts and booleans leave this module. Leaf: imports only walk_contacts, walk_hud
and the stdlib/numpy."""
from __future__ import annotations

import numpy as np

from android import walk_contacts, walk_hud

UID_CORNER = (0, 678, 210, 720)  # x0, y0, x1, y1: the saved frames' UID mask (resource/data/diagnostic_images.json)
LATENCY_PLACE = (walk_contacts.PING_PLACE[0], walk_contacts.PING_PLACE[2] - 8, walk_contacts.PING_PLACE[1],
                 walk_contacts.PING_PLACE[3] + 8)  # x0, y0, x1, y1 around the ping's place (its centre row +- 8 px)


def _overlaps(box, area) -> bool:
    return box[0] < area[2] and area[0] < box[2] and box[1] < area[3] and area[1] < box[3]


def _classes(text) -> dict:
    """Counts only: glyphs (no whitespace), ASCII digits, ASCII letters, CJK, other."""
    glyphs = [ch for ch in str(text or "") if not ch.isspace()]
    digits = sum("0" <= ch <= "9" for ch in glyphs)
    letters = sum(("a" <= ch <= "z") or ("A" <= ch <= "Z") for ch in glyphs)
    cjk = sum("一" <= ch <= "鿿" for ch in glyphs)
    return {"glyphs": len(glyphs), "digits": digits, "letters": letters, "cjk": cjk,
            "other": len(glyphs) - digits - letters - cjk}


def _group(kind, box, text=None) -> dict:
    box = [int(round(v)) for v in box[:4]]
    entry = {"kind": kind, "box": box, "uid_corner": _overlaps(box, UID_CORNER),
             "latency": _overlaps(box, LATENCY_PLACE)}
    if text is not None:
        entry.update(_classes(text))
        entry["ping_icon_form"] = walk_contacts.ping_icon_piece(box, text)  # risk 562: a boolean, never the text
    return entry


def blocking(obs) -> list:
    """The groups that fail the joystick's clearance on ``obs`` (walk_contacts.contacts_clear's rule, jump and bell
    not asked), as records without their text. Each group is judged alone, without the frame's icon-form ping
    allowance (risk 562): such a group is listed with ``ping_icon_form`` true, a candidate, not necessarily what held
    the frame (the walker exempts it when it is the frame's only one)."""
    stick = [(walk_contacts.DEFAULT_LAYOUT.joystick, walk_contacts.joystick_travel_px())]
    found = [_group("prompt", extent) for extent in getattr(obs, "prompts", ()) or ()
             if not walk_contacts.controls_clear(extent)]
    found += [_group("label", extent) for extent in getattr(obs, "world_labels", ()) or ()
              if not walk_contacts.controls_clear(extent)]
    found += [_group("text", extent, text) for extent, text in getattr(obs, "fragments", ()) or ()
              if not walk_contacts.fragments_clear([(extent, text)], stick)]
    return found


def corner_luma(frame):
    """The mean gray of UID_CORNER on ``frame`` (BGR or gray), None for anything not an image."""
    if not isinstance(frame, np.ndarray) or frame.ndim not in (2, 3) or frame.shape[0] < UID_CORNER[3]:
        return None
    x0, y0, x1, y1 = UID_CORNER
    area = frame[y0:y1, x0:x1].astype(np.float64)
    if area.ndim == 3:  # BGR: the luma weights of cv2's BGR2GRAY
        area = area[:, :, 0] * 0.114 + area[:, :, 1] * 0.587 + area[:, :, 2] * 0.299
    return round(float(area.mean()), 1)


def started(reason, seconds) -> str:
    """The detailed-log line of a wait's first frame (move.Walker._look; its text as before 12-14)."""
    return f"transition ({reason}): waiting up to {seconds:.0f} s, nothing decided"


def note(log, obs, joystick_text, jump_hidden, landing=False):
    """``log`` (the walker's detailed log) the record of ``obs`` when it is a frame of one of the two waits; nothing
    while ``landing`` (after a float the frames in the air miss the jump key by design: move.Walker._look)."""
    line = None if landing else record(obs, joystick_text, jump_hidden)
    if line is not None:
        log(line)


def record(obs, joystick_text, jump_hidden):
    """The detailed-log line for a frame of a joystick text wait or a missing-jump-key wait; None for any other."""
    reason = str(getattr(obs, "reason", "") or "")
    joystick = reason == joystick_text
    jump = reason.startswith(jump_hidden) and "jump" in reason
    if not (joystick or jump):
        return None
    entry = {"wait": "joystick_text" if joystick else "jump_hidden", "corner_luma": corner_luma(obs.frame)}
    if joystick:
        entry["groups"] = blocking(obs)
    if jump and isinstance(obs.frame, np.ndarray):
        value, tint = walk_hud.score(obs.frame, "jump")
        entry["jump"] = {"score": round(float(value), 1), "threshold": walk_hud.THRESHOLD,
                         "tint": None if tint is None else round(float(tint), 1),
                         "tint_threshold": walk_hud.TINT_THRESHOLD}
    return f"wait record (risk 562): {entry}"
