"""Android 朝夕心愿 / 星海拾光 rewards (agent/android/daily.py) offline: settling a pending claim and reading the claim's outcome
(unread texts, the queued layers).
python/python.exe -B scripts/test_android_daily_settle.py

Split by test class from test_android_daily.py (refactor lead 122); the composed pages, the scripted game,
the play helper and the records mixin these files share are in android_test_support/daily_game.py.
"""
from __future__ import annotations

import itertools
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
from android_test_support.daily_game import (BLANK, CALENDAR, CLAIMED_PAGE, CURRENT, FRAMES, HUD_SCREEN,  # noqa: E402
                                             KEY, LAYER_SCREENS, MISS, SHOP, XINGHAI_LIT_PAGE,
                                             XINGHAI_PREVIEW_PAGE, Game, RecordsMixin, daily_page,
                                             empty_scan, hit, logger, page_recognizer, play, saved)


def unread(page_, *nodes):
    """``page_`` (a screen tuple) with ``nodes`` not read on a copy of its frame: the same page in the same state with
    some text OCR flickered on (a scene particle beside it; client run 5, 2026-12-07)."""
    screen, frame, recognize = page_
    return screen, frame.copy(), lambda node, override=None: MISS if node in nodes else recognize(node, override)


def queued(game, name, frames):
    """Patch daily.``name`` so that ``frames`` are the next captures right after it returns."""
    real = getattr(daily, name)

    def wrapper(*args, **kwargs):
        result = real(*args, **kwargs)
        game.queue = list(frames)
        return result
    return patch.object(daily, name, wrapper)


class ClaimReadTests(RecordsMixin, unittest.TestCase):
    """Plan risk 703: every post-tap frame of a claim is logged as one detail line of data (claim_reads), never shown,
    never deciding anything."""

    @staticmethod
    def reads(rt):
        rows = [json.loads(text[len("claim read "):]) for text in rt.details if text.startswith("claim read ")]
        assert len(rows) == len(rt.details), rt.details
        return rows

    def test_each_post_tap_frame_of_a_landed_claim_is_logged_as_data(self):
        game = Game(after_claim=[BLANK, "layer"], claimed=CLAIMED_PAGE)
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        rows = self.reads(rt)
        self.assertGreaterEqual(len(rows), 3)  # the blank frame, the layer, the claimed frames
        self.assertFalse(any(text.startswith("claim read") for text in rt.logs))  # data, not a shown line
        for row in rows:
            self.assertEqual((row["mode"], row["circle"]), (daily.ZHAOXI, 100))
            self.assertIsInstance(row["t"], float)
            self.assertLess(len(json.dumps(row, ensure_ascii=False)), 2000)  # numbers and labels, no pixels
        kinds = [row["kind"] for row in rows]
        self.assertIn("layer", kinds)
        layer = rows[kinds.index("layer")]
        self.assertEqual(layer["layer"]["recognised"], True)
        self.assertIsNone(layer["failed"])  # asked of views only
        last = rows[-1]
        self.assertEqual((last["kind"], last["failed"], last["tab"], last["refresh"], last["pointer"]),
                         ("view", None, daily.ZHAOXI, True, True))
        self.assertEqual([circle[0] for circle in last["circles"]], [daily.CLAIMED] + [daily.LOCKED] * 4)
        self.assertEqual(len(last["circles"][0]), 5)  # the look and its four colour shares
        self.assertEqual(len(last["preview_lines"]), 5)
        self.assertEqual((last["score"], last["digits"], last["view"]["score"]), (100, "100", 100))
        self.assertIn("pointer_box", last)

    def test_the_failed_condition_is_named_on_each_frame_of_a_claim_that_does_not_land(self):
        game = Game(claimed=daily_page("zhaoxi lit", 100))
        result, rt = play(game)
        self.assertFalse(result)
        self.assertTrue(any("没有看到它变成已领取" in text for text in rt.logs), rt.logs)
        rows = self.reads(rt)
        self.assertGreater(len(rows), 1)
        self.assertEqual({row["failed"] for row in rows}, {"tapped circle lit"})
        # The unexplained score (one tap on 100 at 200: the score read 300) names the score.
        game = Game(page=daily_page("zhaoxi lit", 100), claimed=daily_page("zhaoxi claimed", 200))
        result, rt = play(game)
        self.assertFalse(result)
        failed = [row["failed"] for row in self.reads(rt) if row["kind"] == "view"]
        self.assertTrue(failed and failed[-1].startswith("score 200 (before 100"), failed)

    def test_a_read_that_raises_is_logged_and_changes_nothing(self):
        game = Game(after_claim=[BLANK, "layer"], claimed=CLAIMED_PAGE)
        with patch.object(daily, "claim_reads", side_effect=ValueError("x")):
            result, rt = play(game)
        self.assertTrue(result, rt.logs)
        rows = self.reads(rt)
        self.assertTrue(rows and all(row["read_error"] == "ValueError" for row in rows), rows)
        game = Game(after_claim=[BLANK, "layer"], claimed=CLAIMED_PAGE)
        with patch.object(daily, "claim_reads", side_effect=LookupError("x")), self.assertRaises(LookupError):
            play(game)  # not one of the listed errors: raised, never swallowed

    def test_a_covered_pointer_reads_none_and_no_digits(self):
        frame, recognize = XINGHAI_PREVIEW_PAGE[1], XINGHAI_PREVIEW_PAGE[2]
        reads = daily.claim_reads(daily.XINGHAI, "view", daily.read_view(frame, recognize), frame,
                                  XINGHAI_PREVIEW_PAGE[0], recognize)
        self.assertEqual((reads["pointer"], reads["score"], reads["preview"]), (False, 0, 0))
        self.assertNotIn("digits", reads)
        self.assertEqual(reads["view"]["score"], None)


class SettleTests(RecordsMixin, unittest.TestCase):
    """A frame of the expected page with the needed text unread is not settled yet: each tap is decided again on
    fresh frames within its own wait and still goes out only on two frames that read everything; a flicker that
    outlasts the wait stops with nothing sent; another screen stops at once (client run 5, 2026-12-07)."""

    def runtime(self, valid=True):
        return SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=valid),
                               pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))

    def test_the_card_label_unread_on_a_tap_frame_is_read_again(self):
        flicker = unread(CALENDAR, daily.CARD_NODES[daily.XINGHAI])
        for frames in ([CALENDAR, flicker, flicker], [CALENDAR, CALENDAR, flicker],
                       [CALENDAR, flicker, CALENDAR, flicker]):
            with self.subTest(frames=len(frames), confirming=frames[1] is CALENDAR):
                game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), after_shortcut=frames)
                result, rt = play(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "back", "back"])
                self.assertIs(game.sources[0], CALENDAR[1])
        # Unread for longer than OPEN_WAIT: no card tap, the last refusing frame saved.
        game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), after_shortcut=[CALENDAR] + [flicker] * 40)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar"])
        self.assertIs(saved(rt)[0], flicker[1])
        # Another page on a tap frame stops at once, though the calendar would follow.
        for frames in ([CALENDAR, flicker, SHOP], [CALENDAR, CALENDAR, SHOP]):
            with self.subTest(other_at=len(frames)):
                game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), after_shortcut=frames)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar"])
                self.assertIs(saved(rt)[0], SHOP[1])

    def test_the_tab_label_or_reading_unread_on_a_tap_frame_is_read_again(self):
        # 星海拾光 asked, 每日灵感 opening on 朝夕心愿 (game.other): the 星海拾光 label unread, or the score's digits read
        # 「1OO」, on the tab tap's deciding or confirming frame.
        none = daily_page("zhaoxi none", 0)
        label = unread(none, daily.TAB_NODES[daily.XINGHAI])
        score = (none[0], FRAMES["zhaoxi none"].copy(), page_recognizer("zhaoxi none", "1OO"))
        self.assertEqual(daily.classify(SimpleNamespace(_frame_still_valid=lambda f: True), *score)[0], "unsettled")
        for frames in ([label], [none, label], [score], [none, score], [label, none, score]):
            with self.subTest(frames=len(frames), first=frames[0] is none):
                game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), opens_on=daily.ZHAOXI)
                game.other = none
                with queued(game, "open_page", frames):
                    result, rt = play(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", f"tab {daily.XINGHAI}", "back",
                                             "back"])
                self.assertIs(game.sources[1], FRAMES["zhaoxi none"])
        # The reading unread through more than TRANSITION_ALLOWANCE of the wait before the tab tap: waited through.
        game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), opens_on=daily.ZHAOXI)
        game.other = none
        with queued(game, "open_page", [score] * 6):
            result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps[2], f"tab {daily.XINGHAI}")
        # Unread past OPEN_WAIT: no tab tap, that frame saved.
        game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), opens_on=daily.ZHAOXI)
        game.other = none
        with queued(game, "open_page", [none] + [label] * 40):
            result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
        self.assertIs(saved(rt)[0], label[1])
        # The page already showing the asked tab, or another page, on a tap frame stops at once.
        for other, stop in ((daily_page("xinghai", 0), FRAMES["xinghai"]), (SHOP, SHOP[1])):
            for frames in ([label, other], [none, other]):
                with self.subTest(other=stop is SHOP[1], confirming=frames[0] is none):
                    game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), opens_on=daily.ZHAOXI)
                    game.other = none
                    with queued(game, "open_page", frames):
                        result, rt = play(game)
                    self.assertFalse(result)
                    self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
                    self.assertIs(saved(rt)[0], stop)

    def test_the_reading_unread_while_the_page_opens_is_waited_through(self):
        score = (daily_page("xinghai", 0)[0], FRAMES["xinghai"].copy(), page_recognizer("xinghai", "1OO"))
        game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), after_card=[score] * 6)
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "back", "back"])
        game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), after_card=[score] * 40)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
        self.assertIs(saved(rt)[0], score[1])
        self.assertTrue(any("超时" in text for text in rt.logs), rt.logs)
        game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), after_card=[score, score, SHOP])
        result, rt = play(game)
        self.assertFalse(result)
        self.assertIs(saved(rt)[0], SHOP[1])

    def claim_game(self, frames):
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=[BLANK, "layer"])
        return game, queued(game, "settle", frames)

    def test_the_reading_or_the_lit_face_unread_on_a_claim_tap_frame_is_read_again(self):
        lit = XINGHAI_LIT_PAGE
        score = (lit[0], FRAMES["xinghai lit"].copy(), page_recognizer("xinghai lit", "1OO", lit=True))
        face = unread(lit, daily.CIRCLE_LIT)
        for frames in ([score], [lit, score], [face], [lit, face], [score, lit, face]):
            with self.subTest(frames=len(frames), face=frames[-1] is face):
                game, patcher = self.claim_game(frames)
                with patcher:
                    result, rt = play(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "claim", "dismiss", "back", "back"])
                self.assertIs(game.sources[1], FRAMES["xinghai lit"])
                self.assertEqual(self.pending(), set())
        # Unread past OPEN_WAIT: no claim, the record taken back, that frame saved.
        for flicker in (score, face):
            with self.subTest(persistent=flicker is face):
                game, patcher = self.claim_game([flicker] * 40)
                with patcher:
                    result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
                self.assertIs(saved(rt)[0], flicker[1])
                self.assertEqual(self.pending(), set())
        # A reading that differs from the settled one (claimed elsewhere: the claimed circle with its preview), the
        # other tab or another page on a tap frame stops at once, though the lit page would follow.
        for other, stop in ((XINGHAI_PREVIEW_PAGE, FRAMES["xinghai claimed preview"]),
                            (daily_page("zhaoxi none", 0), FRAMES["zhaoxi none"]), (SHOP, SHOP[1])):
            for frames in ([score, other], [lit, other]):
                with self.subTest(stop=other[0].title, confirming=frames[0] is lit):
                    game, patcher = self.claim_game(frames)
                    with patcher:
                        result, rt = play(game)
                    self.assertFalse(result)
                    self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
                    self.assertIs(saved(rt)[0], stop)
                    self.assertEqual(self.pending(), set())
        # The account binding void (a focus change right after the record was written) on a frame of the flicker:
        # stop at once with that frame, no claim, nothing read again.
        from android import account
        binding_frame = np.zeros((1, 1, 3), np.uint8)
        valid = {"binding": True}
        self.identify.side_effect = lambda rt_: account.Binding(KEY, binding_frame)
        original_mark = daily.PendingClaims.mark

        def mark_then_focus_change(record, key):
            original_mark(record, key)
            valid["binding"] = False
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=[BLANK, "layer"])
        CURRENT[:] = [game]
        rt = SimpleNamespace(stopped=False, logs=[], pause=Mock(return_value=True), diagnostic=Mock(),
                             TOUCH_KEY_ATTEMPTS=3, action=game.click,
                             _frame_still_valid=lambda frame: valid["binding"] or frame is not binding_frame)
        rt.log = logger(rt)
        with queued(game, "settle", [score, lit, lit]), \
                patch.object(daily.PendingClaims, "mark", mark_then_focus_change), \
                patch("android.wish_scan.scan", side_effect=empty_scan), \
                patch.object(pages, "screen_now", side_effect=game.screen_now), \
                patch.object(pages, "tap_shortcut", side_effect=game.shortcut), \
                patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
            self.assertFalse(daily.run(rt, daily.XINGHAI))
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
        self.assertIs(saved(rt)[0], score[1])
        self.assertEqual(self.pending(), set())  # nothing went out: taken back

    def test_a_layer_text_unread_is_waited_through_and_never_tapped_on(self):
        layer_ = LAYER_SCREENS["xinghai"]
        title_only, hint_only = unread(layer_, daily.LAYER_HINT), unread(layer_, daily.LAYER_TITLE)
        for frames in ([title_only], [hint_only]):
            self.assertTrue(daily.partial_layer(*frames[0], daily.XINGHAI))
        self.assertFalse(daily.partial_layer(*layer_, daily.XINGHAI))  # both read: the layer itself
        self.assertFalse(daily.partial_layer(*unread(LAYER_SCREENS["monthly"], daily.LAYER_HINT), daily.XINGHAI))
        self.assertFalse(daily.partial_layer(*unread(layer_, daily.LAYER_HINT), daily.ZHAOXI))
        for node, result in ((actions.MODAL_CLOSE, hit([929, 177, 36, 36])), (actions.QUIT_TITLE, None)):
            changed = (lambda node_, override=None, node=node, result=result:
                       result if node_ == node else title_only[2](node_, override))
            self.assertFalse(daily.partial_layer(title_only[0], title_only[1], changed, daily.XINGHAI))
        cases = {"deciding": ([layer_, hint_only, "layer"], ()), "confirming": ([layer_, layer_, title_only, "layer"], ()),
                 "both": ([layer_, title_only, layer_, hint_only, "layer"], ()),
                 "before the tap": ([title_only, hint_only, title_only, "layer"], ()),
                 "after the tap": (["layer"], [hint_only, title_only, hint_only])}
        for name, (after_claim, after_dismiss) in cases.items():
            with self.subTest(case=name):
                game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=after_claim,
                            after_dismiss=after_dismiss)
                result, rt = play(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "claim", "dismiss", "back", "back"])
                self.assertIs(game.sources[2], layer_[1])
        # Unread past the dismissal's wait: no blank tap, the claim's record kept, that frame saved; and past the
        # claim's wait before any layer showed whole.
        for after_claim, words in (([layer_] + [hint_only] * 40, "在点之前变了"), ([hint_only] * 40, "没有看到它变成已领取")):
            with self.subTest(words=words):
                game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=after_claim)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "claim"])
                self.assertIs(saved(rt)[0], hint_only[1])
                self.assertTrue(any(words in text for text in rt.logs), rt.logs)
                self.assertEqual(self.pending(), {"xinghai:0"})
        # Another screen (nothing of the layer over the tab) on a tap frame stops at once.
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE,
                    after_claim=[layer_, hint_only, SHOP, "layer"])
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "claim"])
        self.assertIs(saved(rt)[0], SHOP[1])

    def test_the_page_unsettled_after_the_claim_is_waited_for_until_the_deadline(self):
        # The claimed page with its score's digits read 「1OO」 on two frames (past TRANSITION_ALLOWANCE on the test
        # clock, within AFTER_DISMISS_WAIT): waited for.
        claimed = (XINGHAI_PREVIEW_PAGE[0], FRAMES["xinghai claimed preview"].copy(),
                   page_recognizer("xinghai claimed preview", "1OO"))
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=["layer"],
                    after_dismiss=[claimed] * 2)
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "claim", "dismiss", "back", "back"])
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=["layer"],
                    after_dismiss=[claimed] * 40)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "claim", "dismiss"])
        self.assertIs(saved(rt)[0], claimed[1])
        self.assertTrue(any("没有看到它变成已领取" in text for text in rt.logs), rt.logs)
        self.assertEqual(self.pending(), {"xinghai:0"})
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=["layer"],
                    after_dismiss=[claimed, claimed, SHOP])
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "claim", "dismiss"])
        self.assertIs(saved(rt)[0], SHOP[1])
        # Such a frame starts the settling over: claimed, unsettled, claimed is not yet two settled frames.
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=["layer"],
                    after_dismiss=[XINGHAI_PREVIEW_PAGE, claimed, XINGHAI_PREVIEW_PAGE, SHOP])
        result, rt = play(game)
        self.assertFalse(result)
        self.assertIs(saved(rt)[0], SHOP[1])

    def test_the_tab_unread_at_the_start_is_read_again(self):
        # Codex p8-unit6-r1, 2: a run started where a stopped one left 每日灵感 (to_hud before the task).
        zhaoxi = daily_page("zhaoxi none", 0)
        flicker = unread(zhaoxi, daily.TAB_NODES[daily.ZHAOXI])
        rest = [CALENDAR] * 4 + [HUD_SCREEN]
        for frames in ([flicker, flicker] + [zhaoxi] * 3, [zhaoxi, flicker, zhaoxi, zhaoxi],
                       [zhaoxi, zhaoxi, flicker, zhaoxi, zhaoxi]):
            with self.subTest(frames=len(frames), first=frames[0] is zhaoxi):
                rt, rejected = self.runtime(), []
                with patch.object(pages, "screen_now", side_effect=frames + rest), \
                        patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
                    self.assertTrue(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
                self.assertEqual((rt.action.call_count, rejected), (2, []))
                self.assertIs(rt.action.call_args_list[0].kwargs["source_frame"], zhaoxi[1])
        for frames in ([flicker] * 40, [zhaoxi] + [flicker] * 40):  # unread past OPEN_WAIT: refused, no arrow
            with self.subTest(persistent=len(frames)):
                rt, rejected = self.runtime(), []
                with patch.object(pages, "screen_now", side_effect=frames), \
                        patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
                    self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
                rt.action.assert_not_called()
                self.assertIs(rejected[0][0], flicker[1])
        # Once 每日灵感 was left (奇想日历 after its arrow), 每日灵感 again with its tab unread is refused at once
        # (Codex p8-unit6-r2, 1), even with the HUD next.
        rt, rejected = self.runtime(), []
        with patch.object(pages, "screen_now", side_effect=[zhaoxi, zhaoxi, zhaoxi, CALENDAR, flicker, HUD_SCREEN]), \
                patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
            self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
        self.assertEqual(rt.action.call_count, 1)
        self.assertIs(rejected[0][0], flicker[1])
        rt, rejected = self.runtime(), []  # another page on a tap frame still refuses at once
        with patch.object(pages, "screen_now", side_effect=[zhaoxi, flicker, SHOP] + [zhaoxi] * 10 + rest), \
                patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
            self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
        rt.action.assert_not_called()
        self.assertIs(rejected[0][0], SHOP[1])

    def test_the_tab_unread_on_the_way_back_is_read_again(self):
        zhaoxi = daily_page("zhaoxi none", 0)
        flicker = unread(zhaoxi, daily.TAB_NODES[daily.ZHAOXI])  # no tab told
        rest = [CALENDAR] * 4 + [HUD_SCREEN]
        for frames in ([flicker, flicker] + [zhaoxi] * 3, [zhaoxi, flicker, zhaoxi, zhaoxi],
                       [zhaoxi, zhaoxi, flicker, zhaoxi, zhaoxi], [flicker, zhaoxi, flicker, zhaoxi, zhaoxi]):
            with self.subTest(frames=len(frames), first=frames[0] is zhaoxi):
                rt = self.runtime()
                with patch.object(pages, "screen_now", side_effect=frames + rest), \
                        patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
                    self.assertTrue(daily.back_home(rt, daily.ZHAOXI))
                self.assertEqual(rt.action.call_count, 2)
                self.assertIs(rt.action.call_args_list[0].kwargs["source_frame"], zhaoxi[1])
        # Unread past OPEN_WAIT on the first look or on a tap frame: no arrow, that frame kept.
        for frames, raised in (([flicker] * 40, daily.Stop), ([zhaoxi] + [flicker] * 40, pages.FrameMismatch)):
            with self.subTest(raised=raised.__name__):
                rt = self.runtime()
                with patch.object(pages, "screen_now", side_effect=frames), \
                        patch("time.monotonic", side_effect=itertools.count(0, .5).__next__), \
                        self.assertRaises(raised) as caught:
                    daily.back_home(rt, daily.ZHAOXI)
                error = caught.exception
                self.assertIs(error.frames[0] if raised is daily.Stop else error.frame, flicker[1])
                rt.action.assert_not_called()
        # The other tab after a flicker stops at once (first look, or a tap frame).
        xinghai = daily_page("xinghai", 0)
        for frames in ([flicker, xinghai], [zhaoxi, flicker, xinghai], [zhaoxi, zhaoxi, xinghai]):
            with self.subTest(other_at=len(frames)):
                rt = self.runtime()
                with patch.object(pages, "screen_now", side_effect=frames + [zhaoxi] * 10 + rest), \
                        patch("time.monotonic", side_effect=itertools.count(0, .5).__next__), \
                        self.assertRaises((daily.Stop, pages.FrameMismatch)) as caught:
                    daily.back_home(rt, daily.ZHAOXI)
                error = caught.exception
                self.assertIs(error.frames[0] if isinstance(error, daily.Stop) else error.frame, xinghai[1])
                rt.action.assert_not_called()
        # Frames voided by focus changes spend the attempts: no endless look, no arrow.
        rt = self.runtime(valid=False)
        with patch.object(pages, "screen_now", side_effect=[zhaoxi] * 10), \
                patch("time.monotonic", side_effect=itertools.count(0, .5).__next__), \
                self.assertRaises(daily.Stop) as caught:
            daily.back_home(rt, daily.ZHAOXI)
        self.assertIn("返回次数用完了", str(caught.exception))
        rt.action.assert_not_called()


if __name__ == "__main__":
    unittest.main()
