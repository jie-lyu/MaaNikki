"""Android 幻境 (祝福闪光) task, agent/android/realm.py, on a scripted game: python scripts/test_android_realm.py

The rows are the OCR rows of the game 3.0.1 frames of 2026-12-05/06 (奇想日历, 幻境挑战, 祝福闪光幻境, the 「试炼奖励」
dialog); the realm nodes answer from them through their own ROI and pattern in resource_android/pipeline/android_realm.json.
"""
from __future__ import annotations

import itertools
import json
import os
import subprocess
from pathlib import Path
import re
import sys
import tempfile
from contextlib import ExitStack
from datetime import datetime
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

import numpy as np  # noqa: E402

from android import account, actions, options, pages, realm, reward_layer, screen_rows, touch_point  # noqa: E402
from android.actions import Screen  # noqa: E402
from android_test_support.realm import (BACK, BLESS_CARD, CANCEL, CARD, COMMIT, END_LIST, HARD, HEADER_BGR,  # noqa: E402
                                       KEY, LAST_NAME, NODES, QUICK, ROW_BGR, SELECTED_BGR, Game, inside, result, row,
                                       runtime, setUpModule, shifted, tearDownModule)

PAGE_ENERGY = ("227/350+", [1119, 27, 113, 26])


def play(game, spend=False):
    rt = runtime(game, spend)
    with ExitStack() as stack:
        for patcher in (patch.object(pages, "screen_now", side_effect=game.screen_now),
                        patch.object(pages, "tap_shortcut", side_effect=game.shortcut),
                        patch("android.device.android_user_stop", lambda **_kwargs: False),
                        patch("android.device.post_stop_unless_lift_queued", game.post_stop),
                        patch.object(realm, "halt_inputs", game.device.halt),
                        patch("time.monotonic", side_effect=itertools.count(0, .25).__next__),
                        patch.object(account, "identify", game.identify),
                        patch.object(realm, "data_root", return_value=game.root),
                        patch.object(realm, "sent_inputs", side_effect=lambda: game.sent),
                        patch.object(realm, "now", side_effect=lambda: game.now),
                        patch("android.claim_records.now_text", return_value=game.now.isoformat())):
            stack.enter_context(patcher)
        outcome = realm.run(rt)
    return outcome, rt


def record_file(game):
    from android.account import record_path
    return record_path(game.root, KEY, realm.PENDING_NAME)


def stops(rt):
    return [c.args[1] for c in rt.diagnostic.call_args_list if c.args[0].startswith("android_realm_stop_")]


TO_DIALOG = ["calendar", "card", "bless", "hard", "quick"]
HOME = ["back", "back", "back"]


class ReportTests(unittest.TestCase):
    def test_the_default_reports_what_a_spend_would_do_and_leaves_by_cancel_and_the_back_arrows(self):
        game = Game()
        outcome, rt = play(game)
        self.assertTrue(outcome)
        self.assertEqual(game.touches, TO_DIALOG + ["cancel"] + HOME)
        self.assertEqual(game.where, "hud")
        self.assertIn("活跃能量 227/350，每次消耗 40，今日剩余高倍次数 3/3；按能量最多能注入 5 次（共 200 活跃能量）", rt.logs[-1])
        self.assertIn("默认关闭，这次没有注入", rt.logs[-1])
        game.identify.assert_not_called()  # no account needed without the spend
        self.assertFalse(record_file(game).exists())

    def test_too_little_energy_on_the_calendar_goes_back_without_opening_the_realm(self):
        game = Game(energy=30)
        outcome, rt = play(game)
        self.assertTrue(outcome)
        self.assertEqual(game.touches, ["calendar", "back"])
        self.assertIn("活跃能量 30/350，不够一次快速挑战（40）", rt.logs[-1])

    def test_another_level_selected_stops_on_the_realm_page(self):
        game = Game(level=False)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["calendar", "card", "bless"])
        self.assertTrue(any("选中的不是「福鸣之井试炼」" in reason for reason in stops(rt)), stops(rt))

    def test_a_danger_row_next_to_a_label_refuses_its_tap(self):
        cases = {"card": ("calendar", ("立即前往", [601, 262, 100, 24]), ["calendar"]),
                 "bless card": ("hub", ("购买", [248, 555, 60, 24]), ["calendar", "card"]),
                 "hard": ("bless", ("确认", [1040, 380, 50, 24]), ["calendar", "card", "bless"]),
                 "quick": ("bless", ("开始挑战", [700, 690, 120, 24]), ["calendar", "card", "bless", "hard"])}
        for name, (where, extra, touches) in cases.items():
            with self.subTest(name):
                game = Game(extra={where: [extra]})
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, touches)

    def test_the_quick_challenge_cost_label_is_skipped_only_once_and_in_place(self):
        cases = {"a second cost row": ("收取奖励消耗：40", [300, 300, 196, 27]),  # far: only the once rule refuses
                 "the cost row moved": None}
        for name, extra in cases.items():
            with self.subTest(name):
                if extra is None:
                    game = Game(drop={"bless": ("收取奖励消耗：40",)}, extra={"bless": [("收取奖励消耗：40", [830, 603, 196, 27])]})
                else:
                    game = Game(extra={"bless": [extra]})
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, ["calendar", "card", "bless", "hard"])

    def test_the_level_must_show_on_the_tap_frames_of_hard_and_quick(self):
        # After the 祝福闪光幻境 card (touch 3): the page's wait, the two level reads, then 困难's deciding frame; after
        # 困难 (touch 4): its wait, then 快速挑战's deciding frame. A heading that never reads there again within the
        # wait stops without the tap (a few frames without it are read again: SettleTests).
        for touch, before, touches in ((3, 3, ["calendar", "card", "bless"]), (4, 1, ["calendar", "card", "bless", "hard"])):
            with self.subTest(touch):
                game = Game()
                game.screens = {touch: [game.frozen("bless")] * before + [game.frozen("bless", level=False)] * 80}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, touches)
                self.assertTrue(stops(rt))
                self.assertTrue(game.screens[touch])  # stopped within the wait, not after reading every frame

    def test_the_page_after_hard_without_the_level_heading_is_waited_through(self):
        # The page (title exactly 祝福闪光幻境, no layer) with its heading not read yet after 困难: not settled yet.
        game = Game()
        game.screens = {4: [game.frozen("bless", level=False)] * 2 + [game.frozen("bless")] * 3}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, TO_DIALOG + ["cancel"] + HOME)
        game = Game()  # never read within the wait: stops before 快速挑战
        game.screens = {4: [game.frozen("bless", level=False)] * 80}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["calendar", "card", "bless", "hard"])
        self.assertTrue(stops(rt))

    def test_hard_must_show_selected_before_the_quick_challenge(self):
        # risk 314 (device 12-06 17:28: 普通 then 困难 tapped): 困难 starts unselected and the tap selects it (the page
        # with the old tab lit is waited through): the run goes on; a tap the game ignores stops before 快速挑战
        game = Game(hard=False)
        game.screens = {4: [game.frozen("bless")] * 2}  # two frames still showing the old difficulty, then 困难 lit
        outcome, rt = play(game)
        self.assertTrue(outcome)
        self.assertEqual(game.touches, TO_DIALOG + ["cancel"] + HOME)
        game = Game(hard=False, selects=False)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["calendar", "card", "bless", "hard"])
        self.assertTrue(stops(rt))
        self.assertIn("点了「困难」超时", rt.logs[-1] + "".join(stops(rt)))

    def test_hard_must_show_selected_on_both_tap_frames_of_the_quick_challenge(self):
        # after 困难 (touch 4): the wait's frame, the two reads that 快速挑战 is offered, then 快速挑战's deciding
        # frame, then its confirming frame
        # the deciding case: lit wait and reads, unlit decision, then lit frames (Codex p8-unit4-r1, 4: only that
        # frame refuses)
        for name, frames in (("deciding", lambda g: [g.frozen("bless")] * 3 + [g.frozen("bless", hard=False)]
                              + [g.frozen("bless")] * 40),
                             ("confirming", lambda g: [g.frozen("bless")] * 4 + [g.frozen("bless", hard=False)] * 40)):
            with self.subTest(name):
                game = Game()
                game.screens = {4: frames(game)}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertNotIn("quick", game.touches)
                self.assertEqual(game.touches[:4], ["calendar", "card", "bless", "hard"])

    def test_the_refill_timer_is_inert_only_on_the_calendar(self):
        game = Game(extra={"bless": [("13:07:38后全部恢复", [1000, 380, 204, 27])]})
        outcome, _rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["calendar", "card", "bless"])

    def test_a_dialog_button_on_a_page_refuses_its_labels(self):
        game = Game(extra={"bless": [("取消", [400, 500, 60, 30])]})
        outcome, _rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["calendar", "card", "bless"])  # 困难 is not tapped either

    def test_a_dialog_that_does_not_identify_itself_gets_no_tap(self):
        cases = {"the commit button unread": {"drop": {"dialog": ("注入活跃能量",)}},
                 "a second title": {"extra": {"dialog": [("试炼奖励", [581, 400, 116, 35])]}},
                 "a confirm row": {"extra": {"dialog": [("确认", [700, 560, 80, 36])]}},
                 "the title moved": {"drop": {"dialog": ("试炼奖励",)},
                                     "extra": {"dialog": [("试炼奖励", [640, 163, 116, 35])]}},
                 "the quit title": {"hits": {actions.QUIT_TITLE: ("dialog",)}},
                 "a forbidden word": {"extra": {"dialog": [("充值", [1100, 650, 60, 30])]}},
                 "a reward layer": {"hits": {reward_layer.LAYER_TITLE: ("dialog",)}},
                 "a badge next to 取消": {"extra": {"dialog": [("2倍", [530, 455, 40, 26])]}},
                 "another page beneath": {"hits": {}, "page": True}}
        for name, kwargs in cases.items():
            with self.subTest(name):
                page = kwargs.pop("page", False)
                game = Game(**kwargs)
                if page:
                    game.recognize_orig = game.recognize
                    game.recognize = lambda where, node, override, g=game: (
                        result([row("美鸭梨", [92, 24, 90, 33])]) if node == actions.PAGE_TITLE and where == "dialog"
                        else g.recognize_orig(where, node, override))
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, TO_DIALOG)  # no 取消 either: the first unseen screen stays
                self.assertTrue(stops(rt))

    def test_the_trial_dialog_is_never_the_quit_dialog(self):
        game = Game()
        screen, _frame, recognize = game.snapshot("dialog")
        self.assertNotEqual(actions.read_screen(recognize).kind, "quit_dialog")
        self.assertIsNotNone(realm.trial_dialog(screen, recognize))
        quit_too = Game(hits={actions.QUIT_TITLE: ("dialog",)})
        screen, _frame, recognize = quit_too.snapshot("dialog")
        self.assertEqual(actions.read_screen(recognize).kind, "quit_dialog")  # its own title and its 取消
        self.assertIsNone(realm.trial_dialog(screen, recognize))


def without(game, where, *texts):
    """A frozen frame of ``where`` with the rows ``texts`` not read (OCR flicker beside a scene particle)."""
    saved = game.drop
    game.drop = {**saved, where: tuple(saved.get(where, ())) + texts}
    try:
        return game.frozen(where)
    finally:
        game.drop = saved


def adding(game, where, *rows):
    """A frozen frame of ``where`` with ``rows`` read too."""
    saved = game.extra
    game.extra = {**saved, where: list(saved.get(where, ())) + list(rows)}
    try:
        return game.frozen(where)
    finally:
        game.extra = saved


def layered(shown):
    """``shown`` with the 「恭喜获得」 layer's title read over it."""
    screen, frame, recognize = shown
    return screen, frame, lambda node, override=None: (result([row("恭喜获得", [560, 170, 160, 40])])
                                                       if node == reward_layer.LAYER_TITLE else recognize(node, override))


class SettleTests(unittest.TestCase):
    """A frame on which what a step needs is not read (OCR flicker beside a scene particle, the dialog drawing in) is
    read again within the step's own wait; a tap still needs everything on both of its own frames; another screen, a
    dialog, a layer or a guard refusal still stops at once; a flicker that outlasts the wait stops with nothing sent."""

    def test_a_label_unread_on_tap_frames_is_read_again_and_tapped_on_two_frames_that_read_it(self):
        # At touch 1 (奇想日历): its wait, the two energy reads, then the card's tap frames; at touch 2 (幻境挑战): its
        # wait, then the 祝福闪光幻境 card's tap frames; at touch 3: its wait, two level reads, then 困难's tap frames.
        cases = {"card": (1, "calendar", "幻境挑战", 3), "bless card": (2, "hub", "祝福闪光幻境", 1),
                 "hard": (3, "bless", "困难", 3)}
        for name, (touch, where, label, before) in cases.items():
            with self.subTest(name):
                game = Game()
                good, flicker = game.frozen(where), without(game, where, label)
                # deciding frame unread; then decided, confirming frame unread; then two frames that read it
                game.screens = {touch: [good] * before + [flicker, good, flicker, good, good]}
                outcome, rt = play(game)
                self.assertTrue(outcome, (rt.logs, stops(rt)))
                self.assertEqual(game.screens[touch], [])  # every frame read where it was meant to be
                self.assertEqual(game.touches, TO_DIALOG + ["cancel"] + HOME)

    def test_the_quick_challenge_unread_is_read_again_only_while_hard_shows_selected(self):
        # At touch 4: the wait after 困难, then 快速挑战's tap frames.
        game = Game()
        good = game.frozen("bless")
        game.screens = {4: [good, without(game, "bless", "快速挑战"), good, game.frozen("bless", level=False), good, good]}
        outcome, rt = play(game)
        self.assertTrue(outcome, (rt.logs, stops(rt)))
        self.assertEqual(game.screens[4], [])
        self.assertEqual(game.touches, TO_DIALOG + ["cancel"] + HOME)

    def test_a_label_that_never_reads_stops_within_the_wait_with_nothing_sent(self):
        for name, where, label, touches in (("card", "calendar", "幻境挑战", ["calendar"]),
                                            ("quick", "bless", "快速挑战", ["calendar", "card", "bless", "hard"])):
            with self.subTest(name):
                game = Game(drop={where: (label,)})
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, touches)
                self.assertTrue(stops(rt))

    def test_another_screen_layer_or_dialog_while_a_label_is_unread_still_stops_at_once(self):
        cases = {"another page": lambda g: g.frozen("hub"),
                 "a reward layer": lambda g: layered(without(g, "calendar", "幻境挑战")),
                 "a dialog button": lambda g: adding(g, "calendar", ("确定", [600, 400, 80, 36]))}
        for name, odd in cases.items():
            with self.subTest(name):
                game = Game()
                good = game.frozen("calendar")
                game.screens = {1: [good] * 3 + [without(game, "calendar", "幻境挑战"), odd(game)] + [good] * 6}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, ["calendar"])
                self.assertEqual(len(game.screens[1]), 6)  # stopped on that frame
                self.assertTrue(stops(rt))

    def test_a_guard_refusal_while_reading_again_still_stops_all_input(self):
        game = Game()
        good = game.frozen("calendar")
        near = adding(game, "calendar", ("立即前往", [601, 262, 100, 24]))
        game.screens = {1: [good] * 3 + [without(game, "calendar", "幻境挑战"), near] + [good] * 6}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["calendar"])
        self.assertIn(pages.GUARD_TAP, rt.logs[-1])

    def test_the_level_heading_unread_on_a_read_is_not_another_level(self):
        # At touch 3: the page's wait, then the level reads (one frame without the heading between them).
        game = Game()
        good = game.frozen("bless")
        game.screens = {3: [good, good, game.frozen("bless", level=False), good, good]}
        outcome, rt = play(game)
        self.assertTrue(outcome, (rt.logs, stops(rt)))
        self.assertEqual(game.touches, TO_DIALOG + ["cancel"] + HOME)

    def test_another_level_read_on_two_frames_stops_at_once(self):
        game = Game()
        game.level = False
        other = adding(game, "bless", ("愿望梦境仓库试炼", [684, 139, 200, 38]))  # in the heading's place
        game.level = True
        game.screens = {3: [other] * 3}  # the wait, then two reads; every later frame shows 福鸣之井试炼
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["calendar", "card", "bless"])
        self.assertEqual(stops(rt), [realm.LEVEL_STOP])

    def test_selected_level(self):
        game = Game()
        screen, _frame, recognize = game.snapshot("bless")
        self.assertEqual(realm.selected_level(screen, recognize), realm.LEVEL)
        self.assertEqual(realm.LEVEL_PLACE, tuple(NODES[realm.BLESS_LEVEL]["roi"]))
        for text, expected in (("福鸣之井试炼.", None), ("愿望梦境仓库试炼", "other"), ("2", None)):
            with self.subTest(text):
                game = Game(level=False, extra={"bless": [(text, [684, 139, 200, 38])]})
                screen, _frame, recognize = game.snapshot("bless")
                self.assertEqual(realm.selected_level(screen, recognize), expected)
        screen, _frame, recognize = Game(level=False).snapshot("bless")
        self.assertIsNone(realm.selected_level(screen, recognize))
        screen, _frame, recognize = Game().snapshot("hub")
        self.assertIsNone(realm.selected_level(screen, recognize))

    def test_the_wait_after_hard_stops_on_a_layer_over_the_page(self):
        game = Game()
        game.screens = {4: [layered(game.frozen("bless", level=False))] + [game.frozen("bless")] * 3}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["calendar", "card", "bless", "hard"])
        self.assertTrue(stops(rt))

    def test_the_dialog_not_read_whole_yet_is_waited_through_and_cancelled_on_two_whole_frames(self):
        # At touch 5 (after 快速挑战): the dialog's wait, its two reads, 取消's first look, then its tap frames; at touch
        # 6 (after 取消): the wait for the page.
        game = Game()
        full = game.frozen("dialog")
        commit_unread, title_unread = without(game, "dialog", "注入活跃能量"), without(game, "dialog", "试炼奖励")
        game.screens = {5: [commit_unread, title_unread, full,  # the dialog's wait
                            full, full,  # its two reads
                            title_unread, full,  # 取消's first look, read again
                            commit_unread,  # a deciding frame not read whole
                            full, title_unread,  # a confirming frame not read whole
                            full, full],  # both tap frames whole: 取消
                        6: [commit_unread, game.frozen("bless", level=False), game.frozen("bless")]}
        outcome, rt = play(game)
        self.assertTrue(outcome, (rt.logs, stops(rt)))
        self.assertEqual(game.screens, {5: [], 6: []})
        self.assertEqual(game.touches, TO_DIALOG + ["cancel"] + HOME)

    def test_a_dialog_never_read_whole_stops_with_nothing_sent(self):
        game = Game()
        full = game.frozen("dialog")
        game.screens = {5: [full] * 3 + [without(game, "dialog", "注入活跃能量")] * 80}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, TO_DIALOG)
        self.assertTrue(game.screens[5])
        self.assertTrue(any("没有点「取消」" in reason for reason in stops(rt)), stops(rt))

    def test_dialog_rows_read_as_the_page_are_no_partial_dialog(self):
        # 取消's first look on a frame classified as the 祝福闪光幻境 page with the dialog not read whole: it stops there.
        game = Game()
        full = game.frozen("dialog")
        _screen, frame, recognize = without(game, "dialog", "注入活跃能量")
        odd = (Screen("page", {"back": BACK}, title=realm.BLESS), frame, recognize)
        game.screens = {5: [full] * 3 + [odd] + [full] * 6}  # the dialog's wait, its two reads, then the first look
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, TO_DIALOG)
        self.assertEqual(len(game.screens[5]), 6)
        self.assertTrue(any("没有点「取消」" in reason for reason in stops(rt)), stops(rt))

    def test_another_dialog_or_an_energy_shortage_still_stops_at_once(self):
        cases = {"a 确定 row": ("确定", [700, 560, 80, 36]), "an energy shortage": ("活跃能量不足", [520, 300, 200, 30]),
                 "the title out of place": ("试炼奖励", [581, 260, 116, 35]), "the quit title": None}
        for name, extra in cases.items():
            for when in ("the dialog's wait", "取消's first look", "the wait after 取消"):
                if when == "the dialog's wait" and name == "the title out of place":
                    continue  # a frame reading the title anywhere is the dialog drawing in there (wait_dialog)
                with self.subTest(name, when=when):
                    game = Game()
                    full, partial = game.frozen("dialog"), without(game, "dialog", "注入活跃能量")
                    # The dialog's wait already waits through any frame reading its title (drawing in): there the
                    # odd frame reads the dialog's line, not its title.
                    unread = ("注入活跃能量", "试炼奖励") if when == "the dialog's wait" else ("注入活跃能量",)
                    saved = game.drop
                    game.drop = {"dialog": unread}
                    odd = game.frozen("dialog") if extra is None else adding(game, "dialog", extra)
                    game.drop = saved
                    if extra is None:  # the quit dialog's own title read too
                        screen, frame, recognize = odd
                        odd = (screen, frame, lambda node, override=None, r=recognize: (
                            result([row("退出游戏", [560, 200, 160, 40])]) if node == actions.QUIT_TITLE
                            else r(node, override)))
                    if when == "the dialog's wait":
                        game.screens = {5: [partial, odd] + [full] * 6}
                        touches, touch = TO_DIALOG, 5
                    elif when == "取消's first look":
                        game.screens = {5: [full] * 3 + [partial, odd] + [full] * 6}
                        touches, touch = TO_DIALOG, 5
                    else:
                        game.screens = {6: [partial, odd] + [game.frozen("bless")] * 6}
                        touches, touch = TO_DIALOG + ["cancel"], 6
                    outcome, rt = play(game)
                    self.assertFalse(outcome)
                    self.assertEqual(game.touches, touches)
                    self.assertEqual(len(game.screens[touch]), 6)  # stopped on that frame
                    self.assertTrue(stops(rt))

    def test_trial_partial(self):
        game = Game()
        screen, _frame, recognize = game.snapshot("dialog")
        self.assertTrue(realm.trial_partial(screen, recognize))  # a whole dialog reads as one too
        for drop, expected in ((("注入活跃能量",), True), (("试炼奖励", "注入活跃能量换取试炼奖励"), True),
                               (("试炼奖励", "注入活跃能量换取试炼奖励", "注入活跃能量"), False)):  # 取消 alone: no
            with self.subTest(drop):
                screen, _frame, recognize = Game(drop={"dialog": drop}).snapshot("dialog")
                self.assertIs(realm.trial_partial(screen, recognize), expected)
        for name, kwargs in (("a forbidden word", {"extra": {"dialog": [("充值", [1100, 650, 60, 30])]}}),
                             ("a reward layer", {"hits": {reward_layer.LAYER_HINT: ("dialog",)}}),
                             ("the redeem modal", {"hits": {actions.REDEEM_TITLE: ("dialog",)}})):
            with self.subTest(name):
                screen, _frame, recognize = Game(**kwargs).snapshot("dialog")
                self.assertFalse(realm.trial_partial(screen, recognize))
        screen, _frame, recognize = game.snapshot("bless")  # a page is not this
        self.assertFalse(realm.trial_partial(screen, recognize))


class SpendTests(unittest.TestCase):
    def test_the_switch_on_sets_the_maximum_records_and_commits_once_then_stops(self):
        game = Game()
        seen = []
        game.on_tap = lambda what: seen.append((what, record_file(game).exists()))
        outcome, rt = play(game, spend=True)
        self.assertFalse(outcome)  # stops by design after the commit
        self.assertEqual(game.touches, TO_DIALOG + ["max", "commit"])
        self.assertIn(("commit", True), seen)  # the record was written before the tap
        self.assertIn(("max", False), seen)
        self.assertIn("已点了一次「注入活跃能量」（5 次，共 200 活跃能量）", rt.logs[-1])
        saved = [c.args[0] for c in rt.diagnostic.call_args_list]
        self.assertEqual(saved, [f"android_realm_after_commit_{i}" for i in range(3)])

    def test_a_count_already_at_the_maximum_is_not_stepped(self):
        game = Game(dialog_energy=60)  # one time: the count 1 is the maximum
        outcome, _rt = play(game, spend=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, TO_DIALOG + ["commit"])

    def test_a_spend_recorded_today_opens_nothing(self):
        game = Game()
        play(game, spend=True)
        again = Game()
        again.root, again.folder = game.root, game.folder
        outcome, rt = play(again, spend=True)
        self.assertTrue(outcome)
        self.assertEqual(again.touches, [])
        self.assertIn("今天已经点过一次", rt.logs[-1])

    def test_a_spend_recorded_on_an_earlier_game_day_is_cleared(self):
        game = Game()
        path = record_file(game)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                                    "pending": {"bless": {"sent_at": "2020-01-01T00:00:00+00:00"}}}), encoding="utf-8")
        outcome, _rt = play(game, spend=True)
        self.assertEqual(game.touches, TO_DIALOG + ["max", "commit"])

    def test_an_unreadable_record_sends_no_commit(self):
        game = Game()
        path = record_file(game)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{", encoding="utf-8")
        outcome, rt = play(game, spend=True)
        self.assertFalse(outcome)
        self.assertNotIn("commit", game.touches)
        self.assertNotIn("max", game.touches)

    def test_a_count_other_than_the_energy_allows_cancels_without_a_commit(self):
        game = Game(max_count=3)
        outcome, rt = play(game, spend=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, TO_DIALOG + ["max", "cancel"] + HOME)
        self.assertIn("不是按能量算的 5 次，没有注入", rt.logs[-1])
        self.assertFalse(record_file(game).exists())

    def test_a_danger_row_next_to_the_commit_refuses_it_and_takes_the_record_back(self):
        game = Game()
        original = game.rows

        def rows(where, g=game):  # 兑换: a REALM_DANGER word, not a shared forbidden one (that refuses the dialog)
            extra = [("兑换", [900, 530, 60, 30])] if where == "dialog" and "max" in g.touches else []
            return original(where) + extra
        game.rows = rows
        outcome, _rt = play(game, spend=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, TO_DIALOG + ["max"])
        record = json.loads(record_file(game).read_text(encoding="utf-8"))
        self.assertEqual(record["pending"], {})  # nothing went down: taken back

    def test_a_confirming_frame_that_differs_sends_no_commit_and_takes_the_record_back(self):
        # After >|: two settled reads, the commit's first look, its deciding frame, then the confirming frame (the 5th).
        cases = {"another count": {"count": 4}, "too little energy": {"dialog_energy": 187}}
        for name, changes in cases.items():
            with self.subTest(name):
                game = Game()
                last = game.frozen("dialog", **{"count": 5, **changes})  # the cost line follows the count there
                game.screens = {6: [game.frozen("dialog", count=5)] * 4 + [last]}
                outcome, rt = play(game, spend=True)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, TO_DIALOG + ["max"])
                self.assertTrue(any("确认时" in reason for reason in stops(rt)), stops(rt))
                record = json.loads(record_file(game).read_text(encoding="utf-8"))
                self.assertEqual(record["pending"], {})  # marked, then taken back: nothing went down

    def test_the_stepper_not_where_it_was_gets_no_tap(self):
        game = Game()
        game.max_box = [771, 335, 36, 31]  # 10 px left of its place
        outcome, _rt = play(game, spend=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, TO_DIALOG)
        game = Game()
        game.max_box = None  # not matched
        outcome, _rt = play(game, spend=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, TO_DIALOG)
        self.assertFalse(record_file(game).exists())

    def test_no_commit_close_to_the_daily_reset(self):
        game = Game()
        game.now = datetime.fromisoformat("2026-12-06T19:55:00+00:00")  # 03:55 at UTC+8
        outcome, rt = play(game, spend=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, TO_DIALOG + ["max", "cancel"] + HOME)
        self.assertFalse(record_file(game).exists())
        self.assertIn("离游戏每天 4 点的刷新不到 10 分钟", rt.logs[-1])

    def test_a_stall_past_the_reset_margin_before_the_confirming_frame_sends_no_commit(self):
        game = Game()
        game.now = datetime.fromisoformat("2026-12-06T19:49:00+00:00")  # 03:49 at UTC+8: the record is allowed
        last = game.frozen("dialog", count=5)

        def late(node, override=None, recognize=last[2]):  # the confirming capture comes at 03:51
            game.now = datetime.fromisoformat("2026-12-06T19:51:00+00:00")
            return recognize(node, override)
        game.screens = {6: [game.frozen("dialog", count=5)] * 4 + [(last[0], last[1], late)]}
        outcome, rt = play(game, spend=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, TO_DIALOG + ["max"])
        self.assertEqual(json.loads(record_file(game).read_text(encoding="utf-8"))["pending"], {})

    def test_a_refill_by_one_after_the_maximum_still_commits(self):
        game = Game()
        game.on_tap = lambda what: setattr(game, "dialog_energy", 228) if what == "max" else None
        outcome, _rt = play(game, spend=True)
        self.assertEqual(game.touches, TO_DIALOG + ["max", "commit"])

    def test_a_refill_past_the_next_multiple_before_the_tap_sends_no_commit(self):
        # Codex p8-spend-r1, finding 4: 239 -> 240 on the tap frames makes the maximum 6, the count still 5.
        game = Game(dialog_energy=239)
        game.screens = {6: [game.frozen("dialog", count=5)] * 4 + [game.frozen("dialog", count=5, dialog_energy=240)]}
        outcome, _rt = play(game, spend=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, TO_DIALOG + ["max"])
        self.assertEqual(json.loads(record_file(game).read_text(encoding="utf-8"))["pending"], {})
        game.post_stop.assert_not_called()

    def test_the_commit_needs_its_dialog_recognised_positively_on_both_tap_frames(self):
        # Codex p8-spend-r1, finding 1: on the confirming frame (the 5th after >|) each veto alone refuses the commit.
        def confirming(game, rows=(), nodes=None, reason=None):
            saved, game.count = game.count, 5
            screen, frame, recognize = adding(game, "dialog", *rows) if rows else game.frozen("dialog")
            game.count = saved
            if reason is not None:
                screen = Screen("unknown", reason=reason)
            if nodes:
                recognize = (lambda node, override=None, r=recognize:
                             nodes[node] if node in nodes else r(node, override))
            return screen, frame, recognize
        cases = {
            "another layer's close mark": {"nodes": {actions.MODAL_CLOSE: result([row("", [1000, 120, 40, 40])])}},
            "the close-mark check could not run": {"nodes": {actions.MODAL_CLOSE: None}},
            "the duplicate-login check could not run": {"nodes": {actions.DUPLICATE_LOGIN: None}},
            "an energy shortage away from the button": {"rows": [("活跃能量不足", [1040, 400, 180, 30])]},
            "an offer word away from the button": {"rows": [("使用花露", [1040, 400, 120, 30])]},
            "a danger row inside the panel": {"rows": [("兑换", [440, 300, 60, 30])]},
            "another unknown screen": {"reason": "画面上有弹窗，但认不出是哪一个（没有确认过它的关闭按钮）"},
            # Codex p8-spend-r3, 1: a shared forbidden word the regional reads found and the full-frame read missed
            "a forbidden word only the regions read": {"rows": [("删除", [1040, 400, 60, 30])],
                                                      "nodes": {pages.FORBIDDEN: result([])}},
        }
        for name, kwargs in cases.items():
            for index in (3, 4):  # the deciding frame, the confirming frame
                with self.subTest(name, frame=index):
                    game = Game()
                    frames = [game.frozen("dialog", count=5)] * 5
                    frames[index] = confirming(game, **kwargs)
                    game.screens = {6: frames}
                    outcome, _rt = play(game, spend=True)
                    self.assertFalse(outcome)
                    self.assertEqual(game.touches, TO_DIALOG + ["max"])
                    self.assertEqual(json.loads(record_file(game).read_text(encoding="utf-8"))["pending"], {})
                    game.post_stop.assert_not_called()

    def test_the_dialogs_own_close_mark_at_its_place_still_commits(self):
        game = Game()
        own = result([row("", list(realm.TRIAL_MODAL_CLOSE))])
        original = game.recognize
        game.recognize = lambda where, node, override, *rest: (own if where == "dialog" and node == actions.MODAL_CLOSE
                                                               else original(where, node, override, *rest))
        play(game, spend=True)
        self.assertEqual(game.touches, TO_DIALOG + ["max", "commit"])

    def test_round_2_any_close_mark_off_its_place_or_an_empty_region_refuses_the_commit(self):
        # Codex p8-spend-r2, 1 and 2: every ✕ match is checked; each OCR region must read the commit itself.
        own, other = row("", list(realm.TRIAL_MODAL_CLOSE)), row("", [1100, 150, 36, 36])
        cases = {"the dialog's ✕ and another": lambda node, roi: result([own, other]) if node == actions.MODAL_CLOSE
                 else None,
                 "the right region read empty": lambda node, roi: result([]) if node == actions.EXPOSED_TEXT
                 and roi == list(screen_rows.ROW_RECTS[1]) else None,
                 "the top region read empty": lambda node, roi: result([]) if node == actions.EXPOSED_TEXT
                 and roi == list(screen_rows.ROW_RECTS[0]) else None}
        for name, change in cases.items():
            with self.subTest(name):
                game = Game()
                original = game.recognize

                def recognize(where, node, override, *rest, change=change, original=original, game=game):
                    if where == "dialog" and "max" in game.touches:
                        changed = change(node, (override or {}).get("roi"))
                        if changed is not None:
                            return changed
                    return original(where, node, override, *rest)
                game.recognize = recognize
                play(game, spend=True)
                self.assertEqual(game.touches, TO_DIALOG + ["max"])
                game.post_stop.assert_not_called()

    def test_round_2_a_failure_after_the_commit_still_ends_the_run(self):
        # Codex p8-spend-r2, 3: e.g. the 重复登录提醒 in the captures after the commit.
        game = Game()
        with patch.object(realm, "keep_after", side_effect=RuntimeError("a stop screen")):
            with self.assertRaises(RuntimeError):
                play(game, spend=True)
        self.assertEqual(game.touches, TO_DIALOG + ["max", "commit"])
        game.post_stop.assert_called_once_with(game.tasker)

    def overflow(self, **kwargs):
        extra = kwargs.pop("extra", {})
        game = Game(after="overflow", extra={"bless": [PAGE_ENERGY], **extra}, **kwargs)
        outcome, rt = play(game, spend=True)
        return game, outcome, rt

    def test_the_overflow_dialog_is_cancelled_the_record_taken_back_and_the_run_goes_on_from_the_hud(self):
        # 12-10 00:46: 注入活跃能量 with the 祝福闪光 over capacity: nothing injected, the game asks 是否前往消耗.
        game, outcome, rt = self.overflow()
        self.assertFalse(outcome)
        self.assertEqual(game.touches, TO_DIALOG + ["max", "commit", "ov-cancel", "cancel"] + HOME)
        self.assertEqual(game.where, "hud")
        self.assertEqual(json.loads(record_file(game).read_text(encoding="utf-8"))["pending"], {})
        game.post_stop.assert_not_called()
        game.device.halt.assert_not_called()
        self.assertIn("祝福闪光已满（1043/1000），游戏没有注入（活跃能量仍是 227/350）", rt.logs[-1])
        # a refill of one between the reads is no injection
        game, _outcome, _rt = self.overflow(extra={"bless": [("228/350+", PAGE_ENERGY[1])]})
        self.assertEqual(json.loads(record_file(game).read_text(encoding="utf-8"))["pending"], {})

    def test_overflow_energy_changed_keeps_the_record_and_ends_the_run(self):
        for name, energy in (("dropped", "27/350+"), ("rose by two", "229/350+")):
            with self.subTest(name):
                game = Game(after="overflow", extra={"bless": [(energy, PAGE_ENERGY[1])]})
                outcome, rt = play(game, spend=True)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, TO_DIALOG + ["max", "commit", "ov-cancel", "cancel"])
                self.assertIn(realm.SPEND_KEY, json.loads(record_file(game).read_text(encoding="utf-8"))["pending"])
                game.post_stop.assert_called_once_with(game.tasker)
        # the page's energy not read at all: never cleared either
        game = Game(after="overflow")
        play(game, spend=True)
        self.assertIn(realm.SPEND_KEY, json.loads(record_file(game).read_text(encoding="utf-8"))["pending"])
        game.post_stop.assert_called_once_with(game.tasker)

    def test_overflow_cancel_leading_elsewhere_stops_there(self):
        game = Game(after="overflow", extra={"bless": [PAGE_ENERGY]})
        original = game.tap
        game.tap = lambda what, where: original(what, "hub" if what == "ov-cancel" else where)
        outcome, rt = play(game, spend=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, TO_DIALOG + ["max", "commit", "ov-cancel"])
        self.assertIn(realm.SPEND_KEY, json.loads(record_file(game).read_text(encoding="utf-8"))["pending"])
        game.post_stop.assert_called_once_with(game.tasker)

    def test_an_overflow_dialog_not_recognised_whole_is_never_tapped(self):
        # each condition alone: the frames are kept and the run stops by design, as before the overflow was known
        cases = {
            "no title": dict(drop={"overflow": ("祝福闪光数量溢出",)}),
            "the title elsewhere": dict(drop={"overflow": ("祝福闪光数量溢出",)},
                                        extra={"overflow": [("祝福闪光数量溢出", [527, 230, 222, 30])]}),
            "the title twice": dict(extra={"overflow": [("祝福闪光数量溢出", [527, 120, 222, 30])]}),
            "no capacity line": dict(drop={"overflow": ("容量：1043/1000",)}),
            "the capacity line otherwise": dict(drop={"overflow": ("容量：1043/1000",)},
                                                extra={"overflow": [("容量：1043", [540, 325, 199, 29])]}),
            "no question": dict(drop={"overflow": ("是否前往消耗?",)}),
            "no 取消": dict(drop={"overflow": ("取消",)}),
            "取消 twice": dict(extra={"overflow": [("取消", [900, 600, 72, 41])]}),
            "no 确认": dict(drop={"overflow": ("确认",)}),
            "确认 elsewhere": dict(drop={"overflow": ("确认",)}, extra={"overflow": [("确认", [745, 520, 72, 41])]}),
            "a second dialog title": dict(extra={"overflow": [("提示", [600, 120, 60, 30])]}),
            "a second button row": dict(extra={"overflow": [("确定", [600, 600, 60, 30])]}),
            "an offer word anywhere": dict(extra={"overflow": [("使用花露", [100, 560, 100, 30])]}),
            "a forbidden word anywhere": dict(extra={"overflow": [("删除", [100, 650, 60, 30])]}),
            "a danger row inside the panel": dict(extra={"overflow": [("前往兑换", [600, 400, 100, 30])]}),
            "the quit dialog's title": dict(hits={actions.QUIT_TITLE: ["overflow"]}),
            "the duplicate-login screen": dict(hits={actions.DUPLICATE_LOGIN: ["overflow"]}),
            "another close mark": dict(hits={actions.MODAL_CLOSE: ["overflow"]}),
            "a reward layer": dict(hits={reward_layer.LAYER_TITLE: ["overflow"]}),
            "the capacity line twice": dict(extra={"overflow": [("容量：1043/1000", [540, 600, 199, 29])]}),
        }
        for name, kwargs in cases.items():
            with self.subTest(name):
                game = Game(after="overflow", **{**kwargs, "extra": {"bless": [PAGE_ENERGY], **kwargs.get("extra", {})}})
                outcome, rt = play(game, spend=True)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, TO_DIALOG + ["max", "commit"])
                self.assertIn(realm.SPEND_KEY, json.loads(record_file(game).read_text(encoding="utf-8"))["pending"])
                game.post_stop.assert_called_once_with(game.tasker)

    def test_an_overflow_frame_read_otherwise_is_never_tapped(self):
        # mutation check 12-10: the screen's reason, the title beneath, an empty region each refuse alone
        cases = {
            "another reason": ("snapshot", None),
            "another title beneath": ("recognize", lambda where, node, override: result([row("商城", [94, 25, 80, 33])])
                                      if where == "overflow" and node == actions.PAGE_TITLE else None),
            "an empty region": ("recognize", lambda where, node, override: result([])
                                if where == "overflow" and node == actions.EXPOSED_TEXT
                                and (override or {}).get("roi") == list(screen_rows.ROW_RECTS[1]) else None),
        }
        for name, (kind, change) in cases.items():
            with self.subTest(name):
                game = Game(after="overflow", extra={"bless": [PAGE_ENERGY]})
                if kind == "snapshot":
                    original_snapshot = game.snapshot

                    def snapshot(where, original_snapshot=original_snapshot):
                        screen, frame, recognize = original_snapshot(where)
                        if where == "overflow":
                            screen = Screen("unknown", reason=actions.UNRECOGNISED)
                        return screen, frame, recognize
                    game.snapshot = snapshot
                else:
                    original = game.recognize

                    def recognize(where, node, override, *rest, change=change, original=original):
                        answer = change(where, node, override)
                        return answer if answer is not None else original(where, node, override, *rest)
                    game.recognize = recognize
                outcome, rt = play(game, spend=True)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, TO_DIALOG + ["max", "commit"])
                game.post_stop.assert_called_once_with(game.tasker)

    def test_the_overflow_dialog_own_close_mark_and_the_page_beneath_do_not_refuse_it(self):
        own = result([row("", list(realm.OVERFLOW_CLOSE))])
        game = Game(after="overflow", extra={"bless": [PAGE_ENERGY]})
        original = game.recognize
        game.recognize = lambda where, node, override, *rest: (own if where == "overflow" and node == actions.MODAL_CLOSE
                                                               else original(where, node, override, *rest))
        play(game, spend=True)
        self.assertIn("ov-cancel", game.touches)

    def test_a_danger_word_by_the_overflow_cancel_refuses_the_tap(self):
        game = Game(after="overflow", extra={"bless": [PAGE_ENERGY], "overflow": [("前往", [380, 400, 60, 30])]})
        outcome, rt = play(game, spend=True)
        self.assertEqual(game.touches, TO_DIALOG + ["max", "commit"])
        game.post_stop.assert_called_once_with(game.tasker)

    def test_the_commit_ends_the_whole_run(self):
        # Codex p8-spend-r1, finding 3: no later task of the batch starts from the unseen screen after the commit.
        game = Game()
        outcome, rt = play(game, spend=True)
        self.assertFalse(outcome)
        game.post_stop.assert_called_once_with(game.tasker)
        game.device.halt.assert_not_called()
        self.assertIn("这一轮后面的任务也不再开始", rt.logs[-1])
        game = Game()
        game.post_stop.return_value = False  # a lift still queued (or no tasker): this process sends nothing more
        play(game, spend=True)
        game.device.halt.assert_called_once_with()

    def test_a_commit_that_may_have_gone_out_before_an_error_ends_the_run_too(self):
        game = Game()
        original = game.action

        def action(name, target=None, **fields):
            done = original(name, target, **fields)
            if game.touches[-1] == "commit":
                raise RuntimeError("the device stopped answering")
            return done
        game.action = action  # runtime() takes game.action
        with self.assertRaises(RuntimeError):
            play(game, spend=True)
        game.post_stop.assert_called_once_with(game.tasker)
        self.assertIn("bless", json.loads(record_file(game).read_text(encoding="utf-8"))["pending"])

    def test_the_default_and_a_refused_commit_never_end_the_run(self):
        game = Game()
        play(game)
        game.post_stop.assert_not_called()
        game = Game(max_count=3)
        play(game, spend=True)
        game.post_stop.assert_not_called()
        game.device.halt.assert_not_called()

    def test_an_unidentified_account_opens_nothing(self):
        game = Game()
        game.identify = Mock(side_effect=account.Unidentified("左下角没有读到 UID", []))
        outcome, rt = play(game, spend=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, [])
        self.assertIn("认不出现在登录的是哪个游戏账号", rt.logs[-1])

    def test_energy_below_one_time_in_the_dialog_only_reports(self):
        game = Game(dialog_energy=39)
        outcome, rt = play(game, spend=True)
        self.assertTrue(outcome)
        self.assertEqual(game.touches, TO_DIALOG + ["cancel"] + HOME)
        self.assertIn("按能量最多能注入 0 次", rt.logs[-1])


LAST_TO_DIALOG = ["calendar", "card", "bless", "swipe", "hard", "quick"]
LAST = realm.Level(realm.LEVEL_LAST, "“理想之城”试炼", "理想之城试炼", tuple(LAST_NAME))


class LevelTests(unittest.TestCase):
    """The option AndroidRealmLevel: the list's last entry (the default) or 福鸣之井试炼."""

    def test_the_default_is_the_lists_last_entry_found_at_the_end_and_used(self):
        game = Game(mode="last")
        outcome, rt = play(game)
        self.assertTrue(outcome, (rt.logs, stops(rt)))
        self.assertEqual(game.touches, LAST_TO_DIALOG + ["cancel"] + HOME)
        self.assertEqual(game.swipes, [([85, 455], [85, 200], 600)])  # one swipe: the list did not move
        self.assertIn("关卡「“理想之城”试炼」，活跃能量 227/350", rt.logs[-1])
        self.assertIn("默认关闭，这次没有注入", rt.logs[-1])

    def test_a_list_scrolled_up_is_swiped_to_its_end_and_the_last_entry_selected_by_one_tap(self):
        game = Game(mode="last", scroll="up", picked=False)
        outcome, rt = play(game)
        self.assertTrue(outcome, (rt.logs, stops(rt)))
        self.assertEqual(game.touches, ["calendar", "card", "bless", "swipe", "swipe", "entry", "hard", "quick",
                                        "cancel"] + HOME)
        # a group header lay across (85,455), (85,430) and (85,480): the first clear start below the list's rows
        self.assertEqual([begin for begin, _end, _ms in game.swipes], [[85, 405], [85, 455]])
        self.assertEqual([end for _begin, end, _ms in game.swipes], [[85, 150], [85, 200]])

    def test_the_fuming_case_keeps_the_selected_fuming_level_and_never_swipes(self):
        game = Game()
        outcome, rt = play(game)
        self.assertTrue(outcome, (rt.logs, stops(rt)))
        self.assertEqual(game.touches, TO_DIALOG + ["cancel"] + HOME)
        self.assertEqual(game.swipes, [])
        self.assertIn("关卡「福鸣之井试炼」", rt.logs[-1])

    def test_the_level_choice_is_fuming_only_when_its_node_is_exactly_on(self):
        for data, expected in (({"enabled": True}, realm.LEVEL_FUMING), ({"enabled": False}, realm.LEVEL_LAST),
                               ({}, realm.LEVEL_LAST), ({"enabled": "true"}, realm.LEVEL_LAST)):
            rt = SimpleNamespace(context=SimpleNamespace(get_node_data=lambda node, data=data: data
                                                         if node == options.REALM_LEVEL_FUMING else {}))
            self.assertEqual(realm.level_choice(rt), expected, data)
        broken = SimpleNamespace(context=SimpleNamespace(get_node_data=Mock(side_effect=RuntimeError("no node"))))
        self.assertEqual(realm.level_choice(broken), realm.LEVEL_LAST)

    def test_an_end_never_reached_stops_with_nothing_tapped_past_the_swipes(self):
        game = Game(mode="last", scroll="up", endless=True)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["calendar", "card", "bless"] + ["swipe"] * realm.MAX_SWIPES)
        self.assertTrue(any("还没到底" in reason for reason in stops(rt)), stops(rt))

    def test_no_clear_start_on_the_blank_strip_sends_no_swipe(self):
        game = Game(mode="last", strip_lit=True)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["calendar", "card", "bless"])
        self.assertTrue(any("空白处" in reason for reason in stops(rt)), stops(rt))

    def test_a_text_at_the_start_refuses_the_swipe(self):
        game = Game(mode="last", extra={"bless": [("西西亚", [80, 440, 60, 25])]})
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["calendar", "card", "bless"])

    def test_the_last_name_not_read_whole_stops_before_any_level_tap(self):
        game = Game(mode="last", end_list=[r for r in END_LIST if r[1] != LAST_NAME])
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["calendar", "card", "bless", "swipe"])
        self.assertTrue(any("名字没读全" in reason for reason in stops(rt)), stops(rt))

    def test_a_heading_with_another_name_gets_no_hard_tap(self):
        game = Game(mode="last", heading=("母菇梦境试炼", [708, 139, 241, 37]))
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertNotIn("hard", game.touches)
        self.assertEqual(game.touches[:4], ["calendar", "card", "bless", "swipe"])

    def test_no_quick_challenge_for_the_level_is_reported_and_no_other_level_tried(self):
        game = Game(mode="last", quick=False)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["calendar", "card", "bless", "swipe", "hard"])
        self.assertTrue(any("没有「快速挑战」" in reason and "没有换别的关卡" in reason for reason in stops(rt)),
                        stops(rt))

    def test_a_danger_row_by_the_last_entry_refuses_its_tap(self):
        game = Game(mode="last", picked=False, extra={"bless": [("立即前往", [300, 600, 100, 24])]})
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["calendar", "card", "bless", "swipe"])
        self.assertTrue(any("立即前往" in reason for reason in stops(rt)), stops(rt))

    def test_a_list_that_moved_after_the_read_gets_no_swipe(self):
        game = Game(mode="last")
        read = game.frozen("bless")
        moved = game.frozen("bless", end_list=shifted(END_LIST, -30))
        game.screens = {3: [read] * 3 + [moved] * 200}  # the page's wait, the list's two reads, then the swipe frames
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["calendar", "card", "bless"])

    def test_a_last_entry_changed_on_the_tap_frames_gets_no_tap(self):
        game = Game(mode="last", picked=False)
        other = game.frozen("bless", end_list=END_LIST[:-3] + [("”试炼", [260, 631, 60, 31]), ("“梦想之城”试炼", LAST_NAME)])
        good = game.frozen("bless")
        # touch 4 (the swipe): the list's two reads, the level's two reads, then the entry's tap frames
        game.screens = {4: [good] * 4 + [other] * 200}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["calendar", "card", "bless", "swipe"])

    def test_the_page_after_cancel_without_the_level_selected_is_not_left(self):
        game = Game(mode="last")
        dark = game.frozen("bless")
        frame = dark[1].copy()
        frame[617:679, 100:497] = ROW_BGR
        game.screens = {7: [(dark[0], frame, dark[2])] * 200}  # after 取消 (touch 7)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, LAST_TO_DIALOG + ["cancel"])

    def test_the_dialog_energy_is_read_from_the_rows_when_the_node_reads_nothing(self):
        # device 12-10 01:19: TRIAL_ENERGY's own OCR read nothing while the whole-frame rows read 「229/350+」
        game = Game(mode="last", hits={realm.TRIAL_ENERGY: ()})
        outcome, rt = play(game)
        self.assertTrue(outcome, (rt.logs, stops(rt)))
        self.assertIn("活跃能量 227/350", rt.logs[-1])
        self.assertEqual(realm.area_energy([("229/350+", [1118, 27, 114, 26], [[1118, 27, 114, 26]]),
                                            ("229/350十", [1114, 26, 118, 29], [[1114, 26, 118, 29]])],
                                           realm.PAGE_ENERGY_AREA), (229, 350))
        self.assertIsNone(realm.area_energy([("229/350+", [1118, 27, 114, 26], []), ("228/350", [1114, 26, 118, 29], [])],
                                            realm.PAGE_ENERGY_AREA))
        self.assertIsNone(realm.area_energy([("229/350+", [842, 92, 148, 33], [])], realm.PAGE_ENERGY_AREA))
        self.assertEqual(realm.area_energy([("229/350+", [842, 92, 148, 33], [])], realm.TRIAL_ENERGY_AREA), (229, 350))

    def injected(self, **kwargs):
        """The switch on, the last level, the commit answered by the 「恭喜获得」 layer; the page's energy afterwards
        ``after`` (the dialog read 227: 5 times, 200)."""
        after = kwargs.pop("after_energy", "27/350+")
        game = Game(mode="last", after="layer", extra={"bless": [(after, PAGE_ENERGY[1])]},
                    drop={"bless": ("223/350+",)}, **kwargs)
        outcome, rt = play(game, spend=True)
        return game, outcome, rt

    def test_the_layer_after_the_commit_is_closed_the_energy_checked_and_the_run_goes_on(self):
        game, outcome, rt = self.injected()
        self.assertTrue(outcome, (rt.logs, stops(rt)))
        self.assertEqual(game.touches, LAST_TO_DIALOG + ["max", "commit", "close"] + HOME)
        self.assertEqual(game.where, "hud")
        self.assertIn("注入了 5 次活跃能量（共 200），活跃能量 227 → 27", rt.logs[-1])
        self.assertEqual(list(json.loads(record_file(game).read_text(encoding="utf-8"))["pending"]), ["bless"])
        game.post_stop.assert_not_called()
        game.device.halt.assert_not_called()
        game, outcome, rt = self.injected(after_energy="29/350+")  # a refill of two meanwhile
        self.assertTrue(outcome, (rt.logs, stops(rt)))

    def test_energy_not_dropped_by_the_injection_keeps_the_record_stops_and_ends_the_run(self):
        for energy in ("227/350+", "30/350+", "26/350+"):
            with self.subTest(energy):
                game, outcome, rt = self.injected(after_energy=energy)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, LAST_TO_DIALOG + ["max", "commit", "close"])
                self.assertEqual(list(json.loads(record_file(game).read_text(encoding="utf-8"))["pending"]), ["bless"])
                self.assertTrue(any("没法确认注入了多少" in reason for reason in stops(rt)), stops(rt))
                game.post_stop.assert_called_once()

    def test_a_layer_with_text_at_the_close_point_is_never_tapped(self):
        game = Game(mode="last", after="layer", extra={"layer": [("前往", [570, 690, 60, 24])]})
        outcome, rt = play(game, spend=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, LAST_TO_DIALOG + ["max", "commit"])
        game.post_stop.assert_called_once()

    def test_a_layer_whose_close_point_is_not_plain_is_never_tapped(self):
        game = Game(mode="last", after="layer")
        screen, frame, recognize = game.frozen("layer")
        busy = frame.copy()
        busy[690:720:4, 580:620] = 255  # stripes across the close point: an icon or a button drawn there
        game.screens = {8: [(screen, busy, recognize)] * 200}
        outcome, rt = play(game, spend=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, LAST_TO_DIALOG + ["max", "commit"])
        game.post_stop.assert_called_once()

    def test_the_layer_drawing_in_is_waited_through_and_closed_on_two_whole_frames(self):
        game = Game(mode="last", after="layer", extra={"bless": [("27/350+", PAGE_ENERGY[1])]},
                    drop={"bless": ("223/350+",)})
        whole = game.frozen("layer")
        half = without(game, "layer", "点击空白区域继续")
        game.screens = {8: [half, whole, half, whole, whole]}  # after the commit (touch 8)
        outcome, rt = play(game, spend=True)
        self.assertTrue(outcome, (rt.logs, stops(rt)))
        self.assertEqual(game.touches, LAST_TO_DIALOG + ["max", "commit", "close"] + HOME)

    def test_label_guard_needs_the_level_on_each_tap_frame(self):
        game = Game(mode="last")
        screen, frame, recognize = game.snapshot("bless")
        accept = realm.label_guard(realm.BLESS_HARD, LAST)
        self.assertTrue(accept(frame, recognize))
        self.assertTrue(realm.level_shown(screen, frame, recognize, LAST))
        dark = frame.copy()
        dark[617:679, 100:497] = ROW_BGR
        self.assertFalse(accept(dark, recognize))  # the last entry not lit
        self.assertFalse(realm.label_guard(realm.BLESS_QUICK, LAST)(dark, recognize))
        variants = {"heading": dict(heading=("母菇梦境试炼", [708, 139, 241, 37])), "unpicked": dict(picked=False),
                    "moved": dict(end_list=shifted(END_LIST, -8)),  # still lit
                    "other last": dict(end_list=END_LIST[:-3] + [("”试炼", [260, 631, 60, 31]),
                                                                 ("“梦想之城”试炼", LAST_NAME)])}
        for name, changes in variants.items():
            with self.subTest(name):
                _screen, frame_, recognize_ = Game(mode="last", **changes).snapshot("bless")
                self.assertFalse(accept(frame_, recognize_))
        # the 快速挑战 guard too; 福鸣之井's heading alone does not show the last entry
        self.assertTrue(realm.label_guard(realm.BLESS_QUICK, LAST)(frame, recognize))
        _screen, frame_, recognize_ = Game().snapshot("bless")
        self.assertFalse(accept(frame_, recognize_))
        self.assertTrue(realm.label_guard(realm.BLESS_HARD)(frame_, recognize_))

    def test_the_overflow_cancel_returns_to_the_page_with_the_last_level(self):
        game = Game(mode="last", after="overflow", extra={"bless": [PAGE_ENERGY]}, drop={"bless": ("223/350+",)})
        outcome, rt = play(game, spend=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, LAST_TO_DIALOG + ["max", "commit", "ov-cancel", "cancel"] + HOME)
        self.assertEqual(json.loads(record_file(game).read_text(encoding="utf-8"))["pending"], {})
        self.assertIn("祝福闪光已满（1043/1000）", rt.logs[-1])

    def test_list_entries_level_key_and_the_looks(self):
        game = Game(mode="last")
        _screen, frame, recognize = game.snapshot("bless")
        entries = realm.list_entries(recognize)
        self.assertEqual([entry.key for entry in entries], ["母菇梦境试炼", "伊闪闪宝库试炼", "巨兽堡垒试炼", "甜霜梦屿试炼",
                                                          "灵魂大潮试炼", "丰登庆典试炼", "理想之城试炼"])
        self.assertEqual(entries[-1].box, tuple(LAST_NAME))  # the widest row of its line, not the 「”试炼」 fragment
        game = Game(mode="last", scroll="up")
        _screen, _frame, recognize = game.snapshot("bless")
        self.assertIn("菲洛米亚女王行宫遗迹试炼", [entry.key for entry in realm.list_entries(recognize)])
        self.assertEqual(realm.level_key("“理想之城”试炼"), "理想之城试炼")
        self.assertTrue(realm.valid_name("理想之城试炼"))
        for key in ("试炼", "炼", "X试炼", "理想之城"):
            self.assertFalse(realm.valid_name(key), key)
        self.assertEqual(realm.heading_key(game.snapshot("bless")[2]), "理想之城试炼")
        self.assertEqual(realm.heading_key(Game(mode="last", picked=False).snapshot("bless")[2]), "福鸣之井试炼")
        lit = np.zeros((720, 1280, 3), np.uint8)
        for bgr, expected in ((SELECTED_BGR, True), (ROW_BGR, False), ((100, 157, 197), False), ((133, 178, 213), True)):
            lit[617:679, 100:497] = bgr
            self.assertEqual(realm.looks_selected(lit, LAST_NAME), expected, bgr)
        self.assertTrue(realm.strip_clear(np.zeros((720, 1280, 3), np.uint8), 455))
        lit[300:700, 70:500] = HEADER_BGR
        self.assertFalse(realm.strip_clear(lit, 455))
        speck = np.zeros((720, 1280, 3), np.uint8)
        speck[455, 85] = (200, 200, 200)
        self.assertFalse(realm.strip_clear(speck, 455))


class ResourceTests(unittest.TestCase):
    def test_the_realm_nodes_read_the_fitted_boxes_only(self):
        cases = {realm.CALENDAR_CARD: CARD, realm.HUB_BLESS: BLESS_CARD, realm.BLESS_HARD: HARD, realm.BLESS_QUICK: QUICK,
                 realm.BLESS_LEVEL: [684, 139, 200, 38], realm.TRIAL_COUNT: [632, 342, 13, 20],
                 realm.TRIAL_ENERGY: [844, 92, 149, 33], realm.CALENDAR_ENERGY: [602, 97, 102, 25]}
        for node, box in cases.items():
            with self.subTest(node):
                self.assertTrue(inside(box, NODES[node]["roi"]))
                self.assertEqual(NODES[node]["recognition"], "OCR")
        self.assertTrue(inside(list(realm.MAX_BOX), NODES[realm.TRIAL_MAX]["roi"]))
        self.assertEqual(realm.MAX_POINT, tuple(touch_point(list(realm.MAX_BOX))))
        self.assertFalse(inside([805, 603, 196, 27], NODES[realm.BLESS_QUICK]["roi"]))  # not its cost label
        self.assertFalse(inside([997, 643, 72, 41], NODES[realm.BLESS_QUICK]["roi"]))  # not 「挑战」
        self.assertEqual(realm.read_energy("227/350+"), (227, 350))
        self.assertEqual(realm.read_energy("192/350"), (192, 350))
        self.assertIsNone(realm.read_energy("13:07:38"))
        for text in ("192/350", "227 / 350"):
            self.assertTrue(re.search(NODES[realm.CALENDAR_ENERGY]["expected"], text))
        self.assertTrue(re.search(NODES[realm.TRIAL_ENERGY]["expected"], "227/350+"))

    def test_the_switch_is_an_inert_node_off_by_default(self):
        data = json.loads((ROOT / "resource_android/pipeline/android_options.json").read_text(encoding="utf-8"))
        self.assertEqual(data[options.REALM_SPEND], {"recognition": "DirectHit", "action": "DoNothing",
                                                     "enabled": False, "next": [], "on_error": []})
        self.assertIn(options.REALM_SPEND, options.SWITCHES)
        self.assertEqual(data[options.REALM_LEVEL_FUMING], {"recognition": "DirectHit", "action": "DoNothing",
                                                            "enabled": False, "next": [], "on_error": []})
        self.assertIn(options.REALM_LEVEL_FUMING, options.SWITCHES)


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
from android import actions, pages, realm
from android.actions import Screen

fixtures = repo / "scripts/fixtures/android"
crop = lambda name: cv2.imread(str(fixtures / name))
# UID-free crops of the game 3.0.1 frames of device slot 2 (2026-12-06), put back where they were (1280x720).
def compose(name, x, y):
    frame = np.zeros((720, 1280, 3), np.uint8)
    image = crop(name)
    frame[y:y + image.shape[0], x:x + image.shape[1]] = image
    return frame

frames = {"calendar": compose("realm_calendar.jpg", 560, 80), "hub": compose("realm_hub.png", 200, 490),
          "bless": compose("realm_bless.jpg", 600, 120), "dialog": compose("realm_dialog.jpg", 430, 80)}
# The 困难 tab's tile (realm.BLESS_HARD_SELECTED's roi) from device slot 3 (2026-12-06 17:28): lit (困难 selected) and
# unlit (普通 selected), each pasted over the bless page.
for name, tile in (("bless_on", "realm_hard_on.png"), ("bless_off", "realm_hard_off.png")):
    frames[name] = frames["bless"].copy()
    frames[name][316:406, 1012:1104] = crop(tile)
current, results = {}, {}

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-realm-test"
    def screencap(self): return current["frame"]
    def refuse(self, *args): return False
    start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = refuse
    click_key = input_text = key_down = key_up = refuse

class Judge(CustomAction):
    def run(self, context, argv):
        image = context.tasker.controller.post_screencap().wait().get()
        def raw(node, override=None):
            return context.run_recognition(node, image, {node: override} if override else None)
        recognize = pages.frame_recognizer(raw)
        out = {}
        for node in realm.NODES:
            result = recognize(node)
            out[node] = ([[t, b] for t, b in actions._blocks(result)] or [["", actions._box(result)]]) \
                if actions._hit(result) else []  # a template match has no text
        unknown = Screen("unknown", reason="")
        trial = realm.trial_dialog(unknown, recognize)
        out["trial"] = trial and [list(trial.values()), trial.per, trial.cancel, trial.commit,
                                  realm.cancel_guard(unknown, recognize), realm.commit_guard(unknown, recognize),
                                  realm.max_guard(unknown, recognize)]
        out["labels"] = {}
        for node in realm.LABELS:
            try:
                out["labels"][node] = bool(realm.label_guard(node)(image, recognize))
            except pages.GuardRefusal as error:
                out["labels"][node] = "guard"
        out["quit"] = actions.read_screen(raw).kind
        out["quit_cancel"] = actions._hit(raw(actions.QUIT_CANCEL))
        results[current["name"]] = out
        return CustomAction.RunResult(success=True)

resource = Resource()
resource.use_cpu()
for bundle in (repo / "resource", repo / "resource_android"):
    assert resource.post_bundle(bundle).wait().succeeded, bundle
assert resource.register_custom_action("judge", Judge())
controller = Frame()
assert controller.post_connection().wait().succeeded
tasker = Tasker()
assert tasker.bind(resource, controller)
entry = {"Judge": {"recognition": "DirectHit", "action": "Custom", "custom_action": "judge", "next": []}}
for name, frame in frames.items():
    current.update(name=name, frame=frame)
    tasker.post_task("Judge", entry).wait()
print(json.dumps(results, ensure_ascii=True))
"""


@unittest.skipUnless((ROOT / "maafw").exists(), "needs the MaaFramework runtime in ./maafw")
class FrameworkTests(unittest.TestCase):
    """The real nodes and OCR, both layers loaded, on frames composed from UID-free crops of the device slot 2 frames
    (in a fresh interpreter, as in test_android_dig_page.py)."""

    def test_the_realm_nodes_the_dialog_and_the_guards_on_the_saved_pages(self):
        if not (ROOT / "resource_android").is_dir():
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        env = {**os.environ, "MAAFW_BINARY_PATH": str(ROOT / "maafw")}
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import framework_state  # noqa: E402
        run = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", "-c", FRAMEWORK_CHECK + framework_state.CHILD,
                              str(ROOT)], capture_output=True, text=True, encoding="utf-8", timeout=300, env=env,
                             cwd=tempfile.gettempdir())
        self.assertEqual(run.returncode, 0, run.stderr[-2000:])
        out = json.loads(run.stdout.strip().splitlines()[-1])
        state = framework_state.describe(run.stderr)

        def near(box, place, slack=8):
            return all(abs(a - b) <= slack for a, b in zip(box, place))
        calendar, hub, bless, dialog = out["calendar"], out["hub"], out["bless"], out["dialog"]
        self.assertEqual([t for t, _b in calendar[realm.CALENDAR_ENERGY]], ["227/350"], state)
        self.assertTrue(near(calendar[realm.CALENDAR_CARD][0][1], CARD))
        self.assertIs(calendar["labels"][realm.CALENDAR_CARD], True)  # the refill timer above it is no danger
        # The crop is the frame 0.5 s after the card tap: the label sits up to ~14 px lower while the page settles.
        self.assertTrue(near(touch_point(hub[realm.HUB_BLESS][0][1]), touch_point(BLESS_CARD), 14), hub[realm.HUB_BLESS])
        self.assertIs(hub["labels"][realm.HUB_BLESS], True)
        self.assertEqual([t for t, _b in bless[realm.BLESS_LEVEL]], ["福鸣之井试炼"])
        self.assertTrue(near(bless[realm.BLESS_HARD][0][1], HARD))
        self.assertTrue(near(bless[realm.BLESS_QUICK][0][1], QUICK))
        self.assertIs(bless["labels"][realm.BLESS_HARD], True)
        self.assertIs(bless["labels"][realm.BLESS_QUICK], True)  # its cost label in place
        self.assertIsNone(bless["trial"])
        # 困难 selected (risk 314): lit on the slot 2 crop (cut 4 px short of the roi's right edge) and the slot 3 tile;
        # the tile with 普通 selected does not count, and 快速挑战 is then refused
        on, off = out["bless_on"], out["bless_off"]
        self.assertEqual(len(bless[realm.BLESS_HARD_SELECTED]), 1)
        self.assertEqual(len(on[realm.BLESS_HARD_SELECTED]), 1)
        self.assertEqual(off[realm.BLESS_HARD_SELECTED], [])
        self.assertIs(on["labels"][realm.BLESS_QUICK], True)
        self.assertIs(off["labels"][realm.BLESS_QUICK], False)
        self.assertIs(off["labels"][realm.BLESS_HARD], True)
        values, per, cancel, commit, guards = dialog["trial"][0], dialog["trial"][1], *dialog["trial"][2:4], \
            dialog["trial"][4:]
        self.assertEqual(values, [1, 40, 1, [227, 350], [3, 3]])
        self.assertEqual(per, 40)
        self.assertTrue(near(cancel, CANCEL) and near(commit, COMMIT))
        self.assertEqual(guards, [None, None, None])
        self.assertEqual([t for t, _b in dialog[realm.TRIAL_COUNT]], ["1"])
        self.assertEqual(len(dialog[realm.TRIAL_MAX]), 1)
        self.assertEqual(out["bless"][realm.TRIAL_MAX], [])
        self.assertEqual(dialog["quit"], "unknown")  # its 取消 alone is no quit dialog
        self.assertIs(dialog["quit_cancel"], True)  # ... although it matches the quit dialog's 取消 node
        for name in ("calendar", "hub", "bless", "bless_on", "bless_off"):
            self.assertIsNone(out[name]["trial"], name)


if __name__ == "__main__":
    unittest.main()
