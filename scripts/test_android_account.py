"""Android game account (agent/android/account.py) and the per-account records:
python scripts/test_android_account.py

The saved device frames show the UID, so none is in the repository (the fixtures are UID-free crops): the UID text
here is constructed OCR output of the enlarged UID slot (account.read_slot), with made-up digits, and the
real-framework test renders the made-up UID itself. scripts/android/account_frames.py checks the reader on the saved
frames locally; its counts are kept in scripts/fixtures/android/uid_reader_counts.json (UidReaderCountsTests)."""
from __future__ import annotations

import json
import re
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts" / "android"))

import numpy as np  # noqa: E402

from android import account, crystal_route, move, pages, redeem  # noqa: E402
from android.actions import Screen  # noqa: E402

UID_A = "123456789"  # the documented fake UID (scripts/check_uid_literals.py)
CLOCK = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}(?:[+-]\d{2}:\d{2}|Z)?|\d{8}-\d{6}-\d{6}")


def without_clock(text: str) -> str:
    """``text`` less its timestamps and on_error file-name stamps: a run at 12:34:5x wrote ...-123454-... and its
    digits contain the fake UID's first five (Windows CI 12-06 21:34 JST); the UID checks look at the rest."""
    return CLOCK.sub("<clock>", text)
UID_B = UID_A[::-1]  # a second made-up one, derived from it
UID_BOX = [0, 700, 90, 18]  # where the device frames read the UID (move's tests and the saved sequences)
SLOT_BOX = {3: [0, 33, 265, 37], 2: [0, 22, 174, 24]}  # the UID row in the enlarged slot (real OCR, synthetic slot)
HUD = Screen("hud", {"duck": [30, 18, 54, 54]})
PAGE = Screen("page", {"back": [37, 22, 40, 40]}, title="设置")
LABEL_ROW = (("商城", [638, 62, 38, 22]), ("共鸣", [708, 62, 38, 22]),
             ("奇迹之旅活动大厅奇想日历无限之心", [761, 62, 284, 22]), ("任务", [1059, 62, 38, 22]),
             ("设计图", [1125, 62, 54, 22]), ("换装", [1203, 62, 38, 22]))  # where the saved frames read them
OTHER_HUD = (("登上鸣鸣列车", [110, 235, 120, 25]), ("1049米", [120, 262, 60, 20]), ("心誓5×1", [520, 668, 200, 22]))


class Row:
    def __init__(self, text, box, score=0.99):
        self.text, self.box, self.score = text, list(box), score


class Ocr:
    """A recognition result: ``rows`` filtered, ``all_rows`` raw (default: the same rows, as separate objects, as
    the binding builds them)."""

    def __init__(self, rows, all_rows=None, hit=None):
        self.hit, self.box = bool(rows) if hit is None else hit, (rows[0].box if rows else None)
        self.filtered_results, self.best_result = rows, (rows[0] if rows else None)
        self.all_results = [Row(r.text, r.box, r.score) for r in rows] if all_rows is None else all_rows


def ocr(labels=True, corner=(), raw_only=()):
    """A full-frame OCR result: the HUD's label row (unless not ``labels``), its other text and ``corner`` rows
    ((text, box[, score])); ``raw_only`` rows only among the raw rows (under the node's threshold)."""
    rows = [Row(*row) for row in (LABEL_ROW if labels else ()) + OTHER_HUD + tuple(corner)]
    return Ocr(rows, [Row(r.text, r.box, r.score) for r in rows] + [Row(*row) for row in raw_only])


def slot(*rows, scale=3):
    """One enlarged slot's OCR result from ``rows`` ((text[, score][, box])); the box defaults to the UID row's."""
    made = []
    for row in rows:
        text, rest = row[0], row[1:]
        score = next((v for v in rest if isinstance(v, float)), 0.99)
        box = next((v for v in rest if isinstance(v, list)), SLOT_BOX[scale])
        made.append(Row(text, box, score))
    return Ocr(made)


def recognizer(full, slots=None, seen=None):
    """recognize(node, override=None, image=None): ``full`` for the frame, ``slots[scale]`` for an enlarged slot
    (told by its size); ``seen`` collects (scale, override) of the slot reads."""
    def recognize(node, override=None, image=None):
        assert node == move.SCREEN_TEXT, node
        if image is None:
            assert override is None, override
            return full
        scale = {330: 3, 220: 2}[image.shape[1]]
        assert image.shape[:2] == (28 * scale, 110 * scale), image.shape
        if seen is not None:
            seen.append((scale, override))
        return (slots or {}).get(scale)
    return recognize


def frame():
    return np.zeros((720, 1280, 3), np.uint8)


def hidden_frame():
    """A capture on which the HUD is not recognised by its pixels (PixelHud's stand-in: every pixel 1)."""
    return np.ones((720, 1280, 3), np.uint8)


class PixelHud(unittest.TestCase):
    """account.hud_hidden stood in for (the reader tests' frames are blank): the HUD passes on every frame except
    hidden_frame()'s; HudGateTests checks the real one on drawn frames."""

    def setUp(self):
        stand_in = patch.object(account, "hud_hidden",
                                side_effect=lambda f: ("duck",) if f is not None and f.size and f.max() == 1 else ())
        self.hud_hidden = stand_in.start()
        self.addCleanup(stand_in.stop)


def reader(rows3, rows2=None, labels=True):
    """A recognizer whose slot reads are ``rows3`` at x3 and ``rows2`` (default: the same rows) at x2."""
    rows2 = rows3 if rows2 is None else rows2
    return recognizer(ocr(labels), {3: slot(*rows3, scale=3), 2: slot(*rows2, scale=2)})


def read(*rows, rows2=None, screen=HUD, labels=True):
    return account.read_uid(screen, reader(rows, rows2, labels), frame())


class ReadTests(PixelHud):
    """One frame: the HUD gate, then the UID from its enlarged slot at x3 and x2, both clean and equal."""

    def test_both_scales_clean_and_equal_give_the_uid(self):
        for text in (f"UID {UID_A}", f"UID-{UID_A}", f"LID{UID_A}", f"D{UID_A}", f"UID{UID_A}"):
            with self.subTest(text=text):
                self.assertEqual(read((text,)), (UID_A, ""))
        # a row without a digit (an icon's glyph) is no UID read and no other number
        self.assertEqual(read((f"UID {UID_A}",), ("口", 0.4, [300, 10, 20, 20])), (UID_A, ""))
        self.assertEqual(read((f"UID {UID_A}",), rows2=((f"UID-{UID_A}",),)), (UID_A, ""))  # same digits

    def test_the_slot_is_cut_enlarged_and_read_whole(self):
        seen = []
        recognize = recognizer(ocr(), {s: slot((f"UID {UID_A}",), scale=s) for s in (3, 2)}, seen)
        self.assertEqual(account.read_uid(HUD, recognize, frame()), (UID_A, ""))
        self.assertEqual(seen, [(3, {"roi": [0, 0, 330, 84]}), (2, {"roi": [0, 0, 220, 56]})])
        image = frame()
        image[692:720, 0:110] = 200
        image[700, 50] = 10
        image[691, :], image[:, 110] = 255, 255  # outside the slot
        zoomed = account.slot_image(image, 3)
        import cv2
        expected = cv2.resize(image[692:720, 0:110].copy(), None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        self.assertEqual(zoomed.shape, (84, 330, 3))
        self.assertTrue(np.array_equal(zoomed, expected))  # the slot alone (nothing of the 255 lines around it)
        self.assertIsNone(account.slot_image(np.zeros((360, 640, 3), np.uint8), 3))
        self.assertEqual(account.read_slot(np.zeros((360, 640, 3), np.uint8), reader(((f"UID {UID_A}",),)), 3),
                         (None, "截图大小不对，读不了左下角的 UID"))
        with patch.object(account, "hud_hidden", wraps=lambda f: ()):  # (the real gate refuses that frame first)
            self.assertEqual(account.read_uid(HUD, reader(((f"UID {UID_A}",),)), np.zeros((360, 640, 3), np.uint8)),
                             (None, "截图大小不对，读不了左下角的 UID"))
        mask = json.loads((ROOT / "resource/data/diagnostic_images.json").read_text(encoding="utf-8"))["uid_roi"]
        x0, y0, x1, y1 = account.SLOT
        self.assertTrue(mask[0] <= x0 and x1 <= mask[0] + mask[2] and mask[1] <= y0 and y1 <= mask[1] + mask[3])
        self.assertLessEqual(x1, move.PING_PLACE[0] + 8)  # the ping's box starts at x >= 118 on the saved frames

    def test_scales_that_disagree_refuse(self):
        digits, reason = read((f"UID {UID_A}",), rows2=((f"UID {UID_B}",),))
        self.assertEqual((digits, reason), (None, "左下角的 UID 放大两倍和三倍读到的不一样"))
        self.assertNotIn(UID_A[:3], reason)
        digits, reason = read((f"UID {UID_A}",), rows2=((f"UID {UID_A[:8]}",),))  # one scale unclean
        self.assertIsNone(digits)

    def test_another_digit_row_in_the_slot_refuses(self):
        for name, extra in (("a high-score digit", ("0", 0.99, [268, 34, 20, 36])),
                            ("a low-score digit", ("7", 0.3, [268, 34, 20, 36])),
                            ("a second uid", (f"UID {UID_B}", 0.99, [0, 0, 265, 30])),
                            ("the same uid twice", (f"UID {UID_A}", 0.99, [0, 0, 265, 30])),
                            ("a full-width digit", ("０", 0.99, [268, 34, 20, 36])),
                            ("a ping fragment", ("4ms", 0.9, [300, 34, 28, 30]))):
            with self.subTest(name):
                digits, reason = read((f"UID {UID_A}",), extra)
                self.assertEqual((digits, reason), (None, "左下角 UID 的位置读到了不止一行数字"))
                digits, _reason = read((f"UID {UID_A}",), rows2=((f"UID {UID_A}",), extra))  # at x2 only
                self.assertIsNone(digits)
        # rows under the node's threshold count too (all_results)
        low = Ocr([Row(f"UID {UID_A}", SLOT_BOX[3])], [Row(f"UID {UID_A}", SLOT_BOX[3]), Row("1", [270, 34, 9, 30], 0.2)])
        recognize = recognizer(ocr(), {3: low, 2: slot((f"UID {UID_A}",), scale=2)})
        self.assertEqual(account.read_uid(HUD, recognize, frame())[0], None)

    def test_a_uid_of_another_length_or_shape_refuses(self):
        for text in (f"UID {UID_A[:8]}", f"UID {UID_A}0", f"UID{UID_A[:6]}", "UID1234567A9", f"UIDX{UID_A}",
                     f"XUID {UID_A}", f"UlD {UID_A}", f"UID:{UID_A}", f"UID：{UID_A}", f"UID {UID_A[:4]} {UID_A[4:]}",
                     UID_A, "UID " + "".join(chr(0xFF10 + int(d)) for d in UID_A), f"UID {UID_A} 46ms"):
            with self.subTest(text=len(text)):
                digits, reason = read((text,))
                self.assertEqual((digits, reason), (None, "左下角的 UID 读得不完整或不清楚"))
                self.assertNotIn(UID_A[:3], reason)
                self.assertIsNone(read((f"UID {UID_A}",), rows2=((text,),))[0])

    def test_a_uid_row_reaching_the_slots_edge_refuses(self):
        # Review round 1: ten digits rendered up to the crop's edge read as the nine-digit prefix at both scales, the
        # boxes ending at 328 of 330 and 219 of 220.
        edge = "左下角的 UID 一直读到了截取范围的右边（UID 可能更长），认不出是哪个账号"
        for scale, box in ((3, [0, 27, 328, 44]), (2, [0, 21, 219, 27]), (3, [0, 33, 313, 37]), (2, [0, 22, 209, 24])):
            with self.subTest(scale=scale, right=box[0] + box[2]):
                rows = {3: ((f"UID {UID_A}",),), 2: ((f"UID {UID_A}",),)}
                rows[scale] = ((f"UID {UID_A}", box),)
                self.assertEqual(read(*rows[3], rows2=rows[2]), (None, edge))
        # ending EDGE_PX slot pixels before the edge or earlier is a full read (saved reads end by x 89)
        self.assertEqual(read((f"UID {UID_A}", [0, 33, 312, 37]), rows2=((f"UID {UID_A}", [0, 22, 208, 24]),)),
                         (UID_A, ""))

    def test_the_full_frame_pass_vetoes_a_longer_uid_row(self):
        def veto(*corner, raw_only=()):
            recognize = recognizer(ocr(corner=corner, raw_only=raw_only),
                                   {s: slot((f"UID {UID_A}",), scale=s) for s in (3, 2)})
            return account.read_uid(HUD, recognize, frame())
        for name, corner in (("ten digits past the edge", (("UID " + UID_A + "0", [0, 697, 120, 17]),)),
                             ("ten digits inside", (("UID " + UID_A + "0", [0, 698, 97, 19]),)),
                             ("a digit run apart", ((UID_A + "0", [20, 698, 90, 19], 0.6),)),
                             ("a digit at the edge", ((f"UID {UID_A}", UID_BOX), ("0", [110, 700, 8, 16], 0.3))),
                             ("a digit across the edge", (("90", [104, 700, 12, 16], 0.5),)),
                             ("a digit just right of it", (("7", [118, 702, 8, 12], 0.5),)),
                             ("a misread ping", (("23Gms", [120, 700, 56, 17]),)),
                             ("a full-width digit", (("０", [111, 701, 8, 16], 0.99),))):
            with self.subTest(name):
                digits, reason = veto(*corner)
                self.assertIsNone(digits)
                self.assertTrue(reason.startswith("全画面文字里左下角 UID 那一行"), reason)
                self.assertNotIn(UID_A[:3], reason)
        digits, _reason = veto(raw_only=(("0", [110, 700, 8, 16], 0.1),))  # under the node's threshold
        self.assertIsNone(digits)
        # review round 2: without complete raw rows the pass cannot show the row's length (filtered labels, empty or
        # missing all_results, a filtered row not among the raw ones)
        slots = {s: slot((f"UID {UID_A}",), scale=s) for s in (3, 2)}
        labels = [Row(*row) for row in LABEL_ROW + OTHER_HUD]
        incomplete = {"empty raw rows": Ocr(labels, []),
                      "no raw rows": SimpleNamespace(hit=True, filtered_results=labels, best_result=labels[0],
                                                     box=labels[0].box),
                      "a filtered row missing": Ocr(labels, [Row(r.text, r.box, r.score) for r in labels[1:]])}
        for name, result in incomplete.items():
            with self.subTest(name):
                self.assertEqual(account.read_uid(HUD, recognizer(result, slots), frame()),
                                 (None, "全画面文字识别的结果不完整，看不出左下角 UID 那一行有多长"))
        # a raw row's text with a trailing space its filtered twin dropped (the ping on 3 saved frames) is that row
        ping = ("46ms", [120, 698, 34, 17])
        rows = [Row(*row) for row in LABEL_ROW + OTHER_HUD + (ping,)]
        raw = [Row(r.text + (" " if r.text == "46ms" else ""), r.box, r.score) for r in rows]
        self.assertEqual(account.read_uid(HUD, recognizer(Ocr(rows, raw), slots), frame()), (UID_A, ""))
        # not a continuation: the UID itself, the ping at its place, a digit further right, above or below the row
        for name, corner in (("the uid", ((f"UID {UID_A}", UID_BOX),)),
                             ("the ping", ((f"UID {UID_A}", UID_BOX), ("46ms", [138, 700, 34, 17]))),
                             ("the ping at its left", (("46ms", [118, 702, 30, 12]),)),
                             ("a digit 20 px right", (("7", [130, 702, 8, 12], 0.5),)),
                             ("a digit above the row", (("7", [100, 670, 8, 10], 0.5),)),
                             ("an icon glyph at the edge", (("口", [110, 701, 8, 16], 0.4),))):
            with self.subTest(name):
                self.assertEqual(veto(*corner), (UID_A, ""))

    def test_a_failed_or_incomplete_recognition_is_never_clean(self):
        # Review round 1: hit=False with one raw candidate and no filtered one was accepted; an empty raw list fell
        # back to the filtered rows.
        uid = Row(f"UID {UID_A}", SLOT_BOX[3])
        cases = {"no hit, a raw candidate": Ocr([], [uid], hit=False),
                 "no hit, a filtered candidate": Ocr([uid], hit=False),
                 "no raw rows": Ocr([uid], []),
                 "raw rows missing": SimpleNamespace(hit=True, filtered_results=[uid], best_result=uid, box=uid.box),
                 "the candidate only raw": Ocr([Row("UID", [0, 33, 80, 37])],
                                               [Row("UID", [0, 33, 80, 37]), Row(f"UID {UID_A}", [90, 33, 170, 37])]),
                 "a filtered row not among the raw ones": Ocr([uid], [Row(f"UID {UID_A}", [0, 30, 265, 37])])}
        for name, result in cases.items():
            with self.subTest(name):
                recognize = recognizer(ocr(), {3: result, 2: slot((f"UID {UID_A}",), scale=2)})
                digits, reason = account.read_uid(HUD, recognize, frame())
                self.assertIsNone(digits)
                self.assertTrue(reason)
        self.assertEqual(account.slot_read(Ocr([uid], []), 3)[1], "左下角没有读到 UID")
        self.assertEqual(account.slot_read(Ocr([uid], [Row("x", [0, 0, 5, 5])]), 3)[1], "左下角 UID 的文字识别结果不完整")

    def test_a_score_under_the_floor_refuses(self):
        self.assertEqual(read((f"UID {UID_A}", 0.79)), (None, "左下角的 UID 读得不完整或不清楚"))
        # review round 2: the score as returned, not rounded (0.7999998 passed after rounding to six places)
        self.assertEqual(read((f"UID {UID_A}", 0.7999998)), (None, "左下角的 UID 读得不完整或不清楚"))
        self.assertIsNone(read((f"UID {UID_A}",), rows2=((f"UID {UID_A}", 0.7999998),))[0])
        self.assertIsNone(read((f"UID {UID_A}",), rows2=((f"UID {UID_A}", 0.6),))[0])
        self.assertEqual(read((f"UID {UID_A}", 0.8)), (UID_A, ""))

    def test_nothing_read_in_the_slot_refuses(self):
        self.assertEqual(read(), (None, "左下角没有读到 UID"))
        self.assertEqual(read(("UID",)), (None, "左下角没有读到 UID"))
        recognize = recognizer(ocr(), {2: slot((f"UID {UID_A}",), scale=2)})  # no result at x3
        self.assertEqual(account.read_uid(HUD, recognize, frame()), (None, "左下角 UID 的文字识别没能完成"))

    def test_only_on_a_positively_recognised_hud(self):
        uid = (f"UID {UID_A}",)
        self.assertEqual(read(uid, screen=PAGE), (None, "画面不是大世界"))
        self.assertEqual(read(uid, screen=Screen("unknown", reason="x")), (None, "画面不是大世界"))
        # the label row unread no longer refuses (2026-12-07): the HUD is recognised by its pixels
        self.assertEqual(read(uid, labels=False), (UID_A, ""))
        self.assertEqual(account.read_uid(HUD, recognizer(None), frame()), (None, "全画面文字识别没能完成"))
        missed = ocr()
        missed.hit = False  # rows listed, but the recognition itself did not hit
        self.assertEqual(account.read_uid(HUD, recognizer(missed, {s: slot((f"UID {UID_A}",), scale=s) for s in (3, 2)}),
                                          frame()), (None, "全画面文字识别没能完成"))

    def test_the_uid_box_is_the_footers_and_lies_under_the_diagnostic_mask(self):
        # Geometry from the saved device frames (full reads x0 0-1, y0 698-701, height 15-19, right edge 86-89), the
        # area diagnostics black out (resource/data/diagnostic_images.json) and move's UID region (the walker's slot).
        region = dict(move.HUD_REGIONS)["uid"]
        mask = json.loads((ROOT / "resource/data/diagnostic_images.json").read_text(encoding="utf-8"))["uid_roi"]
        for box in (UID_BOX, [1, 701, 85, 15], [0, 698, 88, 19]):
            self.assertTrue(account.in_footer(box) and move._inside(box, region), box)
        mx, my, mw, mh = mask
        self.assertTrue(mx <= account.UID_BOX_X0[0] and account.UID_BOX_X1[1] <= mx + mw
                        and my <= account.UID_BOX_Y0[0] and my + mh == 720)  # down to the frame's bottom
        for box in ([91, 700, 90, 18], [10, 700, 85, 18], [0, 680, 88, 18], [0, 700, 88, 30], [0, 700, 60, 18]):
            with self.subTest(box=box):
                self.assertFalse(account.in_footer(box))
        x, y, w, h = UID_BOX
        image = np.full((720, 1280, 3), 200, np.uint8)
        from diagnostics import diagnostic_image
        masked, _box = diagnostic_image(image)
        self.assertEqual(int(masked[y:y + h, x:x + w].max()), 0)

    def test_the_hud_must_be_recognised_by_its_pixels_before_any_ocr(self):
        # 2026-12-07 (the maintainer's first preview run): over a bright building the full-frame pass read the label
        # row as one block that lost its last characters; the HUD is now recognised by its pixels (hud_hidden).
        calls = []

        def recognize(node, override=None, image=None):
            calls.append(node)
            return ocr()
        self.assertEqual(account.read_uid(HUD, recognize, hidden_frame()),
                         (None, "大世界的界面没有完整露出（按图像认不出鸭子、小地图、跳跃键或快捷栏图标）"))
        self.assertEqual(calls, [])  # refused on the pixels, before the OCR
        self.hud_hidden.assert_called_once()
        # a misread label row with the HUD's pixels present: read as before (the veto and the slot decide)
        misread = (("商城共鸣奇迹之旅活动人厅奇想日历无限", [630, 62, 520, 22]),)
        rows = [Row(*row) for row in misread + OTHER_HUD]
        slots = {s: slot((f"UID {UID_A}",), scale=s) for s in (3, 2)}
        self.assertEqual(account.read_uid(HUD, recognizer(Ocr(rows), slots), frame()), (UID_A, ""))
        self.assertEqual(account.read_uid(PAGE, recognizer(Ocr(rows), slots), frame()), (None, "画面不是大世界"))


def rt_with(frames, *, valid=True, pause=True):
    """A runtime whose captures (pages.screen_now) are ``frames``: [(screen, slot rows[, x2 slot rows]) or None
    (stopped)]; ``valid``: every focus check's answer, or the answers in turn (a list)."""
    checks = Mock(side_effect=list(valid)) if isinstance(valid, list) else Mock(return_value=valid)
    rt = SimpleNamespace(stopped=False, logs=[], pause=Mock(return_value=pause), _frame_still_valid=checks)
    rt.log = rt.logs.append
    shots = []
    for item in frames:
        if item is None:
            shots.append((None, None, None))
            continue
        screen, rows3, *rest = item
        hidden = rest[-1:] == ["hidden"]
        rows2 = [r for r in rest if r != "hidden"]
        shots.append((screen, hidden_frame() if hidden else frame(), reader(rows3, rows2[0] if rows2 else None)))
    return rt, shots


def identify(frames, **kwargs):
    rt, shots = rt_with(frames, **kwargs)
    with patch.object(pages, "screen_now", side_effect=shots) as capture:
        try:
            return account.identify(rt), None, capture.call_count, rt
        except account.Unidentified as error:
            return None, error, capture.call_count, rt


A = (HUD, ((f"UID {UID_A}",),))
B = (HUD, ((f"UID {UID_B}",),))
SHORT = (HUD, ((f"UID {UID_A[:8]}",),))  # refuses (a bright scene's misread)
SPLIT = (HUD, ((f"UID {UID_A}",),), ((f"UID {UID_B}",),))  # the scales disagree: refuses
BLANK = (HUD, ())
HIDDEN = (HUD, ((f"UID {UID_A}",),), "hidden")  # the UID readable, the HUD's pixels not recognised


class IdentifyTests(PixelHud):
    """Two clean reads that agree among at most three separate frames; anything else refuses; the UID itself is
    never given out."""

    def test_two_agreeing_frames_give_the_key(self):
        binding, error, captures, rt = identify([A, A])
        self.assertIsNone(error)
        self.assertEqual((binding.key, captures), (account.account_key(UID_A), 2))
        rt.pause.assert_called_once_with(account.READ_GAP_S)  # the two captures are apart, nothing sent between

    def test_a_refusing_frame_is_skipped_within_the_captures(self):
        for frames in ([SHORT, A, A], [A, SHORT, A], [A, SPLIT, A], [PAGE_A, A, A], [BLANK, A, A], [HIDDEN, A, A]):
            with self.subTest(frames=len(frames)):
                binding, error, captures, rt = identify(frames)
                self.assertIsNone(error)
                self.assertEqual((binding.key, captures), (account.account_key(UID_A), 3))
                self.assertEqual(rt.pause.call_count, 2)

    def test_two_clean_reads_that_differ_refuse_at_once(self):
        key, error, captures, _rt = identify([A, B, A])
        self.assertEqual((key, str(error), captures, len(error.frames)), (None, "两张截图上读到的 UID 不一样", 2, 2))
        key, error, captures, _rt = identify([A, SHORT, B])
        self.assertEqual((key, str(error), captures), (None, "两张截图上读到的 UID 不一样", 3))

    def test_too_many_refusals_refuse(self):
        n = account.CAPTURES
        key, error, captures, _rt = identify([SHORT] * (n - 1) + [A])  # one capture left cannot give two reads
        self.assertEqual((key, str(error), captures, len(error.frames)),
                         (None, "左下角的 UID 读得不完整或不清楚", n - 1, n - 1))
        key, error, captures, _rt = identify([A] + [SHORT] * (n - 2) + [BLANK])
        self.assertEqual((key, str(error), captures, len(error.frames)), (None, "左下角没有读到 UID", n, n))
        key, error, captures, _rt = identify([SHORT, A] + [SHORT] * (n - 2))
        self.assertEqual((key, captures), (None, n))
        self.assertIsInstance(error, account.Unidentified)

    def test_captures_are_spread_over_the_wait_when_the_first_ones_fail(self):
        # 2026-12-07 10:45: three captures 0.3 s apart over one scene all refused. Now up to CAPTURES, READ_GAP_S
        # apart (about four seconds): frames the HUD's pixels do not pass are skipped, later ones decide.
        self.assertEqual((account.CAPTURES, account.READ_GAP_S, account.READS), (6, 0.8, 2))
        binding, error, captures, rt = identify([HIDDEN, HIDDEN, HIDDEN, A, HIDDEN, A])
        self.assertIsNone(error)
        self.assertEqual((binding.key, captures), (account.account_key(UID_A), 6))
        self.assertEqual([c.args for c in rt.pause.call_args_list], [(account.READ_GAP_S,)] * 5)
        key, error, captures, _rt = identify([HIDDEN] * account.CAPTURES)
        self.assertEqual((key, captures), (None, account.CAPTURES - 1))  # stopped once two reads could not come
        self.assertEqual(str(error), "大世界的界面没有完整露出（按图像认不出鸭子、小地图、跳跃键或快捷栏图标）")

    def test_a_stale_or_repeated_frame_refuses(self):
        key, error, _captures, _rt = identify([A, A], valid=False)
        self.assertEqual((key, str(error)), (None, "读游戏账号时焦点变了"))
        # account review round 1, finding 2: a focus change during the second OCR voids both frames
        key, error, _captures, _rt = identify([A, A], valid=[True, True, True, False])
        self.assertEqual((key, str(error), len(error.frames)), (None, "读游戏账号时焦点变了", 2))
        # a focus change after a skipped frame voids it too
        key, error, _captures, _rt = identify([SHORT, A, A], valid=[True, True, True, False, True, True])
        self.assertEqual((key, str(error), len(error.frames)), (None, "读游戏账号时焦点变了", 3))
        rt, shots = rt_with([A])
        with patch.object(pages, "screen_now", side_effect=[shots[0], shots[0]]):
            with self.assertRaises(account.Unidentified) as caught:
                account.identify(rt)
        self.assertIn("不是分开截的", str(caught.exception))

    def test_a_stop_raised_by_the_wait_or_during_the_last_read_gives_nothing(self):
        from android.session import TaskStopped
        rt, shots = rt_with([SHORT, A, A])
        rt.pause = Mock(side_effect=TaskStopped("任务已停止。"))
        with patch.object(pages, "screen_now", side_effect=shots):
            self.assertIsNone(account.identify(rt))
        rt, shots = rt_with([A, A])
        rt.pause = Mock(side_effect=lambda s: setattr(rt, "stopped", True) or True)  # stopped while waiting/reading
        with patch.object(pages, "screen_now", side_effect=shots):
            self.assertIsNone(account.identify(rt))

    def test_a_stop_during_a_read_that_refuses_is_no_refusal(self):
        # Codex p8-account-gate-r2 finding 1: stopped during the last read that would refuse: None, nothing raised.
        for frames in ([A, B], [SHORT] * account.CAPTURES, [A, A]):
            rt, shots = rt_with(frames, valid=[True] * 20 if frames != [A, A] else [True, True, True, False])
            rt.pause = Mock(side_effect=lambda s, rt=rt: setattr(rt, "stopped", True) or True)
            with patch.object(pages, "screen_now", side_effect=shots):
                self.assertIsNone(account.identify(rt), len(frames))

    def test_a_stop_gives_nothing(self):
        self.assertEqual(identify([None])[:2], (None, None))
        self.assertEqual(identify([A, None])[:2], (None, None))
        self.assertEqual(identify([SHORT, A, None])[:2], (None, None))
        key, error, captures, _rt = identify([A, A], pause=False)
        self.assertEqual((key, error, captures), (None, None, 1))

    def test_the_uid_is_never_in_a_reason_or_a_line(self):
        for frames in ([A, B], [SHORT] * account.CAPTURES, [SPLIT] * account.CAPTURES,
                       [(HUD, ((f"UID {UID_A}",), ("23Gms",)))] * account.CAPTURES):
            _key, error, _captures, rt = identify(frames)
            self.assertIsInstance(error, account.Unidentified)  # a refusal whose texts are checked
            for text in (str(error), account.refusal(error), *rt.logs):
                self.assertNotIn(UID_A[:6], text)
                self.assertNotIn(UID_B[:6], text)


PAGE_A = (PAGE, ((f"UID {UID_A}",),))


class ConfirmTests(PixelHud):
    """One fresh HUD read (the same reader) must equal the key told before; the binding is void after any focus
    change."""

    def confirm(self, rows, *, valid=True, frame_taken=True, rows2=None, before=0):
        """``before`` captures the HUD's pixels do not pass come first (each a separate capture)."""
        rt = SimpleNamespace(_frame_still_valid=Mock(side_effect=valid if callable(valid) else lambda f: valid),
                             pause=Mock(return_value=True))
        shot = frame()
        shots = iter([hidden_frame() for _ in range(before)] + [shot])
        # after those, every capture is a new frame read like ``shot``
        rt._fresh_device_frame = Mock(side_effect=(lambda: next(shots, frame())) if frame_taken else [None])
        rt._recognizer_on = lambda f: reader(rows, rows2)
        self.rt = rt
        binding = account.Binding(account.account_key(UID_A), "earlier frame")
        with patch("android.actions.read_screen", return_value=HUD):
            try:
                return account.confirm(rt, binding), None, shot
            except account.Unidentified as error:
                return None, error, shot

    def test_the_same_account_renews_the_binding_on_the_fresh_frame(self):
        renewed, error, shot = self.confirm(((f"UID {UID_A}",),))
        self.assertIsNone(error)
        self.assertEqual((renewed.key, renewed.frame is shot), (account.account_key(UID_A), True))

    def test_another_account_an_unreadable_uid_or_a_focus_change_refuses(self):
        cases = {"another account": (((f"UID {UID_B}",),), None, True, "现在登录的不是开始时认出的那个游戏账号"),
                 "unreadable": (((f"UID {UID_A[:8]}",),), None, True, "左下角的 UID 读得不完整或不清楚"),
                 "scales disagree": (((f"UID {UID_A}",),), ((f"UID {UID_B}",),), True,
                                     "左下角的 UID 放大两倍和三倍读到的不一样"),
                 "focus change": (((f"UID {UID_A}",),), None, False, "确认游戏账号时焦点变了")}
        for name, (rows, rows2, valid, reason) in cases.items():
            with self.subTest(name):
                renewed, error, _shot = self.confirm(rows, valid=valid, rows2=rows2)
                self.assertIsNone(renewed)
                self.assertEqual(str(error), reason)
                self.assertNotIn(UID_B[:5], account.refusal(error))
        self.assertEqual(self.confirm(((f"UID {UID_A}",),), frame_taken=False)[:2], (None, None))  # stopped

    def test_a_stop_raised_by_the_wait_or_during_the_read_gives_nothing(self):
        from android.session import TaskStopped
        binding = account.Binding(account.account_key(UID_A), "earlier frame")
        rt = SimpleNamespace(_frame_still_valid=lambda f: True, _recognizer_on=lambda f: reader(((f"UID {UID_A}",),)),
                             _fresh_device_frame=Mock(side_effect=[hidden_frame(), frame()]),
                             pause=Mock(side_effect=TaskStopped("任务已停止。")))
        with patch("android.actions.read_screen", return_value=HUD):
            self.assertIsNone(account.confirm(rt, binding))  # the first capture refused, the wait raised
        self.assertEqual(rt._fresh_device_frame.call_count, 1)
        rt = SimpleNamespace(_frame_still_valid=lambda f: True, _recognizer_on=lambda f: reader(((f"UID {UID_A}",),)),
                             _fresh_device_frame=Mock(return_value=frame()), pause=Mock(return_value=True),
                             stopped=True)  # the stop came while the only capture was read
        with patch("android.actions.read_screen", return_value=HUD):
            self.assertIsNone(account.confirm(rt, binding))

    def test_a_stop_during_a_read_that_refuses_is_no_refusal(self):
        binding = account.Binding(account.account_key(UID_A), "earlier frame")
        for rows in (((f"UID {UID_B}",),), ((f"UID {UID_A[:8]}",),)):
            rt = SimpleNamespace(_frame_still_valid=lambda f: True, stopped=True, pause=Mock(return_value=True),
                                 _recognizer_on=lambda f, rows=rows: reader(rows),
                                 _fresh_device_frame=Mock(return_value=frame()))
            with patch("android.actions.read_screen", return_value=HUD):
                self.assertIsNone(account.confirm(rt, binding))

    def test_unreadable_frames_are_skipped_within_the_captures_and_another_account_refuses_at_once(self):
        renewed, error, shot = self.confirm(((f"UID {UID_A}",),), before=3)
        self.assertIsNone(error)
        self.assertIs(renewed.frame, shot)
        self.assertEqual(self.rt._fresh_device_frame.call_count, 4)
        self.assertEqual([c.args for c in self.rt.pause.call_args_list], [(account.READ_GAP_S,)] * 3)
        renewed, error, _shot = self.confirm(((f"UID {UID_B}",),), before=2)
        self.assertEqual((renewed, str(error), self.rt._fresh_device_frame.call_count),
                         (None, "现在登录的不是开始时认出的那个游戏账号", 3))
        renewed, error, _shot = self.confirm(((f"UID {UID_A}",),), valid=False)
        self.assertEqual((str(error), self.rt._fresh_device_frame.call_count), ("确认游戏账号时焦点变了", 1))
        renewed, error, _shot = self.confirm(((f"UID {UID_A}",),), before=account.CAPTURES)
        self.assertEqual((renewed, self.rt._fresh_device_frame.call_count), (None, account.CAPTURES))
        self.assertEqual(str(error), "大世界的界面没有完整露出（按图像认不出鸭子、小地图、跳跃键或快捷栏图标）")
        unreadable = self.confirm(((f"UID {UID_A[:8]}",),))  # every capture unreadable: the last reason
        self.assertEqual(str(unreadable[1]), "左下角的 UID 读得不完整或不清楚")
        # hidden HUD on the first captures, an unclear UID on the last ones: the last capture's reason
        renewed, error, _shot = self.confirm(((f"UID {UID_A[:8]}",),), before=2)
        self.assertEqual((renewed, str(error)), (None, "左下角的 UID 读得不完整或不清楚"))
        self.rt.pause.return_value = False
        rt = self.rt
        stopped = SimpleNamespace(**vars(rt))
        stopped._fresh_device_frame = Mock(side_effect=[hidden_frame(), frame()])
        stopped.pause = Mock(return_value=False)
        binding = account.Binding(account.account_key(UID_A), "earlier frame")
        with patch("android.actions.read_screen", return_value=HUD):
            self.assertIsNone(account.confirm(stopped, binding))  # stopped during the wait

    def test_a_binding_is_void_after_a_focus_change(self):
        token = object()
        binding = account.Binding("0" * 16, token)
        self.assertTrue(binding.valid(SimpleNamespace(_frame_still_valid=lambda f: f is token)))
        self.assertFalse(binding.valid(SimpleNamespace(_frame_still_valid=lambda f: False)))


def hud_drawn(seed=0, background=110):
    """A 1280x720 frame: noise around ``background``, every walk_hud element's template pixels in place and the cyan
    chevron at the minimap pivot (as test_android_walk_hud.py draws the HUD)."""
    import cv2
    from android import walk_hud
    from android.minimap import CENTER
    rng = np.random.default_rng(seed)
    image = rng.integers(background - 30, background + 30, (720, 1280, 3)).astype(np.uint8)
    for name in walk_hud.ELEMENTS:
        template, mask, _tint = walk_hud.load(name)
        x0, y0, x1, y1 = walk_hud.window(name)
        image[y0:y1, x0:x1][mask] = template[mask].astype(np.uint8)
    cv2.circle(image, (round(CENTER[0]), round(CENTER[1])), 6, (255, 255, 0), -1)
    return image


class HudGateTests(unittest.TestCase):
    """account.hud_hidden: the account read's own set of walk_hud elements (all but mapbtn_b) and the chevron."""

    def test_the_set_is_the_accounts_own_and_leaves_out_mapbtn_b(self):
        from android import walk_hud
        self.assertEqual(set(account.HUD_ELEMENTS), set(walk_hud.ELEMENTS) - {"mapbtn_b", walk_hud.BELL})
        self.assertEqual(len(set(account.HUD_ELEMENTS)), len(account.HUD_ELEMENTS))
        for name in account.HUD_ELEMENTS:
            self.assertTrue(walk_hud.outside_uid_areas(walk_hud.window(name)), name)

    def test_the_drawn_hud_passes_and_each_element_or_the_chevron_missing_is_named(self):
        import cv2
        from android import walk_hud
        from android.minimap import CENTER
        base = hud_drawn()
        self.assertEqual(account.hud_hidden(base), ())
        for name in walk_hud.ELEMENTS:
            with self.subTest(name=name):
                covered = base.copy()
                x0, y0, x1, y1 = walk_hud.window(name)
                covered[y0:y1, x0:x1] = 110
                expected = (name,) if name in account.HUD_ELEMENTS else ()
                self.assertEqual(account.hud_hidden(covered), expected)
        no_chevron = base.copy()
        cv2.circle(no_chevron, (round(CENTER[0]), round(CENTER[1])), 7, (110, 110, 110), -1)
        self.assertEqual(account.hud_hidden(no_chevron), ("minimap",))
        dimmed = (base * 0.7).astype(np.uint8)  # a layer over the whole frame
        self.assertTrue(set(account.hud_hidden(dimmed)) >= {"duck", "jump"})
        self.assertEqual(account.hud_hidden(np.zeros((700, 1280, 3), np.uint8)), account.HUD_ELEMENTS + ("minimap",))
        self.assertEqual(account.hud_hidden(None), account.HUD_ELEMENTS + ("minimap",))

    def test_a_tinted_element_fails_on_its_tint_alone(self):
        from android import walk_hud
        base = hud_drawn()
        name = next(n for n in account.HUD_ELEMENTS if walk_hud.load(n)[2] is not None)
        with patch.object(walk_hud, "scores", return_value={n: (1.0, 1.0) for n in account.HUD_ELEMENTS}):
            self.assertEqual(account.hud_hidden(base), ())
        bad = {n: (1.0, 1.0) for n in account.HUD_ELEMENTS}
        bad[name] = (1.0, walk_hud.TINT_THRESHOLD + 0.1)
        with patch.object(walk_hud, "scores", return_value=bad):
            self.assertEqual(account.hud_hidden(base), (name,))
        bad[name] = (walk_hud.THRESHOLD + 0.1, None)
        with patch.object(walk_hud, "scores", return_value=bad):
            self.assertEqual(account.hud_hidden(base), (name,))
        with patch.object(walk_hud, "scores", return_value={n: (walk_hud.THRESHOLD, walk_hud.TINT_THRESHOLD)
                                                               for n in account.HUD_ELEMENTS}):
            self.assertEqual(account.hud_hidden(base), ())  # at the thresholds: passes, as in the walk

    def test_only_the_accounts_elements_are_scored(self):
        from android import walk_hud
        with patch.object(walk_hud, "scores", wraps=walk_hud.scores) as scored:
            account.hud_hidden(hud_drawn())
        self.assertEqual(scored.call_args.args[1], account.HUD_ELEMENTS)


class PatternTests(unittest.TestCase):
    def test_the_walkers_uid_slot_shares_the_account_pattern(self):
        # One prefix for both (no drift); the walker also lets a cut-short UID through (it judges the layout only),
        # the account reader never does.
        self.assertTrue(move.UID_FORM.pattern.startswith(account.UID_PREFIX))
        for text in (f"UID {UID_A}", f"UID-{UID_A}", f"LID{UID_A}", f"D{UID_A}", f"UID{UID_A}"):
            self.assertTrue(move.UID_FORM.fullmatch(text) and account._uid_text(text) == UID_A, text)
        self.assertTrue(move.UID_FORM.fullmatch(f"UID {UID_A[:8]}"))
        self.assertIsNone(account._uid_text(f"UID {UID_A[:8]}"))
        for text in ("UID1234567A9", f"UID:{UID_A}", f"XUID{UID_A}", "46ms"):  # a ping is judged by its place
            self.assertFalse(move.UID_FORM.fullmatch(text) or account._uid_text(text), text)


    def test_the_uid_slot_is_left_anchored_for_full_and_cut_short_reads(self):
        # Account review round 2, finding 7: the walker's UID slot is the account reader's, without its right-edge
        # floor (a cut-short read ends earlier).
        for box in (UID_BOX, [0, 700, 40, 18], [2, 702, 60, 14]):
            self.assertTrue(account.in_slot(box), box)
        self.assertFalse(account.in_footer([0, 700, 40, 18]))
        for box in ([185, 702, 30, 14], [10, 700, 80, 18], [0, 680, 88, 18], [0, 700, 100, 18], [0, 694, 89, 27]):
            self.assertFalse(account.in_slot(box), box)
        # 12-06 20:05 by the 星忆晶树: the row over bright bushes read 25 px tall; it stopped the tree task as a
        # "UID-shaped block outside the slot" (two runs, nothing sent)
        self.assertTrue(account.in_slot([0, 694, 89, 25]))


class KeyTests(unittest.TestCase):
    def test_the_key_is_a_salted_sha256_prefix(self):
        import hashlib
        key = account.account_key(UID_A)
        self.assertRegex(key, r"^[0-9a-f]{16}$")
        self.assertEqual(key, hashlib.sha256(b"MaaNikki/android-account/v1\x00" + UID_A.encode()).hexdigest()[:16])
        self.assertNotEqual(key, hashlib.sha256(UID_A.encode()).hexdigest()[:16])
        self.assertNotEqual(key, account.account_key(UID_B))
        self.assertNotIn(UID_A, key)
        for bad in ("", "12a", None, "１２３"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                account.account_key(bad)

    def test_record_paths_are_one_folder_per_account(self):
        root = Path(tempfile.mkdtemp())
        key = account.account_key(UID_A)
        self.assertEqual(account.record_path(root, key, "x.json"), root / "config/android/accounts" / key / "x.json")
        for bad in ("../../etc", "", None, key.upper(), key + "0", UID_A):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                account.record_path(root, bad, "x.json")


KEY_A, KEY_B = account.account_key(UID_A), account.account_key(UID_B)


class RecordTests(unittest.TestCase):
    """Each account its own records; the un-keyed records of before are never read or attributed."""

    def test_redeem_records_are_separate_per_account(self):
        root = Path(tempfile.mkdtemp())
        redeem.Record(root, KEY_A).record("CODE1", "redeemed")
        self.assertEqual(redeem.Record(root, KEY_A).outcomes(), {"CODE1": "redeemed"})
        self.assertEqual(redeem.Record(root, KEY_B).outcomes(), {})
        self.assertEqual(redeem.pending_codes([("CODE1", False)], redeem.Record(root, KEY_B).outcomes()), ["CODE1"])
        data = json.loads(redeem.Record(root, KEY_A).path.read_text(encoding="utf-8"))
        self.assertEqual((data["scope"], data["account"]), ("android_game_account", KEY_A))
        self.assertNotIn(UID_A, json.dumps(data))

    def test_bell_records_are_separate_per_account(self):
        import datetime as dt
        day = dt.date(2026, 11, 26)
        root = Path(tempfile.mkdtemp())
        crystal_route.BellRecord(root, KEY_A).mark(day, "pressed")
        self.assertEqual(crystal_route.BellRecord(root, KEY_A).attempt(day)["state"], "pressed")
        self.assertIsNone(crystal_route.BellRecord(root, KEY_B).attempt(day))
        with self.assertRaises(crystal_route.RecordError):
            crystal_route.BellRecord(root, None)

    def test_the_old_unkeyed_records_are_left_unread(self):
        root = Path(tempfile.mkdtemp())
        old_codes = root.joinpath(*redeem.LEGACY_RECORD_FILE)
        old_bell = root.joinpath(*crystal_route.LEGACY_RECORD_FILE)
        old_codes.parent.mkdir(parents=True)
        old_codes.write_text(json.dumps({"schema_version": 1, "scope": "android_data_directory", "items": {
            "CODE1": {"outcome": "redeemed", "confirmed_at": "2026-11-26T00:00:00+00:00"}}}), encoding="utf-8")
        old_bell.write_text(json.dumps({"schema_version": 1, "scope": "android_data_directory", "attempts": {
            "2026-11-26": {"state": "pressed", "at": "2026-11-26T00:00:00+00:00"}}}), encoding="utf-8")
        before = (old_codes.read_bytes(), old_bell.read_bytes())
        import datetime as dt
        self.assertEqual(redeem.Record(root, KEY_A).outcomes(), {})
        self.assertIsNone(crystal_route.BellRecord(root, KEY_A).attempt(dt.date(2026, 11, 26)))
        redeem.Record(root, KEY_A).record("CODE2", "already_used")
        crystal_route.BellRecord(root, KEY_A).mark(dt.date(2026, 11, 27), "pressed")
        self.assertEqual((old_codes.read_bytes(), old_bell.read_bytes()), before)  # left in place, untouched

    def test_a_record_from_another_accounts_folder_is_refused(self):
        root = Path(tempfile.mkdtemp())
        redeem.Record(root, KEY_A).record("CODE1", "redeemed")
        crystal_route.BellRecord(root, KEY_A).mark(__import__("datetime").date(2026, 11, 26), "pressed")
        for make in (lambda key: redeem.Record(root, key), lambda key: crystal_route.BellRecord(root, key)):
            source, copy = make(KEY_A).path, make(KEY_B).path
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_bytes(source.read_bytes())
            with self.assertRaises((ValueError, crystal_route.RecordError)):
                make(KEY_B).load()


class ScrubTests(unittest.TestCase):
    """What Android writes or shows keeps no UID in its text (the image is masked by diagnostics); the desktop is
    unchanged."""

    def test_uid_like_text_numbers_and_keys_are_masked_and_other_numbers_kept(self):
        for text in (f"UID {UID_B}", f"LID{UID_B}", f"UID-{UID_B[:5]}", f"读到「{UID_B}」", f"UID：{UID_B}",
                     f"page {UID_B} title", "UID " + "".join(chr(0xFF10 + int(d)) for d in UID_B),
                     # account review round 2, finding 5: a colon, a period or a slash next to the bare number
                     f"账号：{UID_B}", f"账号:{UID_B}", f"读到 {UID_B}.", f"{UID_B}。", f"a/{UID_B}/b", f"{UID_B}:",
                     f"x.{UID_B}", "账号：" + "".join(chr(0xFF10 + int(d)) for d in UID_B)):
            with self.subTest(text=len(text)):
                self.assertNotIn(UID_B[:5], account.scrub(text))
                self.assertIn(account.UID_MASK, account.scrub(text))
        for text in ("46ms", "1049米", "X10000", "本周限购0/1", "-25%", "2026-11-26T00:00:00", "¥648",
                     "on_error/20261126-031003-668252-action_exception-f22705bb.jpg", "ab12345678cd"):
            with self.subTest(text=text):
                self.assertEqual(account.scrub(text), text)
        nested = {"rows": [(f"UID {UID_B}", [0, 700, 90, 18])], "score": 0.9, "n": 123456789012, "uid": int(UID_B),
                  UID_B: True, "ok": True}
        self.assertEqual(account.scrub(nested), {"rows": [(account.UID_MASK, [0, 700, 90, 18])], "score": 0.9,
                                                 "n": 123456789012, "uid": account.UID_MASK, account.UID_MASK: True,
                                                 "ok": True})

    def boundaries(self, uid_text=f"UID {UID_B}"):
        """A failure scene saved the way android.registration saves it (AndroidEvidence.save), one through
        AndroidRuntime.diagnostic, a message line (android.registration.write_message, with a report), and an
        AndroidRuntime.log whose message file cannot be written (the display fallback): every text written or
        shown, each holding ``uid_text``. (The old stack's desktop side of this check, «the desktop writes what it is
        given», has no counterpart: the Android package is never the desktop's.)"""
        from android import registration
        from android import runtime
        from android.session import AndroidEvidence
        root = Path(tempfile.mkdtemp())
        shown = []
        evidence = AndroidEvidence()
        evidence.observe("recognition", node=move.SCREEN_TEXT, results=[{"text": uid_text, "score": 0.99}])
        rt = runtime.AndroidRuntime.__new__(runtime.AndroidRuntime)
        rt._evidence, rt._focus_generation, rt.navigation_halted = evidence, 0, False
        rt.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False),
                                     run_task=lambda node, override: shown.append(json.dumps(override,
                                                                                            ensure_ascii=False)))
        frame = np.full((720, 1280, 3), 120, np.uint8)
        with patch.object(runtime, "active_session", return_value=None), \
                patch("android.device.android_user_stop", return_value=False), \
                patch.dict(os.environ, {"MAANIKKI_DATA_DIR": str(root)}):
            evidence.save("action_exception", f"异常：页面标题「{uid_text}」", details={"row": uid_text})
            rt.diagnostic("android_test_stop_0", f"守卫拦下了一行「{uid_text}」", image=frame,
                          details={"digits": UID_B})
            registration.write_message(f"详细：{uid_text}", uid_text, report=uid_text)
            with patch.object(runtime, "write_message", return_value=False):
                rt.log(f"读到 {uid_text}")
        written = [path.read_text(encoding="utf-8") for path in root.rglob("*") if path.suffix in (".json", ".log")]
        self.assertEqual([path for path in root.rglob("*") if path.is_file()
                          and not path.is_relative_to(root / "logs" / "android")], [])  # nothing under debug/
        return written, shown

    def test_android_writes_and_shows_no_uid(self):
        written, shown = self.boundaries()
        self.assertEqual(len([text for text in written if text.lstrip().startswith("{\n")]), 2)  # two scenes
        self.assertTrue(written and shown)
        for text in (*written, *shown):
            self.assertNotIn(UID_B[:5], text)
        self.assertTrue(all(account.UID_MASK in text for text in written))


    def test_a_number_after_a_colon_is_masked_at_every_android_boundary(self):
        # Account review round 2, finding 5: 「账号：」 + the number survived the message log, the failure JSON and
        # the failed-log UI fallback; the desktop keeps it.
        for uid_text in (f"账号：{UID_B}", f"账号:{UID_B}.", f"路径 a/{UID_B}/b"):
            with self.subTest(text=len(uid_text)):
                written, shown = self.boundaries(uid_text)
                self.assertTrue(written and shown)
                for text in (*written, *shown):
                    self.assertNotIn(UID_B[:5], text)

    def test_time_stamps_and_file_names_keep_their_structured_fields(self):
        # The message log's "timestamp" and the failure scene's "time" and image name are not scrubbed.
        written, _shown = self.boundaries(f"账号：{UID_B}")
        scenes = [json.loads(text) for text in written if text.lstrip().startswith("{\n")]
        lines = [json.loads(line) for text in written if not text.lstrip().startswith("{\n")
                 for line in text.splitlines() if line.strip()]
        self.assertTrue(scenes and lines)
        for scene in scenes:
            self.assertRegex(scene["time"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}")
        for line in lines:
            self.assertRegex(line["timestamp"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}")
        for kept in ("2026-11-27T10:15:30.123+08:00", "on_error/20261127-101530-123456-action_exception-ab12cd34.jpg",
                     "20261127_101530.png", "v5.16.1", "12:30:45", "1/12345678-x"):
            with self.subTest(text=kept):
                self.assertEqual(account.scrub(kept), kept)

    def test_a_label_in_any_case_is_masked_at_every_android_boundary(self):
        # Account narrow review, finding 3: a lowercase label kept the digits (a folder /logs/uid<digits>/ in an
        # exception); the desktop keeps them, and a label inside a word is not one.
        for text in (f"uid{UID_A}", f"Uid: {UID_A}", f"/logs/uid{UID_A}/scene.json", f"uId-{UID_A[:5]}",
                     f"lid {UID_A}", f"x_uid{UID_A}"):
            with self.subTest(text=len(text)):
                self.assertNotIn(UID_A[:5], account.scrub(text))
                self.assertIn(account.UID_MASK, account.scrub(text))
        for kept in ("valid 2024", "fluid 300", "Invalid: 404 bytes", "squid-1234"):
            with self.subTest(text=kept):
                self.assertEqual(account.scrub(kept), kept)
        for uid_text in (f"uid{UID_A}", f"Uid: {UID_A}", f"/logs/uid{UID_A}/scene.json"):
            with self.subTest(text=len(uid_text)):
                written, shown = self.boundaries(uid_text)
                self.assertTrue(written and shown)
                for text in (*written, *shown):
                    self.assertNotIn(UID_A[:5], without_clock(text))


    # Riding review, finding 3: an underscore between the label and the digits, and OCR's lone label D in lower case.
    UNDERSCORED = (f"UID_{UID_A}", f"uid_{UID_A}", f"/logs/UID_{UID_A}/scene.json", f"x_Uid_{UID_A}",
                   f"d{UID_A}", f"D{UID_A}", f"shot_d{UID_A}.png", f"d-{UID_A}", f"/logs/d{UID_A}/scene.json")

    def live_log(self, uid_text):
        """AndroidRuntime.log(..., live=True) inside a task session: (payloads sent to the UI, session step texts, files
        written), each holding ``uid_text``. The Android log sets no step text (there is no HUD, docs/android-p2-
        method-map.md section 2), so ``steps`` stays empty: stricter than the old masked step text."""
        from android import runtime
        root = Path(tempfile.mkdtemp())
        shown, steps = [], []
        rt = runtime.AndroidRuntime.__new__(runtime.AndroidRuntime)
        rt._focus_generation, rt.navigation_halted = 0, False
        rt.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False),
                                     run_task=lambda node, override: shown.append(json.dumps(override,
                                                                                            ensure_ascii=False)))
        with patch.object(runtime, "active_session", return_value=SimpleNamespace(set_step_text=steps.append,
                                                                                    stopped=lambda: False)), \
                patch("android.device.android_user_stop", return_value=False), \
                patch.dict(os.environ, {"MAANIKKI_DATA_DIR": str(root)}):
            rt.log(f"读到 {uid_text}", live=True)
        written = [path.read_text(encoding="utf-8") for path in root.rglob("*") if path.is_file()]
        return shown, steps, written

    def test_underscored_and_d_labels_are_masked_at_every_android_boundary(self):
        for text in self.UNDERSCORED:
            with self.subTest(text=len(text)):
                self.assertNotIn(UID_A[:5], account.scrub(text))
                self.assertIn(account.UID_MASK, account.scrub(text))
        # still kept: a label inside a word, unlabelled (underscored or hyphenated) file stems, item and GUID ids
        for kept in ("GUID_12345", f"id_{UID_A}", f"ad{UID_A}", f"d{UID_A}ab", f"shot_20261127_{UID_A}.png",
                     f"item_{UID_A}", "valid 2024", "squid-1234", "20261127_101530.png", "1/12345678-x"):
            with self.subTest(text=kept):
                self.assertEqual(account.scrub(kept), kept)
        for uid_text in self.UNDERSCORED:
            with self.subTest(text=len(uid_text)):
                written, shown = self.boundaries(uid_text)
                self.assertTrue(written and shown)
                for text in (*written, *shown):
                    self.assertNotIn(UID_A[:5], without_clock(text))

    def test_underscored_and_d_labels_are_masked_in_the_live_payload_and_the_session_step(self):
        for uid_text in self.UNDERSCORED:
            with self.subTest(text=len(uid_text)):
                shown, steps, written = self.live_log(uid_text)
                self.assertTrue(shown and written)
                self.assertEqual(steps, [])
                self.assertTrue(all("[[LIVE]]" in payload for payload in shown))
                for text in (*shown, *steps, *written):
                    self.assertNotIn(UID_A[:5], without_clock(text))

    # Riding review round 2, finding 3: whitespace between a standalone label and the underscore (an OCR row).
    SPACED = (f"UID _{UID_A}", f"uid  _{UID_A}", f"Lid\t_ {UID_A}", f"读到 UID _{UID_A}", f"/l/uId _{UID_A}/x.json")

    def test_a_label_then_whitespace_then_an_underscore_is_masked_at_every_android_boundary(self):
        for text in self.SPACED:
            with self.subTest(text=len(text)):
                self.assertNotIn(UID_A[:5], account.scrub(text))
                self.assertIn(account.UID_MASK, account.scrub(text))
        for kept in (f"GUID _{UID_A}", f"GUID_{UID_A}", f"fluid _{UID_A}", f"item _{UID_A}", f"item_{UID_A}",
                     "valid _2024", "squid _1234"):
            with self.subTest(text=kept):
                self.assertEqual(account.scrub(kept), kept)
        for uid_text in self.SPACED:
            with self.subTest(text=len(uid_text)):
                written, shown = self.boundaries(uid_text)
                self.assertTrue(written and shown)
                for text in (*written, *shown):
                    self.assertNotIn(UID_A[:5], without_clock(text))
                shown, steps, written = self.live_log(uid_text)
                self.assertTrue(shown and written)
                self.assertEqual(steps, [])
                for text in (*shown, *steps, *written):
                    self.assertNotIn(UID_A[:5], without_clock(text))


class ExceptionOutputTests(unittest.TestCase):
    """android.registration's exception line and traceback (the old registration's Android side; the desktop's
    unmasked line is upstream's registration, which an Android run never loads)."""

    def test_a_lowercase_label_in_the_exception_line_is_masked_on_android(self):
        # Account narrow review, finding 3: the message_override helper kept a path's /uid<digits>/ folder.
        from android import registration
        try:
            raise PermissionError(13, "Permission denied", f"/logs/uid{UID_A}/scene.json")
        except PermissionError as error:
            line = f"probe 未完成：{error}。"
        shown = registration._android_redacted(line)
        self.assertNotIn(UID_A[:5], without_clock(shown))
        self.assertIn(account.UID_MASK, shown)

    def test_underscored_and_d_labels_in_the_exception_line_are_masked_on_android(self):
        # Riding review, finding 3: a path's UID_<digits> or d<digits> part kept its digits in the override.
        from android import registration
        for part in (f"UID_{UID_A}", f"d{UID_A}"):
            try:
                raise PermissionError(13, "Permission denied", f"/logs/{part}/scene.json")
            except PermissionError as error:
                line = f"probe 未完成：{error}。"
            with self.subTest(part=len(part)):
                shown = registration._android_redacted(line)
                self.assertNotIn(UID_A[:5], without_clock(shown))
                self.assertIn(account.UID_MASK, shown)

    def test_registration_tracebacks_are_masked_on_android(self):
        import contextlib
        import io
        from android import registration
        out = io.StringIO()
        with contextlib.redirect_stderr(out):
            try:
                raise RuntimeError(f"页面标题「UID {UID_B}」")
            except RuntimeError:
                registration._print_exc()
        self.assertNotIn(UID_B, out.getvalue())
        self.assertIn("RuntimeError", out.getvalue())

    def test_the_exception_line_shown_in_the_ui_is_masked_on_android(self):
        # Account review round 2, finding 5: stderr was masked, the message_override sent to the UI kept the digits.
        from contextlib import nullcontext
        import contextlib
        import io
        from android import registration
        with patch("maa.agent.agent_server.AgentServer.register_custom_action", return_value=True):
            @registration.android_action("test.android_account.exception_override")
            class Probe:
                def run(self, context, argv):
                    raise RuntimeError(f"页面标题「账号：{UID_B}」")
        shown = []
        context = SimpleNamespace(run_task=lambda entry, override: shown.append(
            override["MaaNikki_Daily_Message"]["focus"]["Node.Action.Starting"]))
        with patch("android.device.android_user_stop", return_value=False), \
                patch.object(registration, "android_session", return_value=nullcontext(None)), \
                patch.object(registration, "_check_connection"), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(Probe().run(context, SimpleNamespace(node_name="probe")))
        self.assertEqual(len(shown), 1)
        self.assertNotIn(UID_B, shown[0])
        self.assertIn(account.UID_MASK, shown[0])


class UidShapedTests(unittest.TestCase):
    def test_uid_shaped_candidate_texts(self):
        # Account review round 2, finding 6: a UID pasted as a redeem code (the manual parser accepts UID + digits).
        wide = "".join(chr(0xFF10 + int(d)) for d in UID_A)
        for text in (f"UID{UID_A}", f"uid{UID_A}", f"LID{UID_A}", UID_A, f"D{UID_A}", f"UID{UID_A[:4]}", wide,
                     f"码{UID_A}", f"{UID_A}.", f"UID：{UID_A}"):
            with self.subTest(text=len(text)):
                self.assertTrue(account.uid_shaped(text))
        for text in ("ABC123", "NIKKI2025", "拾光二载暖赴新章", "GOLD2025", "NIKKI20251205", "AB12345678CD", "", None):
            with self.subTest(text=text):
                self.assertFalse(account.uid_shaped(text))


class FramesToolTests(PixelHud):
    def test_the_summary_names_accounts_without_their_uid_or_key(self):
        from account_frames import summarise, unmasked
        summary = summarise([None, (KEY_A, ""), (KEY_A, ""), (KEY_B, ""), (None, "左下角没有读到 UID")])
        self.assertEqual(summary, {"hud": 4, "read": 3, "refused": {"左下角没有读到 UID": 1},
                                   "accounts": {"account 1": 2, "account 2": 1}})
        text = json.dumps(summary, ensure_ascii=False)
        for secret in (UID_A, UID_B, KEY_A, KEY_B):
            self.assertNotIn(secret, text)
        frame = np.full((720, 1280, 3), 90, np.uint8)
        self.assertTrue(unmasked(frame))
        frame[678:720, 0:210] = 0
        self.assertFalse(unmasked(frame))
        self.assertFalse(unmasked(None))

    def test_frames_are_found_below_the_top_level_without_the_excluded_folders(self):
        from account_frames import frame_paths
        root = Path(tempfile.mkdtemp())
        for name in ("top.png", "a/one.png", "a/b/two.jpg", "a/notes.txt", "skip/three.png"):
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(b"")
        self.assertEqual([p.relative_to(root).as_posix() for p in frame_paths(root, ("skip",))],
                         ["a/b/two.jpg", "a/one.png"])
        self.assertEqual(len(frame_paths(root)), 3)

    def test_each_frame_is_judged_on_the_recognizers_own_capture(self):
        from account_frames import judge_frame
        shot = frame()
        seen = []

        def recognize(node, override=None, image=None):
            seen.append(image is not None)
            return ocr() if image is None else slot((f"UID {UID_A}",), scale={330: 3, 220: 2}[image.shape[1]])
        recognizer_stub = SimpleNamespace(last_frame=shot, on_one_frame=lambda function: function(recognize))
        with patch("android.actions.read_screen", return_value=HUD):
            verdict = judge_frame(recognizer_stub, None, None)
        self.assertEqual(verdict, (account.account_key(UID_A), ""))  # the salted key, never the digits
        self.assertNotIn(UID_A, json.dumps(verdict))
        self.assertEqual(seen, [False, True, True])
        with patch("android.actions.read_screen", return_value=PAGE):
            self.assertIsNone(judge_frame(recognizer_stub, None, None))


class UidReaderCountsTests(unittest.TestCase):
    """The reader's counts on the saved HUD frames (account_frames.py, recorded in the fixture; the frames hold real
    UIDs and stay out of the repository): never a wrong account, and at least as many reads as the reader before."""

    def test_no_wrong_read_and_no_fewer_reads_than_before(self):
        data = json.loads((ROOT / "scripts/fixtures/android/uid_reader_counts.json").read_text(encoding="utf-8"))
        groups, baseline = data["groups"], data["baseline"]["groups"]
        self.assertEqual(set(groups), {"today", "account 2", "account 1"})
        self.assertEqual(set(baseline), set(groups))
        for name, counts in groups.items():
            with self.subTest(group=name):
                self.assertEqual(counts["wrong"], 0)
                self.assertEqual(counts["clean"] + counts["refused"], counts["hud"])
                self.assertGreaterEqual(counts["hud"], baseline[name]["hud"])  # (today's run kept saving frames)
                self.assertGreaterEqual(counts["clean"], baseline[name]["clean"])
                if "refusals" in counts:
                    self.assertEqual(sum(counts["refusals"].values()), counts["refused"])
        text = json.dumps(data, ensure_ascii=False)
        import re
        self.assertIsNone(re.search(r"[0-9]{6,}", text))  # counts and a date only: nothing UID-like


FRAMEWORK_CHECK = r"""
import json, sys
from pathlib import Path
import cv2
import numpy as np
from maa.controller import CustomController
from maa.custom_action import CustomAction
from maa.resource import Resource
from maa.tasker import Tasker

repo = Path(sys.argv[1])
sys.path.insert(0, str(repo / "agent"))
from android import account, actions, move, walk_hud
from android.minimap import CENTER
read = lambda path: cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)  # any path's characters
duck = read(repo / "resource_android/image/android/menu_duck.png")
row = read(repo / "scripts/fixtures/android/hud_label_row.png")

def hud(text, scale=0.35, background=187, ink=211):
    # the HUD (duck, label row) with a made-up UID where the device frames show the UID row, at a bright scene's
    # contrast by default
    frame = np.full((720, 1280, 3), 90, np.uint8)
    frame[18:72, 30:84], frame[50:100, 600:1280] = duck, row
    for name in account.HUD_ELEMENTS:  # the HUD's pixels the account read requires (account.hud_hidden)
        template, mask, _tint = walk_hud.load(name)
        x0, y0, x1, y1 = walk_hud.window(name)
        frame[y0:y1, x0:x1][mask] = template[mask].astype(np.uint8)
    cv2.circle(frame, (round(CENTER[0]), round(CENTER[1])), 6, (255, 255, 0), -1)  # the minimap's chevron
    frame[680:720, 0:240] = background
    cv2.putText(frame, text, (1, 713), cv2.FONT_HERSHEY_SIMPLEX, scale, (ink, ink, ink), 1, cv2.LINE_AA)
    return frame

frames = {"bright": hud("UID 123456789"), "dark": hud("UID 123456789", background=90, ink=230),
          "ten digits": hud("UID 123456789" + "0"), "ten at the edge": hud("UID 123456789" + "0", 0.44),
          "blank": hud(""), "with the ping": hud("UID 123456789")}
cv2.putText(frames["with the ping"], "46ms", (140, 713), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (211, 211, 211), 1,
            cv2.LINE_AA)
current, results = {}, {}

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-account-test"
    def screencap(self): return current["frame"]
    def refuse(self, *args): return False
    start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = refuse
    click_key = input_text = key_down = key_up = refuse

class Judge(CustomAction):
    def run(self, context, argv):
        shot = context.tasker.controller.post_screencap().wait().get()
        def recognize(node, override=None, image=None):
            return context.run_recognition(node, shot if image is None else image,
                                           {node: override} if override else None)
        out = {"uid": account.read_uid(actions.read_screen(recognize), recognize, shot)[0],
               "hidden": list(account.hud_hidden(shot)),
               "veto": bool(account.full_frame_veto(recognize(move.SCREEN_TEXT)))}
        for scale in account.SCALES:
            digits, reason = account.read_slot(shot, recognize, scale)
            out[str(scale)], out["edge " + str(scale)] = digits, "UID" in reason and "右边" in reason
        results[current["name"]] = out
        return CustomAction.RunResult(success=True)

resource = Resource()
resource.use_cpu()
for bundle in (repo / "resource", repo / "resource_android"):
    assert resource.post_bundle(bundle).wait().succeeded, bundle
action = Judge()
assert resource.register_custom_action("judge", action)
controller = Frame()
assert controller.post_connection().wait().succeeded
tasker = Tasker()
assert tasker.bind(resource, controller)
entry = {"Judge": {"recognition": "DirectHit", "action": "Custom", "custom_action": "judge", "next": []}}
for name, image in frames.items():
    current.update(name=name, frame=image)
    tasker.post_task("Judge", entry).wait()
print(json.dumps(results, ensure_ascii=True))
"""


@unittest.skipUnless((ROOT / "maafw").exists(), "needs the MaaFramework runtime in ./maafw")
class FrameworkTests(unittest.TestCase):
    """The slot reader through the real OCR node (both layers) on a rendered slot with the made-up UID."""

    def test_the_enlarged_slot_reads_the_uid_at_both_scales(self):
        if not (ROOT / "resource_android").is_dir():
            # as the other real-framework tests: a Git checkout must have it (fail); an extracted tree without the
            # Android layer skips, saying so, instead of passing without OCR
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            self.skipTest("resource_android/ is not in this tree: the Android OCR layer cannot be loaded")
        env = {**os.environ, "MAAFW_BINARY_PATH": str(ROOT / "maafw")}
        import framework_state  # noqa: E402
        result = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", "-c",
                                 FRAMEWORK_CHECK + framework_state.CHILD, str(ROOT)],
                                capture_output=True, text=True, encoding="utf-8", timeout=300, env=env,
                                cwd=tempfile.gettempdir())
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        outcome = json.loads(result.stdout.strip().splitlines()[-1])
        state = framework_state.describe(result.stderr)
        self.assertEqual({name: value.pop("hidden") for name, value in outcome.items()},
                         {name: [] for name in outcome}, state)  # the drawn HUD passes the pixel gate
        read = {"uid": UID_A, "veto": False, "3": UID_A, "2": UID_A, "edge 3": False, "edge 2": False}
        self.assertEqual(outcome["bright"], read, state)
        self.assertEqual(outcome["dark"], read, state)
        self.assertEqual(outcome["with the ping"], read, state)  # the ping at its place is no continuation
        # ten digits: the crop reads all ten (not UID_DIGITS), the full-frame pass sees the longer row
        self.assertEqual(outcome["ten digits"], {"uid": None, "veto": True, "3": None, "2": None, "edge 3": False,
                                                 "edge 2": False}, state)
        # review round 1: ten digits reaching the crop's edge read as nine at both scales; the edge refuses each
        # scale and the full-frame pass vetoes the frame
        self.assertEqual(outcome["ten at the edge"], {"uid": None, "veto": True, "3": None, "2": None,
                                                      "edge 3": True, "edge 2": True}, state)
        self.assertEqual(outcome["blank"], {"uid": None, "veto": False, "3": None, "2": None, "edge 3": False,
                                            "edge 2": False}, state)

if __name__ == "__main__":
    unittest.main()
