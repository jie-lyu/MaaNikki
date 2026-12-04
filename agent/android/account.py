"""Which game account the Android client shows: the UID in the open-world HUD's bottom-left corner, as an account key.

Android records that speak for one game account (the 兑换码 record, the 星海 bell attempts) are kept per account under
config/android/accounts/<key>/ in the data directory (record_path). The key is made from the UID only here and the
raw UID never leaves this module: it is not returned, stored, logged or put in a message; every reason below is a
fixed text. Frames handed to diagnostics are masked there (diagnostics.diagnostic_image, uid_roi covers the corner).

Reading (identify): two separate fresh frames, each a positively recognised HUD (android.actions.read_screen "hud",
and the full-frame OCR pass itself positively reading at least move.MIN_LABELS distinct shortcut labels in place: a
label merely covered by a misread block does not count), on each the full-frame OCR (move.SCREEN_TEXT, the walker's own
pass) read in move's UID region; the rows there, with move's score and noise filters, must be exactly the UID text with
its box where the UID row lies on the device frames (UID_BOX_*: x, y, height and right edge) and optionally the ping at
its place; the UID text must be exactly a prefix form seen on the device (UID_PREFIX: 「UID」, misread 「LID」 or 「D」; then
a space, a hyphen or nothing) and UID_DIGITS digits; both frames must give the same digits, and both frames' focus marks
must still be current after the last OCR. Anything else (not the HUD, OCR not run, a cut-short UID or one with a letter
misread among the digits, two UIDs, any other text in the corner, a focus change, the two reads disagreeing) raises
Unidentified, and the task refuses before any record-dependent decision (it neither skips nor acts on another account's
record). The result is a Binding (the key and the frame it was told on), void after any focus change; right before the
record decides something the task confirms the account on one fresh HUD capture (confirm: one read equal to the key). On
the saved device frames the corner reads 「UID 」 and nine digits (box ~[0,700,90,18], text rows y 703-714); the length
range is that one observation. Over the 499 saved HUD frames (scripts/android/account_frames.py) 483 read a UID, all the
same account; 16 refused, 13 of them cut short (8, 6 or 3 digits at OCR score 0.95-1.0) or misread, which a looser
length would have turned into another account's key (re-run with the round-2 rules: 476 read, all one account, 23
refused, 17 of them cut short, misread or other text in the corner; none by the adjacent-digit rule below). A longer
UID cut short to exactly UID_DIGITS on every read would still pass: the second account's UID length is not yet seen on
device frames; a digit read as a separate fragment right next to the UID box (ADJACENT_PX), even one the walker's
noise filters drop, refuses the read (account review round 2, finding 4).

Records kept before the per-account split (config/android/redeem_codes.json, config/android/bell_attempts.json, one
per data directory) belong to an unknown account: they are left in place and never read (docs/android-support-plan.md).
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import re

# The UID text's shape, for any account (shared with android.move's UID slot, so the two cannot drift): the
# label as seen on the device frames, 「UID」 or misread 「LID」 / 「D」, then a space, a hyphen or nothing, then the
# digits. No UID itself is written anywhere in the code or the tests (they use made-up digits).
UID_PREFIX = r"(?:UID|LID|D)[\s\-]?"
UID_DIGITS = (9, 9)  # digits of the UIDs seen on the device (one account so far: nine)
UID_TEXT = re.compile(UID_PREFIX + r"([0-9]+)")
# Where the UID row's box lies on the saved device frames (full reads: x0 0-1, y0 698-701, height 15-19, right edge
# 86-89; with the cut-short and misread reads: x0 0-2, y0 700-702, height 14-18, right edge 79-90), with margin. A row
# outside these bounds is no UID read, whatever it says (e.g. a D-prefixed number starting further right).
UID_BOX_X0 = (0, 4)
UID_BOX_Y0 = (694, 706)
UID_BOX_H = (12, 22)
UID_BOX_X1 = (78, 96)
# A digit fragment whose box starts at most this far right of the UID box's right edge (and reaches past it, on the
# UID row) continues the UID: a longer UID split by OCR. Under the gap to the ping's place (PING_PLACE starts at 110,
# the UID box ends by 96), so the ping is never taken for one.
ADJACENT_PX = 12
READS = 2  # separate frames that must agree
READ_GAP_S = 0.3  # between the two captures (no input in between)
KEY_SALT = b"MaaNikki/android-account/v1\x00"
KEY_HEX = 16
KEY_FORM = re.compile(r"[0-9a-f]{%d}" % KEY_HEX)
ACCOUNTS_DIR = ("config", "android", "accounts")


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


def record_path(root, key, name) -> Path:
    """Where the record ``name`` of the account ``key`` lives in the data directory ``root``."""
    if not isinstance(key, str) or not KEY_FORM.fullmatch(key):
        raise ValueError("游戏账号的记录键无效")
    return Path(root).joinpath(*ACCOUNTS_DIR, key, name)


def _uid_text(text):
    """The digits of an exact UID text (see the module's docstring), else None."""
    match = UID_TEXT.fullmatch(text.strip())
    if match is None or not UID_DIGITS[0] <= len(match.group(1)) <= UID_DIGITS[1]:
        return None
    return match.group(1)


def in_slot(box) -> bool:
    """Whether an OCR box (x, y, w, h) lies in the left-anchored UID slot: starting where the UID row starts on the
    device frames, on its row and at its height, ending by its right edge (UID_BOX_*); a full read or one cut short
    (android.move's walker accepts a UID-shaped block only here)."""
    x, y, w, h = box
    return (UID_BOX_X0[0] <= x <= UID_BOX_X0[1] and UID_BOX_Y0[0] <= y <= UID_BOX_Y0[1]
            and UID_BOX_H[0] <= h <= UID_BOX_H[1] and x + w <= UID_BOX_X1[1])


def in_footer(box) -> bool:
    """Whether an OCR box (x, y, w, h) lies where the full UID row lies on the device frames (in_slot, and its right
    edge within UID_BOX_X1)."""
    return in_slot(box) and UID_BOX_X1[0] <= box[0] + box[2]


def _continues(box, uid_box) -> bool:
    """Whether the OCR box ``box`` lies right next to ``uid_box`` on its row, reaching past its right edge (within
    ADJACENT_PX of it): a fragment of the same row."""
    x0, x1, cy = box[0], box[0] + box[2], box[1] + box[3] / 2
    right = uid_box[0] + uid_box[2]
    return uid_box[0] < x0 <= right + ADJACENT_PX and x1 > right and uid_box[1] <= cy <= uid_box[1] + uid_box[3]


def uid_on(result):
    """``(digits, reason)`` from one full-frame OCR result (move.SCREEN_TEXT): digits when the UID region holds exactly
    the UID text in its slot (and at most the ping at its place), reason "" then; else (None, a fixed reason)."""
    from android import actions, pages
    from android.move import (ASCII_SCORE, HUD_REGIONS, PING_FORM, PING_PLACE, TEXT_SCORE, _cjk, _inside,
                                   counts_as_text)
    import unicodedata
    region = dict(HUD_REGIONS)["uid"]
    found, other, digit_rows, uid_boxes = set(), False, [], []
    if result is not None and actions._hit(result):
        for row in pages._rows(result):
            box = getattr(row, "box", None) if row is not None else None
            if box is None:
                continue
            text, box = str(getattr(row, "text", "") or ""), [int(v) for v in box]
            score = float(getattr(row, "score", 0) or 0)
            if not _inside(box, region):
                continue
            x0, x1, cy = box[0], box[0] + box[2], box[1] + box[3] / 2
            ping = bool(PING_FORM.fullmatch(text.strip())) and x0 >= PING_PLACE[0] and x1 <= PING_PLACE[1] \
                and PING_PLACE[2] <= cy <= PING_PLACE[3]
            if not ping and any(ch.isdigit() for ch in unicodedata.normalize("NFKC", text)):
                digit_rows.append(box)  # at any score: checked against the UID box before the noise filters
            if score < (TEXT_SCORE if _cjk(text) else ASCII_SCORE) or not counts_as_text(text):
                continue  # move.read_rows' noise filters: what the walker does not count either
            if ping:
                continue
            digits = _uid_text(text)
            if digits is None or not in_footer(box):
                other = True
                continue
            found.add(digits)
            uid_boxes.append(box)
    if other:
        return None, "左下角 UID 的位置读到了不完整或别的文字"
    if any(_continues(box, uid_box) for uid_box in uid_boxes for box in digit_rows if box is not uid_box):
        return None, "左下角 UID 的右边紧挨着还读到了数字（UID 可能更长），认不出是哪个账号"
    if not found:
        return None, "左下角没有读到 UID"
    if len(found) > 1:
        return None, "左下角读到了不止一个 UID"
    return next(iter(found)), ""


def read_uid(screen, recognize):
    """``(digits, reason)`` on one frame: ``screen`` (actions.read_screen) the HUD, the full-frame OCR pass itself
    positively reading at least MIN_LABELS distinct shortcut labels in place (move.read_rows' read_labels: a label
    merely covered by a misread block does not count) and uid_on its UID; else (None, a fixed reason)."""
    from android.move import MIN_LABELS, SCREEN_TEXT, read_rows
    if screen is None or screen.kind != "hud":
        return None, "画面不是大世界"
    result = recognize(SCREEN_TEXT)
    if result is None:
        return None, "全画面文字识别没能完成"
    if len(read_rows(result).read_labels) < MIN_LABELS:
        return None, "全画面文字里没有在原位读到大世界的快捷栏"
    return uid_on(result)


class Binding:
    """The account told on ``frame`` (its key; never the UID). Valid only while no focus change happened since that
    frame (rt._frame_still_valid: the focus generation and the device epoch it was captured under): a pause, a resume
    or a lost device may have let another account in, so the binding is then void and the account must be confirmed
    again on a fresh HUD (confirm) before its record decides anything."""

    def __init__(self, key, frame):
        self.key, self.frame = key, frame

    def valid(self, rt) -> bool:
        """The focus generation and device epoch of the binding frame are still the current ones; inputs sent since do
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
        return state.marks_of(self.frame) == (getattr(rt, "_focus_generation", None), state.epoch)


def identify(rt):
    """A Binding from READS separate fresh frames (pages.screen_now; nothing is sent) that each read the same UID
    (read_uid), every frame's focus mark still current after the last OCR. None when the run stopped meanwhile;
    Unidentified (with the frames) when the account cannot be told."""
    from android import pages
    seen, frames = None, []
    for index in range(READS):
        if index and not rt.pause(READ_GAP_S):
            return None
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None
        if any(frame is earlier for earlier in frames):
            raise Unidentified("读游戏账号的两张截图不是分开截的", [frame])
        frames.append(frame)
        if not rt._frame_still_valid(frame):
            raise Unidentified("读游戏账号时焦点变了", frames)
        digits, reason = read_uid(screen, recognize)
        if digits is None:
            raise Unidentified(reason, [frame])
        if seen is not None and digits != seen:
            raise Unidentified("两张截图上读到的 UID 不一样", frames)
        seen = digits
    if not all(rt._frame_still_valid(frame) for frame in frames):  # a focus change during the OCR
        raise Unidentified("读游戏账号时焦点变了", frames)
    return Binding(account_key(seen), frames[-1])


def confirm_frame(rt, binding, frame) -> Binding:
    """A Binding renewed on ``frame`` (a capture of the HUD, focus mark checked after the OCR) when it reads the UID
    of ``binding`` once; Unidentified otherwise ("another account" included)."""
    from android import actions, pages
    recognize = rt._recognizer_on(frame)
    screen = actions.read_screen(recognize)
    pages.refuse_duplicate_login(screen, frame)  # the 「重复登录提醒」 stops the task, not only the account check
    digits, reason = read_uid(screen, recognize)
    if not rt._frame_still_valid(frame):
        raise Unidentified("确认游戏账号时焦点变了", [frame])
    if digits is None:
        raise Unidentified(reason, [frame])
    if account_key(digits) != binding.key:
        raise Unidentified("现在登录的不是开始时认出的那个游戏账号", [frame])
    return Binding(binding.key, frame)


def confirm(rt, binding):
    """The account of ``binding`` confirmed on one fresh HUD capture right before its record decides something
    (confirm_frame). None when the run stopped."""
    frame = rt._fresh_device_frame()
    if frame is None:
        return None
    return confirm_frame(rt, binding, frame)


# Text that may be a UID, masked in what Android writes or shows (scrub): a UID label (UID_PREFIX, or UID / LID with
# colons and spaces) with three or more digits (a cut-short read included), or a bare run of 8-10 digits (the UID read
# apart from its label) that is not part of a word, a hex string or a hyphenated or underscored file stem (no letter,
# digit, - or _ right next to it). A colon (full-width included: the text is NFKC-normalised first), a period or a
# slash next to the digits does not protect them (「账号：」 + the UID, account review round 2, finding 5): free-form
# OCR and exception text is masked whatever punctuation surrounds it. The time stamps and file names Android writes
# keep their own structured fields, which are not passed through scrub (message_log's "timestamp", the failure
# scene's "time" and image name). The label in any case ("uid123…", "Uid: …", a folder "/logs/uid…/") when no letter
# precedes it (account narrow review, finding 3; "valid 2024" and "fluid 300" are kept); upper case anywhere, as before.
# An underscore between a label of its own (no letter before it, any case) and the digits too ("UID_…", "uid_…":
# a file or folder name; "GUID_…" is not one), and OCR's lone label D in either case right before 8-10 digits, also
# after an underscore ("d…", "shot_d….png"), when no letter or digit is on either side (riding review, finding 3); an
# unlabelled underscored stem keeps its digits as before. Whitespace may come between such a label and the underscore
# ("UID _…", an OCR row; riding review round 2, finding 3).
UID_LIKE = re.compile(r"(?:UID|LID|(?<![A-Za-z])(?i:uid|lid))[\s:\-]*[0-9]{3,}"
                      r"|(?<![A-Za-z])(?i:uid|lid)\s*_[\s:\-_]*[0-9]{3,}|" + UID_PREFIX + r"[0-9]{3,}"
                      r"|(?<![0-9A-Za-z])[Dd][\s\-_]?[0-9]{8,10}(?![0-9A-Za-z])"
                      r"|(?<![0-9A-Za-z\-_])[0-9]{8,10}(?![0-9A-Za-z\-_])")
UID_MASK = "UID ***"
# A candidate text (a 兑换码) that is a UID or holds one: a UID label with three or more digits, or 8-10 digits not
# inside a word (optionally right after a lone D, OCR's form of the label). android.redeem drops such a candidate
# before any input and pages.send_text refuses to type one: its raw text is never journalled or kept as a record key.
UID_CODE = re.compile(r"(?:UID|LID)[\s:\-]*[0-9]{3,}|(?<![0-9A-Za-z])D?[\s\-]?[0-9]{8,10}(?![0-9A-Za-z])", re.I)


def uid_shaped(text) -> bool:
    """Whether ``text`` (NFKC-normalised: full-width digits count) is or holds a UID (UID_CODE)."""
    import unicodedata
    return bool(UID_CODE.search(unicodedata.normalize("NFKC", str(text or ""))))


def scrub(value):
    """``value`` (text, numbers, or lists, tuples and dicts of them, keys included) with every UID-like text
    replaced by UID_MASK, and every integer of 8-10 digits by UID_MASK too; other values unchanged."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return UID_MASK if 8 <= len(str(abs(value))) <= 10 else value
    if isinstance(value, str):
        import unicodedata
        normal = unicodedata.normalize("NFKC", value)  # full-width digits read as digits
        return UID_LIKE.sub(UID_MASK, normal) if UID_LIKE.search(normal) else value
    if isinstance(value, dict):
        return {scrub(key): scrub(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(scrub(item) for item in value)
    return value


def refusal(error) -> str:
    """The user-facing line for ``error`` (Unidentified): its fixed reason, never the UID."""
    return f"认不出现在登录的是哪个游戏账号（{error}）"
