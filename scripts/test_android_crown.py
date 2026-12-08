"""Android 奇迹之冠巅峰赛 task, agent/android/crown.py (the parts written before the survey): python scripts/test_android_crown.py

The calendar rows are the OCR rows of the game 3.0.1 奇想日历 frame of 2026-12-06 17:34 (the 奇迹之冠 card); the crown
nodes answer from rows through their own ROI and pattern in resource_android/pipeline/android_crown.json. The crown
pages were never seen on the phone: their rows here are placed where upstream's PC nodes read them.
"""
from __future__ import annotations

import json
import os
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

from android import actions, crown, pages  # noqa: E402
from android.actions import Screen  # noqa: E402

LAYER = ROOT / "resource_android"
NODES = json.loads((LAYER / "pipeline/android_crown.json").read_text(encoding="utf-8")) if LAYER.is_dir() else {}


def setUpModule():
    if not LAYER.is_dir():
        if (ROOT / ".git").exists():
            raise AssertionError("resource_android/ is missing from the checkout")
        raise unittest.SkipTest("no resource_android/ (the release source archive)")


CAL_ROWS = [("奇想日历", [90, 21, 114, 37]), ("每日灵感", [281, 93, 121, 38]), ("朝夕心愿", [190, 366, 92, 29]),
            ("巅峰赛9天11小时后刷新", [598, 375, 244, 30]), ("202/350", [601, 96, 104, 28]),
            ("12:19:41后全部恢复", [601, 193, 204, 26]), ("幻境挑战", [601, 225, 120, 33]), ("奇迹之冠", [602, 410, 118, 33]),
            ("30日", [610, 459, 67, 24]), ("每日幻境", [890, 115, 91, 27]), ("每周幻境", [890, 176, 91, 27]),
            ("搭配赛", [890, 292, 71, 29]), ("巅峰赛", [890, 334, 71, 28]), ("争锋赛", [892, 373, 69, 28]),
            ("24/24", [1064, 337, 88, 28]), ("131/135", [1098, 296, 104, 24]), ("3/3", [1110, 180, 40, 25]),
            ("米 0/70", [1114, 374, 91, 29]), ("0/40", [1124, 484, 82, 33])]
MENU_CROWN = [461, 349, 85, 22]
MENU_ROWS = [("美鸭梨", [92, 23, 85, 33]), ("商城", [114, 187, 47, 26]), ("共鸣", [114, 346, 47, 27]),
             ("搭配势力", [338, 348, 86, 23]), ("奇迹之冠", MENU_CROWN), ("星绘图册", [462, 187, 82, 24]),
             ("美鸭梨挖掘", [572, 349, 104, 22])]
MATCH = [230, 410, 200, 30]  # inside upstream MatchOpen's roi [180,380,340,100]
MODE_ROWS = [("奇迹之冠", [92, 23, 112, 34]), ("奇迹之冠搭配赛", MATCH), ("奇迹之冠争锋赛", [880, 240, 200, 30])]


def row(text, box):
    return SimpleNamespace(text=text, box=list(box))


def result(rows):
    rows = list(rows)
    if not rows:
        return SimpleNamespace(hit=False, box=None, best_result=None, filtered_results=[], all_results=[])
    return SimpleNamespace(hit=True, box=rows[0].box, best_result=rows[0], filtered_results=rows, all_results=rows)


def inside(box, roi):
    return roi[0] <= box[0] and roi[1] <= box[1] and box[0] + box[2] <= roi[0] + roi[2] \
        and box[1] + box[3] <= roi[1] + roi[3]


def recognizer(rows, node_rows=None):
    """recognize(node, override) over ``rows``: the generic text OCR by its roi, a crown node by its own roi and
    expected (over ``node_rows`` when given: the node's own OCR reading differently), anything else (the reward
    layer's nodes, ...) a miss."""
    def recognize(node, override=None):
        if node == actions.EXPOSED_TEXT:
            roi = (override or {}).get("roi", [0, 0, 1280, 720])
            return result(row(t, b) for t, b in rows if inside(b, roi))
        spec = NODES.get(node)
        if spec is None:
            return result([])
        return result(row(t, b) for t, b in (rows if node_rows is None else node_rows)
                      if inside(b, spec["roi"]) and re.search(spec["expected"], re.sub(r"\s", "", t)))
    return recognize


def page(title):
    return Screen("page", {"back": [37, 22, 40, 40]}, title=title)


class ProgressTests(unittest.TestCase):
    def test_the_saved_calendar_reads_24_of_24(self):
        self.assertEqual(crown.read_progress(page("奇想日历"), recognizer(CAL_ROWS)), (24, 24))

    def test_a_star_attached_by_ocr_and_other_counts(self):
        for text, expected in (("*21/24", (21, 24)), ("0/24", (0, 24)), ("25/24", None), ("12/30", None)):
            with self.subTest(text=text):
                rows = [r if r[0] != "24/24" else (text, r[1]) for r in CAL_ROWS]
                self.assertEqual(crown.read_progress(page("奇想日历"), recognizer(rows)), expected)

    def test_not_read_when_off_the_row_doubled_or_not_the_calendar(self):
        moved = [r if r[0] != "24/24" else (r[0], [1064, 300, 88, 28]) for r in CAL_ROWS]  # the 搭配赛 row's height
        cases = {
            "the stars on another row": (page("奇想日历"), moved),
            "a second stars row on the label's": (page("奇想日历"), CAL_ROWS + [("12/24", [1010, 335, 60, 28])]),
            "the label not read": (page("奇想日历"), [r for r in CAL_ROWS if r[0] != "巅峰赛"]),
            "two labels": (page("奇想日历"), CAL_ROWS + [("巅峰赛", [300, 600, 71, 28])]),
            "another page": (page("每日灵感"), CAL_ROWS),
            "the stars left of the stars column": (page("奇想日历"), [r if r[0] != "24/24" else (r[0], [970, 337, 88, 28])
                                                                   for r in CAL_ROWS]),
        }
        for name, (screen, rows) in cases.items():
            with self.subTest(case=name):
                self.assertIsNone(crown.read_progress(screen, recognizer(rows)))

    def test_locked_only_without_the_rows(self):
        card = [r for r in CAL_ROWS if r[0] not in ("搭配赛", "巅峰赛", "争锋赛", "24/24", "131/135", "米 0/70")]
        locked = card + [("尚未解锁", [800, 330, 100, 28])]
        self.assertEqual(crown.read_progress(page("奇想日历"), recognizer(locked)), "locked")
        # 争锋赛 alone locked on an unlocked card: not locked (the 巅峰赛 row reads)
        self.assertEqual(crown.read_progress(page("奇想日历"), recognizer(CAL_ROWS + [("尚未解锁", [1100, 374, 90, 28])])),
                         (24, 24))
        # the rows unread and 尚未解锁 next to a 搭配赛 row: not taken as locked
        self.assertIsNone(crown.read_progress(page("奇想日历"), recognizer(
            locked + [("搭配赛", [890, 292, 71, 29])])))


class LabelGuardTests(unittest.TestCase):
    def accept(self, node, rows):
        return crown.label_guard(node)(None, recognizer(rows))

    def test_menu_entry_clear_and_refused(self):
        self.assertTrue(self.accept(crown.MENU_CROWN, MENU_ROWS))
        with self.assertRaises(pages.GuardRefusal):
            self.accept(crown.MENU_CROWN, MENU_ROWS + [("前往", [461, 380, 60, 24])])
        self.assertFalse(self.accept(crown.MENU_CROWN, MENU_ROWS + [("确认", [600, 500, 80, 30])]))
        self.assertFalse(self.accept(crown.MENU_CROWN, MENU_ROWS + [("巅峰赛速报", [560, 170, 160, 40])]))
        self.assertFalse(self.accept(crown.MENU_CROWN, [r for r in MENU_ROWS if r[0] != "奇迹之冠"]))
        # the node's own read hits, the whole-frame read merged the label with its neighbour: not its own row
        merged = [r for r in MENU_ROWS if r[0] not in ("奇迹之冠", "搭配势力")] + [("搭配势力奇迹之冠", [338, 348, 208, 23])]
        self.assertFalse(crown.label_guard(crown.MENU_CROWN)(None, recognizer(merged, MENU_ROWS)))

    def test_match_guarded_around_the_point_above_it(self):
        point = crown.match_aim(None, None, MATCH)
        self.assertEqual(point, (MATCH[0] + (MATCH[2] - 1) // 2, MATCH[1] - crown.MATCH_RISE))
        self.assertTrue(self.accept(crown.MATCH_LABEL, MODE_ROWS))
        # 开始挑战 within the margin of the point above, far (> margin) from the label itself
        near_point = [point[0] + 10, point[1] - 20, 110, 30]
        self.assertGreater(MATCH[1] - (near_point[1] + near_point[3]), pages.FORBIDDEN_MARGIN)
        with self.assertRaises(pages.GuardRefusal):
            self.accept(crown.MATCH_LABEL, MODE_ROWS + [("开始挑战", near_point)])

    def test_awards_entry_refused_by_the_exchange_beside_it(self):
        award = [60, 580, 80, 24]
        rows = [("奇迹之冠巅峰赛", [92, 23, 200, 34]), ("赛事嘉奖", award), ("晶石兑换", [60, 480, 80, 24])]
        self.assertTrue(self.accept(crown.AWARD_ENTRY, rows))
        with self.assertRaises(pages.GuardRefusal):
            self.accept(crown.AWARD_ENTRY, rows[:2] + [("晶石兑换", [60, 545, 80, 24])])
        with self.assertRaises(pages.GuardRefusal):
            self.accept(crown.AWARD_ENTRY, rows + [("领取奖励", [150, 580, 100, 30])])

    def test_award_list_needs_its_title_in_the_top_band(self):
        self.assertTrue(crown.award_list(page("奇迹之冠巅峰赛"), recognizer([("赛事嘉奖", [520, 60, 200, 40])])))
        self.assertTrue(crown.award_list(page("x"), recognizer([("献予胜者的嘉奖", [480, 150, 300, 40])])))
        self.assertFalse(crown.award_list(page("x"), recognizer([("赛事嘉奖", [60, 580, 80, 24])])))
        self.assertFalse(crown.award_list(page("x"), recognizer([("赛事嘉奖", [520, 60, 200, 40]),
                                                                ("巅峰赛速报", [560, 170, 160, 40])])))

    def test_claims_are_not_written_before_the_fit(self):
        self.assertFalse(crown.REPORT_FITTED)
        self.assertFalse(crown.CLAIM_FITTED)
        self.assertEqual(set(NODES), set(crown.NODES))


if __name__ == "__main__":
    unittest.main()
