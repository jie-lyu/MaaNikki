"""Which game account the Android client shows: the UID in the open-world HUD's bottom-left corner, as an account key.

Android records that speak for one game account (the 兑换码 record, the 星海 bell attempts) are kept per account under
config/android/accounts/<key>/ in the data directory (record_path). The key is made from the UID only here and the
raw UID never leaves this module: it is not returned, stored, logged or put in a message; every reason below is a
fixed text. Frames handed to diagnostics are masked there (diagnostics.diagnostic_image, uid_roi covers the corner).

Reading (read_uid, one frame): the frame must be a positively recognised HUD (android.actions.read_screen "hud", and
the HUD recognised by its pixels, without OCR: hud_hidden, the HUD_ELEMENTS of android.walk_hud's masked templates and
the minimap's cyan chevron at its pivot, also found on the opened mask when every element passes), and the full-frame
OCR pass (move.SCREEN_TEXT) must not show the UID row longer than the slot holds
(full_frame_veto: on the UID row, a run of more than UID_DIGITS digits, or a digit-bearing row
reaching past the slot's right edge and starting at most ADJACENT_PX right of it; the ping at its place is allowed,
and its night form with the icon read as a leading "@" under the stricter rule of _icon_ping, the full-frame UID row
beside it then equal to the slot's read).
The UID itself is read from its slot alone (SLOT: x 0-110, y 692-720 of the 1280x720 frame; the ping starts at x >=
118), enlarged 3x and 2x (cv2.resize, bicubic, in colour; no threshold, no padding) and OCR'd with the same node on
each enlarged image, normal detection (the runtime's recognize(node, override, image=...): MaaFramework's
run_recognition on a supplied image). A scale's read is clean only when the recognition hit, lists its raw rows
(all_results, every filtered row among them; never a fallback to the filtered or best row), exactly one raw row holds
a digit (at any score) and that row is a filtered one with score >= SLOT_SCORE that passes move.counts_as_text,
fullmatches UID_TEXT (UID_PREFIX: 「UID」, misread 「LID」 or 「D」, then a space, a hyphen or nothing; then exactly
UID_DIGITS digits) and ends more than EDGE_PX slot pixels before the slot's right edge (ten digits rendered up to the
edge read as nine at both scales); both scales must be clean and give the same digits. Anything else refuses with a
fixed reason: no letter is mapped to a digit and nothing is voted. Thresholding the crop (Otsu, adaptive) or reading it
recognition-only (with or without padding) produced reads of nine digits naming neither account on the saved frames,
at scores 0.83-0.98; neither is used.

The full-frame pass alone misread the low-contrast UID row on bright scenes (text-band background ~187, text ~211: an
extra letter and one digit fewer). On the saved HUD frames (scripts/android/account_frames.py; counts in
scripts/fixtures/android/uid_reader_counts.json) the crop reader gives clean / refused / wrong: 2026-12-05's frames
14/0/0 (of the first 8, before: 4/4/0), the second account's 2026-12-01 frames 38/0/0 (38/0/0), the first account's
491/9/0 (476/24/0; 4 with no UID read in the slot, 3 stopped by the label gate, 2 by the full-frame veto). 2x, 3x and
4x read the same on these frames. (The label gate, the full-frame pass reading move.MIN_LABELS of the nine shortcut
labels in place, was replaced by hud_hidden on 2026-12-07: over a bright building in 西西亚 the pass read the label row
as one block that lost its last characters, and the maintainer's first preview run could not tell the account.)

Telling the account (identify): separate fresh frames (nothing sent, READ_GAP_S apart, so spread over a few seconds),
at most CAPTURES of them, must give READS clean reads that agree; a frame that refuses is skipped, two clean reads that differ refuse at once,
and every frame's focus mark must still be current after the last OCR. Anything else (not the HUD, OCR not run, a
cut-short UID or one with a letter among the digits, a second number in the slot, the scales or the frames
disagreeing, a focus change) raises Unidentified, and the task refuses before any record-dependent decision (it
neither skips nor acts on another account's record). The result is a Binding (the key and the frame it was told on),
void after any focus change; right before the record decides something the task confirms the account on a fresh
HUD capture (confirm: the first clean read among at most CAPTURES fresh frames READ_GAP_S apart, the same reader, equal
to the key; a clean read of another account refuses at once). A longer UID cut short to exactly
UID_DIGITS on every read and at both scales would still pass; both accounts seen so far have nine digits.

Records kept before the per-account split (config/android/redeem_codes.json, config/android/bell_attempts.json, one
per data directory) belong to an unknown account: they are left in place and never read (docs/android-support-plan.md).
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import re

from android.account_paths import ACCOUNTS_DIR, KEY_FORM, KEY_HEX, record_path  # noqa: F401 (re-exported)
from android.hud_layout import (  # noqa: F401 (re-exported: callers and tests read these through account)
    UID_BOX_H, UID_BOX_X0, UID_BOX_X1, UID_BOX_Y0, UID_DIGITS, UID_PREFIX, UID_TEXT, in_slot)
from android.uid_scrub import UID_CODE, UID_LIKE, UID_MASK, scrub, uid_shaped  # noqa: F401 (re-exported)
from android.walk_contacts import PING_FORM, PING_ICON, PING_PLACE, _inside  # noqa: F401 (PING_ICON re-exported)
from android.walk_text import HUD_REGIONS, SCREEN_TEXT, counts_as_text

# The UID's own read (read_slot): its slot cut from the frame (x0, y0, x1, y1: the UID row lies at y 703-714 and ends
# by x 96 on the saved frames; the ping starts at x >= 118), enlarged at each of SCALES and OCR'd on its own; every
# scale must give the same clean read (slot_read: one row at SLOT_SCORE or above, nothing else with a digit).
FRAME_HW = (720, 1280)
SLOT = (0, 692, 110, 720)
SCALES = (3, 2)
SLOT_SCORE = 0.8
# A UID row ending within this many slot pixels of the slot's right edge may continue past it (ten digits rendered
# there read as nine at both scales: the box ended at 109 of 110): refused. Saved full reads end by x 89.
EDGE_PX = 6
# On the full-frame pass, a digit-bearing row reaching past the slot's right edge and starting at most this far right
# of it continues the UID row (a longer UID, or its tail read apart); the ping's own form at its place is allowed.
ADJACENT_PX = 12
LONGER_ROW = "全画面文字里左下角 UID 那一行越过了截取范围还有数字（UID 可能更长），认不出是哪个账号"
# The ping's wifi icon read as one leading "@" on dark ground (the beach at night, 2026-12-14: the ping's line read
# "@" + PING_FORM at x 120-170 on 4 of 5 night captures, "@4lms"-shaped on the fifth; by day the icon is not read,
# the ping reads plain or not at all). Allowed only at PING_PLACE, as the line's one digit-bearing row besides exactly
# one UID row read on its own (in_footer, an exact UID text), at least PING_GAP_PX right of every row starting left of
# it (measured gaps 31-50; two digits span about 17). Any other leading glyph, or a letter among its digits ("@4lms"),
# refuses as before (that frame is skipped; identify still collects two clean reads from the others).
# PING_ICON: walk_contacts (shared with the walker's joystick clearance, risk 562).
PING_GAP_PX = 20
READS = 2  # clean reads on separate frames that must agree
CAPTURES = 6  # separate frames at most for them (a frame that refuses is skipped); also confirm's
READ_GAP_S = 0.8  # between two captures (no input in between): six span about four seconds plus the reads
# The open-world HUD elements (android.walk_hud's masked pixel templates) the account read requires on its frame, kept
# here apart from the walk's own REQUIRED set so that either can change without the other: every element but
# mapbtn_b (the second button right of the minimap), which scored 9.6-27.9 against the threshold of 12 on six
# captures 0.3 s apart of one open-world scene (西西亚, 2026-12-07 10:45); it changes there.
HUD_ELEMENTS = ("duck", "mapbtn_a", "mapbtn_c", "jump", "sc_638", "sc_852", "sc_991", "sc_1064", "sc_1133")
KEY_SALT = b"MaaNikki/android-account/v1\x00"


class Unidentified(Exception):
    """The account could not be told from the HUD (a fixed Chinese reason, never OCR text); ``frames``: the frames it
    was decided on (diagnostics mask the UID)."""

    def __init__(self, reason, frames=()):
        super().__init__(reason)
        self.frames = list(frames)


def account_key(uid: str) -> str:
    """The account key of ``uid``: the first KEY_HEX hex digits of SHA-256 over KEY_SALT and the digits. A pseudonym
    for file names, not a secret (a nine-digit UID can be found from it by trying them all)."""
    if not isinstance(uid, str) or not uid.isascii() or not uid.isdigit():
        raise ValueError("UID 无效")
    return hashlib.sha256(KEY_SALT + uid.encode("ascii")).hexdigest()[:KEY_HEX]


def _uid_text(text):
    """The digits of an exact UID text (see the module's docstring), else None."""
    match = UID_TEXT.fullmatch(text.strip())
    if match is None or not UID_DIGITS[0] <= len(match.group(1)) <= UID_DIGITS[1]:
        return None
    return match.group(1)


def in_footer(box) -> bool:
    """Whether an OCR box (x, y, w, h) lies where the full UID row lies on the device frames (in_slot, and its right
    edge within UID_BOX_X1)."""
    return in_slot(box) and UID_BOX_X1[0] <= box[0] + box[2]


def _signature(row):
    """A row's text (stripped: a raw row's text may keep a trailing space that its filtered twin drops, seen on the
    ping on 3 saved frames), box and score: the same row as listed in all_results and in filtered_results (the binding
    builds each list's objects separately)."""
    box = getattr(row, "box", None)
    try:
        box = tuple(int(v) for v in box) if box is not None else None
    except (TypeError, ValueError):
        box = None
    return str(getattr(row, "text", "") or "").strip(), box, round(float(getattr(row, "score", 0) or 0), 6)


def _complete(raw, filtered) -> bool:
    """Whether a recognition's raw rows (all_results) are listed and hold every filtered row."""
    return isinstance(raw, list) and bool(raw) and isinstance(filtered, list) \
        and not any(row is None for row in raw + filtered) \
        and {_signature(row) for row in filtered} <= {_signature(row) for row in raw}


def slot_read(result, scale):
    """``(digits, reason)`` from the OCR of the slot enlarged ``scale`` times (slot_image). The recognition must have
    hit, with its raw rows (all_results, rows under the node's threshold included) listed and holding every filtered
    row; no fallback to the filtered or best row. Digits when exactly one raw row holds a digit (at any score,
    full-width digits included) and it is a filtered row with score >= SLOT_SCORE that passes move.counts_as_text,
    fullmatches UID_TEXT with UID_DIGITS digits and ends more than EDGE_PX (slot pixels) before the slot's right edge
    (a longer UID cut by the crop reads short there); else (None, a fixed reason)."""
    import unicodedata
    raw = getattr(result, "all_results", None) if result is not None else None
    filtered = getattr(result, "filtered_results", None) if result is not None else None
    if result is None or getattr(result, "hit", False) is not True or not isinstance(raw, list) or not raw \
            or not isinstance(filtered, list) or not filtered or any(row is None for row in raw + filtered):
        return None, "左下角没有读到 UID"
    if not _complete(raw, filtered):
        return None, "左下角 UID 的文字识别结果不完整"
    kept = {_signature(row) for row in filtered}
    clean, digit_rows = [], 0
    for row in raw:
        text, box, _rounded = _signature(row)
        score = float(getattr(row, "score", 0) or 0)  # as returned: the floor is not met by rounding
        if not any(ch.isdigit() for ch in unicodedata.normalize("NFKC", text)):
            continue
        digit_rows += 1
        digits = _uid_text(text)
        if digits is None or score < SLOT_SCORE or not counts_as_text(text) or box is None \
                or _signature(row) not in kept:
            continue
        if (box[0] + box[2]) / scale > SLOT[2] - SLOT[0] - EDGE_PX:
            return None, "左下角的 UID 一直读到了截取范围的右边（UID 可能更长），认不出是哪个账号"
        clean.append(digits)
    if not digit_rows:
        return None, "左下角没有读到 UID"
    if len(clean) == 1 and digit_rows == 1:
        return clean[0], ""
    if digit_rows > 1:
        return None, "左下角 UID 的位置读到了不止一行数字"
    return None, "左下角的 UID 读得不完整或不清楚"


def full_frame_veto(result, icon_uids=None):
    """A fixed reason when the full-frame pass (move.SCREEN_TEXT) shows the UID row longer than the slot can hold,
    else "": on the UID row (box centre within SLOT's rows) in move's UID region (or starting by the slot's edge), a
    row with a run of more than UID_DIGITS digits, or a row holding a digit that reaches past the slot's right edge
    and starts at most ADJACENT_PX right of it (a longer UID, or its tail read apart). The ping at its place
    (move.PING_FORM at PING_PLACE) is allowed. Its icon form at that place (_icon_form) is allowed only where
    _icon_ping says and only when ``icon_uids`` (a list) is given: the full-frame UID row's digits beside it are
    appended there, for the caller to require that they equal the slot's read (read_uid); else that row refuses,
    wherever it starts. Every raw row counts (all_results, under the node's threshold too); without a complete raw
    list (non-empty, holding every filtered row) the pass cannot show this: refused too."""
    import unicodedata
    region, edge = dict(HUD_REGIONS)["uid"], SLOT[2]
    raw, filtered = getattr(result, "all_results", None), getattr(result, "filtered_results", None)
    if not _complete(raw, filtered) or not filtered:
        return "全画面文字识别的结果不完整，看不出左下角 UID 那一行有多长"
    for row in raw:
        text, box, _score = _signature(row)
        normal = unicodedata.normalize("NFKC", text).strip()
        if _icon_form(normal, box):
            beside = _icon_ping(row, raw) if icon_uids is not None else None
            if beside is None:
                return LONGER_ROW
            icon_uids.append(beside)
            continue
        if box is None or not (_inside(list(box), region) or box[0] <= edge + ADJACENT_PX):
            continue  # (a long row starting by the slot's edge counts wherever its centre lies)
        x0, x1, cy = box[0], box[0] + box[2], box[1] + box[3] / 2
        if not SLOT[1] <= cy <= SLOT[3] or not any(ch.isdigit() for ch in normal):
            continue
        if PING_FORM.fullmatch(normal) and x0 >= PING_PLACE[0] and x1 <= PING_PLACE[1] \
                and PING_PLACE[2] <= cy <= PING_PLACE[3]:
            continue
        if max(len(run) for run in re.findall(r"[0-9]+", normal) or [""]) > UID_DIGITS[1]:
            return "全画面文字里左下角 UID 那一行的数字比 UID 长，认不出是哪个账号"
        if x1 > edge and x0 <= edge + ADJACENT_PX:
            return LONGER_ROW
    return ""


def _icon_form(normal, box) -> bool:
    """Whether a full-frame row (its NFKC text ``normal``, its box) is the ping read with its icon: PING_ICON then a
    full PING_FORM, its box (x, y, w, h; w and h above 0) at PING_PLACE."""
    if not normal.startswith(PING_ICON) or not PING_FORM.fullmatch(normal[len(PING_ICON):]) \
            or box is None or len(box) != 4 or box[2] <= 0 or box[3] <= 0:
        return False
    x0, x1, cy = box[0], box[0] + box[2], box[1] + box[3] / 2
    return x0 >= PING_PLACE[0] and x1 <= PING_PLACE[1] and PING_PLACE[2] <= cy <= PING_PLACE[3]


def _icon_ping(row, raw):
    """For an icon-form ping row (_icon_form), the digits of the full-frame UID row beside it when ``row`` is listed
    once in ``raw`` on a UID line (box centre within SLOT's rows) whose other rows are exactly one UID row read on its
    own (in_footer, an exact UID text) and rows without a digit, every one starting left of it ending at least
    PING_GAP_PX before it starts; else None. Any raw row without a box of four values with width and height above 0:
    None (nothing to measure the line by)."""
    import unicodedata
    signature = _signature(row)
    x0 = signature[1][0]
    signatures = [_signature(other) for other in raw]
    if any(b is None or len(b) != 4 or b[2] <= 0 or b[3] <= 0 for _t, b, _s in signatures) \
            or signatures.count(signature) != 1:
        return None
    uids = []
    for text, obox, _score in signatures:
        if (text, obox, _score) == signature or not SLOT[1] <= obox[1] + obox[3] / 2 <= SLOT[3]:
            continue
        if obox[0] < x0 and obox[0] + obox[2] > x0 - PING_GAP_PX:
            return None  # touching or near it on its left
        if in_footer(list(obox)) and _uid_text(text) is not None:
            uids.append(_uid_text(text))
        elif any(ch.isdigit() for ch in unicodedata.normalize("NFKC", text)):
            return None  # another digit-bearing row on the line (a second ping, digits apart)
    return uids[0] if len(uids) == 1 else None


def slot_image(frame, scale):
    """The UID slot (SLOT: x0, y0, x1, y1) cut from the 1280x720 ``frame`` and enlarged ``scale`` times (bicubic, in
    colour, nothing else: no threshold, no padding); None for a frame of another size."""
    import cv2
    shape = getattr(frame, "shape", None)
    if not isinstance(shape, tuple) or len(shape) < 2 or shape[:2] != FRAME_HW:
        return None
    x0, y0, x1, y1 = SLOT
    return cv2.resize(frame[y0:y1, x0:x1], None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)


def read_slot(frame, recognize, scale):
    """``(digits, reason)``: slot_read of the walker's OCR node (move.SCREEN_TEXT, its ROI the whole crop, normal
    detection) on slot_image(frame, scale), through ``recognize(node, override, image=...)``."""
    image = slot_image(frame, scale)
    if image is None:
        return None, "截图大小不对，读不了左下角的 UID"
    result = recognize(SCREEN_TEXT, {"roi": [0, 0, int(image.shape[1]), int(image.shape[0])]}, image=image)
    if result is None:
        return None, "左下角 UID 的文字识别没能完成"
    return slot_read(result, scale)


def hud_hidden(frame) -> tuple:
    """The HUD_ELEMENTS not positively present and exposed on ``frame`` (android.walk_hud's scores, an element failing
    on either its score or its tint score, as the walk judges them), plus "minimap" when the cyan chevron is not at
    the minimap's pivot (android.minimap.chevron_at_pivot); empty: the open-world HUD is recognised by its pixels. A
    frame that is not 1280x720 BGR fails every element.

    Only when every element passes, the chevron may also be found on the opened cyan mask (chevron_at_pivot(opened=
    True), risk 734: in a town at night a teal teleport icon over the pivot, joined to the chevron by the camera cone's
    1-2 px edge, moved the one blob's centroid 8.9 px off on every frame; opened, the chevron alone was 1.1 px off).
    The plain reading is asked first and decides whenever it passes, so no frame it passes is refused."""
    from android import walk_hud
    from android.minimap import chevron_at_pivot
    hidden = [name for name, (value, tint) in walk_hud.scores(frame, HUD_ELEMENTS).items()
              if not value <= walk_hud.THRESHOLD or (tint is not None and not tint <= walk_hud.TINT_THRESHOLD)]
    if not chevron_at_pivot(frame) and (hidden or not chevron_at_pivot(frame, opened=True)):
        hidden.append("minimap")
    return tuple(hidden)


def read_uid(screen, recognize, frame):
    """``(digits, reason)`` on one frame: ``screen`` (actions.read_screen) the HUD and the HUD recognised by its pixels
    on ``frame`` (hud_hidden empty); the full-frame OCR pass not showing a longer UID row (full_frame_veto); then the
    UID read from its slot on ``frame`` at every scale in SCALES (read_slot), each clean and all equal. Else (None, a
    fixed reason). ``recognize(node, override=None, image=None)`` runs a node on ``frame``, or on ``image`` when one is
    given (runtime._recognizer_on, probe.Recognizer.on_one_frame)."""
    if screen is None or screen.kind != "hud":
        return None, "画面不是大世界"
    if hud_hidden(frame):
        return None, "大世界的界面没有完整露出（按图像认不出鸭子、小地图、跳跃键或快捷栏图标）"
    from android.actions import _hit
    result = recognize(SCREEN_TEXT)
    if result is None or not _hit(result):  # the pass ran and read something (as read_rows required before)
        return None, "全画面文字识别没能完成"
    icon_uids = []
    veto = full_frame_veto(result, icon_uids)
    if veto:
        return None, veto
    reads = []
    for scale in SCALES:
        digits, reason = read_slot(frame, recognize, scale)
        if digits is None:
            return None, reason
        reads.append(digits)
    if len(set(reads)) != 1:
        return None, "左下角的 UID 放大两倍和三倍读到的不一样"
    if icon_uids and set(icon_uids) != {reads[0]}:  # the ping's icon form was allowed beside this UID row only
        return None, "全画面文字里左下角 UID 那一行和放大读到的不一样，认不出是哪个账号"
    return reads[0], ""


class Binding:
    """The account told on ``frame`` (its key; never the UID). Valid only while no focus change happened since that
    frame (rt._frame_still_valid: the focus generation and the device epoch it was captured under): a pause, a resume
    or a lost device may have let another account in, so the binding is then void and the account must be confirmed
    again on a fresh HUD (confirm) before its record decides anything."""

    def __init__(self, key, frame):
        self.key, self.frame = key, frame

    def valid(self, rt) -> bool:
        """The focus generation and device account epoch of the binding frame are still the current ones (the account
        epoch moves with the device epoch except for a failed focus reading that its immediate re-read confirmed:
        DeviceInputState.account_epoch, orchestrator 2026-12-06, option C); inputs sent since do
        not matter (step P4, docs/android-p4-comparison.md: since step P2 rt._frame_still_valid also requires no input
        since the frame, which voided every binding at the first tap after it). The binding frame never authorises a
        touch; in-game taps do not change the account; an account change needs either a restart of the game's process,
        which advances the epoch (DeviceInputState.observed_instance, review round 1 of P4, finding 1), or the game's
        title/login sequence in the same process (after its 「重复登录提醒」, a stop screen, or a logout), which a task
        sees as frames it does not accept (plan risk 187); a pause for focus changes the generation and the epoch; and
        every tap still needs its own current deciding frame (_frame_still_valid).

        rt._frame_still_valid(frame) is this check plus the input count, so asking it first changes nothing on
        AndroidRuntime (true there implies the marks check); it keeps the task tests' stand-in runtimes, which model a
        current frame through it alone, meaning what they did."""
        if rt._frame_still_valid(self.frame):
            return True
        from android.device import device_input
        state = device_input()
        return state.account_marks_of(self.frame) == (getattr(rt, "_focus_generation", None), state.account_epoch)


def _waited(rt) -> bool:
    """READ_GAP_S waited between two captures; False when the run stopped (rt.pause answering False, or the session
    raising TaskStopped from its wait)."""
    from android.session import TaskStopped
    try:
        return bool(rt.pause(READ_GAP_S))
    except TaskStopped:
        return False


def _refused(rt, reason, frames):
    """None when the run stopped meanwhile (a stop is no refusal: no failure line, no frames kept); else raises
    Unidentified(reason, frames)."""
    if getattr(rt, "stopped", False):
        return None
    raise Unidentified(reason, frames)


def identify(rt):
    """A Binding from separate fresh frames (pages.screen_now; nothing is sent, READ_GAP_S apart): READS clean reads
    (read_uid) that agree, among at most CAPTURES frames (a frame that refuses is skipped; two clean reads that differ
    refuse at once), every frame's focus mark still current after the last OCR. None when the run stopped meanwhile;
    Unidentified (with the frames) when the account cannot be told."""
    from android import pages
    seen, frames, reads, reason = None, [], 0, "左下角没有读到 UID"
    for index in range(CAPTURES):
        if READS - reads > CAPTURES - index:  # too few captures left for the reads still missing
            break
        if index and not _waited(rt):
            return None
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None
        if any(frame is earlier for earlier in frames):
            return _refused(rt, "读游戏账号的几张截图不是分开截的", [frame])
        frames.append(frame)
        if not rt._frame_still_valid(frame):
            return _refused(rt, "读游戏账号时焦点变了", frames)
        digits, reason_here = read_uid(screen, recognize, frame)
        if digits is None:
            reason = reason_here
            continue
        if seen is not None and digits != seen:
            return _refused(rt, "两张截图上读到的 UID 不一样", frames)
        seen, reads = digits, reads + 1
        if reads == READS:
            break
    if reads < READS:
        return _refused(rt, reason, frames)
    if not all(rt._frame_still_valid(frame) for frame in frames):  # a focus change during the OCR
        return _refused(rt, "读游戏账号时焦点变了", frames)
    if getattr(rt, "stopped", False):  # stopped during the last read
        return None
    return Binding(account_key(seen), frames[-1])


ANOTHER_ACCOUNT = "现在登录的不是开始时认出的那个游戏账号"
CONFIRM_FOCUS = "确认游戏账号时焦点变了"


def confirm_frame(rt, binding, frame) -> Binding:
    """A Binding renewed on ``frame`` (a capture of the HUD, focus mark checked after the OCR) when it reads the UID
    of ``binding`` once; Unidentified otherwise ("another account" included)."""
    from android import actions, pages
    recognize = rt._recognizer_on(frame)
    screen = actions.read_screen(recognize)
    pages.refuse_duplicate_login(screen, frame)  # the 「重复登录提醒」 stops the task, not only the account check
    digits, reason = read_uid(screen, recognize, frame)
    if not rt._frame_still_valid(frame):
        raise Unidentified(CONFIRM_FOCUS, [frame])
    if digits is None:
        raise Unidentified(reason, [frame])
    if account_key(digits) != binding.key:
        raise Unidentified(ANOTHER_ACCOUNT, [frame])
    return Binding(binding.key, frame)


def confirm(rt, binding):
    """The account of ``binding`` confirmed on a fresh HUD capture right before its record decides something
    (confirm_frame): the first frame that reads the UID cleanly decides, among at most CAPTURES fresh frames
    READ_GAP_S apart (nothing sent); a frame that cannot be read (not the HUD, the HUD not exposed, the UID unclear)
    is skipped. Another account read cleanly, a focus change or the 「重复登录提醒」 refuses at once. None when the run
    stopped; Unidentified when no frame could be read."""
    error = None
    for index in range(CAPTURES):
        if index and not _waited(rt):
            return None
        frame = rt._fresh_device_frame()
        if frame is None:
            return None
        try:
            renewed = confirm_frame(rt, binding, frame)
            return None if getattr(rt, "stopped", False) else renewed  # stopped during the read: None
        except Unidentified as refused:
            if getattr(rt, "stopped", False):
                return None  # stopped during the read: no refusal
            if str(refused) in (ANOTHER_ACCOUNT, CONFIRM_FOCUS):
                raise
            error = refused
    raise error


def refusal(error) -> str:
    """The user-facing line for ``error`` (Unidentified): its fixed reason, never the UID."""
    return f"认不出现在登录的是哪个游戏账号（{error}）"
