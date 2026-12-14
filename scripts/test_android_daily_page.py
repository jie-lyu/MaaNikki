"""Android 朝夕心愿 / 星海拾光 rewards (agent/android/daily.py) offline: the page readings (the look, the score), the entry, the
optional steps and stepping back.
python/python.exe -B scripts/test_android_daily_page.py

Split by test class from test_android_daily.py (refactor lead 122); the composed pages, the scripted game,
the play helper and the records mixin these files share are in android_test_support/daily_game.py.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))  # Windows CI's maa package has no bin of its own
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np  # noqa: E402
from android import actions, daily, pages  # noqa: E402
from android.actions import Screen  # noqa: E402
from android_test_support.overlay import overlay_task  # noqa: E402
from android_test_support.daily_game import (FRAMES, LAYER_FRAMES, MISS, PREVIEW_PAGE, XINGHAI_OPEN,  # noqa: E402
                                             XINGHAI_PREVIEW_PAGE, empty_scan, hit, page_recognizer)


class LookTests(unittest.TestCase):
    """The colour checks on the device crops (no framework needed)."""

    def test_circle_looks_on_the_device_crops(self):
        lit, claimed, xinghai = FRAMES["zhaoxi lit"], FRAMES["zhaoxi claimed"], FRAMES["xinghai"]
        self.assertEqual([daily.circle_look(lit, i) for i in range(5)], [daily.LIT] + [daily.LOCKED] * 4)
        self.assertEqual([daily.circle_look(claimed, i) for i in range(5)], [daily.CLAIMED] + [daily.LOCKED] * 4)
        self.assertEqual([daily.circle_look(xinghai, i) for i in range(5)], [daily.LOCKED] * 5)
        # Game 3.0 (session 3c): the claimed 100 circle beside its open preview reads claimed.
        self.assertEqual([daily.circle_look(FRAMES["zhaoxi claimed preview"], i) for i in range(5)],
                         [daily.CLAIMED] + [daily.LOCKED] * 4)

    def test_the_reward_preview_is_told_by_its_frame(self):
        # Session 3c: the preview's frame beside the claimed 100 circle (top, bottom and right lines); no preview on
        # any other page, beside any circle.
        frame = FRAMES["zhaoxi claimed preview"]
        top, bottom, right = daily.preview_measures(frame, 0)
        self.assertGreaterEqual(min(top, bottom, right), .75, (top, bottom, right))
        self.assertTrue(daily.preview_open(frame, 0))
        self.assertEqual([daily.preview_open(frame, i) for i in range(1, 5)], [False] * 4)
        for name, other in FRAMES.items():
            if name not in ("zhaoxi claimed preview", "xinghai claimed preview"):
                with self.subTest(page=name):
                    self.assertEqual([daily.preview_open(other, i) for i in range(5)], [False] * 5)
        self.assertFalse(daily.preview_open(XINGHAI_OPEN[1], 0))
        # The client run of 2026-12-06 19:04: 星海拾光's two-tile preview, 14 px higher, read by the same check (its
        # top line 2 px off a bright background); its view's score is covered, not 0.
        xinghai = FRAMES["xinghai claimed preview"]
        top, bottom, right = daily.preview_measures(xinghai, 0)
        self.assertGreaterEqual(min(top, bottom, right), .75, (top, bottom, right))
        self.assertEqual([daily.preview_open(xinghai, i) for i in range(5)], [True] + [False] * 4)
        self.assertEqual(daily.read_view(xinghai, XINGHAI_PREVIEW_PAGE[2]),
                         daily.View(daily.XINGHAI, None, (daily.CLAIMED,) + (daily.LOCKED,) * 4, 0))
        # Each of the three lines is needed: the same frame with one of them painted over is no preview.
        for line, (y0, y1, x0, x1) in {"top": (382, 390, 990, 1180), "bottom": (468, 477, 990, 1180),
                                       "right": (380, 480, 1164, 1175)}.items():
            with self.subTest(painted=line):
                painted = xinghai.copy()
                painted[y0:y1, x0:x1] = painted[y0 - 12:y0 - 12 + (y1 - y0), x0:x1] if line != "right" else \
                    painted[y0:y1, x0 - 30:x0 - 30 + (x1 - x0)]
                self.assertFalse(daily.preview_open(painted, 0), daily.preview_measures(painted, 0))
        # No pointer found under it: the score is covered (None), not 0, and such a view never agrees.
        view = daily.read_view(frame, PREVIEW_PAGE[2])
        self.assertEqual(view, daily.View(daily.ZHAOXI, None, (daily.CLAIMED,) + (daily.LOCKED,) * 4, 0))
        self.assertFalse(view.consistent())
        self.assertIn("100 分的奖励预览开着", view.describe())
        # The pointer read beside another circle: the score is read whatever preview is open.
        self.assertEqual(daily.read_view(frame, page_recognizer("zhaoxi claimed preview", 200)).score, 200)
        # Without a preview, a missing pointer still reads 0.
        self.assertEqual(daily.read_view(FRAMES["zhaoxi claimed"], page_recognizer("zhaoxi claimed", 0)).score, 0)

    def test_anything_else_is_unknown(self):
        frame = FRAMES["zhaoxi lit"].copy()
        x, y = daily.CIRCLE_X, daily.CIRCLE_YS[0]
        frame[y - 22:y + 23, x - 22:x + 23] = (128, 128, 128)  # grey
        self.assertEqual(daily.circle_look(frame, 0), daily.UNKNOWN)
        frame[y - 22:y + 23, x - 22:x + 23] = (0, 0, 0)  # nothing there
        self.assertEqual(daily.circle_look(frame, 0), daily.UNKNOWN)
        dimmed = (FRAMES["zhaoxi lit"] * .45).astype(np.uint8)  # under a layer
        self.assertEqual(daily.circle_look(dimmed, 0), daily.UNKNOWN)

    def test_tabs_and_content(self):
        for name, mode in (("zhaoxi lit", daily.ZHAOXI), ("zhaoxi lit go", daily.ZHAOXI), ("xinghai", daily.XINGHAI)):
            with self.subTest(name=name):
                view = daily.read_view(FRAMES[name], page_recognizer(name, 100 if mode == daily.ZHAOXI else 0))
                self.assertEqual(view.tab, mode)
                self.assertTrue(view.consistent())
        self.assertIsNone(daily.read_view(FRAMES["mixed"], page_recognizer("mixed", 0)))
        # Review round 3: the tab is told without the score (d-xinghai-open-0: 星海拾光, score read 「0.」).
        self.assertIsNone(daily.read_view(XINGHAI_OPEN[1], XINGHAI_OPEN[2]))
        self.assertEqual(daily.shown_tab(XINGHAI_OPEN[1], XINGHAI_OPEN[2]), daily.XINGHAI)
        # 星光小铺 not read on 星海拾光 (or read on 朝夕心愿), the score unread, the tabs dimmed: no view.
        recognize = page_recognizer("xinghai", 0)
        self.assertIsNone(daily.read_view(FRAMES["xinghai"], lambda node, override=None: MISS
                                          if node == daily.SHOP_LABEL else recognize(node, override)))
        recognize = page_recognizer("zhaoxi lit", 100)
        self.assertIsNone(daily.read_view(FRAMES["zhaoxi lit"], lambda node, override=None: hit([37, 668, 75, 22])
                                          if node == daily.SHOP_LABEL else recognize(node, override)))
        self.assertIsNone(daily.read_view(FRAMES["zhaoxi lit"], page_recognizer("zhaoxi lit", "1OO")))
        self.assertIsNone(daily.read_view((FRAMES["zhaoxi lit"] * .45).astype(np.uint8),
                                          page_recognizer("zhaoxi lit", 100)))

    def test_the_page_beneath_the_layer(self):
        # Review round 1: only 每日灵感 on the expected tab beneath the layer lets the dismissal tap through.
        expected = {"zhaoxi": {daily.ZHAOXI}, "xinghai": {daily.XINGHAI}, "monthly": set(), "redeem": set()}
        for name, frame in LAYER_FRAMES.items():
            with self.subTest(layer=name):
                self.assertEqual({mode for mode in daily.MODES if daily.layer_over_tab(frame, mode)}, expected[name])
        self.assertFalse(daily.layer_over_tab(np.zeros((720, 1280, 3), np.uint8), daily.ZHAOXI))
        # The 500 and 400 circles glow whatever they show: here lit and claimed (the 100 circle's crops moved up),
        # under the fitted blur and dim (above the band: ~0.33 x + 20).
        import cv2
        x, y = daily.CIRCLE_X, daily.CIRCLE_YS[0]
        for name in ("zhaoxi lit", "zhaoxi claimed"):
            with self.subTest(circles=name):
                frame = FRAMES[name].copy()
                for index in (3, 4):
                    top = daily.CIRCLE_YS[index]
                    frame[top - 30:top + 30, x - 30:x + 30] = FRAMES[name][y - 30:y + 30, x - 30:x + 30]
                under = (cv2.GaussianBlur(frame, (0, 0), 4) * .33 + 20).astype(np.uint8)
                self.assertTrue(all(daily.gift_glow(under, index) >= daily.UNDER_GLOW for index in (3, 4)))

    def test_the_score_must_agree_with_the_circles(self):
        view = daily.View
        L, C, N, U = daily.LIT, daily.CLAIMED, daily.LOCKED, daily.UNKNOWN
        self.assertTrue(view("zhaoxi", 0, (N,) * 5).consistent())
        self.assertTrue(view("zhaoxi", 300, (L, L, L, N, N)).consistent())
        # Claimed is reached (3.0 showed the 2.11 claimed look in device session 3c).
        self.assertTrue(view("zhaoxi", 300, (C, L, C, N, N)).consistent())
        self.assertTrue(view("zhaoxi", 500, (C,) * 5).consistent())
        self.assertTrue(view("zhaoxi", 100, (C, N, N, N, N)).consistent())
        self.assertFalse(view("zhaoxi", 0, (C, N, N, N, N)).consistent())  # session 3c's reading, no preview told
        # A score covered by a preview never agrees, whatever the circles (only a claim explains it).
        self.assertFalse(view("zhaoxi", None, (C, N, N, N, N), 0).consistent())
        self.assertFalse(view("zhaoxi", None, (N,) * 5, 0).consistent())
        self.assertFalse(view("zhaoxi", 100, (N,) * 5).consistent())  # the survey's frame mid-animation
        self.assertFalse(view("zhaoxi", 0, (L, N, N, N, N)).consistent())
        self.assertFalse(view("zhaoxi", 200, (C, U, N, N, N)).consistent())
        self.assertFalse(view("zhaoxi", 100, (C, L, N, N, N)).consistent())


class ScoreTests(unittest.TestCase):
    """read_score on game 3.0's reward column (fakes; the framework check below reads the real crops)."""

    def recognize(self, pointer=None, digits=None, node=daily.SCORE_POINTER):
        nodes, calls = {}, []
        if pointer is not None:
            nodes[node] = hit(pointer)
        if digits is not None:
            nodes[daily.SCORE] = hit([1094, 415, 42, 28], digits)

        def recognize(node, override=None):
            calls.append((node, override))
            return nodes.get(node, MISS)
        return recognize, calls

    def test_the_digits_just_left_of_the_pointer(self):
        recognize, calls = self.recognize([1138, 414, 32, 32], "100")  # session 2: beside the 100 circle
        self.assertEqual(daily.read_score(recognize, daily.ZHAOXI), 100)
        self.assertIn((daily.SCORE, {"roi": [1086, 414, 56, 32]}), calls)
        # Session 7: 星海拾光's own pointer (the sparkle) beside the 500 circle.
        recognize, calls = self.recognize([1136, 135, 32, 32], "500", daily.SCORE_POINTER_XINGHAI)
        self.assertEqual(daily.read_score(recognize, daily.XINGHAI), 500)
        self.assertIn((daily.SCORE, {"roi": [1086, 135, 54, 32]}), calls)

    def test_the_other_tabs_pointer_is_no_score(self):
        # Codex p7-fit review rounds 1-3: a column showing the other tab's pointer is not this tab's: no score at all
        # (not 0, which navy circles or an open preview could explain), and no back arrow on that frame.
        for mode, node in ((daily.ZHAOXI, daily.SCORE_POINTER_XINGHAI), (daily.XINGHAI, daily.SCORE_POINTER)):
            with self.subTest(mode=mode):
                recognize, _calls = self.recognize([1136, 135, 32, 32], "500", node)
                self.assertIsNone(daily.read_score(recognize, mode))
                self.assertTrue(daily.other_pointer(recognize, mode))
                own, _calls = self.recognize([1136, 135, 32, 32], "500", daily.POINTERS[mode])
                self.assertFalse(daily.other_pointer(own, mode))
                self.assertIsNone(daily.other_pointer(lambda node, override=None: None, mode))
        # Both pointers found (never seen): not this tab's column either, whatever the digits say.
        both = {node: hit([1136, 135, 32, 32]) for node in daily.POINTERS.values()}
        both[daily.SCORE] = hit([1094, 135, 42, 28], "500")
        for mode in daily.MODES:
            self.assertIsNone(daily.read_score(lambda node, override=None: both.get(node, MISS), mode))
        # Either pointer check that could not run is no score either.
        for missing in daily.POINTERS.values():
            with self.subTest(missing=missing):
                self.assertIsNone(daily.read_score(lambda node, override=None: None if node == missing else MISS,
                                                   daily.ZHAOXI))

    def test_no_pointer_is_zero_and_a_check_that_could_not_run_is_no_score(self):
        recognize, _calls = self.recognize()
        for mode in daily.MODES:
            self.assertEqual(daily.read_score(recognize, mode), 0)  # session 2: 星海拾光 at 0 draws no pointer
            self.assertIsNone(daily.read_score(lambda node, override=None: None, mode))

    def test_a_bottle_label_run_into_the_score_is_left_out(self):
        # Risk 398 (12-10 05:03-05:04): the 200 bottle's 「★200」 drifted beside the score 「200」 at 200 points and the
        # OCR read one row 「2200」 or 「20200」; the last three digits still name the circle beside the pointer.
        beside_200 = [1138, 344, 32, 32]
        for digits in ("2200", "20200", "100200", "200"):
            with self.subTest(digits=digits):
                recognize, _calls = self.recognize(beside_200, digits)
                self.assertEqual(daily.read_score(recognize, daily.ZHAOXI), 200)
        # The last three still decide: beside the 200 circle these are no score.
        for digits in ("2100", "20100", "2280", "1200200", "2002", "x200", "200 200"):
            with self.subTest(digits=digits):
                recognize, _calls = self.recognize(beside_200, digits)
                self.assertIsNone(daily.read_score(recognize, daily.ZHAOXI))

    def test_digits_that_do_not_fit_the_pointer_are_no_score(self):
        beside_100 = [1138, 414, 32, 32]
        for pointer, digits in ((beside_100, "200"), (beside_100, "1OO"), (beside_100, "0"), (beside_100, "600"),
                                (beside_100, "2200"), (beside_100, None),
                                ([1138, 380, 32, 32], "100")):  # the last: between two circles
            with self.subTest(pointer=pointer, digits=digits):
                recognize, _calls = self.recognize(pointer, digits)
                self.assertIsNone(daily.read_score(recognize, daily.ZHAOXI))


class EntryTests(unittest.TestCase):

    def test_the_nodes_and_the_task_list(self):
        if not (ROOT / "resource_android").is_dir():
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        nodes = json.loads((ROOT / "resource_android/pipeline/android_daily.json").read_text(encoding="utf-8"))
        self.assertEqual(set(nodes), set(daily.NODES))
        for entry in ("MaaNikki_Android_Zhaoxi", "MaaNikki_Android_Xinghai"):
            task = overlay_task(entry)
            self.assertEqual(task["controller"], ["nikki_android"])  # the old list's "experimental"
            self.assertTrue(task["description"])  # the old note
        import re
        for text in ("立即前往", "星光小铺", "购买", "升级"):
            self.assertTrue(re.search(nodes[daily.DAILY_WORDS]["expected"], text), text)
        self.assertEqual(nodes[daily.DAILY_WORDS]["expected"], daily.DAILY_PATTERN)  # the shortcut's words
        for text in ("朝夕心愿", "星海拾光", "每日灵感", "每日4点刷新", "100", "奇想日历"):
            self.assertFalse(re.search(nodes[daily.DAILY_WORDS]["expected"], text), text)


class OptionalStepTests(unittest.TestCase):
    """Risk 709: an optional step (C 拍照, D 点赞) that stops before its own tap on a page it recognises is walked
    back from, noted and the task goes on; every other stop stays final."""
    L, C, N = daily.LIT, daily.CLAIMED, daily.LOCKED

    def collect(self, *, photo_step=True, like_step=True, back=True, mode=daily.XINGHAI, monster_step=True, off=()):
        from android import options, wish_scan
        off = {options.ZHAOXI_JIHUA, *off}  # the switches read as off
        frame = np.zeros((720, 1280, 3), np.uint8)
        self.frame = frame
        rt = SimpleNamespace(stopped=False, logs=[], diagnostic=Mock())
        rt.log = lambda text: rt.logs.append(text)
        records = Mock(keys=Mock(return_value=set()), load=Mock(return_value={"pending": {}}), binding="b")
        self.calls, self.walks = [], []

        def step(name, outcome):
            def run(*_args):
                self.calls.append(name)
                if isinstance(outcome, BaseException):
                    raise outcome
                return outcome
            return run

        def walked(rt_, rejected, attempts=daily.STEP_BACK_ATTEMPTS, accept=daily.step_page):
            self.calls.append("step_back")
            self.walks.append((attempts, accept))
            if back is True:
                return True
            rejected("refused frame", "画面不对")
            return False
        done = daily.View(mode, 200, (self.C, self.N, self.N, self.N, self.N))
        with patch.object(daily, "to_hud", return_value=True), patch.object(daily, "open_page", return_value=True), \
                patch.object(daily, "open_tab", return_value=True), \
                patch.object(daily, "settle", return_value=(daily.View(mode, 200, (self.L, self.N, self.N, self.N,
                                                                                    self.N)), frame)), \
                patch.object(daily, "open_record", return_value=records), \
                patch("android.wish_scan.scan", side_effect=empty_scan), \
                patch.object(wish_scan, "wanted", return_value=(True, "要做")), \
                patch.object(options, "switch_on", side_effect=lambda rt, node: node not in off), \
                patch.object(daily, "photo_first", side_effect=step("photo", photo_step)), \
                patch.object(daily, "like_first", side_effect=step("like", like_step)), \
                patch.object(daily, "monster_first", side_effect=step("monster", monster_step)), \
                patch.object(daily, "step_back", side_effect=walked), \
                patch.object(daily, "claim", return_value=(done, frame)) as self.claim, \
                patch.object(daily, "back_home", return_value=True) as self.home, \
                patch("android.device.android_user_stop", return_value=False):
            result = daily.collect(rt, mode)
        return result, rt

    def test_the_monster_step_follows_the_photo_on_zhaoxi_and_walks_back_by_its_own_pages(self):
        from android import claim_records
        result, rt = self.collect(mode=daily.ZHAOXI)
        self.assertTrue(result)
        self.assertEqual(self.calls, ["photo", "monster"])  # no like on 朝夕心愿
        stop = pages.FrameMismatch("弹窗不对", None, "dlg", None)
        result, rt = self.collect(mode=daily.ZHAOXI, monster_step=claim_records.StepNotDone(stop))
        self.assertFalse(result)
        self.assertEqual(self.calls, ["photo", "monster", "step_back"])
        self.assertEqual(self.walks, [(daily.MONSTER_BACK_ATTEMPTS, daily.monster_page)])
        self.assertIn("拍照做完了；魔物试炼没有做完（弹窗不对）", rt.logs[-1])
        self.assertTrue(all(daily.monster_page(title, "f", "r") for title in ("魔物试炼幻境", "幻境挑战", "奇想日历")))
        self.assertFalse(any(daily.monster_page(title, "f", "r") for title in ("祝福闪光幻境", "星绘图册", "美鸭梨")))

    def test_the_like_switch_off_never_reaches_the_like_step_on_xinghai(self):
        """collect's own read of options.XINGHAI_LIKE (lead 126's audit: like_first reads the switch again, so only
        this test sees the first read): with the like switch off and every wish asking (wish_scan.wanted answers
        yes), the like step is never called; the photo step still runs, and with the switch on both run."""
        from android import options
        result, rt = self.collect(off=(options.XINGHAI_LIKE,))
        self.assertTrue(result)
        self.assertEqual(self.calls, ["photo"])
        self.assertEqual(rt.logs.count("要做"), 1)  # only the photo's wish line
        result, _rt = self.collect()
        self.assertEqual(self.calls, ["photo", "like"])

    def test_no_stop_is_as_before(self):
        result, rt = self.collect()
        self.assertTrue(result)
        self.assertEqual(self.calls, ["photo", "like"])
        self.claim.assert_called_once()
        self.assertFalse(any("本项未完成" in text or "没有做完" in text for text in rt.logs), rt.logs)
        rt.diagnostic.assert_not_called()

    def test_a_photo_stop_before_its_tap_is_walked_back_and_the_task_goes_on(self):
        from android import claim_records, photo
        stop = pages.FrameMismatch("打开相机时出现了不该出现的画面", None, "cam", None)
        result, rt = self.collect(photo_step=claim_records.StepNotDone(stop))
        self.assertFalse(result)  # a due step not done: the task is not succeeded
        self.assertEqual(self.calls, ["photo", "step_back", "like"])
        self.claim.assert_called_once()  # the claims still made
        self.assertEqual(self.home.call_count, 2)  # before the steps, after the claims
        self.assertEqual(rt.diagnostic.call_args.kwargs["image"], "cam")
        final = rt.logs[-1]
        self.assertIn("拍照没有做完（打开相机时出现了不该出现的画面）", final)
        self.assertIn("点赞做完了", final)
        self.assertIn("领取照常做完", final)
        self.assertIn("本项未完成", final)
        self.assertTrue(any("今天的记录没有写" in text for text in rt.logs), rt.logs)
        # the same with photo.Stop's frames
        result, rt = self.collect(like_step=claim_records.StepNotDone(photo.Stop("x", ["a", "b"])))
        self.assertFalse(result)
        self.assertEqual(self.calls, ["photo", "like", "step_back"])
        self.assertEqual([c.kwargs["image"] for c in rt.diagnostic.call_args_list], ["a", "b"])
        self.assertIn("拍照做完了；点赞没有做完（x）", rt.logs[-1])

    def test_both_steps_stopping_still_claim(self):
        from android import claim_records, lookbook
        result, rt = self.collect(photo_step=claim_records.StepNotDone(lookbook.Stop("p")),
                                  like_step=claim_records.StepNotDone(lookbook.Stop("q")))
        self.assertFalse(result)
        self.assertEqual(self.calls, ["photo", "step_back", "like", "step_back"])
        self.claim.assert_called_once()
        self.assertIn("拍照没有做完（p）；点赞没有做完（q）", rt.logs[-1])

    def test_a_way_back_that_does_not_arrive_is_final(self):
        from android import claim_records, lookbook
        with self.assertRaises(daily.Stop) as caught:
            self.collect(photo_step=claim_records.StepNotDone(lookbook.Stop("p")), back=False)
        self.assertEqual(caught.exception.frames, ["refused frame"])
        self.assertEqual(self.calls, ["photo", "step_back"])
        self.claim.assert_not_called()

    def test_a_final_stop_of_a_step_ends_the_task(self):
        from android import photo
        for error in (photo.Stop("按了一次快门之后"), pages.FrameMismatch("x", None, "f", None), RuntimeError("x")):
            with self.subTest(type(error).__name__):
                with self.assertRaises(type(error)):
                    self.collect(photo_step=error)
                self.assertEqual(self.calls, ["photo"])
                self.claim.assert_not_called()

    def test_a_step_that_stops_the_run(self):
        result, _rt = self.collect(photo_step=False)
        self.assertFalse(result)
        self.assertEqual(self.calls, ["photo"])
        self.claim.assert_not_called()


class StepBackTests(unittest.TestCase):
    """Risk 709: the way back after a step's stop: only the pages the steps go through, then the HUD twice."""

    def test_step_page(self):
        from android import dig
        for title in ("大喵相机", "大喵相机·普通模式", "大喵相机 · 普通模式", "星绘图册"):
            with self.subTest(title):
                self.assertTrue(daily.step_page(title, "f", None))
        with patch.object(dig, "guarded", return_value=Mock(return_value=True)) as guarded:
            self.assertTrue(daily.step_page("美鸭梨", "f", "r"))
        guarded.assert_called_once_with(actions.BACK_ARROW)
        guarded.return_value.assert_called_once_with("f", "r")
        with patch.object(dig, "guarded", return_value=Mock(return_value=False)):
            self.assertFalse(daily.step_page("美鸭梨", "f", "r"))
        with patch.object(dig, "guarded", return_value=Mock(return_value=True)):
            for title in ("大喵相机·人像模式", "美鸭梨挖掘", "星绘图册设置", "奇想日历", "每日灵感", "商城", ""):
                with self.subTest(title):
                    self.assertFalse(daily.step_page(title, "f", "r"))

    def walk(self, *, home=True, looks=None):
        hud = Screen("hud", {"duck": [24, 12, 66, 66]})
        looks = list(looks if looks is not None else [(hud, "h1", None), (hud, "h2", None)])
        rt = SimpleNamespace(stopped=False, _frame_still_valid=lambda frame: frame != "void")
        refused = []
        with patch.object(pages, "to_hud", return_value=home) as to_hud, \
                patch.object(pages, "screen_now", side_effect=looks):
            result = daily.step_back(rt, lambda frame, why: refused.append(frame))
        return result, to_hud, refused

    def test_step_back(self):
        result, to_hud, refused = self.walk()
        self.assertTrue(result)
        self.assertEqual(to_hud.call_args.args[1], daily.STEP_BACK_ATTEMPTS)
        self.assertEqual(daily.STEP_BACK_ATTEMPTS, 2)
        self.assertIs(to_hud.call_args.kwargs["accept"], daily.step_page)
        self.assertTrue(to_hud.call_args.kwargs["single"])
        self.assertEqual(refused, [])
        result, _to_hud, _refused = self.walk(home=False)
        self.assertFalse(result)
        hud = Screen("hud", {"duck": [24, 12, 66, 66]})
        page = Screen("page", {}, title="大喵相机")
        for name, looks, frame in (("a page", [(hud, "h1", None), (page, "p", None)], "p"),
                                   ("a void frame", [(hud, "void", None)], "void"),
                                   ("no screen", [(None, "n", None)], "n")):
            with self.subTest(name):
                result, _to_hud, refused = self.walk(looks=looks)
                self.assertFalse(result)
                self.assertEqual(refused, [frame])
        result, _to_hud, refused = self.walk(looks=[(None, None, None)])
        self.assertFalse(result)
        self.assertEqual(refused, [])


if __name__ == "__main__":
    unittest.main()
