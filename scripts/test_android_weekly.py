"""Android 每周免费礼包 reading (agent/host/android/shop.py, pages.swipe_on_page): python scripts/test_android_weekly.py"""
from __future__ import annotations

import itertools
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
# The entry test imports the gameplay action (agent registration imports maa); Windows CI's embedded Python has the
# maa package without its bin folder, so the runtime is taken from ./maafw, as in test_android_backend.py.
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

import numpy as np  # noqa: E402

from android import actions, mailbox, pages, shop, touch_point  # noqa: E402
from android.actions import Screen  # noqa: E402

BACKGROUND = (193, 226, 238)  # BGR of the empty gift list (saved frames)
GOLD = (70, 150, 200)
TAB_BOX = [8, 335, 100, 28]  # in the 3.0 left rail (x 0-128)
BACK_BOX = [37, 22, 40, 40]
HUD = Screen("hud", {"duck": [30, 18, 54, 54]})
SHORTCUT = [655, 48]  # the 商城 shortcut on the HUD
SHORTCUT_MARK = "test:shortcut"  # answered only by a frame of the scripted HUD with the shortcut in place
SHOP = Screen("page", {"back": BACK_BOX}, title="商城")


def row(text, box):
    return SimpleNamespace(text=text, box=list(box))


def result(rows):
    rows = list(rows)
    if not rows:
        return SimpleNamespace(hit=False, box=None, best_result=None, filtered_results=[])
    return SimpleNamespace(hit=True, box=rows[0].box, best_result=rows[0], filtered_results=rows)


MISS = result([])


def gift(content_y, centre, band="免费", pill=True, counter="本周限购0/1"):
    return {"y": content_y, "x": centre, "band": band, "pill": pill, "counter": counter}


def sold_out_week():
    """The three gifts where survey c3 found them: 虹迹赠礼 mid-list, 芳馨赠礼 and 星实置业之礼 at the end (content y)."""
    return {"虹迹赠礼": gift(1200, 839), "芳馨赠礼": gift(1700, 839), "星实置业之礼": gift(2017, 377)}


# The 3.0 left column as session 2 showed it, scrolled by ``offset``: label tops 91 px apart (周年盛惠 at 113), the
# labels inferred below the first screen (闪闪宝藏罐, then 甄选礼包 near y 750) after 美鸭梨优选.
COLUMN_LABELS = ("周年盛惠", "臻享累赠", "当季新选", "心享好礼", "收藏家之函", "美鸭梨优选", "闪闪宝藏罐", "甄选礼包")
COLUMN_DARK = (24, 16, 20)  # BGR of the dark gaps (V ~24)


def column_top(index, offset):
    return 113 + 91 * index - offset


def column_boxes(offset):
    """``(label, label box, English line box)`` of every row wholly in the column (y 95-655) at ``offset``."""
    rows = []
    for index, label in enumerate(COLUMN_LABELS):
        top = column_top(index, offset)
        if 95 <= top and top + 41 <= 655:
            rows.append((label, [8, top, 100, 26], [22, top + 27, 104, 14]))
    return rows


def column_frame(offset, *, selected=None):
    """A 3.0 shop frame's left column: bright label bars, dimmer English lines, a red dot above each label at x 133, the
    divider at x 141-144, on the dark column; ``selected``: that label's box violet (a selected 3.0 tab)."""
    frame = np.full((720, 1280, 3), COLUMN_DARK, np.uint8)
    frame[:, 141:145] = (60, 50, 55)
    for label, (x, y, w, h), (ex, ey, ew, eh) in column_boxes(offset):
        index = COLUMN_LABELS.index(label)
        if label == selected:
            frame[y - 6:y + h + 6, 0:128] = (200, 60, 140)  # violet (H ~150)
        frame[y + 6:y + h - 4, x + 22:x + 22 + 8 * len(label) + 3 * index] = (210, 210, 210)  # thin, as strokes
        frame[ey + 3:ey + eh - 3, ex:ex + ew] = (80, 110, 130)
        frame[max(0, y - 10):y + 6, 126:141] = (80, 80, 240)
    frame[700:720, :] = 0  # below the column (y >= 655 is never looked at)
    return frame


def list_frame(offset, *, selected=True):
    """The gift list at ``offset``: non-periodic bars in the card columns move with the list; the column at x ~960-1110
    stays empty background (where the swipes start)."""
    frame = np.full((720, 1280, 3), BACKGROUND, np.uint8)
    rng = np.random.default_rng(7)
    for content_y in np.cumsum(rng.integers(30, 90, 80)):
        y = int(content_y) - offset + shop.LIST_TOP
        if shop.LIST_TOP <= y < 700:
            frame[y:y + 12, 290:950] = frame[y:y + 12, 1120:1180] = (60, 90, 120)
    if selected:
        x, y, w, h = TAB_BOX
        frame[y:y + h, x:x + w] = GOLD
    return frame


def overlay_task(entry):
    """The Android task ``entry`` of build/android/interface-overlay.json: the old task list (agent/host/android/
    tasks.json, gone with the port) became these preview tasks, its notes their descriptions (step P3)."""
    data = json.loads((ROOT / "build/android/interface-overlay.json").read_text(encoding="utf-8"))
    return next(task for task in data["task"] if task["entry"] == entry)


class Game:
    """A scripted 商城: the HUD, the shop as the shortcut opens it (``opening``: "left", the tab in view, unselected;
    "event", the opening event tab with 甄选礼包 out of view), then the gift list, moved ``step`` px per list swipe up
    to ``end`` (``stuck``: swipes do nothing). The left tab list is never swiped (safe-stop until the 3.0 re-survey).
    ``screens``: frames shown instead of the state, one per capture, once the given number of touches (the shortcut
    tap included) has been sent. ``tab_error``: the 甄选礼包 recognition cannot run. ``opening="column"``: game 3.0's
    shop, the left column with 甄选礼包 below its first screen, moved ``column_step`` px per column swipe up to
    ``column_end``."""

    def __init__(self, gifts=None, *, step=300, end=None, stuck=False, start="hud", screens=None,
                 forbidden=(), prices=(), tab_error=False, opening="left", column_step=200, column_end=400):
        self.gifts = gifts if gifts is not None else sold_out_week()
        last = max(g["y"] for g in self.gifts.values()) if self.gifts else 1400
        self.step, self.end = step, end if end is not None else last - 598
        self.stuck, self.where, self.offset = stuck, start, 0
        self.screens, self.forbidden, self.prices = dict(screens or {}), list(forbidden), list(prices)
        self.touches, self.swipes, self.tab_error = [], 0, tab_error
        self.shortcuts = 0  # shortcut taps (kept out of ``touches``; ``screens`` counts both)
        self.opening = opening
        self.column, self.column_step, self.column_end, self.column_swipes = 0, column_step, column_end, 0

    def column_tab(self):
        """The 甄选礼包 label's box when it is in the column's OCR area (GIFTS_TAB: y 100-675)."""
        top = column_top(COLUMN_LABELS.index("甄选礼包"), self.column)
        return [30, top, 80, 26] if 95 <= top and top + 26 <= 655 else None  # GIFTS_TAB reads y 95-655

    def titles(self):
        return {name: [g["x"] - 45, g["y"] - self.offset, 90, 28] for name, g in self.gifts.items()
                if shop.LIST_TOP <= g["y"] - self.offset <= 700}

    def recognize(self, node, override=None):
        if node == SHORTCUT_MARK:
            return result([row("商城", SHORTCUT + [1, 1])]) if self.where == "hud" else MISS
        if node == pages.FORBIDDEN:
            return result(self.forbidden)
        if node == shop.PRICE_GUARD:
            return result(self.prices)
        if node == shop.GIFTS_TAB:
            if self.tab_error:
                return None
            if self.where == "column":
                box = self.column_tab()
                return result([row("甄选礼包", box)]) if box else MISS
            return result([row("甄选礼包", TAB_BOX)]) if self.where in ("left", "gifts") else MISS
        if node == shop.COLUMN_TEXT:
            if self.where != "column":
                return MISS
            return result(row(text, box) for label, label_box, english in column_boxes(self.column)
                          for text, box in ((label, label_box), ("[SPRAZS.NEOLE]", english)))
        if node == actions.BACK_ARROW:
            return result([row("", BACK_BOX)])
        titles = self.titles()
        if node == shop.GIFT_TITLE:
            return result(row(name, box) for name, box in titles.items())
        offsets = {shop.CARD_TEXT: shop.BAND, shop.SOLD_OUT: shop.PILL, shop.WEEKLY_LIMIT: shop.LIMIT}
        if node in offsets:
            for name, box in titles.items():
                region = shop._region(box, offsets[node])
                if override and override.get("roi") == region:
                    card = self.gifts[name]
                    text = {shop.CARD_TEXT: card["band"], shop.SOLD_OUT: "已售罄" if card["pill"] else "",
                            shop.WEEKLY_LIMIT: card["counter"]}[node]
                    return result([row(text, region)] if text else [])
            return MISS
        return MISS

    def screen_now(self, rt):
        if self.screens.get(len(self.touches) + self.shortcuts):
            return self.screens[len(self.touches) + self.shortcuts].pop(0)
        if self.where == "hud":
            return HUD, np.zeros((720, 1280, 3), np.uint8), self.recognize
        if self.where == "column":
            return SHOP, column_frame(self.column), self.recognize
        if self.where in ("event", "left"):
            return SHOP, list_frame(0, selected=False), self.recognize
        return SHOP, list_frame(self.offset), self.recognize

    def key(self, name):
        assert name == "shop" and self.where == "hud"
        self.where = self.opening
        return True

    def action(self, name, source_frame=None, **fields):
        assert source_frame is not None
        assert type(fields.pop("_not_after")) is float  # every strict tap and swipe carries its deadline
        if name == "Swipe":
            assert set(fields) == {"begin", "end", "duration"} and type(fields["duration"]) is int
            self.touches.append(("swipe", tuple(fields["begin"]), tuple(fields["end"]), fields["duration"]))
            if fields["begin"][0] < shop.LIST[0]:  # the 3.0 left column, only on its dark gaps
                assert self.where == "column", "the left column is swiped only on game 3.0's column"
                assert fields["begin"][0] == fields["end"][0] == shop.COLUMN_X
                self.column_swipes += 1
                self.column = min(self.column_end, self.column + self.column_step)
                return True
            assert self.where == "gifts"
            self.swipes += 1
            if not self.stuck:
                self.offset = min(self.end, self.offset + self.step)
            return True
        target = fields["target"]
        if target == SHORTCUT:
            assert self.where == "hud"
            self.shortcuts += 1
            return self.key("shop")
        if target == TAB_BOX or (self.where == "column" and target == self.column_tab()):
            self.touches.append("tab")
            self.where = "gifts"
            return True
        if target == BACK_BOX:
            self.touches.append("back")
            self.where = "hud"
            return True
        raise AssertionError(f"unexpected tap {target}")


def unknown_frame(nodes=None):
    nodes = nodes or {}
    return (Screen("unknown", reason="认不出当前画面"), np.zeros((720, 1280, 3), np.uint8),
            lambda node, override=None: nodes.get(node, MISS))


QUIT = (Screen("quit_dialog", {"cancel": [494, 480, 20, 20]}), np.full((720, 1280, 3), 7, np.uint8),
        lambda node, override=None: MISS)
# A popup's close mark on an otherwise unrecognised frame (e.g. an unseen dialog over the shop).
POPUP = unknown_frame({actions.MODAL_CLOSE: result([row("", [929, 177, 36, 36])])})
# Something recognised on an otherwise unrecognised frame (an unseen page's back arrow, the duck), or a check that
# could not run there: not a screen in transition (pages.nothing_recognised), so not waited through.
BACK_ONLY = unknown_frame({actions.BACK_ARROW: result([row("", BACK_BOX)])})
DUCK_ONLY = unknown_frame({actions.HUD_DUCK: result([row("", [30, 18, 54, 54])])})
CHECK_FAILED = unknown_frame({actions.QUIT_TITLE: None})
# All three gifts wholly in the list at once: no list swipe needed.
ALL_VISIBLE = {"虹迹赠礼": gift(450, 608), "芳馨赠礼": gift(281, 839), "星实置业之礼": gift(598, 377)}


def stop_diagnostics(rt):
    return [c for c in rt.diagnostic.call_args_list if c.args[0].startswith("android_weekly_stop_")]


def plan_shortcut(action, screen, recognize):
    """actions.plan_tap for the scripted HUD: the shortcut where the frame says it is."""
    assert action == "shop" and screen.kind == "hud"
    found = recognize(SHORTCUT_MARK)
    if not actions._hit(found):
        raise actions.ScreenUnrecognised("大世界的快捷栏上找不到「商城」")
    return actions.Plan(list(found.box[:2]), "label", True, "商城", SHORTCUT[0])


def confirm_shortcut(plan, recognize):
    """actions.confirm_shortcut for the scripted HUD: only a frame that shows the shortcut in the same place."""
    found = recognize(SHORTCUT_MARK)
    if actions._hit(found) and list(found.box[:2]) == plan.target:
        return list(found.box[:2]), None
    return None, "「商城」的标签不在原位，没有点"


ACCOUNT_KEY = "0123456789abcdef"


def play(game, *, told=None, root=None):
    """shop.run on ``game``; the account told at the start is ``told`` (default: a Binding that holds), its records
    under ``root`` (default: a fresh temporary folder, removed afterwards)."""
    from android import account
    if root is None:
        with tempfile.TemporaryDirectory() as tmp:
            return play(game, told=told, root=Path(tmp))
    if told is None:
        told = account.Binding(ACCOUNT_KEY, np.zeros((1, 1, 3), np.uint8))
    with patch.object(shop, "tell_account", return_value=told), patch.object(shop, "data_root", return_value=root), \
            patch.object(shop, "sent_inputs", side_effect=lambda: len(game.touches) + game.shortcuts):
        return _play(game)


def _play(game):
    rt = SimpleNamespace(stopped=False, logs=[], key=Mock(side_effect=AssertionError("no named action")),
                         _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True),
                         diagnostic=Mock(), TOUCH_KEY_ATTEMPTS=3, action=game.action)
    rt.log = rt.logs.append
    game.rt = rt
    # pages.tap_shortcut captures its confirming frame without reading the screen: the next scripted frame, recognised
    # by its own recogniser (its screen is not looked at).
    captured = []

    def capture():
        _screen, frame, recognize = game.screen_now(rt)
        captured.append((frame, recognize))
        return frame
    rt._fresh_device_frame = capture
    rt._recognizer_on = lambda frame: next(recognize for shown, recognize in reversed(captured) if shown is frame)
    with patch.object(pages, "screen_now", side_effect=game.screen_now), \
            patch.object(actions, "plan_tap", side_effect=plan_shortcut), \
            patch.object(actions, "confirm_shortcut", side_effect=confirm_shortcut), \
            patch.object(shop, "keep_frame") as kept, \
            patch("time.monotonic", side_effect=itertools.count(0, .25).__next__):
        outcome = shop.run(rt)
    rt.kept = kept
    return outcome, rt


class FlowTests(unittest.TestCase):
    def test_a_sold_out_week_is_read_to_the_end_and_left_by_the_back_arrow(self):
        game = Game()
        outcome, rt = play(game)
        self.assertTrue(outcome)
        swipes = [t for t in game.touches if t != "tab" and t != "back"]
        self.assertEqual(game.touches[0], "tab")  # the left tab list is never swiped (3.0 safe-stop)
        self.assertEqual(game.touches[-1], "back")
        for touch in swipes:
            _kind, begin, end, ms = touch
            self.assertEqual((begin[1] - end[1], ms), (shop.SWIPE_DISTANCE, shop.SWIPE_MS))
            self.assertEqual(begin[0], end[0])
        self.assertEqual(game.offset, game.end)
        for name in shop.GIFTS:
            self.assertIn(f"每周免费礼包：「{name}」本周已领取（已售罄，本周限购 0/1）。", rt.logs)
        moved = [line for line in rt.logs if "次滑动礼包列表" in line]
        self.assertEqual(len(moved), game.swipes)  # the movement is logged after every list swipe
        self.assertIn("列表移动 300 像素", moved[0])
        self.assertEqual(rt.diagnostic.call_args_list, [])  # no failure evidence on a run that goes well
        (name, _frame), = [c.args for c in rt.kept.call_args_list]  # the frame before the first list swipe is kept
        self.assertEqual(name, "before_first_swipe")
        self.assertEqual(game.shortcuts, 1)
        self.assertEqual(rt.key.call_count, 0)  # never the named action, which would cancel a quit dialog

    def test_the_counter_alone_or_the_pill_alone_means_sold_out(self):
        gifts = sold_out_week()
        gifts["虹迹赠礼"] = gift(1200, 839, pill=False, counter="本周限购0/1")
        gifts["星实置业之礼"] = gift(2017, 377, pill=True, counter="")
        outcome, rt = play(Game(gifts))
        self.assertTrue(outcome)
        self.assertIn("每周免费礼包：「星实置业之礼」本周已领取（已售罄，限购数没读出）。", rt.logs)

    def test_a_card_that_cannot_be_read_stops_with_nothing_more_sent(self):
        for changed, words in ((gift(1200, 839, pill=False, counter=""), "认不出是否已售罄"),
                               (gift(1200, 839, band="8060", pill=False, counter="本周限购1/1"), "价格栏不是「免费」"),
                               (gift(1200, 839, band="免费 ¥6"), "价格栏不是「免费」")):
            with self.subTest(changed=changed):
                gifts = sold_out_week()
                gifts["虹迹赠礼"] = changed
                game = Game(gifts)
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertNotIn("back", game.touches)
                self.assertTrue(any(words in line for line in rt.logs), rt.logs)
                self.assertEqual(len(stop_diagnostics(rt)), 1)
                # What the band read is in the saved scene only (review d2-mailstart-r2, 4).
                band = changed["band"].replace(" ", "")  # the band is read with its spaces removed
                self.assertFalse(any(f"价格栏「{band}」" in line for line in rt.logs), rt.logs)
                self.assertIn(f"价格栏「{band}」", stop_diagnostics(rt)[0].args[1])

    def test_a_list_that_stops_moving_before_every_gift_was_seen_stops(self):
        game = Game({"虹迹赠礼": gift(1200, 839), "芳馨赠礼": gift(1700, 839)}, end=700)  # 星实置业之礼 missing
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertNotIn("back", game.touches)
        self.assertTrue(any("连续两次滑不动" in line and "芳馨赠礼" in line and "星实置业之礼" in line
                            for line in rt.logs), rt.logs)
        list_swipes = [t for t in game.touches if isinstance(t, tuple) and t[1][0] >= shop.LIST[0]]
        self.assertNotEqual(list_swipes[-1][1], list_swipes[-2][1])  # the retry starts somewhere else

    def test_the_number_of_swipes_is_bounded(self):
        game = Game(step=40)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.swipes, shop.MAX_SWIPES)
        self.assertTrue(any(f"滑了 {shop.MAX_SWIPES} 次" in line for line in rt.logs))

    def test_an_unrecognised_screen_during_the_scan_stops_with_nothing_more_sent(self):
        game = Game(screens={4: [unknown_frame()] * 40})  # after list swipe 2 (shortcut, tab, swipe 1, swipe 2)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.swipes, 2)
        self.assertNotIn("back", game.touches)
        self.assertEqual(len(stop_diagnostics(rt)), 1)
        self.assertTrue(any("第 2 次滑动礼包列表" in line and "没有停稳" in line for line in rt.logs), rt.logs)

    def test_one_positively_other_frame_after_a_swipe_stops_with_that_frame(self):
        # Review round 1 replay: one quit-dialog frame (or a popup's close mark) right after list swipe 2; the same for
        # an unrecognised frame showing a back arrow or the duck, or one whose checks could not run.
        for label, other in (("quit", QUIT), ("popup", POPUP), ("back arrow", BACK_ONLY), ("duck", DUCK_ONLY),
                             ("check failed", CHECK_FAILED)):
            with self.subTest(kind=label):
                game = Game(screens={4: [other]})
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.swipes, 2)
                self.assertNotIn("back", game.touches)
                saved, = stop_diagnostics(rt)
                self.assertIs(saved.kwargs["image"], other[1])
                self.assertTrue(any("不该出现的画面" in line for line in rt.logs), rt.logs)

    def test_one_frame_not_recognised_yet_is_waited_through(self):
        # Nothing recognisable (no page, dialog or popup mark) for one frame: only that is forgiven, briefly.
        game = Game(screens={4: [unknown_frame()]})
        outcome, rt = play(game)
        self.assertTrue(outcome)
        self.assertEqual(stop_diagnostics(rt), [])

    def test_a_mismatch_on_a_swipe_frame_stops_with_that_frame(self):
        # The confirming frame of list swipe 2 shows another 商城 tab: no retry, that frame saved.
        game = Game()
        unselected = (SHOP, list_frame(300, selected=False), game.recognize)
        settle = [(SHOP, list_frame(300), game.recognize)] * 2
        game.screens = {3: settle + [(SHOP, list_frame(300), game.recognize), unselected]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.swipes, 1)
        saved, = stop_diagnostics(rt)
        self.assertIs(saved.kwargs["image"], unselected[1])

    def test_a_forbidden_word_on_a_swipe_confirming_frame_saves_that_frame(self):
        # Review round 2 finding 4: the refusal carries its frame; not the next clean one.
        game = Game()
        settle = [(SHOP, list_frame(300), game.recognize)] * 3  # settled (two frames), the deciding frame
        image = list_frame(300)
        words = lambda node, override=None: result([row("购买", [shop.LIST[0], 120, shop.LIST[2], 580])]) \
            if node == pages.FORBIDDEN else game.recognize(node, override)  # noqa: E731
        game.screens = {3: settle + [(SHOP, image, words)]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.swipes, 1)
        saved, = stop_diagnostics(rt)
        self.assertIs(saved.kwargs["image"], image)

    def test_leaving_needs_the_gifts_tab_still_selected(self):
        game = Game(ALL_VISIBLE)
        gifts = (SHOP, list_frame(0), game.recognize)
        unselected = (SHOP, list_frame(0, selected=False), game.recognize)
        # Settled after the tab tap and again for the scan (two frames each), then another tab before leaving.
        game.screens = {2: [gifts] * 4 + [unselected]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertNotIn("back", game.touches)
        saved, = stop_diagnostics(rt)
        self.assertIs(saved.kwargs["image"], unselected[1])
        self.assertTrue(any("离开之前确认商城" in line for line in rt.logs), rt.logs)

    def test_a_mismatch_on_a_back_arrow_tap_frame_stops_with_that_frame(self):
        # The confirming frame of the back-arrow tap shows another 商城 tab: no second attempt, that frame saved.
        game = Game(ALL_VISIBLE)
        gifts = (SHOP, list_frame(0), game.recognize)
        unselected = (SHOP, list_frame(0, selected=False), game.recognize)
        game.screens = {2: [gifts] * 6 + [unselected]}  # settled twice, the check before leaving, the deciding frame
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches.count("back"), 0)
        saved, = stop_diagnostics(rt)
        self.assertIs(saved.kwargs["image"], unselected[1])
        self.assertTrue(any("离开商城时" in line for line in rt.logs), rt.logs)

    def test_a_mismatch_on_a_tab_tap_frame_stops_with_that_frame(self):
        # After the shortcut: the tab is unselected on the frame waited for and on the deciding frame, but already
        # selected on the confirming frame. No second attempt (retry=False), that frame saved.
        game = Game()
        left = (SHOP, list_frame(0, selected=False), game.recognize)
        selected = (SHOP, list_frame(0), game.recognize)
        game.screens = {1: [left, left, left, selected]}  # settled (two), the deciding frame, the confirming one
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))  # the shortcut only: no tab tap, nothing after it
        saved, = stop_diagnostics(rt)
        self.assertIs(saved.kwargs["image"], selected[1])

    def test_a_merged_price_box_by_the_gifts_tab_refuses_the_tab_tap(self):
        # Codex sync review round 2, finding 2: OCR reads the first card's 「100」 (centred at x 235) and the next
        # card's 「200」 as one box. Banded from that box's centre, the zone started at x 185 and the tab at (129,348)
        # (2.11's tab list; the label now sits in the 3.0 rail, TAB_BOX, still inside the first card's band)
        # was tapped; now the tab's label lies in the first card's band on the deciding frame: nothing but the
        # shortcut is sent, that frame saved.
        for label, prices in (("merged", [row("100 200", [225, 340, 240, 20])]),
                              ("separate", [row("100", [225, 340, 20, 20]), row("200", [445, 340, 20, 20])])):
            with self.subTest(label):
                game = Game(prices=prices)
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual((game.touches, game.shortcuts), ([], 1))
                saved, = stop_diagnostics(rt)
                self.assertEqual(saved.kwargs["image"].shape, (720, 1280, 3))

    def test_a_price_by_the_back_arrow_refuses_the_way_back_on_either_frame(self):
        # Codex sync review round 2, finding 2: a recognised currency price 「100」 at [170,86,40,20] bands the back
        # arrow (centre (56,41)). The way back after the scan refuses it on the deciding frame and on the confirming
        # frame alone, with that frame saved and a reason; a price check that could not run refuses too.
        price = row("100", [170, 86, 40, 20])
        self.assertTrue(any(shop._overlaps([56, 41, 1, 1], zone)
                            for zone in shop.price_zones(lambda node, override=None: result([price]))))
        for label, where, reason in (("deciding", "all", shop.ARROW_IN_PRICE_ZONE),
                                     ("confirming", "confirming", shop.ARROW_IN_PRICE_ZONE),
                                     ("unread", "unread", shop.ARROW_PRICES_UNREAD)):
            with self.subTest(label):
                game = Game(ALL_VISIBLE)
                gifts = (SHOP, list_frame(0), game.recognize)

                def priced(node, override=None, unread=where == "unread"):
                    if node == shop.PRICE_GUARD:
                        return None if unread else result([price])
                    return game.recognize(node, override)
                last = (SHOP, list_frame(0), priced)
                if where == "all":
                    game.prices = [price]  # clear of the tab's label: only the arrow is in a zone
                    game.screens = {}
                else:  # settled twice, the check before leaving, the deciding frame, then the confirming frame
                    game.screens = {2: [gifts] * 6 + [last]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, ["tab"])
                saved, = stop_diagnostics(rt)
                self.assertEqual(saved.args[1], reason)
                if where != "all":
                    self.assertIs(saved.kwargs["image"], last[1])
                self.assertTrue(any(reason in line for line in rt.logs), rt.logs)

    def test_a_card_read_that_stops_saves_the_frame_it_was_read_on(self):
        game = Game(ALL_VISIBLE)
        frames = [(SHOP, list_frame(0), game.recognize) for _ in range(4)]
        game.screens = {2: list(frames)}
        with patch.object(shop, "read_gifts", side_effect=shop.Stop("同一张画面上同一个礼包的名字出现了两次")):
            outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertNotIn("back", game.touches)
        saved, = stop_diagnostics(rt)
        self.assertIs(saved.kwargs["image"], frames[3][1])  # the scan's settled frame, the one read

    def test_an_unexpected_frame_after_the_back_arrow_is_saved(self):
        game = Game()
        game.screens = {}
        outcome, rt = play(game)  # the plain run, to count its touches
        count = len(game.touches) + game.shortcuts
        game = Game(screens={count: [POPUP]})
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches[-1], "back")
        names = [c.args[0] for c in rt.diagnostic.call_args_list]
        self.assertEqual(names, ["android_weekly_stop_0"])
        self.assertIs(stop_diagnostics(rt)[0].kwargs["image"], POPUP[1])

    def test_an_absent_gifts_tab_on_a_column_without_dark_gaps_sends_nothing_more(self):
        # 甄选礼包 out of view on a left list that is not game 3.0's dark column (2.11's beige list): no gap passes
        # gap_clear, so the list is not swiped (the 2.x client's (130,600)->(130,250) is gone); only the shortcut.
        game = Game(opening="event")
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        saved, = stop_diagnostics(rt)
        self.assertIn("暗色空隙", saved.args[1])
        self.assertIn("没有滑动", saved.args[1])
        self.assertEqual(saved.kwargs["image"].shape, (720, 1280, 3))
        self.assertTrue(any("暗色空隙" in line for line in rt.logs), rt.logs)

    def test_a_tab_recognition_that_could_not_run_allows_no_sidebar_swipe(self):
        game = Game(tab_error=True)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, [])
        self.assertEqual(len(stop_diagnostics(rt)), 1)  # waited through briefly as not recognised yet, then stopped

    def test_no_safe_place_to_start_a_swipe_sends_nothing(self):
        # A forbidden word next to every candidate column: the list is not swiped at all.
        words = [row("购买", [shop.LIST[0], 120, shop.LIST[2], 580])]  # clear of the shortcut, the tab and the left list
        game = Game(forbidden=words)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.swipes, 0)
        self.assertTrue(any("找不到可以安全开始滑动的空白处" in line for line in rt.logs))

    def test_a_modal_at_the_start_sends_nothing(self):
        modal = Screen("modal", {"close": [929, 177, 36, 36]}, title="兑换奖励")
        game = Game(start="modal")
        image = np.zeros((720, 1280, 3), np.uint8)
        game.screen_now = lambda rt: (modal, image, game.recognize)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, [])
        saved, = rt.diagnostic.call_args_list  # the screen it would not start from
        self.assertEqual(saved.args[0], "android_weekly_start")
        self.assertIs(saved.kwargs["image"], image)

    def test_the_tab_already_selected_is_not_tapped_again(self):
        game = Game(start="hud")
        game.key = lambda name: setattr(game, "where", "gifts") or True
        outcome, _rt = play(game)
        self.assertTrue(outcome)
        self.assertNotIn("tab", game.touches)
        self.assertFalse(any(t[1][0] < shop.LIST[0] for t in game.touches if isinstance(t, tuple)))


# A dimmed HUD (pages.fading: the duck matched but not lit, nothing else) and the HUD itself, as game 3.0 shows them
# right after the 商城 shortcut tap (session 2: dimmed at +0.6 s, the loading picture at +3 s, the shop at +13 s).
DIMMED = DUCK_ONLY
LOADING = unknown_frame()  # nothing at all recognised on the loading picture (session 2's frame at +3 s)


def column_swipes(game):
    return [t for t in game.touches if isinstance(t, tuple) and t[1][0] < shop.LIST[0]]


# ---------------------------------------------------------------- the claim (written from upstream, never seen)

# 商品详情 as upstream's PC task reads it (agent/daily/shop.py, resource/pipeline/weekly_shop.json), made up: no phone
# frame of it exists.
DETAIL_ROWS = (("商品详情", [580, 150, 120, 30]), ("{name}", [360, 385, 150, 30]), ("免费", [380, 430, 60, 28]),
               ("合计 0", [570, 465, 110, 30]), ("确认", [610, 515, 60, 30]))
CONFIRM_POINT = [639, 529]  # touch_point of the 确认 box
LAYER_FRAME = np.full((720, 1280, 3), 40, np.uint8)  # dimmed and flat around redeem.DISMISS_POINT


def detail_rows(name, change=None):
    rows = [(text.format(name=name), list(box)) for text, box in DETAIL_ROWS]
    return change(rows) if change else rows


def on_card(target, title):
    """A tap target (a point's box) inside the card titled at ``title``: upstream's card click box, from 55 px above
    the title through it (daily/shop.py card_click_box)."""
    if title is None or target is None or len(target) != 4 or target[2:] != [1, 1]:
        return False
    x, y, w, h = title
    return x <= target[0] < x + w and y - 55 <= target[1] < y + h


class ClaimGame(Game):
    """Game with a claimable card that opens 商品详情 (``rows``: the rows read on it, per frame shown: a list of row
    lists used one after another, the last one kept), whose 确认 leads to the reward layer (``layer``) or straight
    back to the list, and the card then sold out (``lands``). ``recorded``: the claim record's keys at the 确认 tap."""

    def __init__(self, gifts, claim, *, rows=None, layer=True, lands=True, forbidden_detail=(), **kwargs):
        super().__init__(gifts, **kwargs)
        self.claim, self.layer, self.lands = claim, layer, lands
        self.rows = list(rows) if rows is not None else [detail_rows(claim)]
        self.forbidden_detail, self.recorded, self.root = list(forbidden_detail), None, None

    def recognize(self, node, override=None, rows=None):
        if self.where == "detail":
            if node == shop.DETAIL_TEXT:
                rows = rows if rows is not None else self.rows[0]
                return result(row(text, box) for text, box in rows)
            if node == pages.FORBIDDEN:
                return result(self.forbidden_detail)
            return MISS
        if self.where == "layer":
            if node in (mailbox.LAYER_TITLE, mailbox.LAYER_HINT):
                return result([row("恭喜获得", [570, 165, 136, 42])])
            if node == actions.DUPLICATE_LOGIN:
                return MISS
            return MISS
        if node == shop.PRICE_GUARD:
            # each card in view reads its own 「免费」 in its band too, as the whole-frame price read does on the device
            # (shop.card_zones needs it: Codex p8-unit7-r1, finding 1)
            own = [row("免费", [b[0] + 70, b[1] + 8, 60, 28]) for name, box in self.titles().items()
                   if self.gifts[name]["band"] == "免费" for b in [shop._region(box, shop.BAND)]]
            return result([*self.prices, *own])
        if node == shop.GIFT_TITLE and override:
            wanted = re.compile(override["expected"])
            return result(row(name, box) for name, box in self.titles().items() if wanted.search(name))
        if node == shop.DETAIL_TEXT:
            return result(row(name, box) for name, box in self.titles().items())
        return super().recognize(node, override)

    def screen_now(self, rt):
        if self.screens.get(len(self.touches) + self.shortcuts):
            return self.screens[len(self.touches) + self.shortcuts].pop(0)
        if self.where in ("detail", "layer"):
            frame = LAYER_FRAME.copy()
            if self.where == "detail":  # one entry of ``rows`` per frame shown, the last one kept
                rows = self.rows[0] if len(self.rows) == 1 else self.rows.pop(0)
                return Screen("unknown", reason="认不出当前画面"), frame, \
                    lambda node, override=None: self.recognize(node, override, rows)
            return Screen("unknown", reason="认不出当前画面"), frame, self.recognize
        return super().screen_now(rt)

    def action(self, name, source_frame=None, **fields):
        target = fields.get("target")
        if name == "Click" and self.where == "gifts" and on_card(target, self.titles().get(self.claim)):
            fields.pop("_not_after")
            self.touches.append("card")
            self.where = "detail"
            return True
        if name == "Click" and self.where == "detail":
            assert target == CONFIRM_POINT, target
            assert type(fields.pop("_not_after")) is float
            self.touches.append("confirm")
            self.recorded = PendingKeys.read(self.root)
            if self.lands:
                self.gifts[self.claim] = {**self.gifts[self.claim], "pill": True, "counter": "本周限购0/1"}
            self.where = "layer" if self.layer else "gifts"
            return True
        if name == "Click" and self.where == "layer":
            from android import redeem
            assert target == list(redeem.DISMISS_POINT), target
            fields.pop("_not_after")
            self.touches.append("dismiss")
            self.where = "gifts"
            return True
        return super().action(name, source_frame=source_frame, **fields)


class PendingKeys:
    @staticmethod
    def read(root):
        files = list(Path(root).rglob(shop.PENDING_NAME)) if root else []
        if not files:
            return set()
        return set(json.loads(files[0].read_text(encoding="utf-8"))["pending"])

    @staticmethod
    def write(root, keys):
        from android import account
        path = account.record_path(root, ACCOUNT_KEY, shop.PENDING_NAME)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schema_version": 1, "scope": "android_game_account", "account": ACCOUNT_KEY,
                                    "pending": {key: {"sent_at": "x"} for key in keys}}), encoding="utf-8")


def claimable_week(name="芳馨赠礼"):
    gifts = sold_out_week()
    gifts[name] = {**gifts[name], "pill": False, "counter": "本周限购1/1"}
    return gifts


class ClaimTests(unittest.TestCase):
    def run_claim(self, game, *, keys=(), told=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game.root = root
            if keys:
                PendingKeys.write(root, keys)
            outcome, rt = play(game, told=told, root=root)
            return outcome, rt, PendingKeys.read(root)

    def test_a_claimable_gift_is_opened_confirmed_once_and_seen_sold_out(self):
        game = ClaimGame(claimable_week(), "芳馨赠礼")
        outcome, rt, left = self.run_claim(game)
        self.assertTrue(outcome, rt.logs)
        taps = [t for t in game.touches if isinstance(t, str)]
        self.assertEqual(taps, ["tab", "card", "confirm", "dismiss", "back"])
        self.assertEqual(game.recorded, {"fangxin"})  # written before the 确认
        self.assertEqual(left, set())  # cleared once the card read sold out twice
        self.assertIn("每周免费礼包：领取了「芳馨赠礼」（点了一次「确认」，之后看到它已售罄）。", rt.logs)
        self.assertIn("每周免费礼包：「虹迹赠礼」本周已领取（已售罄，本周限购 0/1）。", rt.logs)
        self.assertEqual(stop_diagnostics(rt), [])

    def test_the_list_back_without_a_layer_is_a_claim_too(self):
        game = ClaimGame(claimable_week(), "芳馨赠礼", layer=False)
        outcome, rt, left = self.run_claim(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual([t for t in game.touches if isinstance(t, str)], ["tab", "card", "confirm", "back"])
        self.assertEqual(left, set())

    def test_a_detail_that_does_not_read_whole_is_never_confirmed(self):
        def replace(old, new):
            return lambda rows: [(new, box) if text == old else (text, box) for text, box in rows]

        def add(text, box):
            return lambda rows: [*rows, (text, box)]
        changes = {
            "a total that is not 0": replace("合计 0", "合计 60"),
            "no total": lambda rows: [r for r in rows if not r[0].startswith("合计")],
            "a second total": add("合计 0", [570, 600, 110, 30]),
            "not free": replace("免费", "60"),
            "a ¥ price anywhere": add("¥30", [900, 300, 60, 30]),
            "a purchase prompt": add("购买", [900, 300, 60, 30]),
            "the button reads 购买": replace("确认", "购买"),
            "the button reads 确认购买": replace("确认", "确认购买"),
            "a second 确认": add("确认", [800, 515, 60, 30]),
            "the button reads 确认兑换": replace("确认", "确认兑换"),
            "a second title": add("商品详情", [580, 600, 120, 30]),
            "another gift's name": replace("芳馨赠礼", "虹迹赠礼"),
            "no title": lambda rows: rows[1:],
            "the name above the title": lambda rows: [("芳馨赠礼", [360, 100, 150, 30]) if t == "芳馨赠礼" else (t, b)
                                                      for t, b in rows],
            "确认 above the total": lambda rows: [("确认", [610, 440, 60, 30]) if t == "确认" else (t, b)
                                                  for t, b in rows],
            "确认 in the bottom-left corner": lambda rows: [("确认", [100, 670, 60, 30]) if t == "确认" else (t, b)
                                                           for t, b in rows],
        }
        for what, change in changes.items():
            with self.subTest(what):
                game = ClaimGame(claimable_week(), "芳馨赠礼", rows=[detail_rows("芳馨赠礼", change)])
                outcome, rt, left = self.run_claim(game)
                self.assertFalse(outcome)
                self.assertEqual([t for t in game.touches if isinstance(t, str)], ["tab", "card"])  # popup left open
                self.assertEqual(left, set())  # nothing recorded: nothing sent
                self.assertEqual(len(stop_diagnostics(rt)), 1)
                self.assertTrue(any("没有点「确认」" in line or "没有出现商品详情" in line for line in rt.logs), rt.logs)

    def test_a_detail_frame_with_a_price_stops_at_once_even_if_later_frames_read_free(self):
        priced = detail_rows("芳馨赠礼", lambda rows: [("合计 60", b) if t == "合计 0" else (t, b) for t, b in rows])
        game = ClaimGame(claimable_week(), "芳馨赠礼", rows=[priced, detail_rows("芳馨赠礼")])
        outcome, rt, left = self.run_claim(game)
        self.assertFalse(outcome)
        self.assertNotIn("confirm", game.touches)
        self.assertTrue(any("合计不是 0" in line for line in rt.logs), rt.logs)

    def test_a_purchase_word_among_the_raw_candidates_refuses(self):
        game = ClaimGame(claimable_week(), "芳馨赠礼")
        plain = game.recognize

        def recognize(node, override=None, rows=None):
            found = plain(node, override, rows)
            if game.where == "detail" and node == shop.DETAIL_TEXT:
                found.all_results = [row("购买", [900, 300, 60, 30])]
            return found
        game.recognize = recognize
        outcome, rt, left = self.run_claim(game)
        self.assertFalse(outcome)
        self.assertNotIn("confirm", game.touches)

    def test_the_confirm_guard_follows_the_button_where_each_frame_reads_it(self):
        moved = detail_rows("芳馨赠礼", lambda rows: [("确认", [618, 515, 60, 30]) if t == "确认" else (t, b)
                                                       for t, b in rows])
        # the button 8 px right on the deciding and confirming frames; a forbidden word 40 px right of the moved box
        game = ClaimGame(claimable_week(), "芳馨赠礼", rows=[detail_rows("芳馨赠礼")] * 2 + [moved],
                         forbidden_detail=[row("删除", [716, 515, 40, 30])])
        outcome, rt, left = self.run_claim(game)
        self.assertFalse(outcome)
        self.assertNotIn("confirm", game.touches)
        self.assertEqual(left, set())

    def test_the_confirm_guard_keeps_the_first_point_too(self):
        # a 14 px high 确认 that moves 8 px down: the first point is outside the moved box, a word 40 px above it
        flat = lambda y: detail_rows("芳馨赠礼", lambda rows: [("确认", [610, y, 60, 14]) if t == "确认" else (t, b)  # noqa: E731
                                                               for t, b in rows])
        game = ClaimGame(claimable_week(), "芳馨赠礼", rows=[flat(515)] * 2 + [flat(523)],
                         forbidden_detail=[row("删除", [620, 470, 40, 13])])
        outcome, rt, left = self.run_claim(game)
        self.assertFalse(outcome)
        self.assertNotIn("confirm", game.touches)
        self.assertEqual(left, set())

    def test_a_stop_while_waiting_after_the_confirm_reports_nothing_and_keeps_the_record(self):
        game = ClaimGame(claimable_week(), "芳馨赠礼")
        shown = game.screen_now

        def screen_now(rt):  # the stop lands while after_claim waits on the reward layer
            frame = shown(rt)
            if game.where == "layer":
                game.rt.stopped = True
            return frame
        game.screen_now = screen_now
        outcome, rt, left = self.run_claim(game)
        self.assertEqual(game.touches[-1], "confirm")  # nothing after it, not even the layer's close
        self.assertFalse(outcome)
        self.assertEqual(left, {"fangxin"})

    def test_a_confirming_frame_that_does_not_read_whole_sends_nothing_and_takes_the_record_back(self):
        broken = detail_rows("芳馨赠礼", lambda rows: rows[:-1])  # 确认 no longer read
        # wait_detail's frame, claim_gift's own look and the deciding frame read whole; the confirming frame does not.
        game = ClaimGame(claimable_week(), "芳馨赠礼", rows=[detail_rows("芳馨赠礼")] * 3 + [broken])
        outcome, rt, left = self.run_claim(game)
        self.assertFalse(outcome)
        self.assertNotIn("confirm", game.touches)
        self.assertEqual(left, set())  # taken back: the input count proves nothing went down

    def test_a_forbidden_word_by_the_confirm_refuses_and_takes_the_record_back(self):
        game = ClaimGame(claimable_week(), "芳馨赠礼", forbidden_detail=[row("充值", [672, 515, 60, 30])])
        outcome, rt, left = self.run_claim(game)
        self.assertFalse(outcome)
        self.assertNotIn("confirm", game.touches)
        self.assertEqual(left, set())

    def test_a_claim_recorded_and_not_seen_to_land_is_never_sent_again(self):
        game = ClaimGame(claimable_week(), "芳馨赠礼")
        outcome, rt, left = self.run_claim(game, keys=["fangxin"])
        self.assertFalse(outcome)
        self.assertEqual([t for t in game.touches if isinstance(t, str)], ["tab"])  # not even the card
        self.assertEqual(left, {"fangxin"})
        self.assertTrue(any("之前点过一次「芳馨赠礼」的「确认」" in line for line in rt.logs), rt.logs)

    def test_a_sold_out_card_clears_its_record(self):
        game = Game()
        with tempfile.TemporaryDirectory() as tmp:
            PendingKeys.write(Path(tmp), ["fangxin", "hongji"])
            outcome, rt = play(game, root=Path(tmp))
            self.assertTrue(outcome)
            self.assertEqual(PendingKeys.read(Path(tmp)), set())

    def test_no_claim_without_a_told_account_or_once_it_no_longer_holds(self):
        from android import account
        for told in (account.Unidentified("左下角没有读到 UID", []), None):
            with self.subTest(told=told):
                game = ClaimGame(claimable_week(), "芳馨赠礼")
                if told is None:  # told, then a focus change voids it before the claim
                    told = account.Binding(ACCOUNT_KEY, np.zeros((1, 1, 3), np.uint8))
                    told.valid = lambda rt: False
                outcome, rt, left = self.run_claim(game, told=told)
                self.assertFalse(outcome)
                self.assertEqual([t for t in game.touches if isinstance(t, str)], ["tab"])
                self.assertEqual(left, set())
                reason = "左下角没有读到 UID" if isinstance(told, account.Unidentified) else shop.ACCOUNT_VOID
                self.assertTrue(any(reason in line for line in rt.logs), rt.logs)

    def test_a_card_not_sold_out_after_the_claim_stops_and_keeps_the_record(self):
        game = ClaimGame(claimable_week(), "芳馨赠礼", lands=False)
        outcome, rt, left = self.run_claim(game)
        self.assertFalse(outcome)
        self.assertEqual([t for t in game.touches if isinstance(t, str)], ["tab", "card", "confirm", "dismiss"])
        self.assertEqual(left, {"fangxin"})
        self.assertTrue(any("没有看到它售罄" in line for line in rt.logs), rt.logs)

    def test_an_unexpected_screen_after_the_card_tap_stops(self):
        game = ClaimGame(claimable_week(), "芳馨赠礼", screens={3: [QUIT]})  # tab, card -> 2 touches + shortcut
        outcome, rt, left = self.run_claim(game)
        self.assertFalse(outcome)
        self.assertNotIn("confirm", game.touches)
        self.assertEqual(left, set())

    def test_the_card_tap_point_is_clear_of_other_price_bands_but_may_sit_by_its_own(self):
        gifts = claimable_week()
        title = None
        game = ClaimGame(gifts, "芳馨赠礼")
        game.where, game.offset = "gifts", gifts["芳馨赠礼"]["y"] - 400
        title = game.titles()["芳馨赠礼"]
        band = shop._region(title, shop.BAND)
        own = row("免费", [band[0] + 70, band[1] + 8, 60, 28])
        rt = SimpleNamespace(_frame_still_valid=lambda frame: True)
        from android import account
        told = account.Binding(ACCOUNT_KEY, np.zeros((1, 1, 3), np.uint8))
        accept = shop.card_ready(rt, "芳馨赠礼", told)
        frame = list_frame(game.offset)
        game.prices = [own]
        self.assertTrue(accept(frame, game.recognize))
        self.assertEqual(shop.card_aim("芳馨赠礼")(frame, game.recognize, title), touch_point(title))  # its middle
        # another price just below the title: the tap aims above it, on the card's art (upstream's card click box),
        # clear of that price's zone by CARD_AIM_CLEAR
        game.prices = [own, row("60", [title[0] + 20, title[1] + 60, 30, 20])]
        self.assertTrue(accept(frame, game.recognize))
        point = shop.card_aim("芳馨赠礼")(frame, game.recognize, title)
        self.assertTrue(on_card([*point, 1, 1], title))
        self.assertLess(point[1], title[1] + 60 - 8 - shop.MARGIN - shop.CARD_AIM_CLEAR)
        # a price whose zone covers the whole click box: no point, refused
        game.prices = [own, row("60", [title[0] - 20, title[1] - 30, 30, 20])]
        self.assertFalse(accept(frame, game.recognize))
        self.assertIsNone(shop.card_aim("芳馨赠礼")(frame, game.recognize, title))
        game.prices = [row("免费", [title[0], title[1] + 2, 60, 28])]  # a 免费 that is not in the card's own band
        self.assertFalse(accept(frame, game.recognize))


def no_tab(recognize):
    """``recognize`` with the 甄选礼包 label not read (OCR flicker beside a scene particle; the recognition ran)."""
    return lambda node, override=None: MISS if node == shop.GIFTS_TAB else recognize(node, override)


def no_counter(recognize):
    """A card read with neither its counter nor its pill (read_card: "unknown")."""
    return lambda node, override=None: MISS if node in (shop.WEEKLY_LIMIT, shop.SOLD_OUT) else recognize(node, override)


def still_claimable(recognize):
    """Every card read with a counter left and no pill (the list not updated yet after a claim)."""
    def changed(node, override=None):
        if node == shop.WEEKLY_LIMIT and override:
            return result([row("本周限购1/1", override["roi"])])
        return MISS if node == shop.SOLD_OUT else recognize(node, override)
    return changed


def half_layer(recognize):
    """The 「恭喜获得」 layer with its bottom hint not read."""
    return lambda node, override=None: MISS if node == mailbox.LAYER_HINT else recognize(node, override)


def script(game, count, pattern, change=no_tab):
    """From the moment ``count`` inputs (the shortcut included; a string: right after that touch, e.g. "confirm")
    were sent, the successive frames the game shows are changed by ``change`` (their recogniser) where ``pattern``
    says True; ``pattern`` is consumed, so what is left of it afterwards tells how far the run read. An entry that is
    a frame tuple is shown instead."""
    original = game.screen_now

    def now():
        if isinstance(count, str):
            return bool(game.touches) and game.touches[-1] == count
        return len(game.touches) + game.shortcuts == count

    def screen_now(rt):
        shown = original(rt)
        if now() and pattern:
            entry = pattern.pop(0)
            if isinstance(entry, tuple):
                return entry
            if entry:
                return shown[0], shown[1], change(shown[2])
        return shown
    game.screen_now = screen_now
    return pattern


class SettleTests(unittest.TestCase):
    """OCR flicker on the 商城 page (whole-preset client run 5, 2026-12-07: a label not read beside a scene particle):
    a tap or swipe frame with the 甄选礼包 label unread is read again within shop.UNREAD_WAIT and the input sent only on
    two frames that read everything; past the deadline nothing is sent; another screen still stops at once."""
    run_claim = ClaimTests.run_claim

    def test_the_tab_tap_waits_out_an_unread_label_and_taps_on_two_frames_that_read_it(self):
        # [the opening's two settling frames, then tap frames]: the deciding frame twice, then the confirming frame.
        for pattern in ([False, False, True, True, False, False], [False, False, False, True, False, False]):
            with self.subTest(pattern):
                game = Game()
                script(game, 1, list(pattern))
                outcome, rt = play(game)
                self.assertTrue(outcome, rt.logs)
                self.assertEqual(game.touches.count("tab"), 1)
                self.assertEqual(game.touches[0], "tab")
                self.assertEqual(stop_diagnostics(rt), [])

    def test_a_label_that_stays_unread_stops_the_tab_tap_within_the_wait(self):
        game = Game()
        left = script(game, 1, [False, False] + [True] * 60)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        self.assertEqual(len(stop_diagnostics(rt)), 1)
        self.assertGreater(len(left), 30)  # stopped at UNREAD_WAIT, not after every frame

    def test_another_screen_on_a_tab_tap_frame_after_an_unread_label_stops_at_once(self):
        game = Game()
        script(game, 1, [False, False, True, QUIT])
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        saved, = stop_diagnostics(rt)
        self.assertIs(saved.kwargs["image"], QUIT[1])

    def test_the_back_arrow_waits_out_an_unread_label(self):
        # [settled after the tab (2), the scan's settling (2), the check before leaving, then tap frames]
        game = Game(ALL_VISIBLE)
        script(game, 2, [False] * 5 + [True, False, True, False, False])
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, ["tab", "back"])
        self.assertEqual(stop_diagnostics(rt), [])
        game = Game(ALL_VISIBLE)
        left = script(game, 2, [False] * 5 + [True] * 60)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["tab"])
        self.assertGreater(len(left), 30)
        self.assertTrue(any("离开商城时" in line for line in rt.logs), rt.logs)
        game = Game(ALL_VISIBLE)
        unselected = (SHOP, list_frame(0, selected=False), game.recognize)
        script(game, 2, [False] * 5 + [True, unselected])
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["tab"])
        self.assertIs(stop_diagnostics(rt)[0].kwargs["image"], unselected[1])

    def test_a_price_by_the_arrow_on_a_frame_after_an_unread_label_still_stops_at_once(self):
        price = row("100", [170, 86, 40, 20])
        game = Game(ALL_VISIBLE)

        def priced(node, override=None):
            return result([price]) if node == shop.PRICE_GUARD else game.recognize(node, override)
        script(game, 2, [False] * 5 + [True, (SHOP, list_frame(0), priced)])
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["tab"])
        self.assertEqual(stop_diagnostics(rt)[0].args[1], shop.ARROW_IN_PRICE_ZONE)

    def test_the_hud_or_a_page_whose_text_is_not_read_yet_after_the_back_arrow_is_waited_through(self):
        game = Game()
        play(game)  # the plain run, to count its inputs
        count = len(game.touches) + game.shortcuts
        lit = {actions.HUD_DUCK: result([row("", [30, 18, 54, 54])]),
               actions.HUD_DUCK_LIT: result([row("", [30, 18, 54, 54])])}
        hud_unread = (Screen("unknown", reason=actions.HUD_TEXT_UNREAD), *unknown_frame(lit)[1:])
        arrow = {actions.BACK_ARROW: result([row("", BACK_BOX)]), actions.BACK_ARROW_LIT: result([row("", BACK_BOX)])}
        title_unread = (Screen("unknown", reason=actions.TITLE_UNREAD), *unknown_frame(arrow)[1:])
        for shown in (hud_unread, title_unread):
            with self.subTest(shown[0].reason):
                game = Game(screens={count: [shown] * 3})
                outcome, rt = play(game)
                self.assertTrue(outcome, rt.logs)
                self.assertEqual(stop_diagnostics(rt), [])
                # Not read for longer than TRANSITION_ALLOWANCE in a row: stopped, as any frame not recognised yet.
                game = Game(screens={count: [shown] * 20})
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertIn("一直认不出", stop_diagnostics(rt)[0].args[1])
        # The same lit duck without that reason (a popup's dimming checked out, something else unread) still stops.
        lit_duck = unknown_frame(lit)
        game = Game(screens={count: [lit_duck]})
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertIs(stop_diagnostics(rt)[0].kwargs["image"], lit_duck[1])

    def test_a_list_swipe_waits_out_an_unread_label_and_swipes_on_two_frames_that_read_it(self):
        # After list swipe 1: [the settling frames (2), then swipe frames]
        game = Game()
        script(game, 3, [False, False, True, False, True, False, False])
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.offset, game.end)
        self.assertEqual(stop_diagnostics(rt), [])
        game = Game()
        left = script(game, 3, [False, False] + [True] * 60)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.swipes, 1)
        self.assertGreater(len(left), 30)
        self.assertEqual(len(stop_diagnostics(rt)), 1)

    def test_a_swipe_frame_with_the_label_unread_and_anything_else_wrong_stops_at_once(self):
        game = Game()
        begin, _end = shop.choose_swipe(list_frame(300), game.recognize)
        covered = list_frame(300)  # a card edge drawn over the begin point: not blank
        covered[begin[1] - 10:begin[1] + 10, begin[0] - 10:begin[0] + 10] = (60, 90, 120)
        # (An unselected tab is not placed here: this script's position falls in the wait before the stroke, which
        # takes 「甄选礼包」 unselected as a view of the page, so the frame never reaches the swipe.)
        for label, entry in (("the list moved", (SHOP, list_frame(420), no_tab(game.recognize))),
                             ("the begin not blank", (SHOP, covered, no_tab(game.recognize))), ("quit", QUIT)):
            with self.subTest(label):
                game = Game()
                script(game, 3, [False, False, True, entry])
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.swipes, 1)
                saved, = stop_diagnostics(rt)
                self.assertIs(saved.kwargs["image"], entry[1])

    def test_a_column_swipe_from_below_waits_out_an_unread_label(self):
        # Stroke 1 brings 甄选礼包 to y 625-651, read but below TAB_TAP_ZONE (column_state "below"); stroke 2's frames: [the settling frames (2), then swipe frames]
        game = Game(opening="column", column_step=125)
        script(game, 2, [False, False, True, False, True, False, False])
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(len(column_swipes(game)), 2)
        self.assertEqual(game.touches[2], "tab")
        game = Game(opening="column", column_step=125)
        left = script(game, 2, [False, False] + [True] * 60)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(len(column_swipes(game)), 1)
        self.assertGreater(len(left), 30)
        game = Game(opening="column", column_step=125)
        moved = (SHOP, column_frame(185), no_tab(game.recognize))  # the column elsewhere: not the same state
        script(game, 2, [False, False, True, moved])
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(len(column_swipes(game)), 1)
        self.assertIs(stop_diagnostics(rt)[0].kwargs["image"], moved[1])

    def test_a_card_read_unknown_is_read_again_on_settled_frames(self):
        # [settled after the tab (2), then the scan's settled frames]: the scan's frame and one re-read unknown.
        game = Game(ALL_VISIBLE)
        script(game, 2, [False, False, False, True, False, True, False, False], change=no_counter)
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, ["tab", "back"])
        self.assertEqual(stop_diagnostics(rt), [])
        game = Game(ALL_VISIBLE)  # unknown on every frame: the scan's and UNKNOWN_REREADS more, then the stop
        left = script(game, 2, [False, False] + [True] * 30, change=no_counter)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["tab"])
        self.assertEqual(len(left), 30 - 2 * (1 + shop.UNKNOWN_REREADS))
        self.assertTrue(any("认不出是否已售罄" in line for line in rt.logs), rt.logs)

    def test_a_card_read_not_free_stops_at_once_even_if_later_frames_read_free(self):
        game = Game(ALL_VISIBLE)

        def priced(recognize):
            return lambda node, override=None: (result([row("¥6", override["roi"])]) if node == shop.CARD_TEXT
                                                and override else recognize(node, override))
        left = script(game, 2, [False, False, False, True] + [False] * 10, change=priced)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(len(left), 10)
        self.assertTrue(any("价格栏不是「免费」" in line for line in rt.logs), rt.logs)

    def test_the_list_with_the_label_unread_after_the_confirm_is_waited_through(self):
        game = ClaimGame(claimable_week(), "芳馨赠礼", layer=False)
        script(game, "confirm", [True, True, True])  # right after 确认
        outcome, rt, left = self.run_claim(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual([t for t in game.touches if isinstance(t, str)], ["tab", "card", "confirm", "back"])
        self.assertEqual(left, set())

    def test_the_layer_dismissal_waits_out_a_partly_read_layer(self):
        # [after_claim's look, then dismissal tap frames]: the deciding frame, then the confirming frame
        game = ClaimGame(claimable_week(), "芳馨赠礼")
        script(game, "confirm", [False, True, False, True, False, False], change=half_layer)
        outcome, rt, left = self.run_claim(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual([t for t in game.touches if isinstance(t, str)], ["tab", "card", "confirm", "dismiss", "back"])
        self.assertEqual(left, set())
        game = ClaimGame(claimable_week(), "芳馨赠礼")
        rest = script(game, "confirm", [False] + [True] * 60, change=half_layer)
        outcome, rt, left = self.run_claim(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches[-1], "confirm")
        self.assertEqual(left, {"fangxin"})  # sent: kept
        self.assertGreater(len(rest), 30)
        game = ClaimGame(claimable_week(), "芳馨赠礼")
        script(game, "confirm", [False, True, QUIT], change=half_layer)
        outcome, rt, left = self.run_claim(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches[-1], "confirm")
        self.assertIs(stop_diagnostics(rt)[0].kwargs["image"], QUIT[1])

    def test_a_partly_read_layer_once_the_account_no_longer_holds_stops_at_once(self):
        from android import account
        game = ClaimGame(claimable_week(), "芳馨赠礼")
        told = account.Binding(ACCOUNT_KEY, np.zeros((1, 1, 3), np.uint8))
        told.valid = lambda rt: "confirm" not in game.touches
        rest = script(game, "confirm", [False] + [True] * 20, change=half_layer)
        outcome, rt, left = self.run_claim(game, told=told)
        self.assertFalse(outcome)
        self.assertEqual(game.touches[-1], "confirm")
        self.assertEqual(len(rest), 19)  # the first partly read frame

    def test_the_card_still_claimable_right_after_the_claim_is_read_again_until_sold_out(self):
        # After the dismissal: [the watch's two settling frames, then settled pairs]
        game = ClaimGame(claimable_week(), "芳馨赠礼")
        script(game, "dismiss", [True] * 4 + [False] * 4, change=still_claimable)
        outcome, rt, left = self.run_claim(game)
        self.assertTrue(outcome, rt.logs)
        self.assertIn("每周免费礼包：领取了「芳馨赠礼」（点了一次「确认」，之后看到它已售罄）。", rt.logs)
        self.assertEqual(left, set())
        # Read sold out, then claimable on the confirming read: a contradiction, stopped at once with the record kept.
        game = ClaimGame(claimable_week(), "芳馨赠礼")
        rest = script(game, "dismiss", [False, False] + [True] * 12, change=still_claimable)
        outcome, rt, left = self.run_claim(game)
        self.assertFalse(outcome)
        self.assertEqual(left, {"fangxin"})
        self.assertEqual(len(rest), 10)
        self.assertTrue(any("没有看到它售罄" in line for line in rt.logs), rt.logs)
        # Unread (no counter, no pill) on the confirming read: read again.
        game = ClaimGame(claimable_week(), "芳馨赠礼")
        script(game, "dismiss", [False, False, True, True, False, False], change=no_counter)
        outcome, rt, left = self.run_claim(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(left, set())
        # Still claimable past AFTER_LAYER_WAIT: stopped within it, the record kept.
        game = ClaimGame(claimable_week(), "芳馨赠礼")
        rest = script(game, "dismiss", [True] * 80, change=still_claimable)
        outcome, rt, left = self.run_claim(game)
        self.assertFalse(outcome)
        self.assertEqual(left, {"fangxin"})
        self.assertGreater(len(rest), 50)

    def test_a_column_swipe_frame_with_the_label_unread_and_the_column_changed_stops_at_once(self):
        # Stroke 2 (from "below"): its deciding frame with the label unread is read again; then a frame with the label
        # unread, both stroke points still in their dark gaps, but the column's content changed everywhere else: not
        # the column the stroke was decided on, so it stops there (the swipe never sent).
        probe = Game(opening="column", column_step=125)
        probe.where, probe.column = "column", 125
        (begin_x, begin_y), (end_x, end_y) = shop.choose_column_swipe(column_frame(125), probe.recognize)
        changed = column_frame(125)
        x, top, w, h = shop.COLUMN
        for y in range(top, top + h):
            if abs(y - begin_y) > 30 and abs(y - end_y) > 30:
                changed[y, x:x + w] = (200, 200, 200)
        game = Game(opening="column", column_step=125)
        guarded = (SHOP, changed, no_tab(game.recognize))
        self.assertTrue(shop.column_points_clear(changed, game_at(game, 125), (begin_x, begin_y), (end_x, end_y)))
        self.assertGreaterEqual(shop.column_diff(column_frame(125), changed), shop.UNCHANGED_DIFF)
        left = script(game, 2, [False, False, True, guarded, False, False])
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(len(column_swipes(game)), 1)
        self.assertEqual(len(left), 2)  # stopped on that frame
        self.assertIs(stop_diagnostics(rt)[0].kwargs["image"], changed)

    def test_the_unknown_rereads_start_again_after_a_decided_frame(self):
        # 虹迹赠礼 in view at first, read unknown on the scan's frame and on the re-reads until the last one allowed,
        # which decides it; after the one list swipe the other two come into view and read unknown once: read again
        # (the count started again on the decided frame), then decided.
        gifts = {"虹迹赠礼": gift(300, 608), "芳馨赠礼": gift(880, 839), "星实置业之礼": gift(880, 377)}
        game = Game(gifts)
        # [settled after the tab (2), the scan's settled pair and UNKNOWN_REREADS - 1 re-read pairs unknown, the last
        # re-read pair decided]
        before = script(game, 2, [False, False] + [False, True] * shop.UNKNOWN_REREADS + [False, False],
                        change=no_counter)
        # after the swipe: [settled (2): the second unknown, then one re-read (2)]
        after = script(game, 3, [False, True, False, False], change=no_counter)
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual((game.touches[0], game.touches[-1], game.swipes), ("tab", "back", 1))
        self.assertEqual((before, after, stop_diagnostics(rt)), ([], [], []))

    def layer_guard(self, entry, change=None):
        """The claim with the dismissal's deciding frame ``entry`` (a frame tuple, or True with ``change``), good layer
        frames after it: must stop on it, the 确认 sent, its record kept."""
        game = ClaimGame(claimable_week(), "芳馨赠礼")
        rest = script(game, "confirm", [False, entry, False, False], change=change or half_layer)
        outcome, rt, left = self.run_claim(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches[-1], "confirm")
        self.assertEqual(left, {"fangxin"})
        self.assertEqual(len(rest), 2)  # stopped on that frame: no dismissal on the good ones after it

    def test_a_whole_layer_refused_for_text_at_the_point_is_no_partial_layer(self):
        from android import redeem

        def texted(recognize):
            def changed(node, override=None):
                if node == actions.PAGE_TITLE and override and list(override.get("roi") or []) == list(
                        redeem.DISMISS_CLEAR):
                    return result([row("前往查看", [560, 690, 90, 30])])
                return recognize(node, override)
            return changed
        self.layer_guard(True, texted)

    def test_one_layer_text_on_a_recognised_screen_is_no_partial_layer(self):
        hint = result([row("点击空白区域继续", [569, 638, 141, 20])])
        modal = (Screen("modal", {"close": [929, 177, 36, 36]}, title="恭喜获得"), LAYER_FRAME.copy(),
                 lambda node, override=None: hint if node == mailbox.LAYER_HINT else MISS)
        self.layer_guard(modal)

    def test_one_layer_text_beside_a_close_mark_is_no_partial_layer(self):
        hint = result([row("点击空白区域继续", [569, 638, 141, 20])])
        close = result([row("", [929, 177, 36, 36])])
        marked = (Screen("unknown", reason="认不出当前画面"), LAYER_FRAME.copy(),
                  lambda node, override=None: {mailbox.LAYER_HINT: hint, actions.MODAL_CLOSE: close}.get(node, MISS))
        self.layer_guard(marked)


def game_at(game, column):
    """``game``'s recogniser as it reads with the column at ``column`` (the game's own state left as it was)."""
    def recognize(node, override=None):
        saved = game.where, game.column
        game.where, game.column = "column", column
        try:
            return game.recognize(node, override)
        finally:
            game.where, game.column = saved
    return recognize


class OpeningTests(unittest.TestCase):
    """Game 3.0's way into 甄选礼包: the dimmed HUD and the loading screen waited through, the left column swiped on
    its dark gaps until 甄选礼包 can be tapped. Each scripted frame is requested 0.25 s after the previous one."""

    def hud(self):
        return HUD, np.zeros((720, 1280, 3), np.uint8), lambda node, override=None: MISS

    def test_the_dimmed_hud_and_the_loading_screen_are_waited_through_then_the_column_is_swiped(self):
        game = Game(opening="column")
        # HUD 0.5 s, dimmed 1 s, loading 10 s, all after the shortcut (then the shop as the state shows it).
        game.screens = {1: [self.hud()] * 2 + [DIMMED] * 4 + [LOADING] * 40}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        (_kind, begin, end, ms), = column_swipes(game)
        self.assertEqual((begin, end, ms), ((shop.COLUMN_X, 543), (shop.COLUMN_X, 361), shop.COLUMN_SWIPE_MS))
        self.assertEqual(game.touches[1], "tab")  # tapped once 甄选礼包 was in reach, after the one column swipe
        self.assertEqual(game.touches[-1], "back")
        self.assertIn("每周免费礼包：第 1 次滑动商城左栏 (60, 543)→(60, 361)，左栏移动 200 像素。", rt.logs)
        self.assertEqual(rt.diagnostic.call_args_list, [])
        self.assertEqual([c.args[0] for c in rt.kept.call_args_list][:1], ["before_first_column_swipe"])

    def test_a_loading_screen_longer_than_the_allowance_stops_with_that_frame(self):
        game = Game(opening="column")
        frames = [unknown_frame() for _ in range(80)]  # 20 s of frames on which nothing is recognised
        game.screens = {1: list(frames)}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        saved, = stop_diagnostics(rt)
        self.assertIn("加载太久", saved.args[1])
        index = next(i for i, shown in enumerate(frames) if shown[1] is saved.kwargs["image"])
        self.assertTrue(shop.LOADING_WAIT <= (index + 1) * .25 <= shop.LOADING_WAIT + 1, index)

    def test_a_dimmed_or_unchanged_hud_past_the_fade_allowance_stops(self):
        dimmed = lambda: unknown_frame({actions.HUD_DUCK: result([row("", [30, 18, 54, 54])])})  # noqa: E731
        for label, shown, words in (("dimmed", dimmed, "不该出现的画面"), ("hud", self.hud, "仍然没有离开")):
            with self.subTest(label):
                game = Game(opening="column")
                frames = [shown() for _ in range(30)]
                game.screens = {1: list(frames)}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual((game.touches, game.shortcuts), ([], 1))
                saved, = stop_diagnostics(rt)
                self.assertIn(words, saved.args[1])
                index = next(i for i, f in enumerate(frames) if f[1] is saved.kwargs["image"])
                self.assertTrue(shop.OPENING_FADE <= (index + 1) * .25 <= shop.OPENING_FADE + 1, index)

    def test_a_page_fading_in_after_the_loading_is_waited_through(self):
        # A dimmed back arrow alone (a page fading in, pages.fading) at +10 s: waited through within LOADING_WAIT.
        game = Game(opening="column")
        game.screens = {1: [LOADING] * 38 + [BACK_ONLY] * 2}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        game = Game(opening="column")
        game.screens = {1: [LOADING] * 10 + [BACK_ONLY] * 70}  # still fading past LOADING_WAIT: stops
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertIs(stop_diagnostics(rt)[0].kwargs["image"], BACK_ONLY[1])

    def test_a_positively_other_screen_while_loading_stops_at_once(self):
        lit_arrow = unknown_frame({actions.BACK_ARROW: result([row("", BACK_BOX)]),
                                   actions.BACK_ARROW_LIT: result([row("", BACK_BOX)])})
        for label, other in (("quit", QUIT), ("popup", POPUP), ("lit back arrow", lit_arrow),
                             ("check failed", CHECK_FAILED),
                             ("another page", (Screen("page", {"back": BACK_BOX}, title="奇迹之旅"),
                                               np.zeros((720, 1280, 3), np.uint8), lambda node, override=None: MISS))):
            with self.subTest(label):
                game = Game(opening="column")
                game.screens = {1: [LOADING] * 8 + [other]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual((game.touches, game.shortcuts), ([], 1))
                saved, = stop_diagnostics(rt)
                self.assertIs(saved.kwargs["image"], other[1])
        # The HUD, lit or dimmed, after OPENING_FADE, between loading frames: positively something else.
        for shown in (DIMMED, self.hud()):
            game = Game(opening="column")
            game.screens = {1: [LOADING] * 20 + [shown]}
            outcome, rt = play(game)
            self.assertFalse(outcome)
            self.assertIs(stop_diagnostics(rt)[0].kwargs["image"], shown[1])

    def test_the_column_swipes_are_bounded(self):
        # The column moves 20 px a stroke: 甄选礼包 never comes into reach within MAX_COLUMN_SWIPES strokes.
        game = Game(opening="column", column_step=20)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(len(column_swipes(game)), shop.MAX_COLUMN_SWIPES)
        self.assertNotIn("tab", game.touches)
        saved, = stop_diagnostics(rt)
        self.assertIn(f"滑了 {shop.MAX_COLUMN_SWIPES} 次", saved.args[1])
        for _kind, begin, end, ms in column_swipes(game):
            stroke = begin[1] - end[1]
            self.assertTrue(any(abs(stroke - s) <= shop.COLUMN_STROKE_SLACK for s in shop.COLUMN_STROKES), stroke)
            self.assertEqual(ms, shop.COLUMN_SWIPE_MS)

    def test_a_column_that_does_not_move_stops_after_two_strokes(self):
        game = Game(opening="column", column_end=0)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(len(column_swipes(game)), 2)
        saved, = stop_diagnostics(rt)
        self.assertIn("连续两次滑不动", saved.args[1])
        self.assertEqual(sum("左栏没有移动" in line for line in rt.logs), 2)

    def test_a_tab_below_the_tap_zone_is_brought_up_first(self):
        # One stroke brings 甄选礼包 to y 650-676: read, but below TAB_TAP_ZONE, so a second stroke, then the tap.
        game = Game(opening="column", column_step=100)
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(len(column_swipes(game)), 2)
        self.assertEqual(game.touches[2], "tab")

    def test_a_label_in_the_gap_on_a_swipe_frame_stops_with_that_frame(self):
        # The column settled, then on the confirming swipe frame a bright line crosses the begin's gap: no swipe.
        game = Game(opening="column")
        image = column_frame(0)
        image[538:548, 30:100] = 220
        settled = [(SHOP, column_frame(0), game.recognize)] * 3  # two to settle, then the deciding frame
        game.screens = {1: settled + [(SHOP, image, game.recognize)]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        saved, = stop_diagnostics(rt)
        self.assertIs(saved.kwargs["image"], image)

    def test_a_forbidden_word_by_a_column_point_refuses(self):
        # A forbidden word within the margin of every gap: no stroke fits, nothing sent.
        words = [row("购买", [95, 100, 10, 520])]
        game = Game(opening="column", forbidden=words)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        self.assertIn("暗色空隙", stop_diagnostics(rt)[0].args[1])

    def test_the_label_read_twice_stops(self):
        game = Game(opening="column", column_step=200)
        original = game.recognize

        def twice(node, override=None):
            if node == shop.GIFTS_TAB and game.column_swipes:
                return result([row("甄选礼包", game.column_tab()), row("甄选礼包", [300, 200, 80, 26])])
            return original(node, override)
        game.recognize = twice
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertNotIn("tab", game.touches)
        self.assertIn("不该出现的画面", stop_diagnostics(rt)[0].args[1])  # read twice: positively not the expected

    def test_a_tab_that_turns_selected_after_a_column_swipe_stops(self):
        game = Game(opening="column")
        original = game.screen_now

        def screen_now(rt):
            screen, frame, recognize = original(rt)
            if game.where == "column" and game.column_swipes:
                frame = column_frame(game.column, selected="甄选礼包")
            return screen, frame, recognize
        game.screen_now = screen_now
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertNotIn("tab", game.touches)
        self.assertIn("成了选中的页签", stop_diagnostics(rt)[0].args[1])


class ReviewRound1Tests(unittest.TestCase):
    """Codex weekly review round 1 (e9db212e): its fake-recognition paths, now refused with nothing more sent."""

    def test_a_failed_tab_read_on_a_swipe_frame_refuses_the_column_swipe(self):
        # Finding 1: the opening establishes 甄选礼包 absent; a tab read that fails on the deciding or the confirming
        # swipe frame is no state at all (never None == None): no swipe, that frame saved.
        for label, at in (("deciding", 2), ("confirming", 3)):
            with self.subTest(label):
                game = Game(opening="column")

                def failing(node, override=None):
                    return None if node == shop.GIFTS_TAB else game.recognize(node, override)
                frames = [(SHOP, column_frame(0), game.recognize) for _ in range(at)]
                bad = (SHOP, column_frame(0), failing)
                game.screens = {1: frames + [bad]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual((game.touches, game.shortcuts), ([], 1))
                saved, = stop_diagnostics(rt)
                self.assertIs(saved.kwargs["image"], bad[1])

    def test_a_label_outside_the_rail_is_never_tapped(self):
        # Finding 2: a single 甄选礼包 read in the merchandise area (x 150-238) with a price lower on its card.
        game = Game(opening="column", prices=[row("¥68", [170, 420, 40, 20])])
        original = game.recognize

        def merchandise(node, override=None):
            if node == shop.GIFTS_TAB:
                return result([row("甄选礼包", [150, 300, 88, 26])])
            return original(node, override)
        game.recognize = merchandise
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        self.assertIn("不在商城左栏里", stop_diagnostics(rt)[0].args[1])
        self.assertFalse(shop.tab_reachable([150, 300, 88, 26]))
        self.assertFalse(shop.in_rail([100, 300, 40, 26]))
        self.assertTrue(shop.tab_reachable([30, 300, 80, 26]))

    def test_a_title_that_only_starts_with_the_shop_s_is_another_page(self):
        # Finding 3: 「商城充值」 (a test input, not a known game title) is not the shop, in the opening wait and on a
        # confirming swipe frame.
        other = Screen("page", {"back": BACK_BOX}, title="商城充值")
        game = Game(opening="column")
        image = column_frame(0)
        game.screens = {1: [(other, image, game.recognize)]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        self.assertIs(stop_diagnostics(rt)[0].kwargs["image"], image)
        game = Game(opening="column")
        image = column_frame(0)
        game.screens = {1: [(SHOP, column_frame(0), game.recognize)] * 3 + [(other, image, game.recognize)]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        self.assertIs(stop_diagnostics(rt)[0].kwargs["image"], image)
        self.assertTrue(shop.shop_view(Screen("page", {"back": BACK_BOX}, title="商 城"), column_frame(0),
                                       lambda node, override=None: MISS) == "absent")

    def test_dark_artwork_without_a_rail_is_never_swiped(self):
        # Finding 4: the 商城 page, nothing read in the column, flat dark areas and a price between them.
        game = Game(opening="column", prices=[row("100", [150, 440, 30, 16])])
        original = game.recognize
        game.recognize = lambda node, override=None: MISS if node == shop.COLUMN_TEXT else original(node, override)
        frame = np.full((720, 1280, 3), COLUMN_DARK, np.uint8)
        game.screen_now = lambda rt: (SHOP, frame, game.recognize) if game.where == "column" \
            else Game.screen_now(game, rt)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        self.assertIn("暗色空隙", stop_diagnostics(rt)[0].args[1])

    def test_nothing_requested_after_the_deadline_is_accepted(self):
        # Round 1's record: two equal shop frames requested at 17.75 s and 18 s do not end the opening (the column
        # changes on every frame before them), and frames voided by focus changes stop at the deadline too.
        game = Game(opening="column")
        a, b = column_frame(0), column_frame(40)
        frames = [(SHOP, a if k % 2 else b, game.recognize) for k in range(1, 72)]  # 0.25 s apart, until 17.75 s
        game.screens = {1: frames + [(SHOP, a, game.recognize)] * 3}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.shortcuts), ([], 1))
        self.assertIn("超时", stop_diagnostics(rt)[0].args[1])
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=False), pause=Mock())
        voided = (SHOP, column_frame(0), MISS)
        with patch.object(pages, "screen_now", return_value=voided), \
                patch("time.monotonic", side_effect=itertools.count(0, .25).__next__):
            with self.assertRaises(shop.Stop) as stop:
                shop.watch(rt, "打开商城", shop.SHOP_VIEWS, seconds=5)
        self.assertIn("超时", str(stop.exception))


class GapTests(unittest.TestCase):
    """gap_clear, the start (and end) test of a 3.0 column stroke, on synthetic columns."""

    def texts(self, offset=0):
        return [(text, box) for label, label_box, english in column_boxes(offset)
                for text, box in ((label, label_box), ("[SPRAZS.NEOLE]", english))]

    def test_the_gaps_between_rows_pass_and_nothing_else(self):
        frame, texts = column_frame(0), self.texts()
        self.assertEqual(shop.column_gaps(frame, texts), [543, 452, 361, 270, 179])
        for y in range(95, 660):
            ok = shop.gap_clear(frame, (shop.COLUMN_X, y), texts)
            in_gap = any(0 <= y - (column_top(i, 0) + 63) <= 6 for i in range(5))  # a read label below each
            self.assertEqual(ok, in_gap, y)
        for _label, (x, y, w, h), _english in column_boxes(0):
            self.assertFalse(shop.gap_clear(frame, (60, y + h // 2), texts))  # on a label
            self.assertFalse(shop.gap_clear(frame, (133, y - 2), texts))  # on its red dot
        self.assertFalse(shop.gap_clear(frame, (142, 270), texts))  # on the divider
        self.assertFalse(shop.gap_clear(frame, (60, 270), None))  # the column text could not be read

    def test_a_gap_needs_dark_flat_and_no_text_near(self):
        texts = self.texts()
        for label, paint in (("bright", lambda f: f.__setitem__((slice(250, 290), slice(20, 100)), 120)),
                             ("not flat", lambda f: f.__setitem__((slice(262, 278, 2), slice(30, 90)), 70)),
                             ("text near", lambda f: f.__setitem__((slice(252, 255), slice(40, 80)), 160)),
                             ("specks", lambda f: [f.__setitem__((250 + 3 * i, 20 + 7 * i), 200) for i in range(5)])):
            with self.subTest(label):
                frame = column_frame(0)
                paint(frame)
                self.assertFalse(shop.gap_clear(frame, (60, 270), texts))
        frame = column_frame(0)
        for i in range(shop.GAP_SPECKS):  # a few stars drifting over the column do not count
            frame[250 + 3 * i, 20 + 7 * i] = 200
        self.assertTrue(shop.gap_clear(frame, (60, 270), texts))
        # A text box read within GAP_TEXT_CLEAR of the patch refuses, even where the pixels are dark.
        self.assertFalse(shop.gap_clear(column_frame(0), (60, 270), texts + [("·", [40, 290, 20, 4])]))
        self.assertTrue(shop.gap_clear(column_frame(0), (60, 270), texts + [("·", [40, 293, 20, 4])]))

    def test_a_point_whose_window_leaves_the_column_is_refused(self):
        frame = np.full((720, 1280, 3), COLUMN_DARK, np.uint8)
        rail = [("当季新选", [8, 250, 100, 26]), ("心享好礼", [8, 341, 100, 26])]  # read labels only: dark pixels
        self.assertTrue(shop.gap_clear(frame, (shop.COLUMN_X, 300), rail))
        self.assertTrue(shop.gap_clear(frame, (75, 300), rail))
        for point in ((51, 300), (76, 300)):
            self.assertFalse(shop.gap_clear(frame, point, rail), point)
        for point in ((60, 116), (60, 634)):
            self.assertFalse(shop.gap_clear(frame, point, [("周年盛惠", [8, point[1] - 60, 100, 26]),
                                                           ("臻享累赠", [8, point[1] + 31, 100, 26])]), point)

    def test_a_gap_needs_two_rail_labels_around_it(self):
        # Codex weekly review round 1, finding 4: flat dark artwork with no rail around it is no gap.
        frame = np.full((720, 1280, 3), COLUMN_DARK, np.uint8)
        point = (shop.COLUMN_X, 300)
        for label, rows in (("no text", []),
                            ("one label", [("当季新选", [8, 250, 100, 26])]),
                            ("labels too far apart", [("当季新选", [8, 230, 100, 26]), ("心享好礼", [8, 361, 100, 26])]),
                            ("not labels", [("[SRAO]", [8, 250, 100, 26]), ("8060", [8, 341, 100, 26])]),
                            ("right of the rail", [("当季新选", [60, 250, 100, 26]), ("心享好礼", [60, 341, 100, 26])]),
                            ("both above", [("当季新选", [8, 159, 100, 26]), ("心享好礼", [8, 250, 100, 26])])):
            with self.subTest(label):
                self.assertFalse(shop.gap_clear(frame, point, rows))
        self.assertEqual(shop.column_gaps(frame, []), [])
        self.assertIsNone(shop.choose_column_swipe(frame, lambda node, override=None: MISS))

    def test_the_stroke_prefers_two_row_pitches_and_falls_back_to_one(self):
        recognize = lambda node, override=None: MISS  # noqa: E731
        texts = lambda offset: (lambda node, override=None: result(  # noqa: E731
            row(text, box) for text, box in self.texts(offset)) if node == shop.COLUMN_TEXT else MISS)
        self.assertEqual(shop.choose_column_swipe(column_frame(0), texts(0)), ((60, 543), (60, 361)))
        frame = column_frame(0)
        frame[340:380, 20:100] = 120  # the gap at 361 lost: 543 has no partner two pitches up, 452 has (270)
        self.assertEqual(shop.choose_column_swipe(frame, texts(0)), ((60, 452), (60, 270)))
        frame[160:200, 20:100] = frame[250:290, 20:100] = 120  # 179 and 270 lost too: one pitch from the lowest
        self.assertEqual(shop.choose_column_swipe(frame, texts(0)), ((60, 543), (60, 452)))
        self.assertIsNone(shop.choose_column_swipe(column_frame(0), lambda node, override=None: None))
        self.assertIsNone(shop.choose_column_swipe(np.full((720, 1280, 3), 230, np.uint8), recognize))
        # A price band over the lower gap: the next pair up.
        priced = lambda node, override=None: result([row("100", [150, 535, 30, 16])]) \
            if node == shop.PRICE_GUARD else texts(0)(node, override)  # noqa: E731
        self.assertEqual(shop.choose_column_swipe(column_frame(0), priced), ((60, 452), (60, 270)))

    def test_the_selected_look_is_gold_or_violet(self):
        found = lambda node, override=None: result([row("甄选礼包", [8, 295, 100, 26])])  # noqa: E731
        self.assertEqual(shop.tab_state(column_frame(0), found), "unselected")
        self.assertEqual(shop.tab_state(column_frame(0, selected="当季新选"), found), "selected")
        twice = lambda node, override=None: result([row("甄选礼包", [8, 295, 100, 26]),  # noqa: E731
                                                    row("甄选礼包", [300, 200, 80, 26])])
        self.assertEqual(shop.tab_state(column_frame(0), twice), "twice")
        self.assertIsNone(shop.gifts_tab(twice))
        self.assertEqual(shop.shop_view(SHOP, column_frame(0), twice), "other")
        self.assertTrue(shop.tab_reachable([8, 600, 100, 26]))
        self.assertFalse(shop.tab_reachable([8, 630, 100, 26]))


class EntryRecoveryTests(unittest.TestCase):
    """The way into the shop (review round 2): the HUD shortcut only from the HUD, one attempt; the way back to the
    HUD before the task taps each back arrow once and waits for the page to go."""

    def hud(self, game, recognize=None, image=None):
        return HUD, np.zeros((720, 1280, 3), np.uint8) if image is None else image, recognize or game.recognize

    def test_the_shortcut_never_cancels_a_quit_dialog_or_passes_a_modal(self):
        modal = (Screen("modal", {"close": [929, 177, 36, 36]}, title="兑换奖励"), np.full((720, 1280, 3), 9, np.uint8),
                 lambda node, override=None: MISS)
        for label, frames in (("quit on the deciding frame", lambda g: [self.hud(g), QUIT]),
                              ("quit on the confirming frame", lambda g: [self.hud(g), self.hud(g), QUIT]),
                              ("modal on the confirming frame", lambda g: [self.hud(g), self.hud(g), modal])):
            with self.subTest(label):
                game = Game()
                shown = frames(game)
                game.screens = {0: list(shown)}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual((game.touches, game.shortcuts), ([], 0))  # neither 取消 nor the shortcut
                saved, = stop_diagnostics(rt)
                self.assertIs(saved.kwargs["image"], shown[-1][1])

    def test_a_forbidden_word_by_the_shortcut_saves_the_refusing_frame(self):
        game = Game()
        image = np.full((720, 1280, 3), 5, np.uint8)
        words = lambda node, override=None: result([row("购买", [640, 70, 40, 20])]) \
            if node == pages.FORBIDDEN else game.recognize(node, override)  # noqa: E731
        game.screens = {0: [self.hud(game), self.hud(game), self.hud(game, words, image)]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.shortcuts, 0)
        saved, = stop_diagnostics(rt)
        self.assertIs(saved.kwargs["image"], image)

    def test_a_restart_in_the_open_shop_taps_back_once_then_runs(self):
        game = Game(start="gifts")
        outcome, rt = play(game)
        self.assertTrue(outcome)
        self.assertEqual(game.touches[0], "back")
        self.assertEqual(game.touches.count("back"), 2)  # the recovery and the way back after the scan
        self.assertEqual(game.shortcuts, 1)

    def test_a_shop_still_showing_after_its_back_arrow_is_not_tapped_again(self):
        # Review round 2 replay: the first back arrow did not take (yet); the next check still sees the shop.
        game = Game(start="gifts")
        still = [(SHOP, list_frame(0), game.recognize) for _ in range(60)]
        game.screens = {1: list(still)}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["back"])
        saved, = rt.diagnostic.call_args_list
        self.assertEqual(saved.args[0], "android_weekly_start")
        self.assertTrue(any(saved.kwargs["image"] is frame[1] for frame in still))

    def test_a_modal_on_a_back_arrow_tap_frame_stops_with_that_frame(self):
        game = Game(start="gifts")
        modal = (Screen("modal", {"close": [929, 177, 36, 36]}, title="兑换奖励"), np.full((720, 1280, 3), 9, np.uint8),
                 lambda node, override=None: MISS)
        shop_frame = (SHOP, list_frame(0), game.recognize)
        game.screens = {0: [shop_frame, shop_frame, modal]}  # to_hud's look, the deciding frame, the confirming one
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, [])
        saved, = rt.diagnostic.call_args_list
        self.assertEqual(saved.args[0], "android_weekly_start")
        self.assertIs(saved.kwargs["image"], modal[1])

    def test_a_price_by_the_back_arrow_refuses_the_recovery_tap_on_either_frame(self):
        # Codex sync review round 2, finding 2: from an already-open shop, the recovery back arrow is refused when a
        # recognised price 「100」 at [170,86,40,20] bands it (centre (56,41)), on the deciding frame or on the
        # confirming frame alone, and when the price check could not run: nothing is sent, that frame saved.
        price = row("100", [170, 86, 40, 20])
        for label, where, reason in (("deciding", "all", shop.ARROW_IN_PRICE_ZONE),
                                     ("confirming", "confirming", shop.ARROW_IN_PRICE_ZONE),
                                     ("unread", "unread", shop.ARROW_PRICES_UNREAD)):
            with self.subTest(label):
                game = Game(start="gifts")
                shop_frame = (SHOP, list_frame(0), game.recognize)

                def priced(node, override=None, unread=where == "unread"):
                    if node == shop.PRICE_GUARD:
                        return None if unread else result([price])
                    return game.recognize(node, override)
                last = (SHOP, list_frame(0), priced)
                if where == "all":
                    game.prices = [price]
                else:  # to_hud's look, the deciding frame, the confirming one
                    game.screens = {0: [shop_frame, shop_frame, last]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual((game.touches, game.shortcuts), ([], 0))
                saved, = stop_diagnostics(rt)
                self.assertEqual(saved.args[1], reason)
                if where != "all":
                    self.assertIs(saved.kwargs["image"], last[1])
        # Every page's back arrow is checked against prices, whatever its title reads (a misread 商城 included);
        # an unreadable price check stops on any page.
        failed = lambda node, override=None: None  # noqa: E731
        for title in ("邮件 7/300", "商 城", "商域", "·商城", ""):
            with self.assertRaises(shop.Stop):
                shop.recovery_arrow_clear(title, None, failed)

    def test_without_single_to_hud_keeps_its_old_behaviour(self):
        # The default (the mailbox): back arrows with the retrying tap, no wait for the page to go; the page is left
        # by its whole observed title (exact, whitespace aside) and named without it in messages.
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True))
        frames = iter([(SHOP, "a", None), (HUD, "b", None)])
        with patch.object(pages, "screen_now", side_effect=lambda rt: next(frames)), \
                patch.object(pages, "tap_on_page", return_value=True) as tap, \
                patch.object(pages, "left_page") as left:
            self.assertTrue(pages.to_hud(rt))
        tap.assert_called_once_with(rt, "商城", actions.BACK_ARROW, retry=True, exact=True, place=pages.LEAVING)
        left.assert_not_called()


class ToHudSingleTests(unittest.TestCase):
    """pages.to_hud(single=True) on a scripted stack of screens (review round 3)."""

    @staticmethod
    def page(title):
        return Screen("page", {"back": BACK_BOX}, title=title)

    def run_stack(self, stack, inserts=None, attempts=4):
        """``stack``: screens from the top (shown) down; a back-arrow tap pops the top one. ``inserts``: frames shown
        instead, keyed by the number of taps sent (one per capture)."""
        stack, inserts, sent, rejected = list(stack), dict(inserts or {}), [], []
        images = {}

        def recognize(node, override=None):
            return result([row("", BACK_BOX)]) if node == actions.BACK_ARROW else MISS

        def screen_now(rt):
            if inserts.get(len(sent)):
                return inserts[len(sent)].pop(0)
            top = stack[0]
            image = images.setdefault(id(top), np.full((720, 1280, 3), len(images) + 1, np.uint8))
            return top, image, recognize

        def action(name, target=None, source_frame=None, **fields):
            assert name == "Click" and target == BACK_BOX and source_frame is not None
            sent.append(stack[0].title)
            stack.pop(0)
            return True
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True),
                             TOUCH_KEY_ATTEMPTS=3, action=action)
        with patch.object(pages, "screen_now", side_effect=screen_now), \
                patch("time.monotonic", side_effect=itertools.count(0, .25).__next__):
            outcome = pages.to_hud(rt, attempts, rejected=lambda frame, reason: rejected.append((frame, reason)),
                                   single=True)
        return outcome, sent, rejected

    def test_reaching_the_hud_after_the_last_allowed_back_arrow_is_success(self):
        stack = [self.page(t) for t in ("一", "二", "三", "四")] + [HUD]
        outcome, sent, rejected = self.run_stack(stack, attempts=4)
        self.assertTrue(outcome)
        self.assertEqual(sent, ["一", "二", "三", "四"])
        self.assertEqual(rejected, [])

    def test_a_dialog_or_popup_after_a_back_arrow_stops_with_that_frame(self):
        modal = (Screen("modal", {"close": [929, 177, 36, 36]}, title="兑换奖励"), np.full((720, 1280, 3), 9, np.uint8),
                 lambda node, override=None: MISS)
        for label, other in (("quit", QUIT), ("modal", modal), ("popup", POPUP)):
            with self.subTest(label):
                # Review round 3 replay: one Back, the dialog for one poll, then the same page again.
                shop_page = self.page("商城")
                again = (shop_page, np.full((720, 1280, 3), 4, np.uint8),
                         lambda node, override=None: result([row("", BACK_BOX)])
                         if node == actions.BACK_ARROW else MISS)
                outcome, sent, rejected = self.run_stack([shop_page, shop_page, HUD], {1: [other] + [again] * 10})
                self.assertFalse(outcome)
                self.assertEqual(sent, ["商城"])  # never a second Back
                (frame, _reason), = rejected
                self.assertIs(frame, other[1])

    def test_titles_must_match_exactly(self):
        # Review round 3 replay: the look sees 美鸭梨, the tap frames show 美鸭梨挖掘 (the same prefix): no tap.
        dig = (self.page("美鸭梨挖掘"), np.full((720, 1280, 3), 6, np.uint8),
               lambda node, override=None: result([row("", BACK_BOX)]) if node == actions.BACK_ARROW else MISS)
        outcome, sent, rejected = self.run_stack([self.page("美鸭梨"), HUD], {0: [(self.page("美鸭梨"), np.zeros(
            (720, 1280, 3), np.uint8), dig[2]), dig, dig, dig]})
        self.assertFalse(outcome)
        self.assertEqual(sent, [])
        (frame, _reason), = rejected
        self.assertIs(frame, dig[1])

    def test_the_wait_is_for_the_page_that_was_tapped(self):
        # 美鸭梨挖掘 tapped (its exact title on both tap frames), still showing afterwards: not "another page".
        stack = [self.page("美鸭梨挖掘"), HUD]
        dig = stack[0]
        outcome, sent, rejected = self.run_stack(stack, {1: [(dig, np.full((720, 1280, 3), 6, np.uint8),
                                                              lambda node, override=None: MISS)] * 40})
        self.assertFalse(outcome)
        self.assertEqual(sent, ["美鸭梨挖掘"])
        self.assertEqual(len(rejected), 1)
        self.assertIn("一直没有离开", rejected[0][1])


class CardTests(unittest.TestCase):
    def read(self, card, title_y=450):
        game = Game({"虹迹赠礼": {**card, "y": title_y}})
        return shop.read_card(game.recognize, "虹迹赠礼", game.titles()["虹迹赠礼"])

    def test_states(self):
        self.assertEqual(self.read(gift(0, 839)).state, "sold_out")
        self.assertEqual(self.read(gift(0, 839, pill=False, counter="本周限购1/1")).state, "claimable")
        # the pill with a counter left contradict each other: unknown, so one such read never clears a claim record
        self.assertEqual(self.read(gift(0, 839, pill=True, counter="本周限购1/1")).state, "unknown")
        self.assertEqual(self.read(gift(0, 839, pill=True, counter="")).state, "sold_out")  # the pill alone
        self.assertEqual(self.read(gift(0, 839, pill=False, counter="")).state, "unknown")
        self.assertEqual(self.read(gift(0, 839, band="7260", pill=False, counter="本周限购10/10")).state, "not_free")
        self.assertEqual(self.read(gift(0, 839)).limit, (0, 1))
        for impossible in ("本周限购1/0", "本周限购2/1", "本周限购0/0"):  # misreads: neither sold out nor claimable
            self.assertEqual(self.read(gift(0, 839, pill=False, counter=impossible)).state, "unknown", impossible)
            self.assertEqual(self.read(gift(0, 839, pill=True, counter=impossible)).state, "unknown", impossible)

    def test_a_card_not_wholly_in_the_list_is_not_read(self):
        self.assertIsNone(self.read(gift(0, 839), title_y=240))  # the counter is under the top bar
        self.assertIsNone(self.read(gift(0, 839), title_y=640))  # the band is below the frame
        self.assertIsNotNone(self.read(gift(0, 839), title_y=598))  # 星实置业之礼 at the list's end

    def test_the_same_gift_twice_on_one_frame_stops(self):
        twice = lambda node, override=None: result([row("芳馨赠礼", [794, 281, 90, 28]),  # noqa: E731
                                                    row("芳馨赠礼", [313, 598, 90, 28])]) \
            if node == shop.GIFT_TITLE else MISS
        with self.assertRaises(shop.Stop):
            shop.read_gifts(twice)


class DetailPanelTests(unittest.TestCase):
    """The first 商品详情 seen on the phone (2026-12-07 05:25, 虹迹赠礼, the runner's stop frame, rows as OCR read
    them on the whole frame, the currency counters and the left rail's English lines left out): the popup's own rows
    inside DETAIL_PANEL, the shop beneath showing through left and right of it."""

    POPUP = [("商品详情", [581, 97, 111, 34]), ("本周限购1/1", [373, 161, 117, 24]),
             ("映射虹光的礼包，内含服装虹染道具。", [520, 161, 293, 22]), ("6日", [438, 187, 59, 24]),
             ("3", [608, 300, 18, 18]), ("3", [726, 300, 18, 18]), ("虹迹赠礼", [328, 391, 104, 33]),
             ("免费", [350, 443, 63, 36]), ("合计0", [604, 506, 65, 31]), ("确认", [600, 546, 72, 40])]
    BENEATH = [("商城", [89, 23, 64, 36]), ("购物车", [254, 25, 87, 27]), ("当季新选", [9, 88, 99, 24]),
               ("晶", [186, 223, 30, 21]), ("67%", [154, 235, 58, 44]), ("本周限购1/", [1102, 369, 98, 22]),
               ("6日", [1162, 394, 47, 24]), ("虹迹赠礼", [1073, 510, 88, 28]), ("50%", [156, 528, 57, 41]),
               ("甄选礼包", [25, 540, 84, 27]), ("免费", [1093, 547, 52, 31]), ("不", [1172, 620, 41, 43])]

    def confirm(self, popup=None, beneath=None):
        rows = [*(self.POPUP if popup is None else popup), *(self.BENEATH if beneath is None else beneath)]

        def recognize(node, override=None):
            if node == shop.DETAIL_TEXT:
                found = result(row(t, b) for t, b in rows)
                found.all_results = [SimpleNamespace(text=t, box=list(b)) for t, b in rows]
                return found
            return MISS  # no reward layer
        return shop.detail_confirm(Screen("unknown", reason="认不出当前画面"), recognize, "虹迹赠礼")

    def test_the_device_reading_confirms(self):
        self.assertEqual(self.confirm(), [600, 546, 72, 40])
        self.assertEqual(self.confirm(beneath=[]), [600, 546, 72, 40])

    def test_what_still_refuses(self):
        popup, beneath = self.POPUP, self.BENEATH
        cases = {
            "a second 免费 in the popup": dict(popup=[*popup, ("免费", [600, 443, 63, 36])]),
            "a second name in the popup": dict(popup=[*popup, ("虹迹赠礼", [600, 391, 104, 33])]),
            "the name only beneath": dict(popup=[r for r in popup if r[0] != "虹迹赠礼"]),
            "免费 only beneath": dict(popup=[r for r in popup if r[0] != "免费"]),
            "the title beneath only": dict(popup=[r for r in popup if r[0] != "商品详情"],
                                           beneath=[*beneath, ("商品详情", [1000, 97, 111, 34])]),
            "确认 outside the panel": dict(popup=[r for r in popup if r[0] != "确认"],
                                         beneath=[*beneath, ("确认", [1000, 546, 72, 40])]),
            "a price beneath": dict(beneath=[*beneath, ("¥30", [1100, 620, 49, 26])]),
            "a purchase word beneath": dict(beneath=[*beneath, ("购买", [1100, 450, 60, 26])]),
            "a total not 0 beneath": dict(beneath=[*beneath, ("合计30", [1100, 450, 80, 26])]),
            "a total not 0 in the popup": dict(popup=[*[r for r in popup if r[0] != "合计0"], ("合计30", [604, 506, 80, 31])]),
            "a second total beneath": dict(beneath=[*beneath, ("合计0", [1100, 450, 70, 26])]),
            "a second title beneath": dict(beneath=[*beneath, ("商品详情", [1000, 97, 111, 34])]),
            "a second 确认 beneath": dict(beneath=[*beneath, ("确认", [1100, 600, 72, 40])]),
            "a row just over the panel's edge": dict(popup=[*[r for r in popup if r[0] != "免费"],
                                                            ("免费", [290, 443, 63, 36])]),
        }
        for name, kw in cases.items():
            with self.subTest(case=name):
                self.assertIsNone(self.confirm(**kw))


class ClaimableCardTests(unittest.TestCase):
    """The first claimable card seen on the phone (2026-12-07 05:10, 虹迹赠礼, the runner's stop frame, read with the
    product's nodes): the band read 「免费」 and a low-score glyph at the card's corner, the counter only as the raw
    candidate 「本周限购1/」."""

    TITLE = [1074, 582, 85, 25]
    FREE, GLYPH = ("免费", [1091, 617, 57, 31]), ("天", [1162, 618, 52, 40])
    CUT = ("本周限购1/", [1099, 437, 108, 25])

    def read(self, band=None, limit=None, raw=None, pill=False):
        band = [self.FREE, self.GLYPH] if band is None else band
        raw = [self.CUT] if raw is None else raw

        def recognize(node, override=None):
            if node == shop.CARD_TEXT:
                return result(row(t, b) for t, b in band)
            if node == shop.SOLD_OUT:
                return result([row("已售罄", [1090, 515, 65, 27])] if pill else [])
            if node == shop.WEEKLY_LIMIT:
                found = result(row(t, b) for t, b in (limit or []))
                found.all_results = [SimpleNamespace(text=t, box=list(b), score=1.0) for t, b in [*(limit or []), *raw]]
                return found
            raise AssertionError(node)
        return shop.read_card(recognize, "虹迹赠礼", self.TITLE)

    def test_the_device_reading_is_claimable(self):
        card = self.read()
        self.assertEqual((card.state, card.band, card.limit), ("claimable", "免费", (1, None)))
        self.assertIn("1/?", self.report_line(card))

    def report_line(self, card):
        lines = []
        rt = SimpleNamespace(log=lines.append)
        others = {name: shop.Card(name, "sold_out", "免费", True, (0, 1)) for name in shop.GIFTS}
        shop.report(rt, {**others, "虹迹赠礼": shop.Card("虹迹赠礼", "sold_out", "免费", False, card.limit)})
        return " ".join(lines)

    def test_the_corner_glyph_is_left_out_only_so(self):
        free, glyph = self.FREE, self.GLYPH
        cases = {
            "a digit": [free, ("1", glyph[1])],
            "a price": [free, ("¥", glyph[1])],
            "元": [free, ("元", glyph[1])],
            "钻": [free, ("钻", glyph[1])],
            "two characters": [free, ("天天", glyph[1])],
            "latin": [free, ("x", glyph[1])],
            "overlapping 免费": [free, ("天", [1140, 618, 52, 40])],
            "left of 免费": [("天", [1020, 618, 52, 40]), free],
            "another row": [free, ("天", [1162, 660, 52, 40])],
            "two glyphs": [free, glyph, ("天", [1200, 618, 10, 40])],
            "no 免费": [("免", [1091, 617, 30, 31]), glyph],
            "免费 twice": [free, ("免费", [1162, 618, 52, 40])],
        }
        for name, band in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.read(band=band).state, "not_free")
        self.assertEqual(self.read(band=[free]).state, "claimable")

    def test_the_glyph_only_inside_the_top_buttons_place(self):
        # the same band moved left of 回到顶部 (title, 免费 and glyph shifted 200 px): the glyph is no longer the
        # button's icon, so the band is not free
        def shift(box):
            return [box[0] - 200, *box[1:]]
        title = shift(self.TITLE)

        def recognize(node, override=None):
            if node == shop.CARD_TEXT:
                return result(row(t, shift(b)) for t, b in (self.FREE, self.GLYPH))
            if node == shop.SOLD_OUT:
                return MISS
            if node == shop.WEEKLY_LIMIT:
                found = MISS
                return SimpleNamespace(**vars(found), all_results=[SimpleNamespace(text=self.CUT[0], box=shift(self.CUT[1]))])
            raise AssertionError(node)
        self.assertEqual(shop.read_card(recognize, "虹迹赠礼", title).state, "not_free")

    def test_the_tap_aims_at_the_card_art_clear_of_both_zones(self):
        # run 2's stop frame (05:15:53): the title under 回到顶部's zone and the paid neighbour's 「¥298￥396+」 zone
        title = [1074, 587, 86, 26]
        neighbour = [852, 626, 138, 25]
        recognize = lambda node, override=None: result([row("免费", [1091, 622, 57, 31]), row("¥298￥396+", neighbour)]) \
            if node == shop.PRICE_GUARD else MISS  # noqa: E731
        zones = shop.card_zones(recognize, title)
        self.assertTrue(any(shop._overlaps([*touch_point(title), 1, 1], zone) for zone in zones))  # its middle is not
        point = shop.card_point(title, zones)
        self.assertEqual(point, [1082, 570])
        self.assertTrue(on_card([*point, 1, 1], title))
        for zone in zones:
            self.assertFalse(shop._overlaps([*point, 1, 1], shop._grow(list(zone), shop.CARD_AIM_CLEAR)))
        # outside upstream's card click box nothing is chosen: a title whose whole box is covered
        covered = [*zones, [1000, 500, 300, 200]]
        self.assertIsNone(shop.card_point(title, covered))
        # a price read without the card's own 免费 (it may have missed the neighbour too): no zones, no point
        no_own = lambda node, override=None: result([row("¥298￥396+", neighbour)]) \
            if node == shop.PRICE_GUARD else MISS  # noqa: E731
        self.assertIsNone(shop.card_zones(no_own, title))
        self.assertIsNone(shop.card_aim("虹迹赠礼")(None, no_own, title))
        empty = lambda node, override=None: MISS  # noqa: E731
        self.assertIsNone(shop.card_zones(empty, title))
        # below the list's tap bottom or left of the rail: none
        self.assertIsNone(shop.card_point([1074, 700, 86, 26], []))
        self.assertIsNone(shop.card_point([60, 300, 80, 26], []))

    def test_the_cut_counter(self):
        self.assertEqual(self.read(raw=[("本周限购0/", self.CUT[1])]).state, "sold_out")
        self.assertEqual(self.read(raw=[("本周限购2/", self.CUT[1])]).state, "unknown")  # above the weekly limit
        self.assertEqual(self.read(raw=[]).state, "unknown")
        self.assertEqual(self.read(raw=[self.CUT, ("本周限购1/", [1099, 470, 108, 25])]).state, "unknown")  # twice
        self.assertEqual(self.read(raw=[("本周限购1/9", self.CUT[1])]).state, "unknown")  # not whole: no cut
        self.assertEqual(self.read(raw=[("x本周限购1/", self.CUT[1])]).state, "unknown")
        self.assertEqual(self.read(pill=True).state, "unknown")  # the pill and one left contradict
        # a whole counter read wins over a cut one
        self.assertEqual(self.read(limit=[("本周限购0/1", self.CUT[1])]).limit, (0, 1))


# Game 3.0's 甄选礼包 list at its end, as OCR read it on device session 3e's after-capture (2026-12-01; recorded with
# scripts/android/replay.py, the bottom-left corner left out): the 花露礼包 row (100 and 150 diamonds, 芳馨赠礼 sold out)
# and 支援礼包's one card (星实置业之礼 sold out, a faint large 「x 10000」 behind its pill, read as 「XT0000」), the
# currency counters at the top right, and the back arrow.
S3E_TEXTS = [("芳馨赠礼", [649, 289, 84, 26]), ("已售罄", [658, 239, 65, 27]), ("免费", [668, 324, 48, 30]),
             ("本周限购0/1", [676, 144, 104, 26]), ("5日", [734, 171, 47, 24]),
             ("星实置业之礼", [203, 581, 124, 25]), ("已售罄", [231, 530, 67, 26]), ("XT0000", [231, 546, 114, 35]),
             ("免费", [240, 618, 49, 28]), ("本周限购0/1", [251, 437, 105, 23]), ("5日", [308, 463, 48, 23]),
             ("100", [232, 329, 69, 28]), ("150", [444, 329, 72, 28]), ("6040", [978, 19, 51, 26]),
             ("82900", [1138, 19, 62, 24])]
S3E_BACK = [37, 22, 40, 40]
S3E_TITLE = [96, 28, 56, 30]  # where read_screen read 「商城」 (approximate box; only its text decides)
S3E_TOP_BUTTON = [1163, 613, 61, 49]  # 回到顶部's dark pixels on the same frame


# The card nodes of resource_android/pipeline/android_shop.json, as the recorded-read tests use them (kept equal to
# the pipeline by test_the_title_roi_...; written out so these tests also run from the release's source ZIP, which
# does not ship resource_android/).
S3E_NODES = {
    shop.GIFT_TITLE: {"roi": [150, 60, 1100, 600], "expected": "^(虹迹赠礼|芳馨赠礼|星实置业之礼)$"},
    shop.CARD_TEXT: {"roi": [260, 60, 990, 650], "expected": ".+"},
    shop.SOLD_OUT: {"roi": [260, 60, 990, 650], "expected": "^已售罄$"},
    shop.WEEKLY_LIMIT: {"roi": [260, 60, 990, 650], "expected": "^本周限购\\s*\\d+\\s*/\\s*\\d+$"},
    shop.PRICE_GUARD: {"roi": [0, 0, 1280, 720], "expected": "^\\s*[¥￥]|^[\\d\\s]+$|^免费$|购买"},
}
# The four cards on the frame (x, y, w, h).
S3E_CARDS = ([170, 145, 188, 217], [384, 145, 188, 217], [597, 145, 188, 217], [172, 437, 186, 218])


def s3e_recognize(texts=S3E_TEXTS):
    """The recorded session 3e reads as OCR nodes: a node (its roi, or the override's) returns the recorded texts whose
    box lies wholly inside the roi and that match its expected pattern, as an OCR crop would."""
    nodes = S3E_NODES

    def recognize(node, override=None):
        if node == actions.BACK_ARROW or node == actions.BACK_ARROW_LIT:
            return result([row("", S3E_BACK)])
        if node == actions.PAGE_TITLE:
            return result([row("商城", S3E_TITLE)])
        if node not in nodes:
            return MISS  # the quit dialog, a popup's close mark, the duck, the forbidden words: none on this frame
        roi = (override or {}).get("roi", nodes[node]["roi"])
        expected = (override or {}).get("expected", nodes[node]["expected"])
        return result(row(text, box) for text, box in texts
                      if shop._overlaps(box, roi) and roi[0] <= box[0] and box[0] + box[2] <= roi[0] + roi[2]
                      and roi[1] <= box[1] and box[1] + box[3] <= roi[1] + roi[3] and re.search(expected, text))
    return recognize


class ThreeZeroListTests(unittest.TestCase):
    """The 3.0 gift list on device session 3e's recorded reads (shop.py's 3.0 note)."""

    def test_both_sold_out_cards_of_the_3_0_list_end_are_read(self):
        # 3e stopped with 星实置业之礼 unread: GIFT_TITLE read from x 260, its title starts at x 203; and 2.11's counter
        # window cut off both 3.0 counters (the pills alone said sold out).
        cards = shop.read_gifts(s3e_recognize())
        self.assertEqual(cards, {name: shop.Card(name, "sold_out", "免费", True, (0, 1))
                                 for name in ("芳馨赠礼", "星实置业之礼")})
        old_limit = (-20, -185, 150, 50)
        for name, counter in (("芳馨赠礼", [676, 144, 104, 26]), ("星实置业之礼", [251, 437, 105, 23])):
            title = dict(S3E_TEXTS)[name]
            x, y, w, h = shop._region(title, old_limit)
            self.assertGreater(counter[1] + counter[3], y + h, name)  # 2.11's window: the counter cut off
            region = shop._region(title, shop.LIMIT)
            self.assertTrue(region[1] <= counter[1] and counter[1] + counter[3] <= region[1] + region[3], name)

    def test_the_title_roi_takes_the_3_0_first_column_but_not_the_rail_or_the_uid_corner(self):
        x, y, w, h = S3E_NODES[shop.GIFT_TITLE]["roi"]
        self.assertGreaterEqual(x, shop.RAIL_RIGHT + 17)  # right of the divider (x ~128-145)
        self.assertLessEqual(y + h, 660)  # the bottom-left corner (x < 260, y > 660) may show the UID
        for name in ("芳馨赠礼", "星实置业之礼"):
            bx, by, bw, bh = dict(S3E_TEXTS)[name]
            self.assertTrue(x <= bx and bx + bw <= x + w and y <= by and by + bh <= y + h, name)
        # The faint 「x 10000」 matches none of the card's nodes (and is no price).
        for node in (shop.GIFT_TITLE, shop.SOLD_OUT, shop.WEEKLY_LIMIT, shop.PRICE_GUARD):
            self.assertIsNone(re.search(S3E_NODES[node]["expected"], "XT0000"), node)
        if not (ROOT / "resource_android").is_dir():  # the release source archive does not list it (plan risk 13)
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        pipeline = json.loads((ROOT / "resource_android/pipeline/android_shop.json").read_text(encoding="utf-8"))
        for node, fields in S3E_NODES.items():
            self.assertEqual({key: pipeline[node][key] for key in fields}, fields, node)

    def test_every_3_0_card_band_is_a_no_touch_zone_and_the_top_button_is_covered(self):
        zones = shop.price_zones(s3e_recognize())
        # The price bands of the four cards on the frame (x 170-358, 384-572, 597-785; the bands y ~322-362 and the
        # 星实置业之礼 card's y ~612-652), the 3.0 first column outside LIST included.
        for left, top in ((172, 322), (386, 322), (599, 322), (172, 612)):
            for px in range(left, left + 187, 6):
                for py in range(top, top + 41, 5):
                    self.assertTrue(any(shop._overlaps([px, py, 1, 1], zone) for zone in zones), (px, py))
        x, y, w, h = shop.TOP_BUTTON
        bx, by, bw, bh = S3E_TOP_BUTTON
        self.assertTrue(x <= bx and bx + bw <= x + w and y <= by and by + bh <= y + h)
        self.assertTrue(x <= 1160 and 1225 <= x + w and y <= 610 and 675 <= y + h)  # its whole circle

    def test_a_swipe_on_the_3_0_list_starts_on_blank_background_clear_of_every_band(self):
        # Swipe candidates reach into the 3.0 first column (x 310 and 340 lie within its cards, x 172-358): what keeps
        # a swipe off its cards is the blank start and the price zones, not the grid.
        frame = np.full((720, 1280, 3), BACKGROUND, np.uint8)
        rng = np.random.default_rng(3)
        for x, y, w, h in S3E_CARDS:
            frame[y:y + h, x:x + w] = rng.integers(60, 250, (h, w, 3), dtype=np.uint8)
        recognize = s3e_recognize()
        zones = shop.price_zones(recognize)
        begin, end = shop.choose_swipe(frame, recognize)
        self.assertTrue(shop.blank(frame, begin))
        self.assertFalse(any(shop._overlaps([px, py, 1, 1], zone) for px, py in (begin, end) for zone in zones))
        cx, cy, cw, ch = S3E_CARDS[3]
        for x in (x for x in shop.SWIPE_XS if cx <= x < cx + cw):
            for y in range(cy, cy + ch, 10):
                self.assertFalse(shop.points_clear(frame, recognize, (x, y), (x, y - 100), zones, end_blank=False),
                                 (x, y))

    def test_the_next_run_goes_back_from_the_3_0_shop_by_its_back_arrow(self):
        # The game was left on 甄选礼包 with the list at its end: run's to_hud (single, recovery_arrow_clear) taps the
        # back arrow once, confirmed on a fresh frame, the arrow clear of every price zone and forbidden word.
        recognize = s3e_recognize()
        frames = [np.full((720, 1280, 3), tag, np.uint8) for tag in (1, 2, 3)]
        shown = iter(frames)
        sent = []

        def screen_now(rt):
            frame = next(shown)
            return actions.read_screen(recognize), frame, recognize

        def action(name, target=None, source_frame=None, **fields):
            sent.append((name, target, source_frame))
            return True
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True),
                             TOUCH_KEY_ATTEMPTS=3, action=action)
        with patch.object(pages, "screen_now", side_effect=screen_now), \
                patch.object(pages, "left_page", return_value=("left", frames[2], HUD)):
            self.assertTrue(pages.to_hud(rt, rejected=Mock(side_effect=AssertionError("rejected")), single=True,
                                         accept=shop.recovery_arrow_clear))
        (name, target, source), = sent
        self.assertEqual((name, target), ("Click", S3E_BACK))
        self.assertIs(source, frames[2])  # to_hud's look, the deciding frame, then the confirming frame
        self.assertTrue(shop.arrow_clear(frames[2], recognize))
        self.assertIsNone(pages._forbidden_near(recognize, S3E_BACK))


class TabTests(unittest.TestCase):
    def test_a_recognition_that_could_not_run_is_not_an_absent_tab(self):
        frame = list_frame(0)
        self.assertIsNone(shop.tab_state(frame, lambda node, override=None: None))
        self.assertEqual(shop.tab_state(frame, lambda node, override=None: MISS), "absent")
        found = lambda node, override=None: result([row("甄选礼包", TAB_BOX)])  # noqa: E731
        self.assertEqual(shop.tab_state(frame, found), "selected")
        self.assertEqual(shop.tab_state(list_frame(0, selected=False), found), "unselected")
        # Only a completed recognition without the label lets the sidebar be swiped.
        self.assertEqual(shop.shop_view(SHOP, frame, lambda node, override=None: None), "pending")
        self.assertEqual(shop.shop_view(SHOP, frame, lambda node, override=None: MISS), "absent")
        self.assertEqual(shop.shop_view(*QUIT), "other")
        self.assertEqual(shop.shop_view(*POPUP), "other")
        self.assertEqual(shop.shop_view(*unknown_frame()), "pending")
        for other in (BACK_ONLY, DUCK_ONLY, CHECK_FAILED):
            self.assertEqual(shop.shop_view(*other), "other")
        self.assertEqual(shop.shop_view(Screen("page", {"back": BACK_BOX}, title="奇迹之旅"), frame,
                                        lambda node, override=None: MISS), "other")


class SwipePointTests(unittest.TestCase):
    def test_a_price_band_excludes_the_whole_band_and_the_top_button_is_avoided(self):
        frame = list_frame(0)
        # 「免费」 text centred at x 840: a point 60 px right of the text is on the band, so it is excluded.
        prices = shop.price_zones(lambda node, override=None: result([row("免费", [812, 491, 57, 35])]))
        self.assertFalse(shop.points_clear(frame, None, (1060, 640), (900, 500), prices))
        self.assertTrue(shop.points_clear(frame, None, (1060, 640), (1060, 390), prices))
        self.assertFalse(shop.points_clear(frame, None, (1100, 640), (1100, 390), prices))  # 回到顶部
        # Left of the 2.x list edge too (a red dot on a left tab read as 「8」), the whole band is excluded now
        # (safe-stop until the 3.0 re-survey): only a wider no-touch zone.
        left = shop.price_zones(lambda node, override=None: result([row("8", [16, 222, 12, 16])]))
        self.assertTrue(any(shop._overlaps([22 + shop.BAND_HALF_WIDTH, 230, 1, 1], zone) for zone in left))

    def test_every_price_gets_its_whole_band_whatever_its_x(self):
        # Codex sync review round 1, finding 2: upstream's 3.0 PC grid starts at x 140 (2.x: 270). A price centred at
        # x 235 used to protect only its text; its whole card band (and the margin) is a no-touch zone now.
        zones = shop.price_zones(lambda node, override=None: result([row("¥68", [215, 400, 40, 24])]))
        for x in (235 - shop.BAND_HALF_WIDTH, 235 + shop.BAND_HALF_WIDTH, 235 + shop.BAND_HALF_WIDTH + 30):
            self.assertTrue(any(shop._overlaps([x, 412, 1, 1], zone) for zone in zones), x)
        frame = list_frame(0)
        frame[60:720, 240:1240] = BACKGROUND
        self.assertFalse(shop.points_clear(frame, None, (330, 412), (330, 300), zones))  # on the band, beyond the text
        for centre in (70, 140, 235, 270, 600):  # the band is the same wherever the price is
            band = shop.price_zones(lambda node, override=None, c=centre: result([row("免费", [c - 20, 300, 40, 24])]))
            # Round 2: from BAND_HALF_WIDTH left of the box's left edge to BAND_HALF_WIDTH right of its right edge.
            self.assertEqual(band[0][2], 40 + 2 * shop.BAND_HALF_WIDTH + 2 * shop.MARGIN, centre)

    def test_the_begin_point_must_be_empty_background(self):
        frame = list_frame(0)
        frame[520:700, 950:1120] = (250, 250, 250)  # a card's white panel over the lower empty column
        recognize = lambda node, override=None: MISS  # noqa: E731
        self.assertFalse(shop.blank(frame, (1060, 640)))
        begin, end = shop.choose_swipe(frame, recognize)
        self.assertTrue(shop.blank(frame, begin) and shop.blank(frame, end))
        self.assertFalse(950 - 30 < begin[0] < 1120 + 30 and begin[1] > 520 - shop.BLANK_HALF, begin)  # not on it
        frame[60:720, 240:1240] = BACKGROUND  # an empty list: the lowest begin right of centre, clear of 回到顶部
        self.assertEqual(shop.choose_swipe(frame, recognize), ((1060, 640), (1060, 390)))
        self.assertEqual(shop.choose_swipe(frame, recognize, avoid=(1060, 640)), ((1000, 640), (1000, 390)))
        # Empty background only near the top (device run 1): the stroke must still end inside the list.
        frame[340:720, 240:1240] = (250, 250, 250)  # the begin's 60 px patch fits only at y 310 and above
        begin, end = shop.choose_swipe(frame, recognize)
        self.assertEqual((begin[1], end[1]), (shop.LIST_TOP + shop.SWIPE_DISTANCE, shop.LIST_TOP))
        # Not tall enough for a full stroke: a shorter one, at the same speed.
        frame[330:720, 240:1240] = (250, 250, 250)
        begin, end = shop.choose_swipe(frame, recognize)
        self.assertEqual((begin, end), ((1150, 300), (1150, 100)))
        self.assertEqual(shop.stroke_ms(begin, end), 800)
        frame[160:720, 240:1240] = (250, 250, 250)  # no room even for the shortest stroke
        self.assertIsNone(shop.choose_swipe(frame, recognize))

    def test_an_end_on_empty_background_is_preferred(self):
        # Review round 2: when a stroke with both ends on empty background fits, one is used.
        frame = list_frame(0)
        frame[60:720, 240:1240] = BACKGROUND
        frame[330:450, 300:1240] = (250, 250, 250)  # a row of cards above the empty lower part of the list
        recognize = lambda node, override=None: MISS  # noqa: E731
        self.assertFalse(shop.points_clear(frame, recognize, (1060, 640), (1060, 390), []))
        begin, end = shop.choose_swipe(frame, recognize)
        self.assertEqual(begin[1] - end[1], shop.SWIPE_DISTANCE)
        for point in (begin, end):
            self.assertTrue(shop.blank(frame, point), point)
            self.assertFalse(330 - shop.BLANK_HALF < point[1] < 450 + shop.BLANK_HALF, point)

    def test_the_end_falls_back_to_a_card_only_when_no_blank_stroke_fits(self):
        # Device run 2 (839474c8): cards everywhere above y ~560, empty background only below. The press stays on
        # empty background; the lift may then lie on a card's illustration (still clear of price zones and words).
        frame = list_frame(0)
        frame[60:720, 240:1240] = BACKGROUND
        frame[60:600, 270:1180] = (250, 250, 250)
        recognize = lambda node, override=None: MISS  # noqa: E731
        begin, end = shop.choose_swipe(frame, recognize)
        self.assertEqual((begin, end), ((1060, 640), (1060, 390)))
        self.assertTrue(shop.blank(frame, begin))
        self.assertFalse(shop.blank(frame, end))
        self.assertTrue(shop.points_clear(frame, recognize, begin, end, [], end_blank=False))
        self.assertFalse(shop.points_clear(frame, recognize, begin, end, []))  # a blank-end choice would not hold
        # A price band where the lift would be: that end is never used; the press is never on a card.
        band = lambda node, override=None: result([row("¥98", [1000, 380, 60, 24])]) \
            if node == shop.PRICE_GUARD else MISS  # noqa: E731
        choice = shop.choose_swipe(frame, band)
        self.assertNotEqual(choice[1], (1060, 390))
        self.assertTrue(shop.blank(frame, choice[0]))
        frame[60:720, 270:1180] = (250, 250, 250)  # no empty background for the press at all
        self.assertIsNone(shop.choose_swipe(frame, recognize))

    def test_low_begins_are_tried_when_the_empty_strip_is_below_the_band_margin(self):
        # The client run of 4a4be7cc: a row's price band margin reaches y ~645, empty background only below it.
        frame = list_frame(0)
        frame[60:720, 240:1240] = BACKGROUND
        frame[60:615, 270:1180] = (250, 250, 250)
        band = [row("¥198", [1010, 572, 120, 24])]
        recognize = lambda node, override=None: result(band) if node == shop.PRICE_GUARD else MISS  # noqa: E731
        begin, end = shop.choose_swipe(frame, recognize)
        self.assertIn(begin[1], shop.SWIPE_LOW_BEGIN_YS)
        self.assertTrue(shop.blank(frame, begin))
        self.assertLessEqual(begin[1] + shop.BLANK_HALF, shop.LIST[1] + shop.LIST[3])  # its patch inside the list
        self.assertTrue(shop.points_clear(frame, recognize, begin, end, end_blank=False))

    def test_a_merged_price_box_keeps_its_full_extent(self):
        # OCR reading four prices of a row as one box: the whole box is excluded, not only ~290 px around its centre.
        zones = shop.price_zones(lambda node, override=None: result([row("¥3 ¥6 ¥12 ¥30", [300, 270, 860, 26])]))
        for x in (300, 600, 1100, 1159):
            self.assertTrue(any(shop._overlaps([x, 283, 1, 1], zone) for zone in zones), x)
        single = shop.price_zones(lambda node, override=None: result([row("¥30", [1050, 270, 60, 26])]))
        self.assertTrue(any(shop._overlaps([1080 - shop.BAND_HALF_WIDTH, 283, 1, 1], zone) for zone in single))

    def test_a_merged_price_box_protects_the_whole_band_of_its_outer_cards(self):
        # Codex sync review round 2, finding 2: 「100」 centred at x 235 and 「200」 one card to its right, read as one
        # box. Separately, the first card's band (and margin) starts at x 90; banded from the merged box's centre it
        # started at x 185. Now each card whose price lies inside the box is covered whole, whichever card it is.
        merged = shop.price_zones(lambda node, override=None: result([row("100 200", [225, 340, 240, 20])]))
        separate = shop.price_zones(lambda node, override=None: result([row("100", [225, 340, 20, 20]),
                                                                        row("200", [445, 340, 20, 20])]))
        for x in (235 - shop.BAND_HALF_WIDTH - shop.MARGIN, 129, 455 + shop.BAND_HALF_WIDTH + shop.MARGIN - 1):
            self.assertTrue(any(shop._overlaps([x, 350, 1, 1], zone) for zone in separate), x)
            self.assertTrue(any(shop._overlaps([x, 350, 1, 1], zone) for zone in merged), x)
        self.assertTrue(any(shop._overlaps(TAB_BOX, zone) for zone in merged))  # the 甄选礼包 label

    def test_a_failed_check_offers_no_swipe(self):
        self.assertIsNone(shop.choose_swipe(list_frame(0), lambda node, override=None: None))


class SwipeOnPageTests(unittest.TestCase):
    def rt(self, frames):
        sent = []
        rt = SimpleNamespace(TOUCH_KEY_ATTEMPTS=3, _frame_still_valid=Mock(return_value=True),
                             pause=Mock(return_value=True), sent=sent,
                             action=lambda name, **fields: sent.append((name, fields)) or True)
        return rt, patch.object(pages, "screen_now", side_effect=frames)

    def frame(self, words=(), screen=SHOP, tag=0):
        image = np.full((720, 1280, 3), tag, np.uint8)
        return screen, image, lambda node, override=None: result(words) if node == pages.FORBIDDEN else MISS

    def test_the_swipe_is_sent_on_the_confirming_frame_through_the_touch_path(self):
        deciding, confirming = self.frame(tag=1), self.frame(tag=2)
        rt, frames = self.rt([deciding, confirming])
        with frames:
            self.assertTrue(pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000,
                                                accept=lambda frame, recognize: True))
        (name, fields), = rt.sent
        self.assertEqual(name, "Swipe")
        self.assertEqual((fields["begin"], fields["end"], fields["duration"]), ([1070, 640], [1070, 390], 1000))
        self.assertIs(fields["source_frame"], confirming[1])

    def test_a_forbidden_word_near_either_point_refuses_on_either_frame(self):
        near_end = [row("¥6", [1050, 370, 40, 27])]
        for frames in ([self.frame(near_end)], [self.frame(), self.frame(near_end)]):
            rt, patched = self.rt(frames)
            with patched, self.assertRaises(pages.GuardRefusal):
                pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000,
                                    accept=lambda frame, recognize: True)
            self.assertEqual(rt.sent, [])

    def test_the_page_and_accept_must_hold_on_both_frames(self):
        rt, patched = self.rt([self.frame(screen=HUD)])
        with patched, self.assertRaises(pages.PageMismatch):
            pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000, accept=lambda f, r: True)
        rt, patched = self.rt([self.frame(tag=1)])
        with patched, self.assertRaises(pages.PageMismatch):
            pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000, accept=lambda f, r: False)
        # accept fails on the confirming frame: not decided again; that frame goes back with the refusal.
        frames = [self.frame(tag=1), self.frame(tag=2), self.frame(tag=1), self.frame(tag=1)]
        rt, patched = self.rt(frames)
        with patched, self.assertRaises(pages.SwipeMismatch) as raised:
            pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000,
                                accept=lambda frame, recognize: frame[0, 0, 0] == 1)
        self.assertEqual(raised.exception.frame[0, 0, 0], 2)
        self.assertIsInstance(raised.exception, pages.FrameMismatch)  # the run's FrameMismatch path saves it too
        self.assertEqual(rt.sent, [])
        # Another page on the confirming frame: the same.
        rt, patched = self.rt([self.frame(tag=1), self.frame(screen=HUD, tag=3)])
        with patched, self.assertRaises(pages.SwipeMismatch) as raised:
            pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000, accept=lambda f, r: True)
        self.assertEqual(raised.exception.frame[0, 0, 0], 3)
        self.assertEqual(rt.sent, [])

    def test_each_recognition_runs_once_per_swipe_frame(self):
        # Device session 3e: two list swipes expired before sending. The guard's OCR serves both points, and what the
        # caller's accept reads twice is read once; every check still runs on each frame.
        calls = []

        def counted(tag):
            def recognize(node, override=None):
                calls.append((tag, node, json.dumps(override, sort_keys=True) if override else None))
                return MISS
            return recognize
        frames = [(SHOP, np.full((720, 1280, 3), tag, np.uint8), counted(tag)) for tag in (1, 2)]
        rt, patched = self.rt(frames)

        def accept(frame, recognize):
            for _ in range(2):
                recognize(shop.GIFTS_TAB)
                recognize(shop.CARD_TEXT, {"roi": [1, 2, 3, 4]})
            recognize(shop.CARD_TEXT, {"roi": [5, 6, 7, 8]})
            return True
        with patched:
            self.assertTrue(pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000, accept=accept))
        for tag in (1, 2):
            made = [call[1:] for call in calls if call[0] == tag]
            self.assertEqual(len(made), len(set(made)), made)
            self.assertEqual(sorted(made, key=str), sorted([
                (pages.FORBIDDEN, None), (shop.GIFTS_TAB, None), (shop.CARD_TEXT, '{"roi": [1, 2, 3, 4]}'),
                (shop.CARD_TEXT, '{"roi": [5, 6, 7, 8]}')], key=str))
        self.assertEqual(len(rt.sent), 1)

    def test_a_guard_that_could_not_run_still_refuses_with_the_shared_read(self):
        unread = (SHOP, np.full((720, 1280, 3), 2, np.uint8),
                  lambda node, override=None: None if node == pages.FORBIDDEN else MISS)
        for frames in ([unread], [self.frame(tag=1), unread]):
            rt, patched = self.rt(frames)
            with patched, self.assertRaises(pages.GuardRefusal) as raised:
                pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000, accept=lambda f, r: True)
            self.assertIs(raised.exception.frame, frames[-1][1])
            self.assertEqual(rt.sent, [])

    def test_only_the_shop_s_swipes_take_the_longer_deadline_and_the_confirming_side_is_recorded(self):
        self.assertEqual(actions.CONFIRM_DEADLINE_S, 1.8)  # taps and every other swipe: unchanged
        self.assertGreater(actions.SWIPE_CONFIRM_DEADLINE_S, actions.CONFIRM_DEADLINE_S)
        self.assertLessEqual(actions.SWIPE_CONFIRM_DEADLINE_S, 2.5)
        # A caller that does not opt in (e.g. 兑换码's list swipe, redeem.open_modal) keeps CONFIRM_DEADLINE_S.
        for deadline, kwargs in ((actions.CONFIRM_DEADLINE_S, {}),
                                 (actions.SWIPE_CONFIRM_DEADLINE_S, {"deadline": actions.SWIPE_CONFIRM_DEADLINE_S})):
            rt, patched = self.rt([self.frame(tag=1), self.frame(tag=2)])
            with patched, patch("time.monotonic", return_value=100.0), patch("android.runtime.record") as record:
                self.assertTrue(pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000,
                                                    accept=lambda f, r: True, **kwargs))
            (_name, fields), = rt.sent
            self.assertAlmostEqual(fields["_not_after"], 100.0 + deadline)
            (name, seconds), = [c.args for c in record.call_args_list]
            self.assertEqual(name, "confirm.swipe")
            self.assertGreaterEqual(seconds, 0)
        # The shop's list and column swipes (shop.swipe) opt in: their accept checks the start pixels on both frames.
        with patch.object(pages, "swipe_on_page", return_value=True) as swipe:
            self.assertTrue(shop.swipe(SimpleNamespace(), (1060, 640), (1060, 390), 1000, lambda f, r: True))
        self.assertEqual(swipe.call_args.kwargs["deadline"], actions.SWIPE_CONFIRM_DEADLINE_S)
        # A tap's confirmation keeps CONFIRM_DEADLINE_S.
        taps = []
        tap_rt = SimpleNamespace(TOUCH_KEY_ATTEMPTS=3, _frame_still_valid=Mock(return_value=True),
                                 pause=Mock(return_value=True),
                                 action=lambda name, **fields: taps.append(fields) or True)
        page = (Screen("page", {"back": BACK_BOX}, title="邮件"), np.zeros((720, 1280, 3), np.uint8),
                lambda node, override=None: result([row("", BACK_BOX)]) if node == actions.BACK_ARROW else MISS)
        with patch.object(pages, "screen_now", side_effect=[page, page]), patch("time.monotonic", return_value=100.0):
            self.assertTrue(pages.tap_on_page(tap_rt, "邮件", actions.BACK_ARROW, retry=False))
        (fields,) = taps
        self.assertAlmostEqual(fields["_not_after"], 100.0 + actions.CONFIRM_DEADLINE_S)

    def test_a_focus_change_at_dispatch_is_decided_again(self):
        from android.session import ForegroundChanged
        frames = [self.frame(tag=1), self.frame(tag=2), self.frame(tag=3), self.frame(tag=4)]
        rt, patched = self.rt(frames)
        calls = []

        def action(name, **fields):
            calls.append(fields["source_frame"][0, 0, 0])
            if len(calls) == 1:
                raise ForegroundChanged("lost")
            return True
        rt.action = action
        with patched:
            self.assertTrue(pages.swipe_on_page(rt, "商城", (1070, 640), (1070, 390), duration=1000,
                                                accept=lambda f, r: True))
        self.assertEqual(calls, [2, 4])


class ResourceTests(unittest.TestCase):
    def test_nodes_tier_and_guard_words(self):
        task = overlay_task("MaaNikki_Android_WeeklyFreeGifts")
        self.assertEqual(task["controller"], ["nikki_android"])  # the old list's "experimental"
        note = task["description"]
        # The claim ran on the phone once (2026-12-07, all three gifts): the note says so and that another screen stops.
        self.assertTrue(note.startswith("领取虹迹赠礼、芳馨赠礼、星实置业之礼"), note)
        for words in ("合计0", "2026-12-07 三个礼包都真的领到了", "会停下", "不点任何价格或购买按钮"):
            self.assertIn(words, note)
        self.assertTrue(task["label"].endswith("（预览）"))  # verified only after device runs
        if not (ROOT / "resource_android").is_dir():  # the release source archive does not list it (plan risk 13)
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        nodes = json.loads((ROOT / "resource_android/pipeline/android_shop.json").read_text(encoding="utf-8"))
        self.assertEqual(set(nodes), {shop.GIFTS_TAB, shop.GIFT_TITLE, shop.CARD_TEXT, shop.SOLD_OUT,
                                      shop.WEEKLY_LIMIT, shop.PRICE_GUARD, shop.COLUMN_TEXT, shop.DETAIL_TEXT})
        self.assertLessEqual(sum(nodes[shop.COLUMN_TEXT]["roi"][1::2]), 655)  # above the corner that may show the UID
        title = re.compile(nodes[shop.GIFT_TITLE]["expected"])
        for name in shop.GIFTS:
            self.assertTrue(title.search(name))
        for text in ("虹迹赠礼·一", "斑斓虹染礼包·二", "芳馨", "星实置业之礼包"):
            self.assertFalse(title.search(text), text)
        price = re.compile(nodes[shop.PRICE_GUARD]["expected"])
        for text in ("¥6", "￥396¥298", "¥61¥6", "8060", "18560", "100", "免费", "购买", "4365"):
            self.assertTrue(price.search(text), text)
        for text in ("本周限购0/1", "剩余限购1/1", "虹迹赠礼", "x80", "X10000", "-25%", "4日", "甄选礼包", "UID 123456789"):
            self.assertFalse(price.search(text), text)
        limit = re.compile(nodes[shop.WEEKLY_LIMIT]["expected"])
        self.assertTrue(limit.search("本周限购0/1") and limit.search("本周限购 10/10"))
        self.assertFalse(limit.search("剩余限购1/1"))
        forbidden = re.compile(json.loads((ROOT / "resource_android/pipeline/android_mailbox.json")
                                          .read_text(encoding="utf-8"))[pages.FORBIDDEN]["expected"])
        for text in ("¥6", "￥124￥45", "购买", "星石获取", "共鸣商店"):
            self.assertTrue(forbidden.search(text), text)
        for text in ("甄选礼包", "免费", "已售罄", "本周限购0/1", "购物车", "商城"):
            self.assertFalse(forbidden.search(text), text)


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
from android import actions, pages, shop, touch_point

fixtures = repo / "scripts/fixtures/android"
crop = lambda name: cv2.imread(str(fixtures / name))
# UID-free crops of the survey frames (c3-shop-*), put back where they were on a flat list background.
title, selected, unselected, tabs = (crop(n) for n in ("shop_title.png", "shop_tab_selected.png",
                                                       "shop_tab_unselected.png", "shop_tabs_forbidden.png"))
stop_list = crop("shop_run1_stop_list.jpg")  # device run 1's stop frame, x 250-1240, y 60-420 (no UID)
fangxin, xingshi, hongji, currency, paid = (crop(f"shop_card_{n}.png") for n in
                                            ("fangxin", "xingshi", "hongji", "currency", "paid"))
# An unseen claimable card, made up: 虹迹赠礼 without its 已售罄 pill and with a counter of 「本周限购10/10」.
claimable = hongji.copy()
claimable[0:34, 70:212] = currency[0:34, 70:212]
claimable[100:142, 55:160] = currency[100:142, 55:160]

def compose(tab, cards):
    frame = np.full((720, 1280, 3), (193, 226, 238), np.uint8)
    frame[0:60, :] = (120, 170, 200)
    # The 2.11 tab crop shifted left by 74 px: its label (x 82-177 in the crop) in the 3.0 rail, x 8-103.
    for image, x, y in [(title, 0, 0), (tab[:, 74:], 0, 315), (tabs, 60, 465), *cards]:
        frame[y:y + image.shape[0], x:x + image.shape[1]] = image
    return frame

frames = {
    "list end": compose(selected, [(fangxin, 733, 118), (xingshi, 270, 430)]),
    "hongji row": compose(selected, [(hongji, 733, 285), (currency, 270, 285), (paid, 962, 180)]),
    "claimable": compose(selected, [(claimable, 733, 285), (currency, 270, 285)]),
    "tab unselected": compose(unselected, []),
    "run 1 stop": compose(selected, [(stop_list, 250, 60)]),
    # A full row of cards above empty list (as c3-shop-gifts-00/-02, where a 250 px stroke from the empty part
    # ended inside a paid card): the stroke must end on the empty part too.
    "card row": compose(selected, [(currency, x, 180) for x in (270, 500, 733, 962)]),
    # Device run 2's stop (839474c8): two full rows of cards, a third row with one card, empty background only at
    # x ~500-1230 below y ~575. No stroke with both ends blank fits; the lift falls back to a card.
    "two full rows": compose(selected, [(currency, x, y) for x in (270, 500, 733, 962) for y in (65, 320)]
                             + [(currency[:145], 270, 575)]),
    # The client run's stop (4a4be7cc): the same layout ~40 px lower; empty background only below y ~615.
    "two full rows lower": compose(selected, [(currency, x, y) for x in (270, 500, 733, 962) for y in (105, 365)]
                                   + [(currency[:95], 270, 625)]),
}
frames["run 1 stop"][420:720, 250:1240] = 250  # below the crop: white card panels, not background
current, results = {}, {}

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-weekly-test"
    def screencap(self): return current["frame"]
    def refuse(self, *args): return False
    start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = refuse
    click_key = input_text = key_down = key_up = refuse

class Judge(CustomAction):
    def run(self, context, argv):
        image = context.tasker.controller.post_screencap().wait().get()
        def recognize(node, override=None):
            return context.run_recognition(node, image, {node: override} if override else None)
        screen = actions.read_screen(recognize)
        out = {"kind": screen.kind, "title": screen.title, "tab": shop.tab_state(image, recognize)}
        box = shop.gifts_tab(recognize)
        out["tab_tap"] = touch_point(box) if box else None
        out["tab_refused"] = pages._forbidden_near(recognize, box) if box else None
        if screen.kind == "page":
            out["back_refused"] = pages._forbidden_near(recognize, screen.targets["back"])
            zones = shop.price_zones(recognize)
            out["back_in_price_zone"] = any(shop._overlaps(screen.targets["back"], z) for z in zones)
        out["cards"] = {n: [c.state, c.band, c.sold_out_pill, list(c.limit) if c.limit else None]
                        for n, c in shop.read_gifts(recognize).items()}
        choice = shop.choose_swipe(image, recognize)
        out["swipe"] = choice and [list(choice[0]), list(choice[1]),
                                   [pages._forbidden_near(recognize, [*p, 1, 1]) for p in choice]]
        out["prices"] = [t for t, _b in shop._rows(recognize(shop.PRICE_GUARD))]
        out["forbidden"] = [t for t, _b in shop._rows(recognize(pages.FORBIDDEN))]
        # Right beside the ¥ band of the paid card (text at x 1009-1132, y 236-260): refused by the guard.
        out["beside_paid_band"] = pages._forbidden_near(recognize, [1070, 290, 1, 1])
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
for name, frame in frames.items():
    current.update(name=name, frame=frame)
    tasker.post_task("Judge", entry).wait()
print(json.dumps(results, ensure_ascii=False))
"""


FRAMEWORK_CHECK_30 = r"""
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
from android import actions, pages, shop

fixtures = repo / "scripts/fixtures/android"
crop = lambda name: cv2.imread(str(fixtures / name))
# UID-free crops of device session 2's frames (game 3.0, 2026-12-01): the shop's top-left with the whole left column
# (x 0-200, y 0-650), the loading picture (x 260-1280, y 0-655, the menu panel's UID place blacked out) and the HUD's
# top strip ~0.6 s after the 商城 shortcut tap (dimmed), each on a black frame.
def compose(image, x, y):
    frame = np.zeros((720, 1280, 3), np.uint8)
    frame[y:y + image.shape[0], x:x + image.shape[1]] = image
    return frame

frames = {"shop": compose(crop("shop_column_30.png"), 0, 0), "loading": compose(crop("shop_loading_30.jpg"), 260, 0),
          "dimmed": compose(crop("hud_dimmed_top_30.jpg"), 0, 0)}
current, results = {}, {}

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-weekly-test-30"
    def screencap(self): return current["frame"]
    def refuse(self, *args): return False
    start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = refuse
    click_key = input_text = key_down = key_up = refuse

class Judge(CustomAction):
    def run(self, context, argv):
        image = context.tasker.controller.post_screencap().wait().get()
        def recognize(node, override=None):
            return context.run_recognition(node, image, {node: override} if override else None)
        screen = actions.read_screen(recognize)
        out = {"kind": screen.kind, "title": screen.title, "view": shop.shop_view(screen, image, recognize),
               "nothing": pages.nothing_recognised(screen, recognize), "fading": pages.fading(screen, recognize),
               "duck": actions._hit(recognize(actions.HUD_DUCK))}
        if screen.kind == "page":
            texts = shop.column_texts(recognize)
            labels = [box for text, box in texts if shop.rail_label(text, box)]
            out["texts"], out["labels"] = len(texts), [box[1] for box in labels]
            out["exact"], out["column_state"] = pages.is_exactly(screen, "商城"), shop.column_state(image, recognize)
            # The same column with its labels unread: no rail evidence, no gap.
            out["gaps_unread"] = shop.column_gaps(image, [(t, b) for t, b in texts if not shop.rail_label(t, b)])
            out["gaps"] = shop.column_gaps(image, texts)
            choice = shop.choose_column_swipe(image, recognize)
            out["choice"] = choice and [list(point) for point in choice]
            if choice:
                out["clear"] = shop.column_points_clear(image, recognize, *choice)
                out["guard"] = [pages._forbidden_near(recognize, [*point, 1, 1]) for point in choice]
            out["on_labels"] = [shop.gap_clear(image, (shop.COLUMN_X, y + h // 2), texts) for _x, y, _w, h in labels]
            out["on_dots"] = [shop.gap_clear(image, (133, y - 2), texts) for _x, y, _w, _h in labels if y > 150]
            out["on_divider"] = [shop.gap_clear(image, (142, y), texts) for y in (185, 269, 360, 452, 541)]
            out["passing"] = [y for y in range(95, 660) if shop.gap_clear(image, (shop.COLUMN_X, y), texts)]
            out["selected_look"] = shop.tab_look(image, [6, 111, 102, 27])  # 周年盛惠, the selected tab
            out["unselected_looks"] = [shop.tab_look(image, box) for box in labels if box[1] > 150]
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
for name, frame in frames.items():
    current.update(name=name, frame=frame)
    tasker.post_task("Judge", entry).wait()
print(json.dumps(results, ensure_ascii=False))
"""


@unittest.skipUnless((ROOT / "maafw").exists(), "needs the MaaFramework runtime in ./maafw")
class Framework30Tests(unittest.TestCase):
    """The real nodes and OCR on UID-free crops of game 3.0's device session 2 (in a fresh interpreter)."""

    def test_the_loading_screen_the_dimmed_hud_and_the_column_strokes(self):
        if not (ROOT / "resource_android").is_dir():
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        env = {**os.environ, "MAAFW_BINARY_PATH": str(ROOT / "maafw")}
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import framework_state  # noqa: E402
        completed = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", "-c",
                                    FRAMEWORK_CHECK_30 + framework_state.CHILD, str(ROOT)],
                                   capture_output=True, text=True, encoding="utf-8", timeout=300, env=env,
                                   cwd=tempfile.gettempdir())
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
        outcome = json.loads(completed.stdout.strip().splitlines()[-1])
        state = framework_state.describe(completed.stderr)
        loading, dimmed, page = outcome["loading"], outcome["dimmed"], outcome["shop"]
        # The loading picture: nothing at all recognised, so only waited through (LOADING_WAIT), never decided on.
        self.assertEqual((loading["kind"], loading["view"], loading["nothing"]), ("unknown", "pending", True),
                         state)
        # The dimmed HUD: positively a HUD fading (the duck, not lit), waited through only within OPENING_FADE.
        self.assertEqual((dimmed["kind"], dimmed["view"], dimmed["fading"], dimmed["duck"]),
                         ("unknown", "other", True, True), state)
        self.assertEqual((page["kind"], page["title"], page["view"]), ("page", "商城", "absent"), state)
        self.assertEqual(page["labels"], [111, 204, 295, 386, 476, 567])  # the six rail labels (not 2ND)
        self.assertEqual((page["exact"], page["column_state"]), (True, "absent"))
        self.assertEqual(page["gaps_unread"], [])
        self.assertEqual(page["gaps"], [541, 360, 269])
        self.assertEqual(page["choice"], [[shop.COLUMN_X, 541], [shop.COLUMN_X, 360]])
        self.assertEqual((page["clear"], page["guard"]), (True, [None, None]))
        self.assertFalse(any(page["on_labels"] + page["on_dots"] + page["on_divider"]))
        self.assertEqual((len(page["on_labels"]), len(page["on_dots"]), len(page["on_divider"])), (6, 5, 5))
        self.assertTrue(all(any(abs(y - gap) <= 8 for gap in page["gaps"]) for y in page["passing"]),
                        page["passing"])
        self.assertTrue(page["selected_look"])
        self.assertFalse(any(page["unselected_looks"]))

@unittest.skipUnless((ROOT / "maafw").exists(), "needs the MaaFramework runtime in ./maafw")
class FrameworkTests(unittest.TestCase):
    """The real nodes and OCR, both layers loaded, on frames composed from UID-free crops of the saved 商城 frames
    (in a fresh interpreter, as in test_android_monthly.py)."""

    def test_the_gift_cards_tab_swipe_points_and_guards(self):
        if not (ROOT / "resource_android").is_dir():
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        env = {**os.environ, "MAAFW_BINARY_PATH": str(ROOT / "maafw")}
        # -X utf8: the child prints Chinese text, and -I ignores PYTHONUTF8 (Windows consoles default to cp1252).
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import framework_state  # noqa: E402
        completed = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", "-c",
                                    FRAMEWORK_CHECK + framework_state.CHILD, str(ROOT)],
                                   capture_output=True, text=True, encoding="utf-8", timeout=300, env=env,
                                   cwd=tempfile.gettempdir())
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
        outcome = json.loads(completed.stdout.strip().splitlines()[-1])
        state = framework_state.describe(completed.stderr)
        self.assertEqual({name: (value["kind"], value["title"]) for name, value in outcome.items()},
                         {name: ("page", "商城") for name in outcome}, state)
        self.assertEqual({name: value["cards"] for name, value in outcome.items()}, {
            "list end": {"芳馨赠礼": ["sold_out", "免费", True, [0, 1]],
                         "星实置业之礼": ["sold_out", "免费", True, [0, 1]]},
            "hongji row": {"虹迹赠礼": ["sold_out", "免费", True, [0, 1]]},
            "claimable": {"虹迹赠礼": ["claimable", "免费", False, [10, 10]]},
            "tab unselected": {}, "run 1 stop": {}, "card row": {}, "two full rows": {},
            "two full rows lower": {}})
        self.assertEqual({name: value["tab"] for name, value in outcome.items()},
                         {"list end": "selected", "hongji row": "selected", "claimable": "selected",
                          "tab unselected": "unselected", "run 1 stop": "selected", "card row": "selected",
                          "two full rows": "selected", "two full rows lower": "selected"})
        for value in outcome.values():
            x, y = value["tab_tap"]
            self.assertLessEqual(max(abs(x - 55), abs(y - 348)), 6)  # 2.11's (129,348), shifted into the rail
            self.assertIsNone(value["tab_refused"])
            self.assertIsNone(value["back_refused"])
            self.assertFalse(value["back_in_price_zone"])
            self.assertIn("星石获取", value["forbidden"])
            self.assertIn("共鸣商店", value["forbidden"])
        for name in ("list end", "hongji row", "claimable", "run 1 stop"):
            begin, end, refused = outcome[name]["swipe"]
            self.assertEqual(refused, [None, None])
            self.assertEqual(begin[1] - end[1], shop.SWIPE_DISTANCE)
        row = outcome["hongji row"]
        self.assertTrue({"8060", "免费", "￥396¥298"} <= set(row["prices"]) or {"8060", "免费", "¥396¥298"}
                        <= set(row["prices"]), row["prices"])
        self.assertTrue(any("¥" in text or "￥" in text for text in row["forbidden"]), row["forbidden"])
        self.assertIsNotNone(row["beside_paid_band"])
        self.assertEqual(outcome["list end"]["swipe"][0], [1060, 640])
        # Run 1 stopped here: the only empty background is above the 颂愿感悟之礼 header (x ~500-1180, y ~80-355).
        begin, end, _refused = outcome["run 1 stop"]["swipe"]
        self.assertTrue(500 <= begin[0] <= 1180 and 310 <= begin[1] <= 360, begin)
        self.assertGreaterEqual(end[1], shop.LIST_TOP)
        self.assertIn("¥", "".join(outcome["run 1 stop"]["forbidden"]) + "".join(outcome["run 1 stop"]["prices"]))
        # Below the row of cards (y 180-430): both ends on the empty part, so a shorter stroke.
        begin, end, refused = outcome["card row"]["swipe"]
        self.assertEqual(refused, [None, None])
        self.assertGreaterEqual(end[1], 430 + shop.BLANK_HALF)
        self.assertLess(begin[1] - end[1], shop.SWIPE_DISTANCE)
        begin, end, refused = outcome["two full rows"]["swipe"]
        self.assertEqual(refused, [None, None])
        self.assertTrue(500 <= begin[0] <= 1230 and begin[1] >= 575 + shop.BLANK_HALF, begin)
        self.assertLess(end[1], 575)  # on a card: the fallback
        begin, end, refused = outcome["two full rows lower"]["swipe"]
        self.assertEqual(refused, [None, None])
        self.assertTrue(500 <= begin[0] <= 1230 and begin[1] >= 615 + shop.BLANK_HALF, begin)
        self.assertIn(begin[1], shop.SWIPE_LOW_BEGIN_YS)


if __name__ == "__main__":
    unittest.main()
