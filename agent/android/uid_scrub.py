"""The UID scrub: what Android writes or shows has every UID-like text masked (scrub), and text that is or holds
a UID is never typed, journalled or kept (uid_shaped). Moved verbatim from android.account, which re-exports these
names (the same objects); a change to the scrub is a change to this file alone (the label form UID_PREFIX is the
reader's own, android.hud_layout)."""
from __future__ import annotations

import re

from android.hud_layout import UID_PREFIX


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
