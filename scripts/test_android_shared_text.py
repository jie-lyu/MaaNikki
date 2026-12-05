"""One full-frame OCR per frame for the SHARED_TEXT nodes (pages.frame_recognizer): python scripts/test_android_shared_text.py"""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from android import dig, pages  # noqa: E402


def row(text, box):
    return SimpleNamespace(text=text, box=box, score=.9)


class FakeOcr:
    """The frame's text rows; FORBIDDEN with an ``expected`` override keeps the rows that pattern finds, like
    MaaFramework's OCR filter; any other node misses (a new object per call); every call is recorded."""

    def __init__(self, rows, *, broken=False):
        self.rows, self.broken, self.calls = rows, broken, []

    def __call__(self, node, override=None, image=None):
        self.calls.append((node, override, image is not None))
        if self.broken:
            return None
        if node == pages.FORBIDDEN and override and set(override) == {"expected"}:
            kept = [r for r in self.rows if re.search(override["expected"], r.text)]
            return SimpleNamespace(hit=bool(kept), box=kept[0].box if kept else None,
                                   best_result=kept[0] if kept else None, filtered_results=kept,
                                   all_results=list(self.rows))
        return SimpleNamespace(hit=False, box=None, best_result=None, filtered_results=[],
                               all_results=[row("other", [0, 0, 1, 1])])  # a fresh miss that read something


def alone(rows, node):
    """What the node read by itself would return: the rows its own pattern keeps, in order."""
    kept = [r for r in rows if re.search(pages.SHARED_TEXT[node], r.text)]
    return [(r.text, r.box) for r in kept]


ROWS = [row("删除已读", [480, 655, 40, 30]), row("一键收获", [1150, 660, 90, 24]), row("再次挖掘", [700, 600, 120, 30]),
        row("领取", [300, 100, 50, 24]), row("挖掘", [600, 400, 60, 30])]


class PipelineTests(unittest.TestCase):
    def test_the_shared_nodes_differ_only_in_expected(self):
        # The merge is only sound for nodes with the same recognition, ROI and OCR parameters: each SHARED_TEXT node
        # is defined once, as exactly a full-frame OCR with its pattern and nothing else.
        if not (ROOT / "resource_android").is_dir():  # the release source archive does not list it (plan risk 13)
            assert not (ROOT / ".git").exists(), "resource_android/ is missing from the checkout"
            self.skipTest("no resource_android/ in this tree")
        found = {}
        for path in sorted((ROOT / "resource_android" / "pipeline").glob("*.json")) + \
                sorted((ROOT / "resource" / "pipeline").rglob("*.json")):
            for name, node in json.loads(path.read_text(encoding="utf-8")).items():
                if name in pages.SHARED_TEXT:
                    self.assertNotIn(name, found, f"{name} defined twice")
                    found[name] = node
        self.assertEqual(set(found), set(pages.SHARED_TEXT))
        for name, pattern in pages.SHARED_TEXT.items():
            self.assertEqual(found[name], {"recognition": "OCR", "roi": [0, 0, 1280, 720], "expected": pattern,
                                           "action": "DoNothing"}, name)

    def test_the_dig_nodes_are_the_shared_ones(self):
        self.assertIn(dig.DIG_WORDS, pages.SHARED_TEXT)
        self.assertIn(dig.HARVEST_LIKE, pages.SHARED_TEXT)
        self.assertEqual(pages.SHARED_TEXT[pages.FORBIDDEN], pages.FORBIDDEN_WORDS)
        self.assertEqual(pages.SHARED_EXPECTED, "|".join(pages.SHARED_TEXT.values()))


class FrameRecognizerTests(unittest.TestCase):
    def test_one_ocr_answers_every_shared_node_with_its_own_rows_in_order(self):
        ocr = FakeOcr(ROWS)
        recognize = pages.frame_recognizer(ocr)
        for node in pages.SHARED_TEXT:
            result = recognize(node)
            rows = [(r.text, r.box) for r in result.filtered_results]
            self.assertEqual(rows, alone(ROWS, node), node)
            self.assertEqual(result.hit, bool(rows))
            if rows:
                self.assertEqual((result.best_result.text, result.box), rows[0])
        self.assertEqual(ocr.calls, [(pages.FORBIDDEN, {"expected": pages.SHARED_EXPECTED}, False)])

    def test_a_node_none_of_whose_words_show_misses(self):
        # A miss of the shared read that read other text (all_results) is every node's miss: no second read.
        ocr = FakeOcr([row("邮件", [10, 10, 40, 20])])
        recognize = pages.frame_recognizer(ocr)
        for node in pages.SHARED_TEXT:
            self.assertFalse(recognize(node).hit, node)
            self.assertIsNone(recognize(node).box)
        self.assertEqual(len(ocr.calls), 1)

    def test_a_shared_read_that_read_no_row_at_all_makes_each_node_read_alone(self):
        # A failed OCR inference misses with no rows at all: one such read must not clear every guard at once.
        ocr = FakeOcr([])
        recognize = pages.frame_recognizer(ocr)
        for node in pages.SHARED_TEXT:
            recognize(node)
        self.assertEqual([c[:2] for c in ocr.calls], [(pages.FORBIDDEN, {"expected": pages.SHARED_EXPECTED}),
                                                      *((node, None) for node in pages.SHARED_TEXT)])

    def test_an_ocr_that_could_not_run_answers_none_for_every_shared_node(self):
        recognize = pages.frame_recognizer(FakeOcr(ROWS, broken=True))
        for node in pages.SHARED_TEXT:
            self.assertIsNone(recognize(node), node)

    def test_a_row_no_pattern_matches_here_answers_none_never_a_miss(self):
        # MaaFramework's matching kept a row that Python's re finds in none of the patterns: the two disagree, so
        # every shared node answers "could not check" (refusing), not "nothing there".
        stray = SimpleNamespace(hit=True, box=[5, 5, 5, 5], best_result=row("x", [5, 5, 5, 5]),
                                filtered_results=[row("x", [5, 5, 5, 5])])
        recognize = pages.frame_recognizer(Mock(return_value=stray))
        for node in pages.SHARED_TEXT:
            self.assertIsNone(recognize(node), node)

    def test_a_row_with_a_line_break_answers_none(self):
        # Where ECMAScript's . ^ $ and Python's differ: "解锁\n收获颂歌" is Forbidden for MaaFramework only.
        for text in ("解锁\n收获颂歌", "删除\r", "领取\u2028", "收获\u2029", "挖掘\f购买", "挖掘\u0085购买", "挖掘\v购买"):
            with self.subTest(text=text):
                recognize = pages.frame_recognizer(FakeOcr([row(text, [10, 10, 40, 20])]))
                for node in pages.SHARED_TEXT:
                    self.assertIsNone(recognize(node), node)

    def test_rows_with_the_same_corner_are_read_by_each_node_alone(self):
        # MaaFramework orders rows by their top-left corner with an unstable sort: on a tie the shared order (and best
        # row) could differ from a node's own, so each node is read by itself.
        tied = [row("删除已读", [480, 655, 40, 30]), row("领取", [480, 655, 60, 30])]
        ocr = FakeOcr(tied)
        recognize = pages.frame_recognizer(ocr)
        for node in pages.SHARED_TEXT:
            recognize(node)
        self.assertEqual([c[:2] for c in ocr.calls], [(pages.FORBIDDEN, {"expected": pages.SHARED_EXPECTED}),
                                                      *((node, None) for node in pages.SHARED_TEXT)])

    def test_a_hit_without_filtered_rows_keeps_its_best_row(self):
        only_best = SimpleNamespace(hit=True, box=[480, 655, 40, 30], best_result=row("删除已读", [480, 655, 40, 30]),
                                    filtered_results=None)
        recognize = pages.frame_recognizer(Mock(return_value=only_best))
        self.assertTrue(recognize(pages.FORBIDDEN).hit)
        self.assertEqual(recognize(pages.FORBIDDEN).box, [480, 655, 40, 30])

    def test_other_reads_run_once_per_node_and_override(self):
        ocr = FakeOcr(ROWS)
        recognize = pages.frame_recognizer(ocr)
        first = recognize("Duck")
        self.assertIs(recognize("Duck"), first)
        recognize("Duck", {"roi": [0, 0, 10, 10]})
        recognize("Duck", {"roi": [0, 0, 10, 10]})
        recognize("Duck", {"roi": [0, 0, 20, 10]})
        self.assertEqual([c[:2] for c in ocr.calls], [("Duck", None), ("Duck", {"roi": [0, 0, 10, 10]}),
                                                      ("Duck", {"roi": [0, 0, 20, 10]})])

    def test_a_result_that_did_not_run_or_read_nothing_is_recognised_again(self):
        # A check that could not run, or a miss with no raw result at all (a failed inference looks like that), is
        # asked of the framework again on a repeat, as before the cache: e.g. the shop's deliberate second price
        # check (Codex p7-confirm r3, finding 1). A hit and a miss that read other text are kept.
        empty = SimpleNamespace(hit=False, box=None, best_result=None, filtered_results=[], all_results=[])
        hit = SimpleNamespace(hit=True, box=[1, 1, 2, 2], best_result=row("100", [1, 1, 2, 2]),
                              filtered_results=[row("100", [1, 1, 2, 2])], all_results=[row("100", [1, 1, 2, 2])])
        answers = iter([None, empty, hit])
        calls = []

        def recognize(node, override=None, image=None):
            calls.append(node)
            return next(answers)
        cached = pages.frame_recognizer(recognize)
        self.assertIsNone(cached("ShopPriceGuard"))
        self.assertFalse(cached("ShopPriceGuard").hit)
        self.assertTrue(cached("ShopPriceGuard").hit)
        self.assertTrue(cached("ShopPriceGuard").hit)
        self.assertEqual(calls, ["ShopPriceGuard"] * 3)

    def test_a_shared_node_with_an_override_is_read_as_asked(self):
        # forbidden_word_near widens FORBIDDEN for a task's own words: that read is the node's own, not shared.
        ocr = FakeOcr(ROWS)
        recognize = pages.frame_recognizer(ocr)
        recognize(pages.FORBIDDEN, {"expected": "领取"})
        self.assertEqual(ocr.calls, [(pages.FORBIDDEN, {"expected": "领取"}, False)])

    def test_a_read_on_an_image_is_passed_through_every_time(self):
        ocr = FakeOcr(ROWS)
        recognize = pages.frame_recognizer(ocr)
        image = object()
        recognize("Uid", None, image=image)
        recognize("Uid", None, image=image)
        self.assertEqual(ocr.calls, [("Uid", None, True), ("Uid", None, True)])

    def test_screen_now_reads_through_the_frame_recognizer(self):
        ocr = FakeOcr(ROWS)
        rt = SimpleNamespace(_fresh_device_frame=lambda: "frame", _recognizer_on=lambda frame: ocr)
        _screen, frame, recognize = pages.screen_now(rt)
        self.assertEqual(frame, "frame")
        before = len(ocr.calls)
        recognize(pages.FORBIDDEN)
        recognize(dig.DIG_WORDS)
        recognize(dig.HARVEST_LIKE)
        self.assertEqual(len(ocr.calls) - before, 1)

    def test_the_guards_judge_the_rows_they_judged_before(self):
        # The same rows reach the guards whether a node is read alone or shared (boxes and text as OCR gave them).
        shared = pages.frame_recognizer(FakeOcr(ROWS))
        for node in pages.SHARED_TEXT:
            by_itself = FakeOcr(ROWS)(pages.FORBIDDEN, {"expected": pages.SHARED_TEXT[node]})
            self.assertEqual([(r.text, r.box) for r in pages._rows(shared(node))],
                             [(r.text, r.box) for r in pages._rows(by_itself)], node)
        self.assertEqual(pages._forbidden_near(shared, [500, 640, 10, 10]), "删除已读")
        self.assertEqual(dig.dig_word_near(shared, [690, 590, 10, 10]), "再次挖掘")
        self.assertTrue(dig.harvest_choice(shared))


if __name__ == "__main__":
    unittest.main()
