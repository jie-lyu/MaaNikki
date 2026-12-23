"""The HUD rows, OCR stand-ins, tracker frames and module fixture the movement tests
(scripts/test_android_move_*.py) share: moved verbatim from test_android_move.py (refactor lead 121).

setUpModule is imported by name into each of those files (unittest runs the set-up of the module a test
class belongs to, and pairs it with that module's cleanups), so each file patches walk_hud.missing for its
own tests only."""
from __future__ import annotations

from pathlib import Path

from android import move
from android_test_support import hud

ROOT = Path(__file__).resolve().parents[2]


def setUpModule():
    hud.pixel_free_frames()  # the fake walks' frames carry the HUD's pixel check as an attribute (exposed by default)


FIXTURES = ROOT / "scripts/fixtures/android"


class Row:
    def __init__(self, text, box, score=0.99):
        self.text, self.box, self.score = text, box, score


class Ocr:
    def __init__(self, rows):
        self.hit, self.box = bool(rows), (rows[0].box if rows else None)
        self.filtered_results, self.best_result = rows, (rows[0] if rows else None)


def hud_with(*rows, ocr_fails=False):
    """classify() on a positively recognised HUD whose full-frame OCR reads ``rows`` [(text, [x, y, w, h])]."""
    from android.actions import Screen

    def recognize(node, override=None):
        assert node == move.SCREEN_TEXT
        return None if ocr_fails else Ocr([Row(*row) for row in rows])
    verdict = move.classify_text(Screen("hud", {"duck": [30, 18, 54, 54]}), recognize)
    return verdict.kind, verdict.reason


WIND = (("暖暖", [609, 506, 59, 31]), ("起风了——大喵小心，别被吹跑啦。", [446, 557, 374, 30]))  # m2-goto1, as read


BELL = (("暖暖，", [401, 561, 73, 22]), ("星之铃似乎在闪烁呢！摇动它试试吧", [466, 555, 390, 31]),
        ("大喵", [608, 502, 61, 38]))  # phase0/hud-1280x720.png, as read


LABEL_ROW = (("商城", [638, 62, 38, 22]), ("共鸣", [708, 62, 38, 22]),
             ("奇迹之旅活动大厅奇想日历无限之心", [761, 62, 284, 22]), ("任务", [1059, 62, 38, 22]),
             ("设计图", [1125, 62, 54, 22]), ("换装", [1203, 62, 38, 22]))  # where the saved frames read them


HUD_TEXT = (*LABEL_ROW, ("登上鸣鸣列车", [110, 235, 120, 25]), ("1049米", [120, 262, 60, 20]),
            ("心誓5×1", [520, 668, 200, 22]), ("UID 123456789", [0, 700, 90, 18]))


HUD_WITHOUT_UID = HUD_TEXT[:-1]  # (a UID form judged alone: one UID-shaped block per frame, account review round 2)


NO_MOVE = ("other", "misread")  # verdicts on which no step is ever decided


TRACKER = ("登上鸣鸣列车", move.TRACKER_DISTANCE)


TRACKER_CROP_AT = (100, 220)  # where the move_tracker_*.jpg crops were cut from their 1280x720 frames


STARSEA_NAME = ("·登上鸣鸣列车", [126, 231, 126, 23], 0.971)  # phase0/hud-1280x720.png (星海), as read


HUD_WITHOUT_TRACKER = tuple(row for row in HUD_TEXT if row[0] not in ("登上鸣鸣列车", "1049米"))


def _tracker_frame(name):
    """A 1280x720 frame (flat grey) with a saved tracker crop at its place."""
    import cv2
    import numpy as np
    crop = cv2.imread(str(FIXTURES / name))
    frame = np.full((720, 1280, 3), 90, np.uint8)
    x, y = TRACKER_CROP_AT
    frame[y:y + crop.shape[0], x:x + crop.shape[1]] = crop
    return frame


def tracker_verdict(frame, *rows):
    from android.actions import Screen
    verdict = move.classify_text(Screen("hud", {"duck": [30, 18, 54, 54]}),
                            lambda node, override=None: Ocr([Row(*row) for row in (*HUD_WITHOUT_TRACKER, *rows)]),
                            frame)
    return verdict.kind, verdict.regions, verdict.name_only
