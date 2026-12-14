"""Android 每周免费礼包 (agent/android/shop.py, pages.swipe_on_page) offline: claiming a free gift (商品详情, the confirmation, the
pending record) and reading again within a step's own wait while every tap and swipe still needs both of its frames.
python/python.exe -B scripts/test_android_weekly_claim.py

Split by test class from test_android_weekly.py (refactor lead 124); the scripted shop is in
android_test_support/weekly.py, the few cases and helpers these files share in weekly_parts.py.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
# The entry test imports the gameplay action (agent registration imports maa); Windows CI's embedded Python has the
# maa package without its bin folder, so the runtime is taken from ./maafw, as in test_android_backend.py.
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

import numpy as np  # noqa: E402
from android import actions, mailbox, pages, shop, touch_point  # noqa: E402
from android.actions import Screen  # noqa: E402
from android_test_support.weekly import (ACCOUNT_KEY, BACK_BOX, LAYER_FRAME, MISS, SHOP, Game,  # noqa: E402
                                         column_frame, gift, list_frame, play, result, row, sold_out_week,
                                         unknown_frame)
from android_test_support.weekly_parts import (ALL_VISIBLE, QUIT, column_swipes, on_card,  # noqa: E402
                                               stop_diagnostics)


# ---------------------------------------------------------------- the claim (written from upstream, never seen)

# 商品详情 as upstream's PC task reads it (agent/daily/shop.py, resource/pipeline/weekly_shop.json), made up: no phone
# frame of it exists.
DETAIL_ROWS = (("商品详情", [580, 150, 120, 30]), ("{name}", [360, 385, 150, 30]), ("免费", [380, 430, 60, 28]),
               ("合计 0", [570, 465, 110, 30]), ("确认", [610, 515, 60, 30]))
CONFIRM_POINT = [639, 529]  # touch_point of the 确认 box


def detail_rows(name, change=None):
    rows = [(text.format(name=name), list(box)) for text, box in DETAIL_ROWS]
    return change(rows) if change else rows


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

    def test_a_sparkle_over_a_gap_point_on_a_swipe_frame_is_waited_out(self):
        # 2026-12-10 03:34 on the device: the first stroke's deciding frame failed the gap check at its start point
        # (a drifting sparkle), the column in place: decided again on fresh frames, then sent. A sparkle that stays
        # stops within the wait, nothing sent.
        real, calls = shop.column_points_clear, {"n": 0}
        for stays in (False, True):
            with self.subTest(stays=stays):
                game, calls["n"] = Game(opening="column"), 0

                def points(frame, recognize, begin, end, zones=None):
                    # the swipe frames' check of both points: the start point's gap fails once (or always) before
                    # the first stroke is sent
                    if game.column_swipes == 0:
                        calls["n"] += 1
                        if stays or calls["n"] == 1:
                            return False
                    return real(frame, recognize, begin, end, zones)
                with patch.object(shop, "column_points_clear", side_effect=points):
                    outcome, rt = play(game)
                if stays:
                    self.assertFalse(outcome)
                    self.assertEqual(column_swipes(game), [])
                else:
                    self.assertTrue(outcome, rt.logs)
                    self.assertGreaterEqual(len(column_swipes(game)), 1)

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

class DuplicateUncheckedTests(unittest.TestCase):
    """Risk 726 (lead 128, review claim 30): a free gift's 商品详情 read whole by shop.detail_confirm, the deciding or
    the confirming frame (or both) with its 「重复登录提醒」 check not run: the real screen_now and tap_on_layer send
    no 确认, the refusal carries that frame."""

    def confirm(self, checks):
        clicks, served, rows = [], [], detail_rows("芳馨赠礼")
        frames = [LAYER_FRAME.copy() for _ in checks]
        self.clicks, self.frames = clicks, frames

        def recognizer(check):
            def recognize(node, override=None):
                if node == actions.DUPLICATE_LOGIN:
                    return check
                return result(row(text, box) for text, box in rows) if node == shop.DETAIL_TEXT else MISS
            return recognize
        recognizers = [recognizer(check) for check in checks]

        def capture():
            served.append(frames[min(len(served), len(frames) - 1)])
            return served[-1]
        rt = SimpleNamespace(TOUCH_KEY_ATTEMPTS=3, _fresh_device_frame=capture,
                             _recognizer_on=lambda f: recognizers[next(i for i, x in enumerate(frames) if x is f)],
                             _frame_still_valid=lambda f: True, pause=lambda s: True,
                             action=lambda name, **fields: clicks.append(list(fields["target"])) or True)

        def locate(screen, recognize_):
            box = shop.detail_confirm(screen, recognize_, "芳馨赠礼")
            return touch_point(box) if box is not None else None
        pages.tap_on_layer(rt, "商品详情", lambda s, r: locate(s, r) is not None, CONFIRM_POINT, locate=locate)
        return clicks, frames

    def test_a_gift_detail_whose_duplicate_login_check_could_not_run_is_never_confirmed(self):
        for checks, refused in (((None, MISS), 0), ((MISS, None), 1), ((None, None), 0)):
            with self.subTest(checks=checks):
                with self.assertRaises(pages.GuardRefusal) as caught:
                    self.confirm(checks)
                self.assertEqual(str(caught.exception), actions.DUPLICATE_UNCHECKED_STOP)
                self.assertIs(caught.exception.frame, self.frames[refused])
                self.assertEqual(self.clicks, [])
        clicks, _frames = self.confirm((MISS, MISS))  # control: both checks ran (a miss) and 确认 is tapped once
        self.assertEqual(clicks, [CONFIRM_POINT])

if __name__ == "__main__":
    unittest.main()
