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


def recognizer(rows, node_rows=None, hits=None, nodes=None):
    """recognize(node, override) over ``rows``: the generic text OCR by its roi, a crown node by its own roi and
    expected (over ``node_rows`` when given: the node's own OCR reading differently), anything else (the reward
    layer's nodes, ...) a miss."""
    def recognize(node, override=None):
        if node == actions.EXPOSED_TEXT:
            roi = (override or {}).get("roi", [0, 0, 1280, 720])
            return result(row(t, b) for t, b in rows if inside(b, roi))
        if nodes and node in nodes:
            return nodes[node]
        if hits is not None and node in hits:
            return result([row("", hits[node])]) if hits[node] else result([])
        spec = NODES.get(node)
        if spec is None or "expected" not in spec:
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

    def test_one_value_read_twice_is_one_reading(self):
        """Risk 720 (12-12, every calendar frame after the first two): the row read 「*24/24」 in one rect and
        「24/24」 in the other is one reading; two different values on the row still refuse."""
        self.assertEqual(crown.read_progress(page("奇想日历"), recognizer(
            CAL_ROWS + [("*24/24", [1060, 337, 92, 29])])), (24, 24))
        self.assertIsNone(crown.read_progress(page("奇想日历"), recognizer(
            CAL_ROWS + [("*23/24", [1060, 337, 92, 29])])))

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

    def test_award_list_needs_its_title_in_the_top_band(self):
        self.assertTrue(crown.award_list(page("奇迹之冠巅峰赛"), recognizer([("赛事嘉奖", [520, 60, 200, 40])])))
        self.assertTrue(crown.award_list(page("x"), recognizer([("献予胜者的嘉奖", [480, 150, 300, 40])])))
        self.assertFalse(crown.award_list(page("x"), recognizer([("赛事嘉奖", [60, 580, 80, 24])])))
        self.assertFalse(crown.award_list(page("x"), recognizer([("赛事嘉奖", [520, 60, 200, 40]),
                                                                ("巅峰赛速报", [560, 170, 160, 40])])))

    def test_the_nodes_are_the_pipeline_file(self):
        self.assertEqual(set(NODES), set(crown.NODES))


TAB, ICON = [29, 444, 60, 60], [1187, 581, 40, 40]
SUMMIT_ROWS = [("奇迹之冠", [90, 24, 112, 33]), ("西西亚·奇迹之冠巅峰赛i", [216, 78, 313, 29]),
               ("6天05时02分31秒", [216, 126, 166, 24]), ("场地效果", [248, 163, 78, 24]), ("第7场", [341, 263, 55, 26]),
               ("第8场", [730, 290, 54, 25]), ("晶石兑换", [1160, 523, 96, 29]), ("赛事嘉奖", [1157, 632, 97, 28]),
               ("24/24", [1178, 660, 57, 23])]
MATCH_ROWS = [("奇迹之冠", [90, 24, 112, 33]), ("西西亚·奇迹之冠搭配赛", [217, 78, 313, 29]),
              ("晶石兑换", [1160, 523, 96, 29]), ("赛事嘉奖", [1157, 632, 97, 28]), ("41/45", [1178, 660, 57, 23])]
LIST_ROWS = [("献予胜者的嘉奖", [522, 143, 182, 33]), ("米24/24", [909, 147, 97, 29]), ("3", [304, 226, 34, 33]),
             ("120", [594, 263, 28, 16]), ("6", [312, 337, 25, 29])]


def unknown():
    return Screen("unknown", reason="认不出当前画面（既不是大世界也不是带返回箭头的页面）")


class PageTests(unittest.TestCase):
    def test_the_summit_page_by_itself(self):
        r = recognizer(SUMMIT_ROWS, hits={crown.AWARD_ICON: ICON, crown.SUMMIT_TAB: None})
        self.assertTrue(crown.summit_page(page("奇迹之冠"), r))
        self.assertFalse(crown.match_page(page("奇迹之冠"), r))
        cases = {
            "another title": (page("奇迹之冠巅峰赛"), SUMMIT_ROWS, ICON),
            "the 搭配赛 subtitle": (page("奇迹之冠"), [x for x in SUMMIT_ROWS if "巅峰赛" not in x[0]]
                                  + [("西西亚·奇迹之冠搭配赛", [217, 78, 313, 29])], ICON),
            "no door": (page("奇迹之冠"), [x for x in SUMMIT_ROWS if not x[0].startswith("第")], ICON),
            "no icon": (page("奇迹之冠"), SUMMIT_ROWS, None),
            "the caption not under the icon": (page("奇迹之冠"), [x if x[0] != "赛事嘉奖" else (x[0], [1157, 700, 97, 20])
                                                                for x in SUMMIT_ROWS], ICON),
            "a 速报 row": (page("奇迹之冠"), SUMMIT_ROWS + [("巅峰赛速报", [560, 170, 160, 40])], ICON),
            "the subtitle out of its band": (page("奇迹之冠"), [x if "巅峰赛" not in x[0] else (x[0], [216, 200, 313, 29])
                                                              for x in SUMMIT_ROWS], ICON),
        }
        for name, (screen, rows, icon) in cases.items():
            with self.subTest(name):
                self.assertFalse(crown.summit_page(screen, recognizer(rows, hits={crown.AWARD_ICON: icon})))

    def test_the_match_page_by_its_subtitle_and_tab(self):
        self.assertTrue(crown.match_page(page("奇迹之冠"), recognizer(MATCH_ROWS, hits={crown.SUMMIT_TAB: TAB})))
        self.assertFalse(crown.match_page(page("奇迹之冠"), recognizer(MATCH_ROWS, hits={crown.SUMMIT_TAB: None})))
        self.assertFalse(crown.match_page(page("奇迹之冠"), recognizer(SUMMIT_ROWS, hits={crown.SUMMIT_TAB: TAB})))

    def test_the_icon_tapped_at_its_centre_guarded_there(self):
        r = recognizer(SUMMIT_ROWS, hits={crown.AWARD_ICON: ICON})
        self.assertTrue(crown.icon_accept(None, r))
        self.assertEqual(crown.icon_aim(None, None, ICON), (1206, 600))
        with self.assertRaises(pages.GuardRefusal):  # a 领取奖励 next to the point
            crown.icon_accept(None, recognizer(SUMMIT_ROWS + [("领取奖励", [1150, 610, 80, 20])],
                                               hits={crown.AWARD_ICON: ICON}))
        self.assertFalse(crown.icon_accept(None, recognizer([x for x in SUMMIT_ROWS if x[0] != "赛事嘉奖"],
                                                            hits={crown.AWARD_ICON: ICON})))
        self.assertFalse(crown.icon_accept(None, recognizer(SUMMIT_ROWS + [("确认", [600, 500, 80, 30])],
                                                            hits={crown.AWARD_ICON: ICON})))
        self.assertFalse(crown.icon_accept(None, recognizer(MATCH_ROWS, hits={crown.AWARD_ICON: ICON})))  # 搭配赛's

    def test_the_tab_guarded_around_its_icon(self):
        self.assertTrue(crown.tab_accept(None, recognizer(MATCH_ROWS, hits={crown.SUMMIT_TAB: TAB})))
        with self.assertRaises(pages.GuardRefusal):
            crown.tab_accept(None, recognizer(MATCH_ROWS + [("开始挑战", [100, 450, 100, 30])],
                                              hits={crown.SUMMIT_TAB: TAB}))
        self.assertFalse(crown.tab_accept(None, recognizer(MATCH_ROWS, hits={crown.SUMMIT_TAB: None})))

    def test_the_list_in_place(self):
        self.assertTrue(crown.list_in_place(unknown(), recognizer(LIST_ROWS)))
        moved = [x if x[0] != "献予胜者的嘉奖" else (x[0], [522, 200, 182, 33]) for x in LIST_ROWS]
        for name, screen, rows in (("a page", page("奇迹之冠"), LIST_ROWS), ("the title moved", unknown(), moved),
                                   ("a dialog button", unknown(), LIST_ROWS + [("确定", [600, 500, 80, 30])]),
                                   ("a 速报", unknown(), LIST_ROWS + [("巅峰赛速报", [560, 300, 160, 40])])):
            with self.subTest(name):
                self.assertFalse(crown.list_in_place(screen, recognizer(rows)))
        dup = {actions.DUPLICATE_LOGIN: None}
        self.assertFalse(crown.list_in_place(unknown(), recognizer(LIST_ROWS, nodes=dup)))


def list_frame(states):
    """A 1280x720 frame with each ROW_BANDS row drawn "ticked" (bright pixels in the tick column), "lit" (upstream's
    gift glyph pasted white on pink in the gift column) or "blank"."""
    import cv2
    import numpy as np
    frame = np.full((720, 1280, 3), (120, 110, 60), np.uint8)
    glyph = cv2.imread(str(ROOT / "resource" / "image" / crown.GIFT_TEMPLATE))
    for (top, height), state in zip(crown.ROW_BANDS, states):
        if state == "ticked":
            frame[top + 8:top + 16, 890:920] = 250
        elif state == "lit":
            frame[top:top + height, 820:880] = (180, 120, 250)
            frame[top + 2:top + 2 + glyph.shape[0], 835:835 + glyph.shape[1]] = glyph
    return frame


class RowTests(unittest.TestCase):
    def test_ticked_lit_and_unknown_rows(self):
        self.assertEqual(crown.row_states(list_frame(["ticked"] * 3)), ["ticked"] * 3)
        states = crown.row_states(list_frame(["lit", "ticked", "ticked"]))
        self.assertEqual(states[0][0], "lit")
        self.assertEqual(states[1:], ["ticked", "ticked"])
        self.assertIsNone(crown.row_states(list_frame(["blank", "ticked", "ticked"]))[0])

    def test_a_row_both_ticked_and_lit_is_unknown(self):
        frame = list_frame(["lit", "ticked", "ticked"])
        top = crown.ROW_BANDS[0][0]
        frame[top + 20:top + 30, 930:960] = 250
        self.assertIsNone(crown.row_states(frame)[0])


class AwardsTests(unittest.TestCase):
    def run_awards(self, reads, claims=None):
        from unittest.mock import Mock, patch
        rt = SimpleNamespace(stopped=False, logs=[], log=lambda text, **_k: rt.logs.append(text))
        claim = Mock(side_effect=claims or (lambda *_a: ("list",)))
        with patch.object(crown, "read_rows", side_effect=[(states, "frame") for states in reads]), \
                patch.object(crown, "claim_row", claim), patch.object(crown, "CrownRecord"):
            return crown.awards(rt, told=object()), claim

    def test_all_ticked_claims_nothing(self):
        claimed, claim = self.run_awards([["ticked"] * 3])
        self.assertEqual(claimed, 0)
        claim.assert_not_called()

    def test_a_lit_row_is_claimed_once_then_read_again(self):
        claimed, claim = self.run_awards([[("lit", (850, 245)), "ticked", "ticked"], ["ticked"] * 3])
        self.assertEqual(claimed, 1)
        self.assertEqual(claim.call_args.args[2], (850, 245))

    def test_an_unknown_row_stops_with_nothing_tapped(self):
        from android import realm
        for states in ([None, "ticked", "ticked"], [("lit", (850, 245)), None, "ticked"]):
            with self.subTest(states):
                with self.assertRaises(realm.Stop):
                    self.run_awards([states])

    def test_claims_are_bounded(self):
        from android import realm
        lit = [("lit", (850, 245)), "ticked", "ticked"]
        with self.assertRaises(realm.Stop):
            self.run_awards([lit] * (crown.MAX_CLAIMS + 1))


class AwardLayerTests(unittest.TestCase):
    """Risk 729 (lead 128, review claim 28): a row's claim whose 「恭喜获得」 layer never shows (the list stays, the row
    still lit: the tap not taken, or not yet) stops with AWARD_UNSEEN after one tap, the record (AWARD_KEY) kept, and
    the kept record refuses the next run's claim (upstream's claim_awards requires the reward popup after each claim).
    The real awards, claim_row, _claim, _close_reward and CrownRecord; the taps and the frames scripted."""

    def awards(self, root, layer, reads, late=0, answers=None):
        import itertools
        from unittest.mock import patch
        import numpy as np
        from android import account, mailbox, realm
        taps, miss = [], SimpleNamespace(hit=False, box=None, best_result=None, filtered_results=[])
        rt = SimpleNamespace(stopped=False, logs=[], log=lambda text, **_k: rt.logs.append(text),
                             _frame_still_valid=lambda f: True, pause=lambda s: True)
        told = account.Binding("0123456789abcdef", np.zeros((1, 1, 3), np.uint8))
        error = result = None
        shown = itertools.count()  # frames shown since the start: the layer only from frame ``late`` on
        def tap(rt_, what, *_args, **_kwargs):
            taps.append(what)
            return True
        with patch.object(crown, "data_root", return_value=root), \
                patch.object(account.Binding, "valid", return_value=True), \
                patch.object(crown, "read_rows", side_effect=[(states, "list") for states in reads]), \
                patch.object(pages, "tap_on_layer", side_effect=tap), \
                patch.object(crown, "sent_inputs", side_effect=lambda: len(taps)), \
                patch.object(pages, "screen_now", return_value=(Screen("unknown"), "list", lambda *a: miss)), \
                patch.object(crown, "list_in_place", return_value=True), \
                patch.object(crown, "report_target", return_value=None), \
                patch.object(mailbox, "is_claim_layer", side_effect=lambda s, r: layer and len(taps) == 1 and (
                             next(shown) >= late if answers is None else next(answers))), \
                patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
            try:
                result = crown.awards(rt, told)
            except (pages.PageMismatch, realm.Stop) as caught:
                error = caught
            kept = crown.CrownRecord(root, told).keys()
        return taps, kept, error, result

    def test_a_claim_without_its_reward_layer_stops_keeps_the_record_and_is_not_repeated(self):
        import tempfile
        from android import realm
        lit = [("lit", (850, 245)), "ticked", "ticked"]
        with tempfile.TemporaryDirectory() as tmp:
            taps, kept, error, _result = self.awards(Path(tmp), False, [lit] * (crown.MAX_CLAIMS + 1))
            self.assertEqual(taps, ["赛事嘉奖列表（领取一行）"])  # the real tree tapped that row MAX_CLAIMS times
            self.assertIn(crown.AWARD_KEY, kept)
            self.assertIsInstance(error, realm.Stop)
            self.assertEqual(str(error), crown.AWARD_UNSEEN)
            self.assertEqual(error.frames, ["list"])
            # The next run: the row still lit, the kept record refuses its claim; nothing tapped.
            taps, kept, error, _result = self.awards(Path(tmp), True, [lit])
            self.assertEqual(taps, [])
            self.assertIn("之前点过一次赛事嘉奖的领取按钮", str(error))
            self.assertIn(crown.AWARD_KEY, kept)

    def test_a_claim_with_its_reward_layer_is_tapped_once_and_its_record_cleared(self):
        """The ordinary path as before: the layer within the wait, closed, the list back, the record cleared."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            taps, kept, error, result = self.awards(Path(tmp), True, [[("lit", (850, 245)), "ticked", "ticked"],
                                                                        ["ticked"] * 3])
        self.assertIsNone(error)
        self.assertEqual(result, 1)
        self.assertEqual(taps, ["赛事嘉奖列表（领取一行）", "赛事嘉奖的领取按钮之后的「恭喜获得」奖励层"])
        self.assertNotIn(crown.AWARD_KEY, kept)

    def test_a_reward_layer_read_again_on_its_frame_as_absent_stops_with_the_record_kept(self):
        """Review r2, 1: the layer found by the wait and its re-read on the same frame disagreeing (a check that did
        not run the second time). As before nothing is dismissed; now the claim stops there, AWARD_KEY kept, instead
        of the record being cleared without the layer closed."""
        import tempfile
        from android import realm
        with tempfile.TemporaryDirectory() as tmp:
            taps, kept, error, _result = self.awards(Path(tmp), True, [[("lit", (850, 245)), "ticked", "ticked"]] * 2,
                                                     answers=iter([True, False]))
        self.assertEqual(taps, ["赛事嘉奖列表（领取一行）"])
        self.assertIsInstance(error, realm.Stop)
        self.assertEqual(str(error), crown.AWARD_UNSEEN)
        self.assertIn(crown.AWARD_KEY, kept)

    def test_a_reward_layer_after_some_list_frames_is_waited_for_dismissed_once_and_its_record_cleared(self):
        """Review r1, 1: the list still showing on the first frames after the claim, the layer then (within the wait).
        Waited through; then the same as the layer at once: one dismissal, the list back, the record cleared, and
        no second claim (the old code took the first list frame and read the rows again)."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            taps, kept, error, result = self.awards(Path(tmp), True, [[("lit", (850, 245)), "ticked", "ticked"],
                                                                        ["ticked"] * 3], late=3)
        self.assertIsNone(error)
        self.assertEqual(result, 1)
        self.assertEqual(taps, ["赛事嘉奖列表（领取一行）", "赛事嘉奖的领取按钮之后的「恭喜获得」奖励层"])
        self.assertNotIn(crown.AWARD_KEY, kept)


class ClaimRowVerifyTests(unittest.TestCase):
    """claim_row's ``verify``, the one check of where the lit row is (its ``locate`` returns the fixed point on every
    frame, so tap_on_layer's two-frame agreement says nothing there; lead 126's audit). Nothing is tapped here:
    tap_on_layer is replaced by a recorder of its ``verify``."""
    POINT = (900, 242)

    def verify(self):
        from unittest.mock import patch
        seen = {}

        def tap_on_layer(rt, what, accept, point, **kwargs):
            seen.update(kwargs, point=point)
            return False
        rt = SimpleNamespace(stopped=False, logs=[], log=lambda text, **_k: rt.logs.append(text))
        with patch.object(crown, "_claim", side_effect=lambda rt_, told, key, what, tap: tap()), \
                patch.object(pages, "tap_on_layer", side_effect=tap_on_layer):
            self.assertIsNone(crown.claim_row(rt, SimpleNamespace(valid=lambda rt_: True), list(self.POINT)))
        self.assertEqual(seen["point"], self.POINT)
        return seen["verify"]

    def states(self, *rows):
        from unittest.mock import patch
        return patch.object(crown, "row_states", return_value=list(rows))

    def test_the_lit_row_must_lie_at_the_point_on_the_tap_frame(self):
        verify = self.verify()
        x, y = self.POINT
        for rows, holds in ((("ticked", ("lit", (x + 6, y - 6)), "ticked"), True),
                            ((("lit", (x, y + 7)), "ticked", "ticked"), False),  # 7 px off: the evidence's 6 + 1
                            ((("lit", (x - 7, y)),), False),
                            (("ticked", "ticked", "ticked"), False),
                            ((None, None, None), False)):
            with self.subTest(rows=rows), self.states(*rows):
                self.assertEqual(verify("frame"), holds)

    def test_the_slack_never_reaches_a_neighbouring_row(self):
        """An invariant from the product's own constants: twice GIFT_SLACK stays below the pitch of ROW_BANDS, so a
        lit row next to the one decided on can never pass verify in its place."""
        pitch = min(b[0] - a[0] for a, b in zip(crown.ROW_BANDS, crown.ROW_BANDS[1:]))
        self.assertLess(2 * crown.GIFT_SLACK, pitch)


class ClaimRecordTests(unittest.TestCase):
    def claim(self, root, sent_counts, tap):
        from unittest.mock import patch
        import numpy as np
        from android import account
        told = account.Binding("0123456789abcdef", np.zeros((1, 1, 3), np.uint8))
        rt = SimpleNamespace(stopped=False)
        counts = iter(sent_counts)
        with patch.object(crown, "data_root", return_value=root), \
                patch.object(crown, "sent_inputs", side_effect=lambda: next(counts)), \
                patch.object(account.Binding, "valid", return_value=True):
            result_ = crown._claim(rt, told, crown.AWARD_KEY, "x", tap)
            return result_, crown.CrownRecord(root, told).keys()

    def test_written_before_the_tap_kept_after_a_send_and_refusing_a_second(self):
        import tempfile
        from android import realm
        with tempfile.TemporaryDirectory() as folder:
            root, seen = Path(folder), []

            def tap():
                seen.append(crown.CrownRecord(root, SimpleNamespace(key="0123456789abcdef")).path.exists())
                return True
            sent, keys = self.claim(root, [0, 1], tap)
            self.assertTrue(sent)
            self.assertEqual(seen, [True])
            self.assertIn(crown.AWARD_KEY, keys)
            with self.assertRaises(realm.Stop):  # no second claim before the first was seen to land
                self.claim(root, [1, 2], tap)

    def test_taken_back_when_nothing_went_down(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            sent, keys = self.claim(Path(folder), [3, 3], lambda: False)
            self.assertFalse(sent)
            self.assertNotIn(crown.AWARD_KEY, keys)
            sent, keys = self.claim(Path(folder), [3, 4], lambda: False)  # an input went down: kept
            self.assertIn(crown.AWARD_KEY, keys)


class ReportTests(unittest.TestCase):
    ROWS = SUMMIT_ROWS + [("巅峰赛速报", [560, 170, 160, 40]), ("领取奖励", [580, 490, 120, 30])]

    def test_the_layer_by_upstream_places(self):
        self.assertEqual(crown.report_target(unknown(), recognizer(self.ROWS)), [580, 490, 120, 30])
        cases = {"the title elsewhere": [x if x[0] != "巅峰赛速报" else (x[0], [560, 300, 160, 40]) for x in self.ROWS],
                 "the button elsewhere": [x if x[0] != "领取奖励" else (x[0], [580, 600, 120, 30]) for x in self.ROWS],
                 "two buttons": self.ROWS + [("领取奖励", [341, 300, 100, 30])],
                 "an offer word": self.ROWS + [("钻石", [100, 600, 60, 30])],
                 "a dialog button": self.ROWS + [("确定", [700, 600, 60, 30])],
                 "a danger row by the button": self.ROWS + [("开始挑战", [710, 490, 100, 30])]}
        for name, rows in cases.items():
            with self.subTest(name):
                self.assertIsNone(crown.report_target(unknown(), recognizer(rows)))
        self.assertIsNone(crown.report_target(Screen("hud", {}), recognizer(self.ROWS)))
        self.assertIsNone(crown.report_target(unknown(), recognizer(self.ROWS, nodes={actions.DUPLICATE_LOGIN: None})))


if __name__ == "__main__":
    unittest.main()
