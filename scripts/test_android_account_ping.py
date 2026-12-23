"""The account read's full-frame veto and the ping read with its icon (agent/android/account.py, risk 733):
python scripts/test_android_account_ping.py

On dark ground (the beach at night, 2026-12-14) the full-frame pass read the ping's wifi icon as a leading "@", and the
veto took the ping's line for digits continuing the UID row past the slot: the account could not be told. Only that
form is allowed now, at the ping's place, beside exactly one UID row read on its own and apart from it by a gap; all
else refuses as before. Constructed OCR rows only, with the documented fake UID and made-up pings."""
from __future__ import annotations

import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))
sys.path.insert(0, str(ROOT / "agent"))

import numpy as np  # noqa: E402

from android import account, pages  # noqa: E402
from android.actions import Screen  # noqa: E402
from android.walk_text import SCREEN_TEXT  # noqa: E402

UID_A = "123456789"  # the documented fake UID (scripts/check_uid_literals.py)
HUD = Screen("hud", {"duck": [30, 18, 54, 54]})
UID_ROW = (f"UID {UID_A}", [2, 701, 86, 15])  # where the night frames read it (x 2-88)
NIGHT_PING = ("@46ms", [120, 697, 50, 20])  # where they read the ping with its icon (x 120-170)
SLOT_BOX = {3: [9, 30, 253, 40], 2: [5, 20, 170, 27]}
OTHER = (("商城", [638, 62, 38, 22]), ("登上鸣鸣列车", [110, 235, 120, 25]))
LONGER = "全画面文字里左下角 UID 那一行越过了截取范围还有数字（UID 可能更长），认不出是哪个账号"
MIXED = "@4lms"  # a letter among the ping's digits: never a digit


class Row:
    def __init__(self, text, box, score=0.99):
        self.text, self.box, self.score = text, list(box), score


class Ocr:
    def __init__(self, rows, hit=True):
        self.hit, self.box = hit, (rows[0].box if rows else None)
        self.filtered_results, self.best_result = rows, (rows[0] if rows else None)
        self.all_results = [Row(r.text, r.box, r.score) for r in rows]


def recognizer(corner):
    """recognize(node, override=None, image=None): the full frame's rows (OTHER + ``corner``), or a clean UID read
    of the enlarged slot."""
    full = Ocr([Row(*row) for row in OTHER + tuple(corner)])

    def recognize(node, override=None, image=None):
        assert node == SCREEN_TEXT, node
        if image is None:
            return full
        scale = {330: 3, 220: 2}[image.shape[1]]
        return Ocr([Row(f"UID {UID_A}", SLOT_BOX[scale])])
    return recognize


def frame():
    return np.zeros((720, 1280, 3), np.uint8)


class PingTests(unittest.TestCase):
    def setUp(self):
        stand_in = patch.object(account, "hud_hidden", return_value=())  # the HUD's pixels pass (blank frames)
        stand_in.start()
        self.addCleanup(stand_in.stop)

    def read(self, *corner):
        return account.read_uid(HUD, recognizer(corner), frame())

    def veto(self, *corner):
        return account.full_frame_veto(recognizer(corner)(SCREEN_TEXT), [])

    def test_the_night_ping_with_its_icon_reads(self):
        self.assertEqual((account.PING_ICON, account.PING_GAP_PX, account.UID_BOX_X1[1]), ("@", 20, 96))
        for text in ("@46ms", "@46m", "@45mm", "@7ms", "@1234ms", "＠46ms", "@46ms "):
            with self.subTest(text=text):
                self.assertEqual(self.read(UID_ROW, (text, NIGHT_PING[1])), (UID_A, ""))
        # the edges of the place and the gap: PING_PLACE (x 110-192, centre y 700-716), PING_GAP_PX right of the UID row
        x1 = account.UID_BOX_X1[1]
        for name, corner in (("the gap exactly", ((f"UID {UID_A}", [0, 701, x1, 15]),
                                                  ("@46ms", [116, 700, 50, 16]))),  # 96 + 20
                             ("the place's right end", (UID_ROW, ("@46ms", [142, 700, 50, 16]))),
                             ("the place's top", (UID_ROW, ("@46ms", [120, 692, 50, 16]))),
                             ("the place's bottom", (UID_ROW, ("@46ms", [120, 708, 50, 16]))),
                             ("a glyph row apart on its left", (UID_ROW, ("口", [92, 701, 8, 15], 0.4), NIGHT_PING)),
                             ("a glyph row on its right", (UID_ROW, NIGHT_PING, ("口", [175, 701, 8, 15], 0.4)))):
            with self.subTest(name):
                self.assertEqual(self.veto(*corner), "")

    def test_without_a_uid_row_read_on_its_own_it_refuses(self):
        for name, corner in (("no uid row", (NIGHT_PING,)),
                             ("the uid row cut short", ((f"UID {UID_A[:8]}", [2, 701, 78, 15]), NIGHT_PING)),
                             ("the uid row longer", ((f"UID {UID_A}0", [2, 701, 94, 15]), NIGHT_PING)),
                             ("the uid row out of place", ((f"UID {UID_A}", [12, 701, 82, 15]), NIGHT_PING)),
                             ("the uid row on another line", ((f"UID {UID_A}", [2, 660, 86, 15]), NIGHT_PING)),
                             ("two uid rows", (UID_ROW, (f"UID {UID_A}", [0, 703, 87, 14]), NIGHT_PING))):
            with self.subTest(name):  # (the longer row is refused for its length first)
                self.assertTrue(self.veto(*corner).startswith("全画面文字里左下角 UID 那一行"), name)
                self.assertIsNone(self.read(*corner)[0])

    def test_another_form_refuses(self):
        for text in ("@12345ms", "@46", "@46s", MIXED, "@@46ms", "©46ms", "令46ms", "@46ms7", "@4 6ms",
                     "46@ms", f"@{UID_A}ms"):
            with self.subTest(text=text):
                self.assertTrue(self.veto(UID_ROW, (text, NIGHT_PING[1])), text)

    def test_another_place_or_no_gap_refuses(self):
        x1 = account.UID_BOX_X1[1]
        for name, corner in (("starting inside the slot", (UID_ROW, ("@46ms", [109, 700, 50, 16]))),  # gap 21
                             ("past the place's right end", (UID_ROW, ("@46ms", [120, 700, 73, 16]))),
                             ("above the place", (UID_ROW, ("@46ms", [118, 692, 50, 14]))),
                             ("below the place", (UID_ROW, ("@46ms", [118, 710, 50, 14]))),
                             ("one pixel short of the gap", ((f"UID {UID_A}", [0, 701, x1, 15]),
                                                             ("@46ms", [115, 700, 50, 16]))),
                             ("a glyph row touching it", (UID_ROW, ("口", [104, 701, 8, 15], 0.4), NIGHT_PING)),
                             ("merged with the uid", ((f"UID {UID_A} @46ms", [2, 697, 168, 20]),))):
            with self.subTest(name):
                self.assertEqual(self.veto(*corner), LONGER)

    def test_another_digit_row_on_the_line_refuses(self):
        for name, extra in (("a second icon ping", ("@47ms", [150, 700, 40, 16])),
                            ("the plain ping beside it", ("46ms", [150, 700, 34, 16])),
                            ("a digit right of it", ("7", [180, 701, 8, 15], 0.3)),
                            ("a digit apart inside the slot", ("5", [60, 720 - 19, 8, 15], 0.3))):
            with self.subTest(name):
                second = (("@46ms", [110, 700, 30, 16]),) if name == "a second icon ping" else (NIGHT_PING,)
                self.assertTrue(self.veto(UID_ROW, *second, extra))
        # under the node's threshold too (all_results only)
        result = recognizer((UID_ROW, NIGHT_PING))(SCREEN_TEXT)
        result.all_results.append(Row("7", [180, 701, 8, 15], 0.1))
        self.assertEqual(account.full_frame_veto(result, []), LONGER)

    def test_the_day_path_is_unchanged(self):
        # without the icon form nothing reaches the new rule's allowance: the same verdicts with it disabled
        corners = ((UID_ROW,), (UID_ROW, ("46ms", [120, 697, 50, 20])), (UID_ROW, ("46ms", [138, 700, 31, 16])),
                   (UID_ROW, ("23Gms", [120, 700, 56, 17])), (UID_ROW, ("7", [118, 702, 8, 12], 0.5)),
                   ((f"UID {UID_A}0", [0, 697, 120, 17]),), (UID_ROW, ("c", [122, 701, 16, 11], 0.3),
                                                             ("46ms", [133, 698, 37, 19])))
        for corner in corners:
            with self.subTest(corner=len(corner)):
                today = self.veto(*corner)
                with patch.object(account, "_icon_ping", return_value=None):
                    self.assertEqual(self.veto(*corner), today)

    def test_the_full_frame_uid_beside_it_must_equal_the_slots_read(self):
        # GPT r1 must-fix: the full-frame UID row's digits were not compared with the slot's read
        other = UID_A[::-1]
        self.assertEqual(self.read((f"UID {other}", UID_ROW[1]), NIGHT_PING),
                         (None, "全画面文字里左下角 UID 那一行和放大读到的不一样，认不出是哪个账号"))
        self.assertEqual(self.read(UID_ROW, NIGHT_PING), (UID_A, ""))
        # without a list to report it in, the icon form is not allowed (fail closed)
        self.assertEqual(account.full_frame_veto(recognizer((UID_ROW, NIGHT_PING))(SCREEN_TEXT)), LONGER)
        uids = []
        self.assertEqual(account.full_frame_veto(recognizer((UID_ROW, NIGHT_PING))(SCREEN_TEXT), uids), "")
        self.assertEqual(uids, [UID_A])
        uids = []  # the day path reports nothing (the plain ping)
        self.assertEqual(account.full_frame_veto(recognizer((UID_ROW, ("46ms", [120, 697, 50, 20])))(SCREEN_TEXT),
                                                 uids), "")
        self.assertEqual(uids, [])

    def test_an_icon_ping_at_its_place_failing_the_rule_refuses_wherever_it_starts(self):
        # GPT r2 must-fix: past the old adjacency bound (x0 > 122) a rejected icon ping was not vetoed, so the
        # full-frame UID row beside it was never compared with the slot's read
        other = (f"UID {UID_A[::-1]}", UID_ROW[1])
        result = recognizer((other, ("@46ms", [123, 697, 50, 20])))(SCREEN_TEXT)
        result.all_results.append(result.all_results[-1])  # the ping object listed twice: the rule rejects it
        self.assertEqual(account.full_frame_veto(result, []), LONGER)
        self.assertEqual(self.veto(UID_ROW, ("@46ms", [140, 697, 50, 20]), ("7", [100, 701, 8, 15], 0.3)), LONGER)
        self.assertEqual(account.full_frame_veto(recognizer((UID_ROW, ("@46ms", [140, 697, 50, 20])))(SCREEN_TEXT)),
                         LONGER)  # (no list given: never allowed)
        # GPT r2 should-fix: a malformed box elsewhere no longer raises on the day path
        result = recognizer((UID_ROW, ("7", [118, 702, 8, 12], 0.5)))(SCREEN_TEXT)
        result.all_results.append(Row("口", [1, 1]))
        self.assertEqual(account.full_frame_veto(result, []), LONGER)

    def test_malformed_or_repeated_rows_refuse(self):
        # GPT r1 should-fix: a row without a usable box, the ping listed twice (one object), a box of no width
        for name, change in (("a digit without a box", lambda r: r.all_results.append(Row("0", [104, 701, 15, 15]))
                              or setattr(r.all_results[-1], "box", [104, 701, None, 15])),
                             ("the ping object twice", lambda r: r.all_results.append(r.all_results[-1])),
                             ("the ping with no width", lambda r: [setattr(x, "box", [120, 697, 0, 20])
                                                                    for x in r.all_results + r.filtered_results
                                                                    if x.text == "@46ms"]),
                             ("a row with no height", lambda r: r.all_results.append(Row("口", [92, 701, 8, 0]))),
                             ("a row with a short box", lambda r: r.all_results.append(Row("口", [92, 701])))):
            with self.subTest(name):
                result = recognizer((UID_ROW, NIGHT_PING))(SCREEN_TEXT)
                change(result)
                self.assertTrue(account.full_frame_veto(result, []), name)

    def test_a_frame_with_the_mixed_form_is_skipped_and_two_clean_reads_still_bind(self):
        def identify(corners):
            checks = Mock(return_value=True)
            rt = SimpleNamespace(stopped=False, logs=[], pause=Mock(return_value=True), _frame_still_valid=checks)
            rt.log = rt.logs.append
            shots = [(HUD, frame(), recognizer(corner)) for corner in corners]
            with patch.object(pages, "screen_now", side_effect=shots):
                try:
                    return account.identify(rt), None, rt
                except account.Unidentified as error:
                    return None, error, rt
        night, mixed = (UID_ROW, NIGHT_PING), (UID_ROW, (MIXED, NIGHT_PING[1]))
        binding, error, _rt = identify([mixed, night, night])
        self.assertIsNone(error)
        self.assertEqual(binding.key, account.account_key(UID_A))
        binding, error, rt = identify([mixed] * account.CAPTURES)
        self.assertIsNone(binding)
        self.assertEqual(str(error), LONGER)
        for text in (str(error), account.refusal(error), *rt.logs):
            self.assertNotIn(UID_A[:6], text)


if __name__ == "__main__":
    unittest.main()
