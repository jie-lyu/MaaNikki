"""Android 每月五抽兑换's way in (agent/android/exchange.py, shop.open_tab with shop.RESONANCE_TAB) and the
orchestrator's narrow exception to the 共鸣 danger word (pages.resonance_shop_row): python scripts/test_android_exchange.py

Offline, scripted frames only (no recognition)."""
from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone
import itertools
import json
import os
import tempfile
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

import numpy as np  # noqa: E402

from android import actions, exchange, mailbox, pages, shop  # noqa: E402
from android.actions import Screen  # noqa: E402
from android_test_support import weekly  # noqa: E402
from android_test_support.weekly import MISS, SHOP, result, row  # noqa: E402

# The 3.0 left column as the weekly tests script it, with 共鸣商店 one row below 甄选礼包 (its place on the phone has
# not been seen yet).
LABELS = weekly.COLUMN_LABELS + ("共鸣商店",)
RESONANCE = "共鸣商店"


def label_box(offset):
    top = weekly.column_top(LABELS.index(RESONANCE), offset)
    return [8, top, 100, 26] if 95 <= top and top + 26 <= 655 else None


# The 静谧水滴兑换 grid as the survey showed it (name tops 242 + 237 per row, columns 213 apart from x 370), with
# 启示水晶 placed below the first screen (not seen on the phone yet).
GRID_CARDS = (("共鸣水晶", 0, 0, "40100", "-60%"), ("噗灵×2000", 1, 0, "4", None), ("纯真丝线×10", 2, 0, "4", None),
              ("闪亮泡泡×10", 3, 0, "4", None), ("万象星实×1250", 0, 1, "8", None), ("璨光棱镜", 1, 1, "16", None),
              ("流辉棱镜", 2, 1, "8", None), ("虹彩棱镜", 3, 1, "4", None), ("噗灵×500", 1, 2, "4", None),
              ("纯真丝线×5", 2, 2, "4", None), ("流辉棱镜", 1, 3, "8", None), ("闪亮泡泡×5", 2, 3, "4", None),
              ("启示水晶", 0, 3, "20", None))
SURGE_CARDS = (("启示水晶", 0, 0, "20", None), ("共鸣水晶", 1, 0, "20", None), ("慢慢恢复花露", 3, 0, "15", None),
               ("缓速花露", 1, 1, "10", None))
QUIET_LABEL, SURGE_LABEL = [156, 247, 114, 23], [161, 153, 107, 23]


def card_rows(cards, offset, sold=None):
    """``[(text, box)]`` of every card part wholly in the grid at list ``offset``, and the price boxes with whether
    each is greyed. ``sold``: name -> what is left (0: 「已售罄」 read over it, as on the device at 04:13)."""
    rows, prices = [], []
    sold = sold or {}
    for name, col, line, price, badge in cards:
        x, y = 370 + 213 * col, 242 + 237 * line - offset
        left = sold.get(name, 5)
        parts = [(name, [x, y, 85, 26]), (f"本月限购{left}/5", [x + 30, y - 143, 104, 21]),
                 (price, [x + 6, y + 38, 86, 27])]
        if badge:
            parts.append((badge, [x - 65, y + 17, 56, 38]))
        if left == 0:
            parts.append(("已售罄", [x + 10, y - 51, 67, 26]))
        if all(exchange._in_grid(box) for _text, box in parts):
            rows += parts
            prices.append((parts[2][1], left == 0))
    return rows, prices


# The 共鸣水晶 商品详情 as the device read it (2026-12-10 03:58:09, count 1); {total} is the struck total and the total.
DETAIL_ROWS = (("-60%", [248, 422, 57, 42]), ("共鸣水晶", [329, 395, 100, 29]), ("40100", [329, 446, 109, 31]),
               ("本月限购5/5", [374, 161, 118, 24]), ("22日", [429, 187, 64, 24]), ("共鸣水晶", [517, 156, 125, 33]),
               ("已拥有184", [520, 461, 89, 23]), ("可用于常驻共鸣。", [530, 217, 131, 18]), ("商品详情", [581, 96, 112, 33]),
               ("合计", [742, 506, 84, 30]), ("确认", [789, 546, 71, 40]), ("{total}", [828, 506, 81, 28]))
BLUE, PINK = (230, 150, 150), (170, 156, 229)


TOP_BOX = [1174, 620, 40, 40]  # where exchange_top.png matched on the 04:20 frame


class ResonanceGame(weekly.Game):
    """The scripted 商城 (game 3.0's column), the 共鸣商店 label read by RESONANCE_TAB and, as the shared forbidden
    words read it, as its own row (``own_row``: the text and place FORBIDDEN reads for it; None: not read there);
    ``forbidden`` rows besides. After the label's tap the shop shows 共鸣商店 selected (violet)."""

    def __init__(self, *, own_row=(RESONANCE, (0, 0, 0, 0)), selected_at_start=False, cards=GRID_CARDS,
                 look=None, icons="blue", grid_end=800, count=1, after_max=5, detail=None, detail_icons=BLUE,
                 max_mark=True, lands="sold", scrolled=0, top_sticks=False, top_check=True, flip=False, **kwargs):
        super().__init__(opening="column", column_step=182, column_end=800, **kwargs)
        self.own_row, self.resonance_taps = own_row, 0
        self.selected = selected_at_start
        self.cards, self.look, self.icons, self.grid, self.grid_end = cards, look, icons, 0, grid_end
        self.quiet_taps, self.card_taps, self.grid_swipes = 0, [], 0
        # the 商品详情: the count shown, the count after >|, a change to its rows, its icons' colour, >| matched
        self.count, self.after_max, self.detail, self.detail_icons, self.max_mark = count, after_max, detail, \
            detail_icons, max_mark
        self.recorded, self.root = None, None
        # after the 确认: "sold" (the layer, then the card 已售罄), "nolayer" (the list back at once, sold), "same"
        # (the layer, then the card as before), "unseen" (an unrecognised screen)
        self.lands, self.sold, self.dismissals = lands, {}, 0
        # the list as an earlier visit left it (``scrolled`` px down: 「回到顶部」 shown); whether that button's tap
        # leaves it there (``top_sticks``); whether the button's check can run (``top_check``)
        self.grid, self.top_sticks, self.top_check = scrolled, top_sticks, top_check
        # ``flip``: right after the button is first seen the page shows 澎湃浪花兑换 selected, the button still there
        self.flip = flip

    def detail_rows(self):
        rows = [(text.format(total=f"{100 * self.count}{40 * self.count}"), list(box)) for text, box in DETAIL_ROWS]
        if self.count == 5:  # as the device read them at count 5 (04:10:32): the digits' box starts inside 「合计」's
            moved = {"合计": [734, 504, 88, 33], "500200": [820, 506, 96, 28]}
            rows = [(text, moved.get(text, box)) for text, box in rows] + [("5", [438, 521, 15, 22])]
        return self.detail(rows) if self.detail else rows

    def detail_frame(self):
        frame = np.full((720, 1280, 3), 60, np.uint8)
        frame[446:477, 336:356] = self.detail_icons  # the price's icon
        frame[506:536, 804:824] = self.detail_icons  # the total's icon
        return frame

    def detail_recognize(self, node, override=None):
        rows = self.detail_rows()
        if node == shop.DETAIL_TEXT:
            found = result(row(text, box) for text, box in rows)
            found.all_results = [row(text, box) for text, box in rows]
            return found
        if node == exchange.COUNT:
            return result([row(str(self.count), [395, 515, 100, 40])])
        if node == exchange.MAX_MARK:
            return result([row("", list(exchange.MAX_BOX))]) if self.max_mark else MISS
        if node == pages.FORBIDDEN:
            return result(row(text, box) for text, box in rows if "共鸣" in text)
        return MISS

    def tab(self):
        """Which sub-tab shows: "surge" right after 共鸣商店 opens, "quiet" after its tap (``look`` overrides)."""
        return self.look or ("quiet" if self.where == "quiet" else "surge")

    def page_cards(self):
        return card_rows(self.cards if self.tab() == "quiet" else SURGE_CARDS, self.grid if self.tab() == "quiet"
                         else 0, self.sold)

    def page_frame(self):
        frame = weekly.column_frame(self.column, selected=RESONANCE)
        frame[:, 145:] = 180
        lit, dim = 205, 170
        if self.tab() == "quiet":
            frame[195:276, 155:290] = lit
            frame[148:180, 158:273] = 185
        elif self.tab() == "surge":
            frame[148:180, 158:273] = lit
            frame[195:276, 162:290] = dim
        frame[85:655, 1170:1215] = 230
        rows, prices = self.page_cards()
        for text, box in rows:
            if text in [c[0] for c in GRID_CARDS + SURGE_CARDS]:
                x, y, w, h = box
                frame[y:y + h, x:x + w] = 50
        for (x, y, w, h), grey in prices:
            colour = (150, 150, 150) if grey else (230, 150, 150) if self.icons == "blue" else (170, 156, 229)
            frame[y - 4:y + h + 4, x - 40:x - 4] = colour  # left of the digits (as 「4」 on the survey frame)
        return frame

    def resonance_box(self):
        return label_box(self.column) if self.where in ("column", "resonance", "quiet") else None

    def recognize(self, node, override=None):
        if node == shop.RESONANCE_TAB:
            box = self.resonance_box()
            return result([row(RESONANCE, box)]) if box else MISS
        if node == pages.FORBIDDEN:
            rows = list(self.forbidden)
            box = self.resonance_box()
            if box and self.own_row is not None:
                text, delta = self.own_row
                rows.append(row(text, [b + d for b, d in zip(box, delta)]))
            if self.where in ("resonance", "quiet"):
                rows += [row(text, box) for text, box in self.page_cards()[0] if "共鸣" in text]
            return result(rows)
        if self.where in ("resonance", "quiet"):
            if node == exchange.QUIET_TAB:
                return result([row("静谧水滴兑换", QUIET_LABEL)])
            if node == exchange.SURGE_TAB:
                return result([row("澎湃浪花兑换", SURGE_LABEL)])
            if node == shop.CARD_TEXT:
                return result(row(text, box) for text, box in self.page_cards()[0])
            if node == exchange.TOP_MARK:
                if not self.top_check:
                    return None
                if self.flip and self.grid > 0:
                    self.look = "surge"
                    return result([row("", list(TOP_BOX))])
                return result([row("", list(TOP_BOX))]) if self.tab() == "quiet" and self.grid > 0 else MISS
            if node == exchange.CARD_NAME:
                wanted = (override or {}).get("expected", "")
                return result(row(text, box) for text, box in self.page_cards()[0]
                              if text in exchange.ITEMS and f"^{text}$" == wanted)
        if node == shop.GIFTS_TAB and self.where == "resonance":
            box = self.column_tab()
            return result([row("甄选礼包", box)]) if box else MISS
        return super().recognize(node, override)

    def screen_now(self, rt):
        if self.screens.get(len(self.touches) + self.shortcuts):
            return self.screens[len(self.touches) + self.shortcuts].pop(0)
        if self.where in ("resonance", "quiet"):
            return SHOP, self.page_frame(), self.recognize
        if self.where == "detail":
            return Screen("unknown", reason="认不出当前画面"), self.detail_frame(), self.detail_recognize
        if self.where == "after":
            return weekly.unknown_frame()
        if self.where == "layer":
            title = result([row("恭喜获得", [570, 165, 136, 42])])
            near = result([row("前往", [560, 680, 80, 30])]) if self.lands == "text" else MISS

            def layer(node, override=None):
                if node in (mailbox.LAYER_TITLE, mailbox.LAYER_HINT):
                    return title
                return near if node == actions.PAGE_TITLE and override else MISS
            return Screen("unknown", reason="认不出当前画面"), weekly.LAYER_FRAME.copy(), layer
        if self.where == "column":
            selected = RESONANCE if self.selected else None
            return SHOP, weekly.column_frame(self.column, selected=selected), self.recognize
        return super().screen_now(rt)

    def action(self, name, source_frame=None, **fields):
        if name == "Click" and self.where == "detail":
            target = list(fields.get("target"))[:2]
            fields.pop("_not_after")
            if target == list(exchange.MAX_POINT):
                self.touches.append("max")
                self.count = self.after_max
                return True
            assert target == [824, 566], target  # 「确认」's centre as read
            self.touches.append("confirm")
            self.recorded = pending(self.root)
            name = self.card_taps[-1]
            if self.lands in ("sold", "nolayer", "text"):
                self.sold[name] = 0
            self.where = {"sold": "layer", "same": "layer", "text": "layer", "nolayer": "quiet",
                          "unseen": "after"}[self.lands]
            return True
        if name == "Click" and self.where == "layer":
            from android import redeem
            assert list(fields.get("target"))[:2] == list(redeem.DISMISS_POINT), fields.get("target")
            fields.pop("_not_after")
            self.touches.append("dismiss")
            self.where = "quiet"
            return True
        if name == "Click" and self.where == "column" and fields.get("target") == self.resonance_box():
            fields.pop("_not_after")
            self.touches.append("resonance")
            self.resonance_taps += 1
            self.where = "resonance"
            return True
        if self.where in ("resonance", "quiet"):
            target = fields.get("target")
            if name == "Swipe":
                fields.pop("_not_after")
                assert fields["begin"][0] == exchange.GRID_SWIPE_X and self.where == "quiet"
                self.touches.append(("swipe", tuple(fields["begin"]), tuple(fields["end"]), fields["duration"]))
                self.grid_swipes += 1
                self.grid = min(self.grid_end, self.grid + 200)
                return True
            if target is not None and list(target) == TOP_BOX:
                fields.pop("_not_after")
                assert self.grid > 0, "「回到顶部」 is tapped only where it shows"
                self.touches.append("top")
                if not self.top_sticks:
                    self.grid = 0
                return True
            if target == QUIET_LABEL:
                fields.pop("_not_after")
                self.touches.append("quiet")
                self.quiet_taps += 1
                self.where = "quiet"
                return True
            names = {tuple(box): text for text, box in self.page_cards()[0] if text in exchange.ITEMS}
            if target is not None and tuple(target) in names:
                fields.pop("_not_after")
                assert self.tab() == "quiet", "a card is opened only on 静谧水滴兑换"
                self.touches.append("card")
                self.card_taps.append(names[tuple(target)])
                self.where = "detail"
                return True
        return super().action(name, source_frame, **fields)


def pending(root):
    files = list(Path(root).rglob(exchange.PENDING_NAME)) if root else []
    return set(json.loads(files[0].read_text(encoding="utf-8"))["pending"]) if files else set()


def write_pending(root, names, sent_at):
    from android import account
    path = account.record_path(root, weekly.ACCOUNT_KEY, exchange.PENDING_NAME)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema_version": 1, "scope": "android_game_account", "account": weekly.ACCOUNT_KEY,
                                "pending": {name: {"sent_at": sent_at} for name in names}}), encoding="utf-8")


def play(game, spend=False, root=None, keys=(), sent_at=None):
    if root is None:
        with tempfile.TemporaryDirectory() as tmp:
            return play(game, spend, Path(tmp), keys, sent_at)
    if keys:
        write_pending(root, keys, sent_at or datetime.now(timezone.utc).isoformat(timespec="seconds"))
    game.root = root
    from android import account
    told = account.Binding(weekly.ACCOUNT_KEY, np.zeros((1, 1, 3), np.uint8))
    rt = SimpleNamespace(stopped=False, logs=[], key=Mock(side_effect=AssertionError("no named action")),
                         _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True),
                         diagnostic=Mock(), TOUCH_KEY_ATTEMPTS=3, action=game.action)
    rt.log = rt.logs.append
    game.rt = rt
    captured = []

    def capture():
        _screen, frame, recognize = game.screen_now(rt)
        captured.append((frame, recognize))
        return frame
    rt._fresh_device_frame = capture
    rt._recognizer_on = lambda frame: next(recognize for shown, recognize in reversed(captured) if shown is frame)
    with patch.object(weekly, "COLUMN_LABELS", LABELS), patch.object(shop, "tell_account", return_value=told), \
            patch.object(pages, "screen_now", side_effect=game.screen_now), \
            patch.object(actions, "plan_tap", side_effect=weekly.plan_shortcut), \
            patch.object(actions, "confirm_shortcut", side_effect=weekly.confirm_shortcut), \
            patch.object(shop, "keep_frame"), \
            patch.object(exchange.options, "switch_on", side_effect=lambda rt, node: spend), \
            patch.object(exchange, "data_root", return_value=root), \
            patch.object(exchange.claim_records, "sent_inputs", side_effect=lambda: len(game.touches) + game.shortcuts), \
            patch.object(exchange, "end_run") as ended, \
            patch.object(account.Binding, "valid", return_value=True), \
            patch("time.monotonic", side_effect=itertools.count(0, .25).__next__):
        outcome = exchange.run(rt)
        rt.ended = ended.call_count
        rt.left = pending(root)
    return outcome, rt


def stops(rt):
    return [c for c in rt.diagnostic.call_args_list if c.args[0].startswith("android_exchange_stop_")]


class WayInTests(unittest.TestCase):
    def test_the_column_is_swiped_to_the_label_which_is_tapped_once_then_the_unfitted_page_stops(self):
        game = ResonanceGame()
        ok, rt = play(game)
        self.assertTrue(ok, rt.logs)
        self.assertEqual(game.resonance_taps, 1)
        self.assertGreaterEqual(game.column_swipes, 1)
        self.assertTrue(any("每月五抽兑换：第 1 次滑动商城左栏" in line for line in rt.logs), rt.logs)

    def test_the_label_own_row_read_a_few_px_off_still_passes(self):
        game = ResonanceGame(own_row=(RESONANCE, (3, -2, -1, 1)))
        play(game)
        self.assertEqual(game.resonance_taps, 1)

    def test_another_gacha_word_by_the_label_refuses_the_tap(self):
        # 共鸣 read as its own row 30 px under the label once the label is in reach: still a danger word
        class Near(ResonanceGame):
            def recognize(self, node, override=None):
                found = super().recognize(node, override)
                box = self.resonance_box()
                if node == pages.FORBIDDEN and box and shop.tab_reachable(box):
                    rows = list(found.filtered_results) + [row("共鸣", [box[0], box[1] + 30, 60, 24])]
                    return result(rows)
                return found
        game = Near()
        ok, rt = play(game)
        self.assertFalse(ok)
        self.assertEqual(game.resonance_taps, 0)
        self.assertEqual(len(stops(rt)), 1)

    def test_a_merged_or_misplaced_own_row_refuses_the_tap(self):
        for own_row in (("共鸣商店SHOP", (0, 0, 0, 0)), ("前往共鸣商店", (0, 0, 0, 0)), (RESONANCE, (12, 0, 0, 0)),
                        (RESONANCE, (0, 20, 0, 0))):
            with self.subTest(own_row=own_row):
                game = ResonanceGame(own_row=own_row)
                ok, _rt = play(game)
                self.assertFalse(ok)
                self.assertEqual(game.resonance_taps, 0)

    def test_the_gifts_task_gets_no_exception(self):
        # the weekly gifts' tab tap passes no allowance: a 共鸣商店 row by 甄选礼包 still refuses it
        game = weekly.Game(forbidden=[row("共鸣商店", [8, 370, 100, 26])])  # 35 px under TAB_BOX
        ok, rt = weekly.play(game)
        self.assertFalse(ok)
        self.assertNotIn("tab", game.touches)


class QuietPageTests(unittest.TestCase):
    def setUp(self):  # the swipe code runs with a bound above upstream's 0 (test_by_default_the_list_is_not_swiped)
        bound = patch.object(exchange, "MAX_GRID_SWIPES", 4)
        bound.start()
        self.addCleanup(bound.stop)

    def test_by_default_the_list_is_not_swiped_and_an_unseen_crystal_is_reported_as_not_seen(self):
        with patch.object(exchange, "MAX_GRID_SWIPES", 0):
            game = ResonanceGame()
            ok, rt = play(game)
        self.assertTrue(ok, rt.logs)
        self.assertEqual(game.grid_swipes, 0)
        self.assertIn("每月五抽兑换：这一页没有看到「启示水晶」，没有兑换（本月已兑换完的卡片会移到列表后面，可能已经兑换完）。",
                      rt.logs)
        self.assertTrue(any("「共鸣水晶」本月还能兑换 5 个" in line for line in rt.logs), rt.logs)
        # The screen read is kept as a local record of where the list stood.
        unseen = [c for c in rt.diagnostic.call_args_list if c.args[0] == exchange.UNSEEN_STAGE]
        self.assertEqual(len(unseen), 1)
        self.assertIn("启示水晶", unseen[0].args[1])
        self.assertIsNotNone(unseen[0].kwargs["image"])

    def test_a_list_left_scrolled_is_returned_to_its_top_by_its_own_button_first(self):
        # Risk 396 (04:22): the list kept the position an earlier fling left it in, and the first screen read had
        # neither crystal. 「回到顶部」 shown: one tap on it, then the list read from its top.
        with patch.object(exchange, "MAX_GRID_SWIPES", 0):
            game = ResonanceGame(scrolled=400)
            ok, rt = play(game)
        self.assertTrue(ok, rt.logs)
        self.assertEqual(game.touches.count("top"), 1)
        self.assertEqual(game.touches.index("top"), game.touches.index("quiet") + 1)
        self.assertIn("每月五抽兑换：卡片列表停在上次的位置，点了一次「回到顶部」。", rt.logs)
        self.assertTrue(any("「共鸣水晶」本月还能兑换 5 个" in line for line in rt.logs), rt.logs)
        # At the top already: no such tap.
        with patch.object(exchange, "MAX_GRID_SWIPES", 0):
            game = ResonanceGame()
            ok, rt = play(game)
        self.assertTrue(ok, rt.logs)
        self.assertNotIn("top", game.touches)

    def test_a_list_still_scrolled_after_the_button_or_an_unchecked_button_stops(self):
        game = ResonanceGame(scrolled=400, top_sticks=True)
        ok, rt = play(game, spend=True)
        self.assertFalse(ok)
        self.assertEqual(game.touches[-1], "top")
        self.assertEqual(game.card_taps, [])
        self.assertTrue(any("点了「回到顶部」以后列表仍然不在顶部" in line for line in rt.logs), rt.logs)
        self.assertEqual(len(stops(rt)), 1)
        for scrolled in (0, 400):
            with self.subTest(scrolled=scrolled):
                game = ResonanceGame(scrolled=scrolled, top_check=False)
                ok, rt = play(game, spend=True)
                self.assertFalse(ok)
                self.assertNotIn("top", game.touches)
                self.assertEqual(game.card_taps, [])
                self.assertTrue(any("检查不了卡片列表是不是在顶部" in line for line in rt.logs), rt.logs)

    def test_the_top_button_is_tapped_only_on_frames_of_the_quiet_tab(self):
        game = ResonanceGame(scrolled=400, flip=True)
        ok, rt = play(game, spend=True)
        self.assertFalse(ok)
        self.assertNotIn("top", game.touches)
        self.assertEqual(game.card_taps, [])

    def test_a_forbidden_word_by_the_top_button_refuses_its_tap(self):
        game = ResonanceGame(scrolled=400, forbidden=[row("购买", [1160, 585, 60, 24])])
        ok, rt = play(game, spend=True)
        self.assertFalse(ok)
        self.assertNotIn("top", game.touches)
        self.assertEqual(game.card_taps, [])

    def test_switch_off_reads_both_crystals_swiping_the_list_and_leaves(self):
        game = ResonanceGame()
        ok, rt = play(game)
        self.assertTrue(ok, rt.logs)
        self.assertEqual(game.quiet_taps, 1)
        self.assertEqual(game.card_taps, [])
        self.assertGreaterEqual(game.grid_swipes, 1)
        self.assertEqual(game.touches[-1], "back")
        self.assertTrue(any("「共鸣水晶」本月还能兑换 5 个（本月限购 5/5），每个 40 静谧水滴" in line for line in rt.logs), rt.logs)
        self.assertTrue(any("「启示水晶」本月还能兑换 5 个（本月限购 5/5），每个 20 静谧水滴" in line for line in rt.logs), rt.logs)

    def test_a_crystal_never_found_is_reported_at_the_list_end(self):
        game = ResonanceGame(cards=GRID_CARDS[:-1], grid_end=600)
        ok, rt = play(game)
        self.assertTrue(ok, rt.logs)
        self.assertTrue(any("没有看到「启示水晶」" in line for line in rt.logs), rt.logs)

    def test_switch_on_exchanges_at_the_maximum_once_closes_the_layer_sees_it_sold_out_and_leaves(self):
        game = ResonanceGame()
        ok, rt = play(game, spend=True)
        self.assertTrue(ok, rt.logs)
        self.assertEqual(game.card_taps, ["共鸣水晶"])
        self.assertEqual([t for t in game.touches if t in ("card", "max", "confirm", "dismiss", "back")],
                         ["card", "max", "confirm", "dismiss", "back"])
        self.assertEqual(game.recorded, {"共鸣水晶"})  # written before the 确认
        self.assertEqual(rt.left, set())  # cleared once the card read sold out
        self.assertEqual(stops(rt), [])
        self.assertEqual(rt.ended, 0)
        self.assertIn("每月五抽兑换：用 200 静谧水滴兑换了 5 个「共鸣水晶」（点了一次「确认」，关掉了「恭喜获得」，回到列表看到它已售罄）。",
                      rt.logs)
        self.assertNotIn("max", game.touches[game.touches.index("confirm"):])

    def test_the_list_back_without_a_layer_counts_too(self):
        game = ResonanceGame(lands="nolayer")
        ok, rt = play(game, spend=True)
        self.assertTrue(ok, rt.logs)
        self.assertNotIn("dismiss", game.touches)
        self.assertEqual(rt.left, set())

    def test_a_card_neither_sold_out_nor_lower_or_an_unseen_screen_keeps_the_record_and_stops(self):
        for lands in ("same", "unseen", "text"):  # text: something read by the layer's blank point (no dismiss)
            with self.subTest(lands=lands):
                game = ResonanceGame(lands=lands)
                ok, rt = play(game, spend=True)
                self.assertFalse(ok)
                self.assertEqual(rt.left, {"共鸣水晶"})
                self.assertGreaterEqual(rt.ended, 1)
                self.assertNotEqual(game.touches[-1], "back")
                self.assertGreaterEqual(len(stops(rt)), 1)
                self.assertIn("兑换记录留着", rt.logs[-1])

    def test_a_sold_out_card_is_read_and_the_page_still_counts_as_quiet(self):
        game = ResonanceGame()
        game.sold = {"共鸣水晶": 0}
        ok, rt = play(game, spend=True)
        self.assertTrue(ok, rt.logs)
        self.assertNotIn("共鸣水晶", game.card_taps)
        self.assertIn("每月五抽兑换：「共鸣水晶」本月已兑换完（本月限购 0/5）。", rt.logs)

    def test_a_sold_mark_without_a_zero_limit_or_the_reverse_reads_unknown(self):
        card = exchange.Card("共鸣水晶", (370, 242, 85, 26), (0, 5), 40, False, False)
        self.assertEqual(card.state, "unknown")
        self.assertEqual(exchange.Card("共鸣水晶", (370, 242, 85, 26), (3, 5), 40, True, True).state, "unknown")
        self.assertEqual(exchange.Card("共鸣水晶", (370, 242, 85, 26), (0, 5), None, False, True).state, "sold_out")

    def test_a_count_already_at_the_limit_left_is_confirmed_without_the_max_tap(self):
        game = ResonanceGame(count=5)
        play(game, spend=True)
        self.assertNotIn("max", game.touches)
        self.assertIn("confirm", game.touches)

    def test_a_crystal_recorded_this_month_is_not_opened_again(self):
        game = ResonanceGame()
        ok, rt = play(game, spend=True, keys=("共鸣水晶",))
        self.assertNotIn("共鸣水晶", game.card_taps)
        self.assertNotIn("confirm", game.touches)
        self.assertTrue(any("这个月已经点过一次「共鸣水晶」的「确认」" in line for line in rt.logs), rt.logs)

    def test_a_record_of_an_earlier_month_is_cleared(self):
        game = ResonanceGame()
        old = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat(timespec="seconds")
        ok, rt = play(game, spend=True, keys=("共鸣水晶",), sent_at=old)
        self.assertIn("confirm", game.touches)
        self.assertEqual(rt.left, set())

    def test_a_detail_that_does_not_read_as_the_card_is_never_confirmed(self):
        def replace(old, new):
            return lambda rows: [(new, box) if text == old else (text, box) for text, box in rows]

        def add(text, box):
            return lambda rows: [*rows, (text, box)]
        cases = {
            "the price disagrees with the card": {"detail": replace("40100", "50100")},
            "the limit disagrees with the card": {"detail": replace("本月限购5/5", "本月限购4/5")},
            "another name": {"detail": lambda rows: [("启示水晶" if t == "共鸣水晶" and b[0] > 480 else t, b)
                                                     for t, b in rows]},
            "a 澎湃浪花 word in the dialog": {"detail": add("澎湃浪花", [600, 300, 80, 24])},
            "a diamond price": {"detail": add("钻石", [600, 300, 60, 24])},
            "pink icons": {"detail_icons": PINK},
            "no 确认 at its place": {"detail": lambda rows: [(t, [b[0], b[1] + 40, b[2], b[3]] if t == "确认" else b)
                                                           for t, b in rows]},
            "a second 合计": {"detail": add("合计", [742, 560, 84, 30])},
        }
        for name, kwargs in cases.items():
            with self.subTest(case=name):
                game = ResonanceGame(**kwargs)
                ok, rt = play(game, spend=True)
                self.assertFalse(ok)
                self.assertEqual(game.card_taps, ["共鸣水晶"])
                self.assertNotIn("max", game.touches)
                self.assertNotIn("confirm", game.touches)
                self.assertEqual(rt.left, set())
                self.assertEqual(rt.ended, 0)

    def test_a_count_or_total_after_max_that_is_not_the_limit_left_times_the_price_is_never_confirmed(self):
        cases = {
            "the count stops at 4": {"after_max": 4},
            "a total that is not count x price": {"detail": lambda rows: [
                ("500240" if t == "500200" else t, b) for t, b in rows]},
        }
        for name, kwargs in cases.items():
            with self.subTest(case=name):
                game = ResonanceGame(**kwargs)
                ok, rt = play(game, spend=True)
                self.assertFalse(ok)
                self.assertIn("max", game.touches)
                self.assertNotIn("confirm", game.touches)
                self.assertEqual(rt.left, set())

    def test_the_flows_own_count_and_total_check_stops_before_the_record(self):
        """Defence in depth (lead 126's audit): the (count, total) check after the detail settles is unreachable with
        the real reader (wait_detail waits for the count left, detail_text refuses a total other than count x price;
        the cases above stop there), so the settled detail is patched to carry a total 40 too high while the tap
        frames read the true one. The check stops with its own reason; no record, no 确认."""
        real = exchange.wait_detail

        def off_by_one_price(*args, **kwargs):
            detail = real(*args, **kwargs)
            return detail and dataclasses.replace(detail, total=detail.total + 40)
        game = ResonanceGame()
        with patch.object(exchange, "wait_detail", side_effect=off_by_one_price):
            ok, rt = play(game, spend=True)
        self.assertFalse(ok)
        self.assertNotIn("confirm", game.touches)
        self.assertEqual(rt.left, set())
        self.assertTrue(any("「共鸣水晶」的数量或合计不对，没有确认" in line for line in rt.logs), rt.logs)

    def test_no_confirm_within_the_margin_before_the_month_changes(self):
        """SPEND_MARGIN_MINUTES (lead 126's audit: no test reached it): five minutes before the game month changes
        (04:00 at UTC+8 on the 1st) the detail is read and left, nothing confirmed, nothing recorded; an hour earlier
        the same game confirms."""
        for moment, confirms in (("2026-12-31T19:55:00+00:00", False), ("2026-12-31T18:55:00+00:00", True)):
            with self.subTest(moment=moment):
                game = ResonanceGame()
                with patch.object(exchange, "now", return_value=datetime.fromisoformat(moment)):
                    ok, rt = play(game, spend=True)
                self.assertEqual("confirm" in game.touches, confirms)
                if not confirms:
                    self.assertFalse(ok)
                    self.assertEqual(rt.left, set())
                    self.assertTrue(any("离这个月的限购刷新不到十分钟" in line for line in rt.logs), rt.logs)

    def test_no_confirm_when_the_margin_is_reached_between_the_record_and_the_tap_frames(self):
        """Risk 727 (lead 128, review claim 31): the margin holds at the check before the record (19:49 UTC, eleven
        minutes before 04:00 at UTC+8 on the 1st) and is reached once the record is written (19:55: a stall before the
        tap frames). Each tap frame checks it again, as realm's commit does: nothing confirmed, the record taken
        back."""
        before, stalled = (datetime.fromisoformat(f"2026-12-31T19:{m}:00+00:00") for m in ("49", "55"))
        for held in (0, 1):  # reached before the deciding frame, or between the deciding and the confirming frame
            with self.subTest(held=held):
                game, asked = ResonanceGame(), []

                def clock(game=game, asked=asked, held=held):
                    if not pending(game.root):
                        return before
                    asked.append(1)
                    return before if len(asked) <= held else stalled
                with patch.object(exchange, "now", side_effect=clock):
                    ok, rt = play(game, spend=True)
                self.assertFalse(ok)
                self.assertIn("max", game.touches)  # the stepper is no spend: still tapped before the record
                self.assertNotIn("confirm", game.touches)
                self.assertEqual(rt.left, set())

    def test_no_max_mark_in_place_sends_nothing_on_the_dialog(self):
        game = ResonanceGame(max_mark=False)
        ok, rt = play(game, spend=True)
        self.assertFalse(ok)
        self.assertNotIn("max", game.touches)
        self.assertNotIn("confirm", game.touches)

    def test_read_total(self):
        self.assertEqual(exchange.read_total("10040", "60"), 40)
        self.assertEqual(exchange.read_total("500200", "60"), 200)
        self.assertIsNone(exchange.read_total("40100", "60"))
        self.assertEqual(exchange.read_total("200", None), 200)

    def test_nothing_is_tapped_past_the_tab_unless_quiet_is_positively_selected(self):
        for look in ("surge", "unreadable"):
            with self.subTest(look=look):
                class Stuck(ResonanceGame):
                    def tab(self):
                        return "surge" if self.where == "resonance" or look == "surge" else "none"
                game = Stuck()
                ok, rt = play(game, spend=True)
                self.assertFalse(ok)
                self.assertEqual(game.card_taps, [])
                self.assertEqual(game.grid_swipes, 0)

    def test_a_pink_currency_or_a_price_that_disagrees_with_its_badge_opens_nothing(self):
        # pink icons: the page never counts as 静谧水滴兑换 (quiet_grid), so it stops before reading any card
        for name, kwargs, why in (("pink icons", {"icons": "pink"}, "没有停在预期的地方"),
                                  ("bad split", {"cards": (("共鸣水晶", 0, 0, "50100", "-60%"),) + GRID_CARDS[1:]},
                                   "读不全")):
            with self.subTest(case=name):
                game = ResonanceGame(**kwargs)
                ok, rt = play(game, spend=True)
                self.assertFalse(ok)
                self.assertEqual(game.card_taps, [])
                self.assertEqual(game.grid_swipes, 0)
                self.assertIn(why, rt.logs[-1])

    def test_read_price(self):
        self.assertEqual(exchange.read_price("40100", "60"), 40)
        self.assertEqual(exchange.read_price("4", None), 4)
        self.assertIsNone(exchange.read_price("50100", "60"))
        self.assertIsNone(exchange.read_price("40", "60"))
        self.assertIsNone(exchange.read_price("4O", None))
        self.assertEqual(exchange.read_price("20", None), 20)


class DetailTextTests(unittest.TestCase):
    """detail_text on one scripted frame of the 共鸣水晶 dialog (the rows as the device read them)."""
    card = exchange.Card("共鸣水晶", (370, 242, 85, 26), (5, 5), 40, True)
    screen = Screen("unknown", reason="认不出当前画面")

    def read(self, **kwargs):
        game = ResonanceGame(**kwargs)
        return exchange.detail_text(self.screen, game.detail_recognize, self.card)

    def test_the_device_reading_reads(self):
        detail = self.read()
        self.assertEqual((detail.count, detail.total, detail.confirm), (1, 40, (789, 546, 71, 40)))

    def test_a_total_that_is_not_count_times_price_does_not_read(self):
        self.assertIsNone(self.read(detail=lambda rows: [("10050" if t == "10040" else t, b) for t, b in rows]))
        self.assertIsNone(self.read(count=2, detail=lambda rows: [("10040" if t == "20080" else t, b) for t, b in rows]))
        self.assertIsNotNone(self.read(count=2))  # 「20080」: 200 struck, 80 = 2 x 40

    def test_a_confirm_off_its_place_does_not_read(self):
        self.assertIsNone(self.read(detail=lambda rows: [(t, [b[0] + 20, b[1], b[2], b[3]] if t == "确认" else b)
                                                         for t, b in rows]))


class ExceptionTests(unittest.TestCase):
    page = Screen("page", {"back": [37, 22, 40, 40]}, title="商城")
    box = [8, 386, 100, 26]

    def test_only_the_label_itself_on_the_exact_shop_page_in_the_rail(self):
        good = (self.page, "共鸣商店", self.box, self.box)
        self.assertTrue(pages.resonance_shop_row(*good))
        self.assertTrue(pages.resonance_shop_row(self.page, "共 鸣 商 店", self.box, self.box))
        for name, args in (
                ("prefixed page", (Screen("page", {}, title="商城共鸣"), "共鸣商店", self.box, self.box)),
                ("another page", (Screen("page", {}, title="共鸣"), "共鸣商店", self.box, self.box)),
                ("the HUD", (Screen("hud", {}), "共鸣商店", self.box, self.box)),
                ("merged text", (self.page, "共鸣商店 SHOP", self.box, self.box)),
                ("only 共鸣", (self.page, "共鸣", self.box, self.box)),
                ("right of the rail", (self.page, "共鸣商店", [40, 386, 100, 26], [40, 386, 100, 26])),
                ("left of the frame", (self.page, "共鸣商店", [-2, 386, 100, 26], [-2, 386, 100, 26])),
                ("not the target", (self.page, "共鸣商店", self.box, [8, 420, 100, 26])),
                ("no box", (self.page, "共鸣商店", None, self.box)),
                ("no target", (self.page, "共鸣商店", self.box, None))):
            with self.subTest(case=name):
                self.assertFalse(pages.resonance_shop_row(*args))

    def test_the_forbidden_check_lets_through_only_the_allowed_row(self):
        rows = [row("共鸣商店", self.box), row("共鸣", [8, 430, 60, 24])]
        recognize = lambda node, override=None: result(rows) if node == pages.FORBIDDEN else MISS  # noqa: E731
        allowed = lambda text, found: pages.resonance_shop_row(self.page, text, found, self.box)  # noqa: E731
        self.assertEqual(pages._forbidden_near(recognize, self.box, allowed), "共鸣")
        rows.pop()
        self.assertIsNone(pages._forbidden_near(recognize, self.box, allowed))
        self.assertEqual(pages._forbidden_near(recognize, self.box), "共鸣商店")  # no allowance: refused as before
        failed = lambda node, override=None: None  # noqa: E731
        self.assertIsNotNone(pages._forbidden_near(failed, self.box, allowed))  # a check that could not run refuses

    def test_the_crystal_card_exception_only_for_its_own_name_in_the_card_area(self):
        box = [370, 242, 85, 26]
        self.assertTrue(pages.crystal_card_row(self.page, "共鸣水晶", box, box))
        for name, args in (("prefixed page", (Screen("page", {}, title="商城共鸣"), "共鸣水晶", box, box)),
                           ("merged", (self.page, "共鸣水晶×5", box, box)), ("the shop label", (self.page, "共鸣商店", box, box)),
                           ("left of the cards", (self.page, "共鸣水晶", [290, 242, 85, 26], [290, 242, 85, 26])),
                           ("right of the cards", (self.page, "共鸣水晶", [1100, 242, 85, 26], [1100, 242, 85, 26])),
                           ("not the target", (self.page, "共鸣水晶", box, [583, 242, 85, 26]))):
            with self.subTest(case=name):
                self.assertFalse(pages.crystal_card_row(*args))
        self.assertFalse(pages.resonance_shop_row(self.page, "共鸣水晶", [8, 386, 100, 26], [8, 386, 100, 26]))

    def test_the_allowance_never_goes_with_an_aimed_point(self):
        rt = SimpleNamespace(TOUCH_KEY_ATTEMPTS=1, stopped=False)
        frame = np.zeros((720, 1280, 3), np.uint8)
        recognize = lambda node, override=None: result([row("共鸣商店", self.box)])  # noqa: E731
        with patch.object(pages, "screen_now", return_value=(self.page, frame, recognize)):
            with self.assertRaises(ValueError):
                pages.tap_on_page(rt, "商城", shop.RESONANCE_TAB, exact=True, aim=lambda f, r, b: b[:2],
                                  allowed_row=pages.resonance_shop_row)

class DuplicateUncheckedTests(unittest.TestCase):
    """Risk 726 (lead 128, review claim 30): the 商品详情's 确认 decided by the real screen_now and tap_on_layer on
    frames that read the whole detail, the deciding or the confirming one (or both) with its 「重复登录提醒」 check
    not run: nothing is sent, the refusal carries that frame."""

    def confirm(self, checks):
        game, clicks, served = ResonanceGame(), [], []
        frames = [game.detail_frame() for _ in checks]
        self.clicks, self.frames = clicks, frames

        def recognizer(check):
            return lambda node, override=None: check if node == actions.DUPLICATE_LOGIN else \
                game.detail_recognize(node, override)
        recognizers = [recognizer(check) for check in checks]

        def capture():
            served.append(frames[min(len(served), len(frames) - 1)])
            return served[-1]
        rt = SimpleNamespace(TOUCH_KEY_ATTEMPTS=3, _fresh_device_frame=capture,
                             _recognizer_on=lambda f: recognizers[next(i for i, x in enumerate(frames) if x is f)],
                             _frame_still_valid=lambda f: True, pause=lambda s: True,
                             action=lambda name, **fields: clicks.append(list(fields["target"])) or True)
        check = exchange.DetailCheck(rt, None, DetailTextTests.card, lambda d: (d.count, d.total) == (1, 40),
                                     lambda d: exchange.centre(d.confirm))
        with patch.object(shop, "bound", return_value=True):
            pages.tap_on_layer(rt, "商品详情（确认）", check.accept, exchange.centre(exchange.CONFIRM_PLACE),
                               guard=exchange.confirm_guard, locate=check.locate, verify=check.verify)
        return clicks, frames

    def test_a_detail_frame_whose_duplicate_login_check_could_not_run_is_never_confirmed(self):
        for checks, refused in (((None, MISS), 0), ((MISS, None), 1), ((None, None), 0)):
            with self.subTest(checks=checks):
                with self.assertRaises(pages.GuardRefusal) as caught:
                    self.confirm(checks)
                self.assertEqual(str(caught.exception), actions.DUPLICATE_UNCHECKED_STOP)
                self.assertIs(caught.exception.frame, self.frames[refused])
                self.assertEqual(self.clicks, [])
        clicks, _frames = self.confirm((MISS, MISS))  # control: both checks ran (a miss) and 确认 is tapped once
        self.assertEqual(clicks, [[824, 566]])

if __name__ == "__main__":
    unittest.main()
