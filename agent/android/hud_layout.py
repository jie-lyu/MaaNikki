"""The open-world HUD's fixed text places and the UID row's shape (refactor: a leaf module).

The label row under the shortcut icons (HUD_LABEL_ROW) and the UID text's form and box (UID_PREFIX, UID_DIGITS,
UID_TEXT, UID_BOX_*, in_slot): they change with the account and the game version, not with the device frame
(android.screen_size). It imports nothing of the agent, so recognition modules can read these without importing
android.actions or android.account (both on the package's import cycle). android.actions and android.account
re-export these same objects (moved verbatim; scripts/test_android_hud_layout.py); what reads and decides about the
account (account.Binding, read_slot, SLOT, slot_read) stays in android.account."""
from __future__ import annotations

import re


# THE HUD label row: each label under the shortcut icons and its x centre on the 1280x720 frame, as on the saved frames
# of the account they came from (single-label OCR boxes: 商城 656.5, 共鸣 727, 任务 1078, 设计图 1152, 换装 1222; the
# middle four, always read as one row, at the same spacing). Another account's HUD may show other labels: this is the
# one place to extend; HUD_ROW_TEXT, pages.HUD_LABELS and move.LABEL_CENTRES all come from it.
HUD_LABEL_ROW = (("商城", 656.5), ("共鸣", 727.0), ("奇迹之旅", 797.0), ("活动大厅", 868.0), ("奇想日历", 938.0),
                 ("无限之心", 1008.0), ("任务", 1078.0), ("设计图", 1152.0), ("换装", 1222.0))


# The UID text's shape, for any account (shared with android.move's UID slot, so the two cannot drift): the
# label as seen on the device frames, 「UID」 or misread 「LID」 / 「D」, then a space, a hyphen or nothing, then the
# digits. No UID itself is written anywhere in the code or the tests (they use made-up digits).
UID_PREFIX = r"(?:UID|LID|D)[\s\-]?"
UID_DIGITS = (9, 9)  # digits of the UIDs seen on the device (both accounts so far: nine)
UID_TEXT = re.compile(UID_PREFIX + r"([0-9]+)")
# Where the UID row's box lies on the saved device frames (full reads: x0 0-1, y0 698-701, height 15-19, right edge
# 86-89; with the cut-short and misread reads: x0 0-2, y0 700-702, height 14-18, right edge 79-90), with margin: the
# walker's UID slot (in_slot; a UID-shaped block elsewhere is foreign text to it). The account's own read is SLOT's.
UID_BOX_X0 = (0, 4)
UID_BOX_Y0 = (694, 706)
UID_BOX_H = (12, 26)  # 22 until 12-06: over the bright bushes by the 星忆晶树 the row read [0,694,89,25] (20:05)
UID_BOX_X1 = (78, 96)


def in_slot(box) -> bool:
    """Whether an OCR box (x, y, w, h) lies in the left-anchored UID slot: starting where the UID row starts on the
    device frames, on its row and at its height, ending by its right edge (UID_BOX_*); a full read or one cut short
    (android.move's walker accepts a UID-shaped block only here)."""
    x, y, w, h = box
    return (UID_BOX_X0[0] <= x <= UID_BOX_X0[1] and UID_BOX_Y0[0] <= y <= UID_BOX_Y0[1]
            and UID_BOX_H[0] <= h <= UID_BOX_H[1] and x + w <= UID_BOX_X1[1])
