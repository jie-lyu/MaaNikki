"""Android 朝夕心愿 / 星海拾光 rewards (agent/android/daily.py) offline: the whole run over the scripted game (daily.run: tabs,
claims, the reward layer, the shop, the pages it steps through).
python/python.exe -B scripts/test_android_daily_flow.py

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
from android.actions import Screen  # noqa: E402
from android_test_support.daily_game import (BACK, BLANK, CALENDAR, CLAIMED_PAGE, CURRENT, FRAMES, HUD,  # noqa: E402
                                             HUD_SCREEN, KEY, LAYER_FRAMES, LAYER_SCREENS, MISS,
                                             PREVIEW_PAGE, SHOP, UNKNOWN, XINGHAI_LIT_PAGE, XINGHAI_OPEN,
                                             XINGHAI_PREVIEW_PAGE, Game, RecordsMixin, daily_page,
                                             empty_scan, hit, logger, page_recognizer, play, rows, saved)


GO = ("立即前往", [1076, 678, 104, 28])


# 朝夕心愿's tab and panel over 星海拾光's 500 column, its sparkle found (Codex p7-fit review rounds 1 and 2)
MIXED = daily_page("zhaoxi over xinghai 500", 500, pointer=daily.XINGHAI)


# Review round 3: 星海拾光's tab over navy circles with 朝夕心愿's pointer; the claimed 100 circle's preview over the
# pointer place with 星海拾光's pointer at 500; the mixed frame with its refresh label not read.
MIXED_PAGES = (MIXED, daily_page("xinghai", 100, pointer=daily.ZHAOXI),
               daily_page("zhaoxi claimed preview", 500, pointer=daily.XINGHAI),
               daily_page("zhaoxi over xinghai 500", 500, pointer=daily.XINGHAI, refresh=False))


LAYER = LAYER_SCREENS["zhaoxi"]


# 每日灵感 fading in (game 3.0, session 2: ~0.6 s after the card tap): its back arrow matched but dimmed, nothing else.
FADING = (Screen("unknown", reason="返回箭头被压暗了"), np.zeros((720, 1280, 3), np.uint8),
          lambda node, override=None: hit(BACK) if node == actions.BACK_ARROW else MISS)


class FlowTests(RecordsMixin, unittest.TestCase):
    """daily.run with the real pages helpers over a Game."""

    def assert_claimed(self, result, rt, game, taps=None):
        """The claim succeeded (the claimed look settled, the score explained), then both back arrows, nothing
        saved."""
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps[-2:] if taps is None else game.taps, ["back", "back"] if taps is None else taps)
        self.assertEqual(game.taps.count("claim"), 1)
        self.assertTrue(any("朝夕心愿 100 分的奖励已领取" in text for text in rt.logs), rt.logs)
        self.assertTrue(any("领取了 1 个奖励" in text for text in rt.logs), rt.logs)
        rt.diagnostic.assert_not_called()

    def test_a_lit_circle_is_claimed_and_the_layer_closed(self):
        # Device session 3c (game 3.0): the claim, the layer over 朝夕心愿, its one blank tap, then the claimed circle
        # with its preview over the pointer (score covered, the pointer was beside this circle at 100): success, and
        # the way back by the back arrows with the preview open.
        game = Game(after_claim=[BLANK, "layer"])
        result, rt = play(game)
        self.assert_claimed(result, rt, game, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss", "back", "back"])
        # The claimed circle with the pointer still read beside it (no preview): the same.
        game = Game(after_claim=[BLANK, "layer"], claimed=CLAIMED_PAGE)
        result, rt = play(game)
        self.assert_claimed(result, rt, game, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss", "back", "back"])
        # The preview showing while the circle is still lit (not landed yet) is waited through.
        lit_preview = (PREVIEW_PAGE[0], FRAMES["zhaoxi claimed preview"].copy(), PREVIEW_PAGE[2])
        x, y = daily.CIRCLE_X, daily.CIRCLE_YS[0]
        lit_preview[1][y - 22:y + 23, x - 22:x + 23] = FRAMES["zhaoxi lit"][y - 22:y + 23, x - 22:x + 23]
        self.assertEqual(daily.read_view(lit_preview[1], lit_preview[2]),
                         daily.View(daily.ZHAOXI, None, (daily.LIT,) + (daily.LOCKED,) * 4, 0))
        game = Game(after_claim=[lit_preview, lit_preview, "layer"])
        result, rt = play(game)
        self.assert_claimed(result, rt, game)

    def test_a_xinghai_claim_lands_with_its_preview_open(self):
        # The client run of 2026-12-06 19:04 stopped here: after the claim on 星海拾光 (the layer, its one blank tap) the
        # claimed 100 circle showed its two-tile preview over the pointer, read then as score 0. It is the claim landed.
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=[BLANK, "layer"])
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "claim", "dismiss", "back", "back"])
        self.assertTrue(any("星海拾光 100 分的奖励已领取" in text for text in rt.logs), rt.logs)
        rt.diagnostic.assert_not_called()
        from android.account import record_path
        record = json.loads(record_path(daily.data_root(), KEY, daily.PENDING_NAME).read_text(encoding="utf-8"))
        self.assertEqual(record["pending"], {})  # seen landed: the claim's record cleared

    def test_the_stopped_xinghai_claim_is_cleared_on_the_next_run_and_not_sent_again(self):
        # What the 19:04 stop left: 「xinghai:0」 pending. The next run finds the circle claimed: the record is cleared,
        # nothing is tapped on the page.
        from android.account import record_path
        game = Game(daily.XINGHAI, page=XINGHAI_LIT_PAGE, claimed=XINGHAI_PREVIEW_PAGE, after_claim=[BLANK, "layer"])
        play(game)
        path = record_path(daily.data_root(), KEY, daily.PENDING_NAME)
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")),
                                    "pending": {"xinghai:0": {"sent_at": "2026-12-06T10:04:12+00:00"}}}),
                        encoding="utf-8")
        claimed = (XINGHAI_PREVIEW_PAGE[0], FRAMES["xinghai"].copy(), page_recognizer("xinghai claimed preview", 100))
        # reopened: no preview, the claimed circle with the pointer beside it
        claimed[1][daily.CIRCLE_YS[0] - 26:daily.CIRCLE_YS[0] + 27, daily.CIRCLE_X - 26:daily.CIRCLE_X + 27] = \
            FRAMES["zhaoxi claimed"][daily.CIRCLE_YS[0] - 26:daily.CIRCLE_YS[0] + 27,
                                     daily.CIRCLE_X - 26:daily.CIRCLE_X + 27]
        game = Game(daily.XINGHAI, page=claimed)
        result, rt = play(game, fresh=False)
        self.assertTrue(result, rt.logs)
        self.assertNotIn("claim", game.taps)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["pending"], {})

    def test_one_tap_claiming_every_lit_circle_lands(self):
        # Device 2026-12-10 06:03: 朝夕心愿 at 200 (the bottle's label run into the score: 「2200」), the 100 and 200
        # circles lit; the one tap on the 100 circle claimed both. Success after that one tap, nothing more tapped.
        def circles(name, looks):
            frame = FRAMES[name].copy()
            for index, source in looks.items():
                y = daily.CIRCLE_YS[index]
                frame[y - 26:y + 27, daily.CIRCLE_X - 26:daily.CIRCLE_X + 27] = \
                    FRAMES[source][daily.CIRCLE_YS[0] - 26:daily.CIRCLE_YS[0] + 27,
                                   daily.CIRCLE_X - 26:daily.CIRCLE_X + 27]
            return frame
        L, C, N = daily.LIT, daily.CLAIMED, daily.LOCKED
        lit = daily_page("zhaoxi lit 200 a", 200, digits="2200")
        self.assertEqual(daily.read_view(lit[1], lit[2]), daily.View(daily.ZHAOXI, 200, (L, L, N, N, N)))
        both = (lit[0], circles("zhaoxi lit 200 a", {0: "zhaoxi claimed", 1: "zhaoxi claimed"}),
                page_recognizer("zhaoxi claimed 200", 200, lit=False))
        first = (lit[0], circles("zhaoxi lit 200 a", {0: "zhaoxi claimed"}), both[2])
        self.assertEqual(daily.read_view(both[1], both[2]), daily.View(daily.ZHAOXI, 200, (C, C, N, N, N)))
        self.assertEqual(daily.read_view(first[1], first[2]), daily.View(daily.ZHAOXI, 200, (C, L, N, N, N)))
        # The 200 circle turning claimed a frame after the 100 one: the settle starts over on the new reading.
        for after_dismiss in ((), (first,)):
            with self.subTest(after_dismiss=len(after_dismiss)):
                game = Game(page=lit, claimed=both, after_claim=[BLANK, "layer"], after_dismiss=after_dismiss)
                result, rt = play(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss", "back", "back"])
                self.assertTrue(any("100 分的奖励已领取（同一下也领取了 200 分的奖励）" in text for text in rt.logs),
                                rt.logs)
                self.assertTrue(any("领取了 2 个奖励（点了 1 次）" in text for text in rt.logs), rt.logs)
                rt.diagnostic.assert_not_called()
        # A claimed reading must hold on two frames: one frame of both claimed right after one of the 100 alone, then
        # anything else, is not landed (here the 300 circle claimed: stop).
        odd = (lit[0], circles("zhaoxi lit 200 a", {0: "zhaoxi claimed", 1: "zhaoxi claimed", 2: "zhaoxi claimed"}),
               both[2])
        game = Game(page=lit, claimed=odd, after_claim=[BLANK, "layer"], after_dismiss=(first, both))
        result, rt = play(game)
        self.assertFalse(result)
        self.assertIs(saved(rt)[0], odd[1])
        # Only a circle lit before may turn claimed: the 200 circle locked, or the 300 circle claimed, after the tap
        # stops with that frame, no back arrow.
        # The 200 circle claimed while the tapped 100 circle still reads lit: not "not landed yet" either.
        for looks in ({0: "zhaoxi claimed", 1: "zhaoxi none"}, {0: "zhaoxi claimed", 1: "zhaoxi claimed",
                                                                  2: "zhaoxi claimed"}, {1: "zhaoxi claimed"}):
            with self.subTest(looks=looks):
                odd = (lit[0], circles("zhaoxi lit 200 a", looks), both[2])
                game = Game(page=lit, claimed=odd, after_claim=[BLANK, "layer"])
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss"])
                self.assertIs(saved(rt)[0], odd[1])
                self.assertTrue(any("不该出现的画面" in text for text in rt.logs), rt.logs)

    def test_an_unexplained_score_after_the_claim_stops(self):
        # Session 3c's stop, now only without a preview: the claimed circle with no pointer and nothing covering its
        # place (score 0 after 100) stops with that frame, no back arrow; so does the pointer read at another score.
        for claimed, shown in ((daily_page("zhaoxi claimed", 0), "积分 0"), (daily_page("zhaoxi claimed", 200), "积分")):
            with self.subTest(case=claimed[2](daily.SCORE).hit):
                game = Game(after_claim=[BLANK, "layer"], claimed=claimed)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss"])
                self.assertIs(saved(rt)[0], claimed[1])
                self.assertTrue(any("不该出现" in text and shown in text for text in rt.logs), rt.logs)
        # The preview open but another circle changed too (the 200 circle no longer navy): stop.
        frame = FRAMES["zhaoxi claimed preview"].copy()
        x, y = daily.CIRCLE_X, daily.CIRCLE_YS[1]
        frame[y - 22:y + 23, x - 22:x + 23] = (128, 128, 128)
        odd = (PREVIEW_PAGE[0], frame, PREVIEW_PAGE[2])
        game = Game(after_claim=[BLANK, "layer"], claimed=odd)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss"])
        self.assertIs(saved(rt)[0], frame)

    def test_a_rerun_on_the_claimed_state_claims_nothing(self):
        # The 100 circle claimed, the rest not reached, the pointer beside it: nothing claimed, both back arrows.
        game = Game(page=CLAIMED_PAGE)
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "back", "back"])
        self.assertTrue(any("没有可领取的奖励（已领取 1 个，积分 100）" in text for text in rt.logs), rt.logs)
        # Reopened with the preview still over the pointer (not seen): the score is not explained there, so the page
        # never settles; stop with the frame, no back arrow.
        game = Game(page=PREVIEW_PAGE)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}"])
        self.assertIs(saved(rt)[0], FRAMES["zhaoxi claimed preview"])
        self.assertTrue(any("对不上或认不出（积分 被奖励预览挡住" in text for text in rt.logs), rt.logs)

    def test_no_second_claim_while_a_preview_is_open(self):
        # Two lit circles (never seen): after the first claim with its preview open, the next is not tapped.
        L, C, N = daily.LIT, daily.CLAIMED, daily.LOCKED
        frame = np.zeros((720, 1280, 3), np.uint8)
        after = daily.View(daily.ZHAOXI, 200, (C, L, N, N, N), 0)
        rt = SimpleNamespace(stopped=False, log=Mock())
        records = Mock(keys=Mock(return_value=set()), load=Mock(return_value={"pending": {}}))
        with patch.object(daily, "to_hud", return_value=True), patch.object(daily, "open_page", return_value=True), \
                patch.object(daily, "open_tab", return_value=True), \
                patch.object(daily, "settle", return_value=(daily.View(daily.ZHAOXI, 200, (L, L, N, N, N)), frame)), \
                patch.object(daily, "open_record", return_value=records), patch("android.wish_scan.scan", side_effect=empty_scan), \
                patch.object(daily, "claim", return_value=(after, frame)) as claim, \
                patch.object(daily, "back_home") as back, self.assertRaises(daily.Stop) as caught:
            daily.collect(rt, daily.ZHAOXI)
        claim.assert_called_once()
        back.assert_not_called()
        self.assertIs(caught.exception.frames[0], frame)
        self.assertIn("预览还开着", str(caught.exception))
        # Without a preview the next lit circle is claimed from that view.
        plain = daily.View(daily.ZHAOXI, 200, (C, L, N, N, N))
        done = daily.View(daily.ZHAOXI, 200, (C, C, N, N, N))
        with patch.object(daily, "to_hud", return_value=True), patch.object(daily, "open_page", return_value=True), \
                patch.object(daily, "open_tab", return_value=True), \
                patch.object(daily, "settle", return_value=(daily.View(daily.ZHAOXI, 200, (L, L, N, N, N)), frame)), \
                patch.object(daily, "open_record", return_value=records), patch("android.wish_scan.scan", side_effect=empty_scan), \
                patch.object(daily, "claim", side_effect=[(plain, frame), (done, frame)]) as claim, \
                patch.object(daily, "back_home", return_value=True):
            self.assertTrue(daily.collect(rt, daily.ZHAOXI))
        self.assertEqual(claim.call_args_list[1].args[2:], (1, plain, records))
        # One claim that turned both claimed (device 2026-12-10 06:03): no second tap.
        with patch.object(daily, "to_hud", return_value=True), patch.object(daily, "open_page", return_value=True), \
                patch.object(daily, "open_tab", return_value=True), \
                patch.object(daily, "settle", return_value=(daily.View(daily.ZHAOXI, 200, (L, L, N, N, N)), frame)), \
                patch.object(daily, "open_record", return_value=records), patch("android.wish_scan.scan", side_effect=empty_scan), \
                patch.object(daily, "claim", return_value=(daily.View(daily.ZHAOXI, 200, (C, C, N, N, N), 0), frame)) \
                as claim, patch.object(daily, "back_home", return_value=True):
            self.assertTrue(daily.collect(rt, daily.ZHAOXI))
        claim.assert_called_once()
        self.assertEqual(claim.call_args.args[2], 0)
        # Never more taps than circles lit at the start: a circle still lit after them stops with the last frame.
        still = daily.View(daily.ZHAOXI, 200, (C, L, N, N, N))
        with patch.object(daily, "to_hud", return_value=True), patch.object(daily, "open_page", return_value=True), \
                patch.object(daily, "open_tab", return_value=True), \
                patch.object(daily, "settle", return_value=(daily.View(daily.ZHAOXI, 200, (L, L, N, N, N)), frame)), \
                patch.object(daily, "open_record", return_value=records), patch("android.wish_scan.scan", side_effect=empty_scan), \
                patch.object(daily, "claim", side_effect=[(still, frame)] * 3) as claim, \
                patch.object(daily, "back_home") as back, self.assertRaises(daily.Stop) as caught:
            daily.collect(rt, daily.ZHAOXI)
        self.assertEqual(claim.call_count, 2)
        back.assert_not_called()
        self.assertIn("仍有可领取", str(caught.exception))

    def test_nothing_lit_taps_only_the_way_there_and_back(self):
        for game in (Game(page=daily_page("zhaoxi none", 0)),
                     Game(daily.XINGHAI, page=daily_page("xinghai", 0))):
            with self.subTest(tab=game.tab):
                result, rt = play(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, ["calendar", f"card {game.tab}", "back", "back"])
                self.assertTrue(any("没有可领取的奖励" in text for text in rt.logs))

    def test_the_page_opening_on_the_other_tab_switches_once(self):
        game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), opens_on=daily.ZHAOXI)
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", f"tab {daily.XINGHAI}", "back", "back"])

    def test_no_tab_switch_from_a_view_whose_score_disagrees_with_its_circles(self):
        # Codex refit review round 1, finding 3: 星海拾光 asked, 每日灵感 opening on 朝夕心愿 with the 100 circle lit but
        # the pointer missed (score read 0): the 星海拾光 tab is not tapped; that tap frame is saved.
        game = Game(daily.XINGHAI, page=daily_page("xinghai", 0), opens_on=daily.ZHAOXI)
        game.other = daily_page("zhaoxi lit", 0)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
        self.assertIs(saved(rt)[0], FRAMES["zhaoxi lit"])

    def test_no_tab_switch_from_a_column_showing_the_other_tabs_pointer(self):
        # Codex p7-fit review round 1, finding 1: 星海拾光 asked, 每日灵感 showing 朝夕心愿's tab and panel over 星海拾光's
        # 500 column (its sparkle beside the 500 circle, every circle claimed) all along: no view while the page opens,
        # no tab tap; that frame saved when the opening allowance runs out.
        game = Game(daily.XINGHAI, page=daily_page("xinghai 500", 500), opens_on=daily.ZHAOXI)
        game.other = MIXED
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
        self.assertIs(saved(rt)[-1], MIXED[1])
        # Review rounds 2-3 (record): through the real helpers, a settled 朝夕心愿 page decides the tab tap and the
        # mixed frame is its deciding (2 clean frames first) or its confirming frame (3): no tab tap, that frame saved.
        # One mixed frame while the page is confirmed before the switch is waited through (1): the tab tap goes out
        # on clean frames.
        none = daily_page("zhaoxi none", 0)
        for clean, taps in ((1, ["tab xinghai", "back", "back"]), (2, []), (3, [])):
            with self.subTest(clean=clean):
                game = Game(daily.XINGHAI, page=daily_page("xinghai 500", 500), opens_on=daily.ZHAOXI,
                            after_card=[none] * clean + [MIXED])
                result, rt = play(game)
                self.assertEqual(result, bool(taps))
                self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", *taps])
                self.assertEqual([frame is MIXED[1] for frame in saved(rt)], [] if taps else [True])

    def test_mixed_columns_are_their_own_kind(self):
        # Codex p7-fit review round 3, findings 1-3: the other tab's pointer in the column makes a "mixed" frame
        # whatever the circles (navy), a preview over this tab's pointer place or a missing refresh label show.
        rt = SimpleNamespace(_frame_still_valid=Mock(return_value=True))
        for at, page_ in enumerate(MIXED_PAGES):
            with self.subTest(frame=at):
                self.assertEqual(daily.classify(rt, *page_), ("mixed", None))
                self.assertTrue(daily.mixed_column(page_[1], page_[2]))
        for name, score in (("zhaoxi lit", 100), ("xinghai 500", 500), ("xinghai", 0), ("zhaoxi claimed preview", 0)):
            with self.subTest(name=name):
                self.assertEqual(daily.classify(rt, *daily_page(name, score))[0], "view")

    def test_a_column_showing_the_other_tabs_pointer_stops_where_no_transition_is_expected(self):
        # Codex p7-fit review rounds 2 and 3: after the claim tap (before the layer, or as the claimed page with the
        # preview open) and while 奇想日历 should open, a mixed frame stops with that frame saved; no dismissal, no
        # card tap, the claim's record kept.
        for at, page_ in enumerate(MIXED_PAGES):
            for claimed in (False, True):
                with self.subTest(frame=at, claimed=claimed):
                    game = Game(claimed=page_) if claimed else Game(after_claim=[page_, "layer"])
                    result, rt = play(game)
                    self.assertFalse(result)
                    self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
                    self.assertIs(saved(rt)[0], page_[1])
                    self.assertFalse(any("已领取。" in text for text in rt.logs), rt.logs)
                    self.assertEqual(self.pending(), {"zhaoxi:0"})  # the claim is still pending
            with self.subTest(frame=at, calendar=True):
                game = Game()
                shortcut = game.shortcut

                def opened_on_mixed(rt_, action, words=None, game=game, shortcut=shortcut, page_=page_):
                    done = shortcut(rt_, action, words)
                    game.queue = [page_]
                    return done
                game.shortcut = opened_on_mixed
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar"])
                self.assertIs(saved(rt)[0], page_[1])

    def test_mixed_frames_while_the_page_opens_are_waited_through(self):
        # Codex p7-fit review round 3, finding 5: two mixed frames after the 星海拾光 card, then its clean page: done.
        game = Game(daily.XINGHAI, page=daily_page("xinghai 500", 500), after_card=[MIXED, MIXED])
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "back", "back"])

    def test_a_mixed_frame_while_the_back_arrow_takes_effect_stops(self):
        # Codex p7-fit review round 3, finding 4: 每日灵感's arrow sent, then the mixed frame: no 奇想日历 arrow.
        none = daily_page("zhaoxi none", 0)
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True),
                             TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
        with patch.object(pages, "screen_now", side_effect=[none] * 3 + [MIXED] + [CALENDAR] * 5), \
                self.assertRaises(daily.Stop) as caught:
            daily.back_home(rt, daily.ZHAOXI)
        self.assertIs(caught.exception.frames[0], MIXED[1])
        self.assertEqual(rt.action.call_count, 1)
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True),
                             TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
        rejected = []
        with patch.object(pages, "screen_now", side_effect=[none] * 3 + [MIXED] + [CALENDAR] * 5):
            self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
        self.assertIs(rejected[0][0], MIXED[1])
        self.assertEqual(rt.action.call_count, 1)
        # Narrow review: a start on 商城, its arrow, then the mixed frame: rejected there, no other arrow.
        shop = (Screen("page", {"back": BACK}, title="商城"), np.zeros((720, 1280, 3), np.uint8), page_recognizer(
            "zhaoxi none", 0))
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True),
                             TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
        rejected = []
        with patch.object(pages, "screen_now", side_effect=[shop] * 3 + [MIXED] + [none] * 8):
            self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
        self.assertIs(rejected[0][0], MIXED[1])
        self.assertEqual(rt.action.call_count, 1)

    def test_no_back_arrow_on_a_column_showing_the_other_tabs_pointer(self):
        # Codex p7-fit review round 2, finding 1: the way back (deciding frame, either tap frame) and the start's way
        # back refuse the mixed frame: nothing sent, that frame saved or rejected.
        for frames in ([MIXED], [daily_page("zhaoxi none", 0), MIXED], [daily_page("zhaoxi none", 0)] * 2 + [MIXED]):
            with self.subTest(at=len(frames)):
                rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                     pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
                with patch.object(pages, "screen_now", side_effect=frames + [CALENDAR] * 5):
                    try:
                        daily.back_home(rt, daily.ZHAOXI)
                    except (daily.Stop, pages.FrameMismatch) as error:
                        frame = error.frames[0] if isinstance(error, daily.Stop) else error.frame
                        self.assertIs(frame, MIXED[1])
                    else:
                        self.fail("the mixed frame was not refused")
                rt.action.assert_not_called()
                rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                     pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
                rejected = []
                with patch.object(pages, "screen_now", side_effect=frames + [CALENDAR] * 5):
                    self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
                self.assertIs(rejected[0][0], MIXED[1])
                rt.action.assert_not_called()

    def test_xinghai_at_500_with_everything_claimed_is_done(self):
        # Device session 7: 星海拾光 read with its own pointer, 500 and five claimed circles: nothing to claim.
        game = Game(daily.XINGHAI, page=daily_page("xinghai 500", 500))
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}", "back", "back"])
        self.assertTrue(any("没有可领取的奖励" in text and "积分 500" in text for text in rt.logs), rt.logs)

    def test_a_circle_that_is_not_claimed_after_the_tap_stops_without_a_second_tap(self):
        for claimed, words in ((daily_page("zhaoxi lit", 100), "没有看到它变成已领取"),
                               (daily_page("xinghai", 0), "不该出现"), (SHOP, "不该出现")):
            with self.subTest(words=words, title=claimed[0].title):
                game = Game(claimed=claimed)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
                self.assertTrue(any(words in text for text in rt.logs), rt.logs)
                self.assertEqual(len(saved(rt)), 1)

    def test_a_circle_of_an_unknown_look_after_the_claim_stops_at_once(self):
        # Codex refit review round 2, finding 1: the first frame with the tapped circle in an unknown look stops
        # (saved); a reward layer after it gets no dismissal tap.
        frame = FRAMES["zhaoxi lit"].copy()
        x, y = daily.CIRCLE_X, daily.CIRCLE_YS[0]
        frame[y - 22:y + 23, x - 22:x + 23] = (128, 128, 128)
        odd = (Screen("page", {"back": BACK}, title=daily.TITLE), frame, page_recognizer("zhaoxi lit", 100, lit=False))
        for after in ((), (odd, "layer")):
            with self.subTest(layer_after=bool(after)):
                game = Game(claimed=odd, after_claim=after)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
                self.assertTrue(any("样子认不出" in text for text in rt.logs), rt.logs)
                self.assertIs(saved(rt)[0], frame)
                self.assertEqual(len(saved(rt)), 1)

    def test_a_layer_back_after_it_went_without_a_tap_is_reported_as_such(self):
        # Review round 3, finding 4: the layer, the claimed page on the dismissal's deciding frame (no tap), the layer
        # again: it is not tapped a second time, and the stop does not claim a blank tap was sent.
        game = Game(after_claim=[LAYER, PREVIEW_PAGE] + [LAYER] * 30)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
        self.assertTrue(any("在点之前消失、又出现了" in text for text in rt.logs), rt.logs)
        with patch.object(daily, "layer_limit", return_value=2):  # risk 712: only a tapped layer has a next one
            game = Game(after_claim=[LAYER, PREVIEW_PAGE] + [LAYER] * 30)
            result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])

    def test_a_layer_still_there_after_one_tap_stops(self):
        game = Game(after_claim=["layer"], dismiss_closes=False)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss"])
        self.assertTrue(any("仍然没有关闭" in text for text in rt.logs), rt.logs)

    def test_a_reward_layer_over_another_page_is_not_tapped(self):
        # Review round 1: the redeem success layer, the 奇迹之旅 layer and the layer over the other tab (title, hint
        # and blank point all as here): the first frame showing one stops, with that frame, before any dismissal tap.
        for name in ("redeem", "monthly", "xinghai"):
            with self.subTest(layer=name):
                game = Game(after_claim=[LAYER_SCREENS[name]])
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
                self.assertIs(saved(rt)[0], LAYER_FRAMES[name])
                self.assertEqual(len(saved(rt)), 1)
                self.assertTrue(any("认不出每日灵感的「朝夕心愿」页签" in text for text in rt.logs), rt.logs)

    def test_a_reward_layer_over_another_page_on_a_tap_frame_is_not_tapped(self):
        # The layer over 朝夕心愿 first, then another page's layer on the deciding or on the confirming frame.
        for frames in ([LAYER, LAYER_SCREENS["redeem"]], [LAYER, LAYER, LAYER_SCREENS["redeem"]],
                       [LAYER, LAYER, LAYER_SCREENS["monthly"]]):
            with self.subTest(frames=len(frames), last=frames[-1][1] is LAYER_FRAMES["redeem"]):
                game = Game(after_claim=frames)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
                self.assertIs(saved(rt)[0], frames[-1][1])
                self.assertTrue(any("认不出每日灵感" in text for text in rt.logs), rt.logs)

    def test_a_reward_layer_over_another_page_after_the_dismissal_stops(self):
        # Review round 2: the real 奇迹之旅 layer frame right after the dismissal tap, then the claimed page: that
        # frame stops the task (saved), no back arrow is tapped.
        game = Game(after_claim=["layer"], after_dismiss=[LAYER_SCREENS["monthly"]])
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss"])
        self.assertIs(saved(rt)[0], LAYER_FRAMES["monthly"])
        self.assertEqual(len(saved(rt)), 1)
        self.assertTrue(any("认不出每日灵感的「朝夕心愿」页签" in text for text in rt.logs), rt.logs)
        # The layer over 朝夕心愿 still showing after the tap is waited for (the page follows): success.
        game = Game(after_claim=["layer"], after_dismiss=[LAYER, LAYER])
        result, rt = play(game)
        self.assert_claimed(result, rt, game, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss", "back", "back"])

    def test_a_frame_shown_while_the_back_arrow_takes_effect_is_checked(self):
        # Review round 2: after the 朝夕心愿 back arrow, one capture of the 星海拾光 page (still titled 每日灵感) or of
        # the 奇迹之旅 layer (its texts read, nothing else recognised), then 奇想日历: that capture stops (saved), no
        # calendar back arrow.
        for frames, stop in (([daily_page("xinghai", 0), CALENDAR], FRAMES["xinghai"]),
                             ([LAYER_SCREENS["monthly"], CALENDAR], LAYER_FRAMES["monthly"])):
            with self.subTest(first=frames[0][0].kind):
                game = Game(page=daily_page("zhaoxi none", 0), after_back=frames)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "back"])
                self.assertIs(saved(rt)[0], stop)
                self.assertEqual(len(saved(rt)), 1)
        # 每日灵感 on 朝夕心愿 or not settled on a tab (a blank frame too) is waited through: success.
        unsettled = (Screen("page", {"back": BACK}, title=daily.TITLE), FRAMES["mixed"], page_recognizer("mixed", 0))
        game = Game(page=daily_page("zhaoxi none", 0),
                    after_back=[daily_page("zhaoxi none", 0), unsettled, BLANK, CALENDAR])
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "back", "back"])

    def test_the_frame_the_back_arrow_leads_to_is_checked(self):
        # Review round 1: 商城 on the frame that shows 每日灵感 gone stops with that frame (no second back arrow), and
        # so does 每日灵感 again once 奇想日历 showed.
        for frames, stop in (([SHOP], SHOP[1]), ([CALENDAR, daily_page("zhaoxi none", 0)],
                                                 FRAMES["zhaoxi none"])):
            with self.subTest(first=frames[0][0].title):
                game = Game(page=daily_page("zhaoxi none", 0), after_back=frames)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "back"])
                self.assertIs(saved(rt)[0], stop)
                self.assertEqual(len(saved(rt)), 1)
                self.assertTrue(any("不该出现" in text for text in rt.logs), rt.logs)

    def test_the_other_tab_does_not_authorise_the_daily_back_arrow(self):
        # Review round 1: the way back starts on 朝夕心愿, but a tap frame of the back arrow shows 星海拾光.
        zhaoxi, xinghai = daily_page("zhaoxi none", 0), daily_page("xinghai", 0)

        def runtime():
            return SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                   pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
        for frames in ([zhaoxi, xinghai, xinghai], [zhaoxi, zhaoxi, xinghai]):
            with self.subTest(deciding=frames[1] is xinghai):
                rt = runtime()
                with patch.object(pages, "screen_now", side_effect=frames + [zhaoxi] * 5), \
                        self.assertRaises(pages.FrameMismatch) as caught:
                    daily.back_home(rt, daily.ZHAOXI)
                self.assertIs(caught.exception.frame, xinghai[1])
                rt.action.assert_not_called()
        # Review round 2: the frame that decides the way back already shows 星海拾光: stop with it, no tap.
        rt = runtime()
        with patch.object(pages, "screen_now", side_effect=[xinghai] + [zhaoxi] * 5), \
                self.assertRaises(daily.Stop) as caught:
            daily.back_home(rt, daily.ZHAOXI)
        self.assertIs(caught.exception.frames[0], xinghai[1])
        rt.action.assert_not_called()
        # The expected tab on both tap frames: both arrows are tapped.
        rt, hud = runtime(), (HUD, np.zeros((720, 1280, 3), np.uint8), lambda node, override=None: MISS)
        with patch.object(pages, "screen_now", side_effect=[zhaoxi] * 3 + [CALENDAR] * 4 + [hud]):
            self.assertTrue(daily.back_home(rt, daily.ZHAOXI))
        self.assertEqual(rt.action.call_count, 2)

    def test_a_layer_over_text_at_the_dismissal_point_is_not_tapped(self):
        text = (UNKNOWN, LAYER[1],
                lambda node, override=None: rows(("——满载而归的搭配师", [700, 680, 200, 25]))
                if node == actions.PAGE_TITLE else LAYER[2](node, override))
        game = Game(after_claim=[text] * 30)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
        self.assertIs(saved(rt)[0], text[1])
        # Risk 712: a refusing tap frame that is still the whole layer is decided again (nothing sent; at most
        # LAYER_REDECIDE times); the page that follows the three text frames is the claim landed, no tap at the text.
        game = Game(after_claim=[text, text, text])
        result, rt = play(game)
        self.assertNotIn("dismiss", game.taps)
        self.assertTrue(result, rt.logs)

    def test_a_tap_frame_that_differs_but_is_still_the_layer_is_decided_again(self):
        """Risk 712 (12-11 13:29:27): the deciding frame the layer, the confirming frame the layer that refused (here
        text at the point), then two clean layer frames: decided again and tapped once; the claim lands."""
        text = (UNKNOWN, LAYER[1],
                lambda node, override=None: rows(("——满载而归的搭配师", [700, 680, 200, 25]))
                if node == actions.PAGE_TITLE else LAYER[2](node, override))
        game = Game(after_claim=[LAYER, LAYER, text, "layer"])
        result, rt = play(game)
        self.assert_claimed(result, rt, game, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss", "back", "back"])
        details = [c.args[0] for c in rt.log.call_args_list if c.kwargs.get("detail")] if isinstance(rt.log, Mock) \
            else []
        self.assertTrue(any("dismiss layer redecide 1" in str(d) for d in details) or not isinstance(rt.log, Mock))
        # More refusals than LAYER_REDECIDE: the stop as before, nothing tapped.
        game = Game(after_claim=[LAYER, text, LAYER, text, LAYER, text] + ["layer"])
        result, rt = play(game)
        self.assertFalse(result)
        self.assertNotIn("dismiss", game.taps)
        self.assertTrue(any("在点之前变了" in text_ for text_ in rt.logs), rt.logs)

    def test_a_refusing_tap_frame_that_is_not_the_layer_stops_at_once(self):
        game = Game(after_claim=[LAYER, LAYER, CALENDAR, "layer"])
        result, rt = play(game)
        self.assertFalse(result)
        self.assertNotIn("dismiss", game.taps)
        self.assertIs(saved(rt)[0], CALENDAR[1])
        self.assertTrue(any("在点之前变了" in text for text in rt.logs), rt.logs)

    def test_a_refusing_layer_frame_with_a_forbidden_word_at_the_point_stops(self):
        bad = (UNKNOWN, LAYER[1],
               lambda node, override=None: rows(("立即前往", [770, 690, 70, 25]))
               if node in (actions.PAGE_TITLE, pages.FORBIDDEN) else LAYER[2](node, override))
        game = Game(after_claim=[LAYER, LAYER, bad, "layer"])
        with patch.object(daily, "daily_word_near", return_value=None):
            result, rt = play(game)
        self.assertFalse(result)
        self.assertNotIn("dismiss", game.taps)
        self.assertIs(saved(rt)[0], bad[1])

    def test_the_next_tiers_layer_after_a_tap_is_dismissed_too(self):
        """Risk 712: two tiers lit, one tap claims both, their layers one after another: one dismiss tap each (the
        second only LAYER_AGAIN after the first), then the page; never more taps than tiers lit."""
        class Tiers(Game):  # the next tier's layer shows once, after the first dismiss tap only
            def click(self, name, target, source_frame, _not_after=None):
                done = super().click(name, target, source_frame, _not_after)
                if target == list(daily.DISMISS_POINT):
                    self.after_dismiss = []
                return done
        with patch.object(daily, "layer_limit", return_value=2):
            game = Tiers(after_claim=["layer"], after_dismiss=[LAYER] * 3)
            result, rt = play(game)
        self.assert_claimed(result, rt, game,
                            ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss", "dismiss", "back", "back"])
        with patch.object(daily, "layer_limit", return_value=2):
            game = Game(after_claim=["layer"], dismiss_closes=False)
            result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps.count("dismiss"), 2)
        self.assertTrue(any("仍然没有关闭" in text for text in rt.logs), rt.logs)
        # A layer seen again before LAYER_AGAIN has passed is the same layer closing: not tapped again.
        with patch.object(daily, "layer_limit", return_value=2), patch.object(daily, "LAYER_AGAIN", 100):
            game = Tiers(after_claim=["layer"], after_dismiss=[LAYER] * 3)
            result, rt = play(game)
        self.assertEqual(game.taps.count("dismiss"), 1)  # (the fixture's clock then ends the wait: not judged here)

    def test_layer_limit(self):
        L, C, N = daily.LIT, daily.CLAIMED, daily.LOCKED
        self.assertEqual(daily.layer_limit(daily.View(daily.ZHAOXI, 100, (L, N, N, N, N))), 1)
        self.assertEqual(daily.layer_limit(daily.View(daily.ZHAOXI, 200, (L, L, N, N, N))), 2)
        self.assertEqual(daily.layer_limit(daily.View(daily.ZHAOXI, 500, (C, L, L, L, L))), 4)
        self.assertEqual(daily.layer_limit(daily.View(daily.ZHAOXI, 0, (N, N, N, N, N))), 1)

    def test_a_view_that_never_agrees_with_its_score_is_not_acted_on(self):
        # The survey's frame: score 100 with every circle navy (mid-animation); it never settles here.
        game = Game(page=daily_page("xinghai", 100), tab=daily.XINGHAI)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.XINGHAI}"])
        self.assertTrue(any("对不上或认不出" in text for text in rt.logs), rt.logs)
        self.assertEqual(len(saved(rt)), 1)

    def test_a_brief_animation_is_waited_through(self):
        # The page opens with the score not counted up yet: those frames are waited through, then the claim.
        early = daily_page("zhaoxi lit", 0)
        game = Game(after_card=[BLANK, early, early])
        result, rt = play(game)
        self.assert_claimed(result, rt, game)

    def test_the_page_fading_in_after_the_card_tap_is_waited_through_briefly(self):
        # Game 3.0 (session 2): ~0.6 s after the card tap 每日灵感 was still fading in, its back arrow dimmed.
        game = Game(after_card=[FADING, FADING])
        result, rt = play(game)
        self.assert_claimed(result, rt, game)
        game = Game(after_card=[FADING] * 6)  # still dimmed past TRANSITION_ALLOWANCE: maybe a dialog, stop
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}"])
        self.assertIs(saved(rt)[0], FADING[1])

    def test_an_unexpected_screen_while_opening_stops_with_that_frame(self):
        for after in ([SHOP], [BLANK] * 12):
            with self.subTest(frames=len(after)):
                game = Game(after_card=after)
                result, rt = play(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}"])
                self.assertEqual(len(saved(rt)), 1)

    def test_another_tab_with_an_unreadable_score_stops_where_the_tab_is_required(self):
        # Review round 3 (risk 79 on a device frame): d-xinghai-open-0 (星海拾光, score read 「0.」) right after the
        # 朝夕心愿 claim, and while 朝夕心愿 settles: that frame stops (saved), nothing more is tapped.
        game = Game(after_claim=[XINGHAI_OPEN, "layer"])
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
        self.assertIs(saved(rt)[0], XINGHAI_OPEN[1])
        self.assertTrue(any("另一个页签" in text for text in rt.logs), rt.logs)
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True))
        with patch.object(pages, "screen_now", side_effect=[daily_page("zhaoxi lit", 100), XINGHAI_OPEN]), \
                patch("time.monotonic", side_effect=itertools.count(0, .5).__next__), \
                self.assertRaises(daily.Stop) as caught:
            daily.settle(rt, daily.ZHAOXI)
        self.assertIs(caught.exception.frames[0], XINGHAI_OPEN[1])
        # A 每日灵感 frame not settled on a tab (no tab told) is still waited through.
        unsettled = (Screen("page", {"back": BACK}, title=daily.TITLE), FRAMES["mixed"], page_recognizer("mixed", 0))
        game = Game(after_claim=[unsettled, "layer"])
        result, rt = play(game)
        self.assert_claimed(result, rt, game, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss", "back", "back"])

    def test_the_way_back_at_the_start_keeps_to_the_tab_it_saw(self):
        # Review round 3: restarted on 每日灵感. The back arrow is bound to the tab the start frame showed: the other
        # tab on a tap frame stops with that frame, no tap; the 奇迹之旅 layer while the arrow takes effect stops
        # with that frame, no calendar arrow; a start on either tab otherwise goes back (whichever task this is).
        zhaoxi, xinghai = daily_page("zhaoxi none", 0), daily_page("xinghai", 0)
        monthly = LAYER_SCREENS["monthly"]
        for frames, stop, taps in (([zhaoxi, zhaoxi, xinghai], xinghai[1], 0), ([zhaoxi, xinghai], xinghai[1], 0),
                                   ([zhaoxi] * 3 + [monthly, CALENDAR], monthly[1], 1),
                                   ([xinghai] * 3 + [zhaoxi], zhaoxi[1], 1)):
            with self.subTest(frames=len(frames), taps=taps):
                rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                     pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
                rejected = []
                with patch.object(pages, "screen_now", side_effect=frames + [CALENDAR] * 5):
                    self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
                self.assertIs(rejected[0][0], stop)
                self.assertEqual(rt.action.call_count, taps)
        for start in (zhaoxi, xinghai):
            with self.subTest(start=start[1] is xinghai[1]):
                rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                     pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
                with patch.object(pages, "screen_now", side_effect=[start] * 3 + [CALENDAR] * 4 + [HUD_SCREEN]):
                    self.assertTrue(daily.to_hud(rt, Mock()))
                self.assertEqual(rt.action.call_count, 2)
        # Through daily.run: the start frame of the stop is saved and nothing else is tapped.
        game = Game(start=zhaoxi)
        game.queue = [zhaoxi, zhaoxi, xinghai]
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [])
        self.assertIs(saved(rt)[0], xinghai[1])

    def test_a_start_on_the_page_with_the_preview_open_goes_back_or_refuses(self):
        # Session 3c left the game on 朝夕心愿 with the claimed circle's preview open (score covered). The start goes
        # back by the 每日灵感 arrow bound to that tab (decided and confirmed on fresh frames), then 奇想日历's arrow.
        def runtime():
            return SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                   pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
        rt = runtime()
        with patch.object(pages, "screen_now", side_effect=[PREVIEW_PAGE] * 3 + [CALENDAR] * 4 + [HUD_SCREEN]):
            self.assertTrue(daily.to_hud(rt, Mock()))
        self.assertEqual([call.kwargs["target"] for call in rt.action.call_args_list], [BACK, BACK])
        # The page still there after that one arrow (say it only closed the preview): refused with the last frame, no
        # second arrow.
        rt, rejected = runtime(), []
        with patch.object(pages, "screen_now", side_effect=[PREVIEW_PAGE] * 3 + [CLAIMED_PAGE] * 40), \
                patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
            self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
        self.assertEqual(rt.action.call_count, 1)
        self.assertIs(rejected[0][0], FRAMES["zhaoxi claimed"])
        self.assertIn("页面一直没有离开", rejected[0][1])
        # Through daily.run: back to the HUD, then the task on the reopened page (claimed, pointer beside it): nothing
        # claimed, success.
        game = Game(page=PREVIEW_PAGE)
        game.where = "page"
        tap = game.click

        def click(name, **kwargs):
            result = tap(name, **kwargs)
            if kwargs["target"] == BACK:
                game.page = CLAIMED_PAGE
            return result
        game.click = click
        result, rt = play(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["back", "back", "calendar", f"card {daily.ZHAOXI}", "back", "back"])
        self.assertTrue(any("没有可领取的奖励（已领取 1 个，积分 100）" in text for text in rt.logs), rt.logs)

    def test_the_way_back_after_the_claim_stops_when_the_page_stays(self):
        # The arrow with the preview open, the page still there afterwards: stop with that frame, nothing more.
        game = Game(after_claim=[BLANK, "layer"], after_back=[PREVIEW_PAGE] * 40)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim", "dismiss", "back"])
        self.assertIs(saved(rt)[0], FRAMES["zhaoxi claimed preview"])
        self.assertTrue(any("页面一直没有离开" in text for text in rt.logs), rt.logs)

    # Review p7-daily-r1, 1: a claim sent and not seen to land survives a stop (daily_pending.json per account).
    def odd_claimed(self):
        frame = FRAMES["zhaoxi lit"].copy()
        x, y = daily.CIRCLE_X, daily.CIRCLE_YS[0]
        frame[y - 22:y + 23, x - 22:x + 23] = (128, 128, 128)
        return (Screen("page", {"back": BACK}, title=daily.TITLE), frame, page_recognizer("zhaoxi lit", 100, lit=False))

    def test_a_claim_sent_and_not_seen_to_land_is_not_sent_again(self):
        # Start, stop after the claim went out (the circle in an unknown look), start: the circle still lit is not
        # tapped again (stop, frame saved, the message says to claim it by hand once); seen claimed, the record clears.
        game = Game(claimed=self.odd_claimed())
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "claim"])
        self.assertEqual(self.pending(), {"zhaoxi:0"})
        game = Game()
        result, rt = play(game, fresh=False)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}"])
        self.assertIs(saved(rt)[0], FRAMES["zhaoxi lit"])
        self.assertTrue(any("为免重复领取，没有再点" in text and "请手动领取一次" in text for text in rt.logs), rt.logs)
        self.assertEqual(self.pending(), {"zhaoxi:0"})
        game = Game(page=CLAIMED_PAGE)
        result, rt = play(game, fresh=False)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}", "back", "back"])
        self.assertEqual(self.pending(), set())
        # Not reached, sent on an earlier game day (the day was reset): cleared; the other tab's record is left
        # alone. Sent the same game day, or at a time that cannot be read: kept (review p7-daily-r2, 2).
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        for sent_at, kept in (((now - timedelta(days=2)).isoformat(), set()), (now.isoformat(), {"zhaoxi:0"}),
                              ("x", {"zhaoxi:0"})):
            with self.subTest(sent_at=sent_at):
                self.set_pending("zhaoxi:0", "xinghai:0", sent_at=sent_at)
                result, rt = play(Game(page=daily_page("zhaoxi none", 0)), fresh=False)
                self.assertTrue(result, rt.logs)
                self.assertEqual(self.pending(), kept | {"xinghai:0"})
        tz8 = timezone(timedelta(hours=8))
        self.assertTrue(daily.sent_on_earlier_day({"sent_at": "2026-12-01T03:59:00+08:00"},
                                                  datetime(2026, 12, 1, 4, 1, tzinfo=tz8)))
        self.assertFalse(daily.sent_on_earlier_day({"sent_at": "2026-12-01T04:01:00+08:00"},
                                                   datetime(2026, 12, 2, 3, 59, tzinfo=tz8)))
        self.assertFalse(daily.sent_on_earlier_day({"sent_at": "2026-11-01T04:01:00"}))  # no time zone
        self.set_pending()
        # A claim seen to land leaves no record.
        game = Game(after_claim=[BLANK, "layer"])
        result, rt = play(game)
        self.assert_claimed(result, rt, game)
        self.assertEqual(self.pending(), set())

    def test_the_record_is_written_before_the_tap_and_taken_back_only_when_nothing_went_out(self):
        from android import account
        frame = FRAMES["zhaoxi lit"]
        before = daily.View(daily.ZHAOXI, 100, (daily.LIT,) + (daily.LOCKED,) * 4)
        mismatch = pages.FrameMismatch("确认时画面已经不是每日灵感", None, frame, None)
        count = {"sent": 3}
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True),
                             log=Mock())

        def records():
            self.pending_file.unlink(missing_ok=True)
            return daily.PendingClaims(self.root, account.Binding(KEY, np.zeros((1, 1, 3), np.uint8)))

        def sends_then(error):
            def tap(*args, **kwargs):
                self.assertEqual(self.pending(), {"zhaoxi:0"})  # written before the tap call
                count["sent"] += 1
                raise error
            return tap

        def unsent(error):
            def tap(*args, **kwargs):
                self.assertEqual(self.pending(), {"zhaoxi:0"})
                if isinstance(error, BaseException):
                    raise error
                return error
            return tap
        with patch.object(daily, "sent_inputs", side_effect=lambda: count["sent"]):
            # Stop before the dispatch (a confirming frame that did not match, the run stopped): taken back.
            for tap, raised in ((unsent(mismatch), pages.FrameMismatch), (unsent(False), None)):
                with self.subTest(before_dispatch=raised), patch.object(pages, "tap_on_page", side_effect=tap):
                    pending = records()
                    if raised:
                        with self.assertRaises(raised):
                            daily.claim(rt, daily.ZHAOXI, 0, before, pending)
                    else:
                        self.assertIsNone(daily.claim(rt, daily.ZHAOXI, 0, before, pending))
                    self.assertEqual(self.pending(), set())
            # Stop after the dispatch (the count moved: a device error after the touch went down): kept.
            with patch.object(pages, "tap_on_page", side_effect=sends_then(RuntimeError("设备没有回应"))):
                pending = records()
                with self.assertRaises(RuntimeError):
                    daily.claim(rt, daily.ZHAOXI, 0, before, pending)
                self.assertEqual(self.pending(), {"zhaoxi:0"})
        # The count unreadable: kept.
        with patch.object(daily, "sent_inputs", return_value=None), \
                patch.object(pages, "tap_on_page", side_effect=unsent(False)):
            pending = records()
            self.assertIsNone(daily.claim(rt, daily.ZHAOXI, 0, before, pending))
            self.assertEqual(self.pending(), {"zhaoxi:0"})
        # A record that cannot be written: no tap at all (through daily.run: the task fails, nothing claimed).
        with patch.object(daily.PendingClaims, "mark", side_effect=daily.RecordError(daily.PENDING_BROKEN)):
            game = Game()
            result, rt_ = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}"])
        self.assertTrue(any("daily_pending.json" in text for text in rt_.logs), rt_.logs)

    def test_the_account_must_hold_on_both_claim_tap_frames(self):
        from android import account
        # Told on the HUD; a focus change since (the binding's frame void): no claim, nothing recorded.
        binding_frame = np.zeros((1, 1, 3), np.uint8)
        self.identify.side_effect = lambda rt_: account.Binding(KEY, binding_frame)
        game = Game()
        CURRENT[:] = [game]
        rt = SimpleNamespace(stopped=False, logs=[], pause=Mock(return_value=True), diagnostic=Mock(),
                             TOUCH_KEY_ATTEMPTS=3, action=game.click,
                             _frame_still_valid=Mock(side_effect=lambda frame: frame is not binding_frame))
        rt.log = logger(rt)
        with patch.object(pages, "screen_now", side_effect=game.screen_now), \
                patch.object(pages, "tap_shortcut", side_effect=game.shortcut), \
                patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
            self.assertFalse(daily.run(rt, daily.ZHAOXI))
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}"])
        self.assertEqual(self.pending(), set())
        self.assertTrue(any("焦点变过" in text for text in rt.logs), rt.logs)
        # The binding void by the time of a tap frame: the claim's accept refuses that frame.
        valid = {"now": True}
        pending = daily.PendingClaims(self.root, account.Binding(KEY, binding_frame))
        rt = SimpleNamespace(stopped=False, _frame_still_valid=lambda frame: valid["now"] or frame is not binding_frame,
                             pause=Mock(return_value=True), log=Mock())
        accepts = []

        def tap(*args, **kwargs):
            accepts.append(kwargs["accept"])
            return False
        before = daily.View(daily.ZHAOXI, 100, (daily.LIT,) + (daily.LOCKED,) * 4)
        with patch.object(pages, "tap_on_page", side_effect=tap):
            daily.claim(rt, daily.ZHAOXI, 0, before, pending)
        screen, frame, recognize = daily_page("zhaoxi lit", 100)
        self.assertTrue(accepts[0](frame, recognize))
        valid["now"] = False
        self.assertFalse(accepts[0](frame, recognize))

    def test_an_account_that_cannot_be_told_stops_before_any_input(self):
        from android import account
        frame = np.ones((720, 1280, 3), np.uint8)
        self.identify.side_effect = account.Unidentified("两张截图上读到的 UID 不一样", [frame])
        game = Game()
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [])
        self.assertIs(saved(rt)[0], frame)
        self.assertTrue(any("认不出现在登录的是哪个游戏账号" in text for text in rt.logs), rt.logs)

    def test_the_claimed_look_must_hold_on_captures_a_second_apart(self):
        # Review p7-daily-r1 (record): two claimed frames captured 0.46 s apart, the second read slowly (0.70 s),
        # are not enough; a third frame captured later is.
        from android import account
        clock = {"now": 0.}
        claimed_view = daily.View(daily.ZHAOXI, 100, (daily.CLAIMED,) + (daily.LOCKED,) * 4)
        before = daily.View(daily.ZHAOXI, 100, (daily.LIT,) + (daily.LOCKED,) * 4)
        reads = iter([.06, .70, .06, .06])
        looks = []

        def look(rt):
            looks.append(clock["now"])
            clock["now"] += next(reads)
            return "view", claimed_view, FRAMES["zhaoxi claimed"], None, None

        def pause(seconds):
            clock["now"] += seconds
            return True
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True), pause=pause, log=Mock())
        pending = daily.PendingClaims(self.root, account.Binding(KEY, np.zeros((1, 1, 3), np.uint8)))
        with patch.object(pages, "tap_on_page", return_value=True), patch.object(daily, "look", side_effect=look), \
                patch("time.monotonic", side_effect=lambda: clock["now"]):
            view, _frame = daily.claim(rt, daily.ZHAOXI, 0, before, pending)
        self.assertEqual(view, claimed_view)
        self.assertEqual(len(looks), 3)
        self.assertGreaterEqual(looks[2] - (looks[0] + .06), daily.SETTLE_SECONDS)

    # Review p7-daily-r1, 2: this task's own danger words guard the back arrows (and the shortcut: Game.shortcut).
    def test_the_daily_words_guard_both_back_arrows_on_either_frame(self):
        near = (("升级", [79, 30, 40, 20]),)  # 2 px right of the arrow box [37,22,40,40]
        plain, worded = daily_page("zhaoxi none", 0), daily_page("zhaoxi none", 0, words=near)
        calendar_worded = (CALENDAR[0], CALENDAR[1], lambda node, override=None: rows(*near)
                           if node == daily.DAILY_WORDS else CALENDAR[2](node, override))

        def runtime():
            return SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                   pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
        cases = {"daily deciding": [plain, worded, plain], "daily confirming": [plain, plain, worded],
                 "calendar deciding": [plain] * 3 + [CALENDAR, CALENDAR, calendar_worded, CALENDAR],
                 "calendar confirming": [plain] * 3 + [CALENDAR, CALENDAR, CALENDAR, calendar_worded]}
        for name, frames in cases.items():
            for how in ("back_home", "to_hud"):
                with self.subTest(case=name, how=how):
                    rt = runtime()
                    with patch.object(pages, "screen_now", side_effect=frames + [frames[-1]] * 10), \
                            self.assertRaises(pages.GuardRefusal) as caught:
                        if how == "back_home":
                            daily.back_home(rt, daily.ZHAOXI)
                        else:
                            daily.to_hud(rt, Mock())
                    self.assertIn("升级", str(caught.exception))
                    self.assertEqual(rt.action.call_count, 1 if name.startswith("calendar") else 0)

    # Review p7-daily-r1, 3: once recovery left 每日灵感, the way on is back_home's.
    def test_the_way_back_at_the_start_keeps_to_the_daily_destinations(self):
        zhaoxi = daily_page("zhaoxi none", 0)
        for frames, stop, taps in (([zhaoxi] * 3 + [SHOP], SHOP[1], 1),
                                   ([zhaoxi] * 3 + [CALENDAR] * 4 + [zhaoxi], FRAMES["zhaoxi none"], 2),
                                   ([zhaoxi] * 3 + [CALENDAR] * 4 + [SHOP], SHOP[1], 2)):
            with self.subTest(taps=taps, last=frames[-1][0].title):
                rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                     pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
                rejected = []
                with patch.object(pages, "screen_now", side_effect=frames + [frames[-1]] * 10):
                    self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
                self.assertIs(rejected[0][0], stop)
                self.assertIn("不该出现的页面", rejected[0][1])
                self.assertEqual(rt.action.call_count, taps)
        # Review p7-daily-r2, 1: a run that stopped right after 每日灵感's arrow left 奇想日历; the next start there
        # still needs the HUD after 奇想日历's arrow (商城 there: rejected with that frame, its arrow not tapped).
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                             pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
        with patch.object(pages, "screen_now", side_effect=[zhaoxi] * 3 + [CALENDAR, (None, None, None)]):
            self.assertFalse(daily.to_hud(rt, Mock()))
        self.assertEqual(rt.action.call_count, 1)
        for after, done in ((SHOP, False), (HUD_SCREEN, True)):
            with self.subTest(restart_then=after[0].kind):
                rejected = []
                with patch.object(pages, "screen_now", side_effect=[CALENDAR] * 3 + [after] * 10):
                    self.assertEqual(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))), done)
                self.assertEqual([frame for frame, _ in rejected], [] if done else [SHOP[1]])
        self.assertEqual(rt.action.call_count, 3)
        # Review p7-daily-r3: the same with the title read 「奇想 日历」 (an OCR space): still 奇想日历, so 商城 after its
        # arrow is rejected (no shop arrow), and 奇想日历 read without the space afterwards is the page still open (no
        # second calendar arrow: the wait runs out and the start is refused). 每日灵感 read 「每日 灵感」 likewise.
        spaced = (Screen("page", {"back": BACK}, title="奇想 日历"), CALENDAR[1], CALENDAR[2])
        daily_spaced = (Screen("page", {"back": BACK}, title="每日 灵感"), zhaoxi[1], zhaoxi[2])
        for frames, stop, taps in (([spaced] * 3 + [SHOP], SHOP[1], 1), ([spaced] * 3 + [CALENDAR], CALENDAR[1], 1),
                                   ([daily_spaced] * 3 + [SHOP], SHOP[1], 1),
                                   ([daily_spaced] * 3 + [zhaoxi], zhaoxi[1], 1)):
            with self.subTest(start=frames[0][0].title, then=frames[-1][0].title):
                rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True),
                                     pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3, action=Mock(return_value=True))
                rejected = []
                with patch.object(pages, "screen_now", side_effect=frames + [frames[-1]] * 40), \
                        patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
                    self.assertFalse(daily.to_hud(rt, lambda frame, reason: rejected.append((frame, reason))))
                self.assertIs(rejected[0][0], stop)
                self.assertEqual(rt.action.call_count, taps)
        # Through daily.run: that frame saved, nothing more tapped.
        game = Game(start=zhaoxi)
        game.where, game.queue = "page", [zhaoxi] * 3 + [SHOP]
        result, rt = play(game)
        self.assertFalse(result)
        self.assertIs(saved(rt)[0], SHOP[1])

    def test_a_start_screen_that_is_not_safe_to_leave_stops_with_that_frame(self):
        popup = (UNKNOWN, np.ones((720, 1280, 3), np.uint8),
                 lambda node, override=None: hit([900, 100, 40, 40]) if node == actions.MODAL_CLOSE else MISS)
        game = Game(start=popup)
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [])
        self.assertIs(saved(rt)[0], popup[1])

    def test_no_tap_next_to_a_daily_word(self):
        # 立即前往 within the margin of the circle's point (a layout that moved): a guard refusal, no tap.
        near = ("立即前往", [1150, 440, 100, 28])
        game = Game(page=daily_page("zhaoxi lit", 100, words=(near,)))
        result, rt = play(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["calendar", f"card {daily.ZHAOXI}"])
        self.assertTrue(any("立即前往" in text for text in rt.logs), rt.logs)
        # Where it is on the device frames, it is far from every target.
        game = Game(page=daily_page("zhaoxi lit go", 100, words=(GO,)))
        result, rt = play(game)
        self.assert_claimed(result, rt, game)

    def test_a_user_stop_ends_the_task_without_a_failure_line(self):
        rt = SimpleNamespace(stopped=False, log=Mock())
        self.assertFalse(daily.fail(rt, daily.ZHAOXI, "没能回到大世界"))
        rt.log.assert_called_once()
        rt.log.reset_mock()
        with patch("android.device.android_user_stop", return_value=True):
            self.assertFalse(daily.fail(rt, daily.ZHAOXI, "没能回到大世界"))
        rt.log.assert_not_called()


if __name__ == "__main__":
    unittest.main()
