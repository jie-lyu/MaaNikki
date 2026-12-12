"""Shared screen measurements (refactor stage 3, moved verbatim from realm.py): the text rows read on a frame minus
the UID corner (frame_rows, regions_read), box geometry (same_block, at, distance), dialog-button rows and the
label-wait predicates the page tasks share. Measurements only: the decisions to tap stay with the tasks and
pages.tap_on_page; nothing here sends input."""
from __future__ import annotations

import re

from android import actions, pages, reward_layer

# Every row read on the frame minus the UID corner (x < 260, y > 660; the probe's ocr_rects): the part above it and the
# part right of it, a row read in both counted once (frame_rows).
UID_CORNER_X, UID_CORNER_Y = 260, 660
ROW_RECTS = ([0, 0, 1280, UID_CORNER_Y + 1], [UID_CORNER_X, 0, 1280 - UID_CORNER_X, 720])
DIALOG_BUTTON = re.compile("^(取消|确认|确定)$")


def same_block(a, b) -> bool:
    width = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    height = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return width > 0 and height > 0 and width * height >= .5 * min(a[2] * a[3], b[2] * b[3])


def in_uid_corner(box) -> bool:
    return box[0] < UID_CORNER_X and box[1] + box[3] > UID_CORNER_Y + 1


def frame_rows(recognize):
    """Every text row read on the frame minus the UID corner, each ``(text without whitespace, box, every box it was
    read at)`` (the same text read in both rects in overlapping places is one row, with the larger box). None when a
    read could not run. The texts stay in memory (never logged)."""
    rows = []
    for rect in ROW_RECTS:
        result = recognize(actions.EXPOSED_TEXT, {"roi": list(rect)})
        if result is None:
            return None
        for text, box in actions._blocks(result):
            if in_uid_corner(box):
                continue
            same = next((i for i, (seen, seen_box, _all) in enumerate(rows)
                         if seen == text and same_block(seen_box, box)), None)
            if same is None:
                rows.append((text, box, [box]))
                continue
            seen, seen_box, every = rows[same]
            every.append(box)
            if box[2] * box[3] > seen_box[2] * seen_box[3]:
                rows[same] = (text, box, every)
    return rows


def at(box, place, tolerance) -> bool:
    return all(abs(int(a) - int(b)) <= tolerance for a, b in zip(box, place))


def distance(point, box) -> float:
    x, y = point
    bx, by, bw, bh = box
    dx = max(bx - x, 0, x - (bx + bw - 1))
    dy = max(by - y, 0, y - (by + bh - 1))
    return (dx * dx + dy * dy) ** .5


def regions_read(recognize, text) -> bool:
    """Each region frame_rows reads (ROW_RECTS) ran and read ``text`` (the button about to be tapped, which lies in
    both): a region whose OCR came back empty cannot hide an offer word from the commit's scan (Codex p8-spend-r2,
    2: a failed inference may return zero rows)."""
    for rect in ROW_RECTS:
        result = recognize(actions.EXPOSED_TEXT, {"roi": list(rect)})
        if result is None or not any(found == text for found, _box in actions._blocks(result)):
            return False
    return True


def titled(title):
    return lambda screen, frame, recognize: pages.is_exactly(screen, title)


def label_unsettled(page):
    """``unsettled(screen, frame, recognize)`` for a label tap on ``page`` (pages.until_settled): a refusing tap frame
    that is that page (title exactly so) with no reward layer and no dialog button row (取消, 确认, 确定) read, i.e. the
    label, the level heading or the rows not read on that frame (OCR flicker beside a particle): read again. A guard
    refusal, another page or a dialog still stop at once."""
    def unsettled(screen, frame, recognize):
        if not pages.is_exactly(screen, page) or reward_layer.layer_evidence(recognize):
            return False
        rows = frame_rows(recognize)
        return rows is not None and not any(DIALOG_BUTTON.match(row[0]) for row in rows)
    return unsettled


def no_dialog_rows(recognize) -> bool:
    rows = frame_rows(recognize)
    return rows is not None and not any(DIALOG_BUTTON.match(row[0]) for row in rows)
