"""Android 美鸭梨挖掘 flow (agent/host/android/dig.py): python scripts/test_android_dig.py"""
from __future__ import annotations

import ast
import itertools
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from contextlib import ExitStack
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

import numpy as np  # noqa: E402

from android import account, actions, dig, pages  # noqa: E402
from android.actions import Screen  # noqa: E402

# Where the saved frames show things (1280x720).
BACK = [37, 22, 40, 40]
DUCK = [30, 18, 54, 54]
DUCK_POINT = [70, 58]  # the centre of the duck's tap region (actions.DUCK), on its verified artwork
ENTRY = [326, 347, 108, 25]      # 「美鸭梨挖掘」 on the menu (menu-p1)
HEADER = [1153, 88, 80, 19]      # 「挖掘队列」 (dig)
COUNT = [1162, 107, 62, 23]      # 「(0/4)」
CLOSE = [900, 150, 36, 36]
DIG_PAGE_WORDS = [("！选择物资", [780, 406, 109, 32]), ("挖掘", [797, 639, 73, 39]), ("消耗", [809, 533, 52, 26]),
                  ("小时", [970, 529, 26, 14])]
# The 3.0.1 frames of 2026-12-05 (numbers read by the real nodes on them): a queue digging (02:29), its times left
# under the slots as COUNTDOWN reads them; a finished queue (01:05), the 一键收获 caption as HARVEST_ALL reads it, and
# as the whole-frame OCR (HARVEST_LIKE, DIG_WORDS) reads it.
TIMERS = [("19:10:52", [1159, 221, 76, 21]), ("19:10:52", [1158, 315, 74, 21]), ("19:10:52", [1158, 410, 74, 21]),
          ("19:10:52", [1159, 506, 76, 22])]
CAPTION = ("键收获", [1168, 664, 81, 30])
CAPTION_FULL = ("键收获", [1166, 661, 83, 35])
HARVEST_TAP = [1197, 634]  # the icon's point from CAPTION (dig.harvest_aim)
RUNNING = {"count": "(4/4)", "timers": TIMERS, "busy_slots": (1, 2, 4)}
FINISHED = {"count": "(4/4)", "button": CAPTION, "busy_slots": (1, 2, 4)}
KEY = "0123456789abcdef"  # a made-up account key (never derived from a UID here)

HUD = Screen("hud", {"duck": DUCK})
UNKNOWN = Screen("unknown", reason=actions.UNRECOGNISED)  # read_screen's own reason when nothing is known
TITLES = {"menu": "美鸭梨", "menu2": "美鸭梨", "dig": "美鸭梨挖掘", "mail": "邮件8/300", "stuck": "美鸭梨挖掘"}
BACK_TO = {"dig": "menu", "stuck": "stuck", "menu": "hud", "menu2": "hud", "mail": "hud"}


def row(text, box):
    return SimpleNamespace(text=text, box=list(box))


def result(rows):
    rows = list(rows)
    if not rows:
        return SimpleNamespace(hit=False, box=None, best_result=None, filtered_results=[])
    return SimpleNamespace(hit=True, box=rows[0].box, best_result=rows[0], filtered_results=rows)


MISS = result([])


def overlay_task(entry):
    """The Android task ``entry`` of build/android/interface-overlay.json: the old task list (agent/host/android/
    tasks.json, gone with the port) became these preview tasks, its notes their descriptions (step P3)."""
    data = json.loads((ROOT / "build/android/interface-overlay.json").read_text(encoding="utf-8"))
    return next(task for task in data["task"] if task["entry"] == entry)


class Game:
    """A scripted game: HUD -> 美鸭梨 (page 1, or ``menu2`` without the entry) -> 美鸭梨挖掘. ``count``: what the queue
    counter reads (None: nothing), ``harvest``: harvest-like texts read on the dig page, ``busy_slots``: slots
    (1-based) that show something bright, ``words``: extra DIG_WORDS rows per place, ``screens``: frames shown instead,
    keyed by the number of touches sent, ``stop_on``: the touch after which the run is stopped, ``titles``: page
    titles read instead of TITLES's, ``request_after``: the number of touches after which stop.request is published
    while the tasker is not stopping yet (rt.stopped stays False; host.android_user_stop answers True)."""

    def __init__(self, *, start="hud", count="(0/4)", harvest=(), busy_slots=(), words=None, screens=None,
                 menu="menu", stop_on=None, titles=None, request_after=None, timers=(), button=None):
        self.request_after, self.requested = request_after, False
        self.where, self.count, self.harvest, self.busy_slots = start, count, tuple(harvest), tuple(busy_slots)
        self.timers, self.button = tuple(timers), button
        self.on_tap = None  # on_tap(what): called right before a touch is recorded (e.g. to look at the record)
        self.sends, self.last_frame = [], None  # (point, decided on the latest frame, its deadline) per touch
        self.sent = 0  # touches that went down (claim_records.sent_inputs as the task reads it)
        self.folder = tempfile.TemporaryDirectory()  # the data folder (dig.data_root), removed with the game
        self.root = Path(self.folder.name)
        self.identify = Mock(side_effect=lambda rt: account.Binding(KEY, np.zeros((1, 1, 3), np.uint8)))
        self.words, self.screens, self.menu, self.stop_on = dict(words or {}), dict(screens or {}), menu, stop_on
        self.titles = {**TITLES, **(titles or {})}
        self.touches, self.rt = [], None

    def snapshot(self, where, **changes):
        """``(screen, frame, recognize)`` at ``where``, with ``count``/``harvest``/``busy_slots`` changed if given;
        ``layer=True``: the reward layer's texts read too, over a screen that still reads."""
        state = {"count": self.count, "harvest": self.harvest, "busy_slots": self.busy_slots, "layer": False,
                 "timers": self.timers, "button": self.button, "caption_full": True, "choice": False, **changes}
        frame = np.zeros((720, 1280, 3), np.uint8)
        if where in ("dig", "stuck"):
            for slot in state["busy_slots"]:
                x, y = dig.SLOTS[slot - 1]
                frame[y - 30:y + 30, x - 30:x + 30] = 220
        if where == "hud":
            screen = HUD
        elif where in TITLES:
            screen = Screen("page", {"back": BACK}, title=self.titles[where])
        else:
            screen = UNKNOWN
        return screen, frame, lambda node, override=None: self.recognize(where, state, node)

    def recognize(self, where, state, node):
        on_dig = where in ("dig", "stuck")
        if node == pages.FORBIDDEN:
            return MISS
        if node in (actions.QUIT_TITLE, actions.QUIT_CANCEL):
            return result([row("退出游戏", [560, 200, 160, 40])]) if where == "quit" else MISS
        if node == actions.MODAL_CLOSE:
            return result([row("", CLOSE)]) if where == "popup" else MISS
        layer = where == "layer" or state["layer"]
        if node == dig.LAYER_TITLE:
            return result([row("恭喜获得", [560, 170, 160, 40])]) if layer else MISS
        if node == dig.LAYER_HINT:
            return result([row("点击空白区域继续", [540, 640, 200, 30])]) if layer else MISS
        if node in (actions.HUD_DUCK, actions.DUCK_EXPOSED, actions.HUD_DUCK_LIT):  # the duck, exposed (risk 158)
            return result([row("", DUCK)]) if where == "hud" else MISS
        if node == actions.DUCK.tap:  # its tap region, on its artwork
            return result([row("", [60, 50, 20, 16])]) if where == "hud" else MISS
        if node == actions.BACK_ARROW:
            return result([row("", BACK)]) if where in TITLES else MISS
        if node == dig.MENU_DIG:
            return result([row("美鸭梨挖掘", ENTRY)]) if where == "menu" else MISS
        if node == dig.QUEUE_HEADER:
            return result([row("挖掘队列", HEADER)]) if on_dig else MISS
        if node == dig.QUEUE_COUNT:
            if on_dig and state.get("counts"):  # several rows read in the counter's place
                return result([row(text, COUNT) for text in state["counts"]])
            return result([row(state["count"], COUNT)]) if on_dig and state["count"] is not None else MISS
        caption = [row(CAPTION_FULL[0], CAPTION_FULL[1])] if on_dig and state["button"] and state["caption_full"] else []
        if state["choice"]:  # the harvest choice read over any screen (what may follow a harvest tap)
            caption = caption + [row("确认收获", [500, 420, 120, 36])]
        if node == dig.DIG_WORDS:
            return result([row(*item) for item in (DIG_PAGE_WORDS if on_dig else []) + self.words.get(where, [])]
                          + caption)
        if node == dig.HARVEST_LIKE:
            return result(([row(text, [1150, 200, 90, 30]) for text in state["harvest"]] if on_dig else []) + caption)
        if node == dig.COUNTDOWN:
            return result([row(*item) for item in state["timers"]]) if on_dig else MISS
        if node == dig.HARVEST_ALL:
            return result([row(*state["button"])]) if on_dig and state["button"] else MISS
        return MISS

    def screen_now(self, rt):
        if rt.stopped:
            return None, None, None
        if self.screens.get(len(self.touches)):
            shown = self.screens[len(self.touches)].pop(0)
        else:
            shown = self.snapshot(self.where)
        self.last_frame = shown[1]
        return shown

    def action(self, name, target=None, source_frame=None, **fields):
        assert name == "Click" and source_frame is not None
        target = list(target)
        self.sends.append((target, source_frame is self.last_frame, fields.get("_not_after")))
        if target == DUCK_POINT and self.where == "hud":
            self.where, what = self.menu, "duck"
        elif target == ENTRY and self.where == "menu":
            self.where, what = "dig", "entry"
        elif target == BACK and self.where in BACK_TO:
            self.where, what = BACK_TO[self.where], "back"
        elif target == HARVEST_TAP and self.where == "dig" and self.button:
            self.where, what = "after", "harvest"  # what follows has never been seen: an unknown screen here
        else:
            raise AssertionError(f"unexpected tap {target} on {self.where}")
        if self.on_tap is not None:
            self.on_tap(what)
        self.touches.append(what)
        self.sent += 1
        if self.request_after == len(self.touches):
            self.requested = True
        if self.stop_on == what:
            self.rt.stopped = True
        return True


def runtime(game):
    rt = SimpleNamespace(stopped=False, logs=[], key=Mock(side_effect=AssertionError("shared named action")),
                         _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True),
                         diagnostic=Mock(return_value={"image_status": "saved"}), TOUCH_KEY_ATTEMPTS=3,
                         action=game.action)
    rt.log = lambda text, **kwargs: rt.logs.append(text)
    game.rt = rt
    return rt


def patched(game):
    """The fakes of ``game`` in place: its frames (pages.screen_now), the stop request, a clock that advances .25 s per
    read, the account told on the HUD (game.identify), the data folder and the input count."""
    stack = ExitStack()
    for patcher in (patch.object(pages, "screen_now", side_effect=game.screen_now),
                    patch("android.device.android_user_stop", lambda **_kwargs: game.requested),
                    patch("time.monotonic", side_effect=itertools.count(0, .25).__next__),
                    patch.object(account, "identify", game.identify),
                    patch.object(dig, "data_root", return_value=game.root),
                    patch.object(dig, "sent_inputs", side_effect=lambda: game.sent)):
        stack.enter_context(patcher)
    return stack


def play(game, call=None):
    rt = runtime(game)
    with patched(game):
        outcome = (call or dig.run)(rt)
    return outcome, rt


def pending_file(game):
    from android.account import record_path
    return record_path(game.root, KEY, dig.PENDING_NAME)


def stops(rt):
    return [c for c in rt.diagnostic.call_args_list if c.args[0].startswith("android_dig_stop_")]


WAY = ["duck", "entry", "back", "back"]


class FlowTests(unittest.TestCase):
    def test_an_empty_queue_succeeds_with_its_message_after_the_way_back(self):
        game = Game()
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(game.where, "hud")
        self.assertEqual(rt.logs, ["美鸭梨挖掘：没有可收获的挖掘。"])
        rt.diagnostic.assert_not_called()
        rt.key.assert_not_called()

    def test_a_non_empty_queue_sends_no_harvest_tap_and_reports_after_the_way_back(self):
        for name, changes in (("count", {"count": "(1/4)"}), ("harvest word", {"harvest": ("一键收获",)}),
                              ("bright slot", {"busy_slots": (2,)})):
            with self.subTest(name):
                game = Game(**changes)
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, WAY)  # in, the page's back arrow, the menu's back arrow: nothing else
                self.assertEqual(game.where, "hud")
                queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
                self.assertEqual(len(queue), 1)
                self.assertIsNotNone(queue[0].kwargs["image"])
                self.assertEqual(stops(rt), [])
                self.assertEqual(len(rt.logs), 1)
                self.assertIn("认不出挖掘队列的状态", rt.logs[0])
                self.assertNotIn("没有可收获的挖掘", rt.logs[0])

    def test_an_empty_first_read_needs_a_second_empty_read(self):
        game = Game()
        game.screens = {2: [game.snapshot("dig"), game.snapshot("dig", count="(1/4)")]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        self.assertIn("队列 1/4", rt.logs[0])
        rt.pause.assert_any_call(dig.SETTLE_SECONDS)

    def test_the_start_goes_back_from_any_page_first(self):
        for start, back in (("dig", ["back", "back"]), ("mail", ["back"]), ("menu", ["back"])):
            with self.subTest(start):
                game = Game(start=start)
                outcome, rt = play(game)
                self.assertTrue(outcome, rt.logs)
                self.assertEqual(game.touches, back + WAY)

    def test_recognised_unexpected_screens_stop_with_the_frame_and_send_nothing_more(self):
        cases = {
            "quit dialog at the start": (Game(start="quit"), []),
            "popup after the entry": (None, ["duck", "entry"]),
            "menu opened on page 2": (Game(menu="menu2"), ["duck"]),
            "another page after the entry": (None, ["duck", "entry"]),
        }
        popup = Game()
        popup.screens = {2: [popup.snapshot("popup")] * 3}
        cases["popup after the entry"] = (popup, ["duck", "entry"])
        other = Game()
        other.screens = {2: [other.snapshot("mail")] * 3}
        cases["another page after the entry"] = (other, ["duck", "entry"])
        for name, (game, touches) in cases.items():
            with self.subTest(name):
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, touches)
                self.assertEqual(len(stops(rt)), 1)
                self.assertIsNotNone(stops(rt)[0].kwargs["image"])
                self.assertTrue(rt.logs and rt.logs[-1].endswith("本项未完成。"), rt.logs)

    def test_a_dig_page_that_never_settles_stops_without_the_way_back(self):
        game = Game(count=None)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "entry"])
        self.assertEqual(len(stops(rt)), 1)

    def test_frames_with_nothing_recognised_yet_are_forgiven_briefly(self):
        game = Game()
        blank = (UNKNOWN, np.zeros((720, 1280, 3), np.uint8), lambda node, override=None: MISS)
        game.screens = {2: [blank, game.snapshot("dig", count=None)]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)

    def test_a_page_that_does_not_go_after_its_back_arrow_stops(self):
        game = Game()
        original = game.action

        def action(name, target=None, source_frame=None, **fields):
            if game.where == "dig" and list(target) == BACK:
                game.where = "stuck"
                game.touches.append("back")
                return True
            return original(name, target=target, source_frame=source_frame, **fields)
        game.action = action
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "entry", "back"])
        self.assertEqual(len(stops(rt)), 1)
        self.assertNotIn("没有可收获的挖掘", " ".join(rt.logs))

    def test_a_dig_word_near_a_target_refuses_it_on_either_tap_frame(self):
        near_back = ("再次挖掘", [80, 50, 90, 30])
        near_entry = ("选择物资", [330, 380, 100, 30])
        for name, words, touches in (("back arrow of the dig page", {"dig": [near_back]}, ["duck", "entry"]),
                                     ("the menu entry", {"menu": [near_entry]}, ["duck"]),
                                     ("the menu's back arrow", {"menu": [("消耗", [40, 70, 50, 26])]},
                                      ["duck", "entry", "back"])):
            with self.subTest(name):
                game = Game(words=words)
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, touches)
                self.assertTrue(any("没有点，任务停止" in line for line in rt.logs), rt.logs)
                self.assertEqual(len(stops(rt)), 1)  # the refusing frame is saved
        # Only on the confirming frame: decided on a clean frame, refused on the second.
        game = Game()
        clean, dirty = game.snapshot("dig"), Game(words={"dig": [near_back]}).snapshot("dig")
        # Two reads of the queue, the way back's look, the back arrow's deciding frame, then its confirming frame.
        game.screens = {2: [clean, clean, clean, clean, dirty]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "entry"])
        self.assertEqual(game.screens[2], [])  # refused on the fifth frame, the confirming one
        self.assertIs(stops(rt)[0].kwargs["image"], dirty[1])

    def test_a_dig_word_near_the_whole_duck_refuses_it(self):
        # Within the margin of the duck's box, not of the tap point: the duck is checked as the shared tap reads it.
        game = Game(words={"hud": [("加速", [40, 100, 60, 26])]})
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, [])
        self.assertEqual(len(stops(rt)), 1)
        self.assertEqual(rt.logs, [f"美鸭梨挖掘：{pages.GUARD_TAP}，本项未完成。"])

    def test_a_quit_dialog_on_a_duck_tap_frame_stops_with_that_frame(self):
        for name, before in (("the duck's own look", 1), ("deciding", 2), ("confirming", 3)):
            with self.subTest(name):
                game = Game()
                quit_ = game.snapshot("quit")
                # The start's look, the duck's own look, then its deciding and confirming frames.
                game.screens = {0: [game.snapshot("hud")] * before + [quit_]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.screens[0], [])  # the quit frame was read where it was meant to be
                self.assertEqual(game.touches, [])
                self.assertEqual(len(stops(rt)), 1)
                self.assertIs(stops(rt)[0].kwargs["image"], quit_[1])
                self.assertTrue(rt.logs[-1].endswith("本项未完成。"), rt.logs)

    def test_titles_are_compared_whole_with_whitespace_aside(self):
        game = Game(titles={"dig": "美鸭梨 挖掘", "menu": "美 鸭梨"})
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        # The page that is still there with other spacing after its back arrow has not gone: it stops, no second tap.
        game = Game(titles={"stuck": "美鸭梨 挖掘"})
        original = game.action

        def action(name, target=None, source_frame=None, **fields):
            if game.where == "dig" and list(target) == BACK:
                game.where = "stuck"
                game.touches.append("back")
                return True
            return original(name, target=target, source_frame=source_frame, **fields)
        game.action = action
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "entry", "back"])
        self.assertEqual(len(stops(rt)), 1)

    def test_no_user_message_carries_ocr_text(self):
        # A refusing label: the fixed text for the user, the label in the saved diagnostic.
        game = Game(words={"dig": [("再次挖掘吧", [80, 50, 90, 30])]})
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(rt.logs, [f"美鸭梨挖掘：{pages.GUARD_TAP}，本项未完成。"])
        self.assertIn("再次挖掘吧", stops(rt)[0].args[1])
        # Harvest-like words: named in the diagnostic, not in the report.
        game = Game(harvest=("一键收获",))
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertNotIn("一键收获", " ".join(rt.logs))
        self.assertIn("读到像收获的文字", rt.logs[0])
        queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
        self.assertIn("一键收获", queue[0].args[1])
        # A page observed at the start, by its title: neither when it does not go nor when it is not safe to leave.
        game = Game(start="mail")
        original = game.action

        def stay(name, target=None, source_frame=None, **fields):
            if game.where == "mail" and list(target) == BACK:
                game.touches.append("back")
                return True
            return original(name, target=target, source_frame=source_frame, **fields)
        game.action = stay
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["back"])
        self.assertEqual(len(stops(rt)), 1)
        game_after = Game()
        game_after.screens = {2: [game_after.snapshot("mail")] * 3}
        outcome, rt_after = play(game_after)
        self.assertFalse(outcome)
        for logs in (rt.logs, rt_after.logs):
            self.assertTrue(logs and logs[-1].endswith("本项未完成。"), logs)
            self.assertNotIn("邮件", " ".join(logs))
            self.assertNotIn("8/300", " ".join(logs))

    def test_a_requested_stop_before_the_tasker_stops_reports_nothing(self):
        # stop.request is published before post_stop: rt.stopped (the tasker) is still False meanwhile.
        for name, changes, linger in (("empty", {}, False), ("busy", {"count": "(1/4)"}, False),
                                      ("empty, menu still shown", {}, True), ("busy, menu still shown",
                                                                              {"count": "(1/4)"}, True)):
            with self.subTest(name):
                game = Game(request_after=4, **changes)
                if linger:
                    game.screens = {4: [game.snapshot("menu")] * 3}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, WAY)  # nothing more sent
                self.assertFalse(rt.stopped)
                self.assertEqual(rt.logs, [])  # neither 「没有可收获的挖掘」 nor 「本项未完成」
                self.assertEqual(stops(rt), [])
        # Requested after the entry: the queue is not reported either, nor the way back sent.
        game = Game(request_after=2)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "entry"])
        self.assertEqual(rt.logs, [])

    def test_the_frame_a_back_arrow_leads_to_decides_the_next_step(self):
        # 美鸭梨挖掘 -> 邮件 for one frame -> 美鸭梨: stops with the 邮件 frame, no back arrow on the menu.
        game = Game()
        mail = game.snapshot("mail")
        game.screens = {3: [mail]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "entry", "back"])
        self.assertEqual(len(stops(rt)), 1)
        self.assertIs(stops(rt)[0].kwargs["image"], mail[1])
        self.assertNotIn("没有可收获的挖掘", " ".join(rt.logs))
        # 美鸭梨 -> the dig page again: not the HUD, stops with that frame.
        game = Game()
        again = game.snapshot("dig")
        game.screens = {4: [again]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        self.assertIs(stops(rt)[0].kwargs["image"], again[1])

    def test_positive_evidence_is_no_transition(self):
        game = Game()
        layer = game.snapshot("layer")
        game.screens = {2: [layer, game.snapshot("dig")]}
        harvest = Game()
        revealing = harvest.snapshot("dig", count=None, harvest=("确认收获",))
        harvest.screens = {2: [revealing, harvest.snapshot("dig")]}
        for name, game_, frame in (("reward layer", game, layer[1]), ("harvest text, unreadable counter", harvest,
                                                                       revealing[1])):
            with self.subTest(name):
                outcome, rt = play(game_)
                self.assertFalse(outcome)
                self.assertEqual(game_.touches, ["duck", "entry"])
                self.assertEqual(len(stops(rt)), 1)
                self.assertIs(stops(rt)[0].kwargs["image"], frame)
                self.assertNotIn("没有可收获的挖掘", " ".join(rt.logs))

    def test_queue_evidence_on_the_way_back_overturns_an_empty_read(self):
        clean = Game().snapshot("dig")
        # Two empty reads, then the way back's deciding frame; or a frame waited through after the back arrow.
        for name, at, changes in (("deciding frame, counter", 2, {"count": "(1/4)"}),
                                  ("deciding frame, occupied slot", 2, {"busy_slots": (1,)}),
                                  ("deciding frame, another total", 2, {"count": "(0/8)"}),
                                  ("tap frame, harvest text", 2, {"harvest": ("可收获",)}),
                                  ("frame waited through", 3, {"count": "(1/4)"})):
            with self.subTest(name):
                game = Game()
                busy = game.snapshot("dig", **changes)
                game.screens = {2: [clean, clean, clean, busy]} if name.startswith("tap") else \
                    {2: [clean, clean, busy]} if at == 2 else {3: [busy]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, WAY)
                self.assertEqual(stops(rt), [])
                queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
                self.assertEqual(len(queue), 1)
                self.assertIs(queue[0].kwargs["image"], busy[1])
                self.assertEqual(len(rt.logs), 1)
                self.assertIn("认不出挖掘队列的状态", rt.logs[0])
                self.assertIn("画面已保存", rt.logs[0])
                self.assertNotIn("没有可收获的挖掘", rt.logs[0])
                self.assertNotIn("可收获", rt.logs[0])

    def test_only_the_surveyed_four_slot_queue_reads_empty(self):
        game = Game(count="(0/8)")
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        self.assertIn("队列 0/8", rt.logs[0])
        self.assertNotIn("没有可收获的挖掘", rt.logs[0])

    def test_the_report_says_saved_only_when_the_frame_was_saved(self):
        for reference, words in (({"image_status": "saved"}, "画面已保存"), ({"image_status": "save_failed"}, "画面没能保存"),
                                 (None, "画面没能保存")):
            with self.subTest(str(reference)):
                game = Game(count="(1/4)")
                rt = runtime(game)
                rt.diagnostic.return_value = reference
                with patched(game):
                    self.assertFalse(dig.run(rt))
                self.assertEqual(len(rt.logs), 1)
                self.assertIn(words, rt.logs[0])
                self.assertNotIn("画面已保存" if words != "画面已保存" else "画面没能保存", rt.logs[0])

    def test_a_reward_layer_over_a_readable_screen_is_neither_accepted_nor_tapped(self):
        game = Game()
        hud, menu = game.snapshot("hud"), game.snapshot("menu")
        cases = {  # touches before, the frames shown then, the touches expected
            "the duck's confirming frame": (0, [hud, hud, hud], []),
            "the menu awaited after the duck": (1, [], ["duck"]),
            "the entry's confirming frame": (1, [menu, menu], ["duck"]),
            "the dig page's back arrow": (2, [game.snapshot("dig")] * 4, ["duck", "entry"]),
            "the HUD reached at the end": (4, [], WAY),
        }
        for name, (at, before, touches) in cases.items():
            with self.subTest(name):
                game = Game()
                where = {0: "hud", 1: "menu", 2: "dig", 4: "hud"}[at]
                layered = game.snapshot(where, layer=True)
                game.screens = {at: [*before, layered]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.screens[at], [])
                self.assertEqual(game.touches, touches)
                self.assertEqual(len(stops(rt)), 1)
                self.assertIs(stops(rt)[0].kwargs["image"], layered[1])
                self.assertNotIn("没有可收获的挖掘", " ".join(rt.logs))
                self.assertTrue(rt.logs and rt.logs[-1].endswith("本项未完成。"), rt.logs)

    def test_later_evidence_is_saved_when_seen_even_if_the_way_back_then_fails(self):
        game = Game()
        clean, busy, mail = game.snapshot("dig"), game.snapshot("dig", count="(1/4)"), game.snapshot("mail")
        game.screens = {2: [clean, clean, busy], 3: [mail]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "entry", "back"])
        queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
        self.assertEqual(len(queue), 1)
        self.assertIs(queue[0].kwargs["image"], busy[1])
        self.assertEqual(len(stops(rt)), 1)
        self.assertIs(stops(rt)[0].kwargs["image"], mail[1])
        self.assertNotIn("没有可收获的挖掘", " ".join(rt.logs))

    def test_the_dig_words_check_that_cannot_run_refuses(self):
        game = Game()
        _screen, frame, recognize = game.snapshot("dig")
        broken = lambda node, override=None: None if node == dig.DIG_WORDS else recognize(node)  # noqa: E731
        with self.assertRaises(pages.GuardRefusal):
            dig.guarded(actions.BACK_ARROW)(frame, broken)

    def test_a_user_stop_sends_nothing_more_and_reports_no_failure(self):
        game = Game(stop_on="entry")
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "entry"])
        self.assertEqual(rt.logs, [])


RUNNING_LOG = "美鸭梨挖掘：挖掘队列还在进行（队列 4/4），约 19:10:52 后挖完。"
INTO = ["duck", "entry"]


def after_frames(rt):
    return [c for c in rt.diagnostic.call_args_list if c.args[0].startswith("android_dig_after_harvest_")]


def refused(rt):
    return [c for c in rt.diagnostic.call_args_list if c.args[0].startswith("android_dig_harvest_refused_")]


class RunningTests(unittest.TestCase):
    def test_a_queue_still_digging_is_a_success_with_the_time_left(self):
        game = Game(**RUNNING)
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(game.where, "hud")
        self.assertEqual(rt.logs, [RUNNING_LOG])
        rt.diagnostic.assert_not_called()
        self.assertEqual(list(game.root.iterdir()), [])  # no record and no lock file written without a harvest

    def test_the_longest_time_left_is_reported(self):
        timers = [("0:59:09", TIMERS[0][1]), ("12:00:00", TIMERS[2][1])]
        outcome, rt = play(Game(**{**RUNNING, "count": "(2/4)", "timers": timers}))
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(rt.logs, ["美鸭梨挖掘：挖掘队列还在进行（队列 2/4），约 12:00:00 后挖完。"])

    def test_only_the_whole_evidence_reads_digging(self):
        moved = [("19:10:52", [1159, 251, 76, 21])]  # 54 px below slot 1: under no slot
        cases = {
            "no countdown": {"timers": ()},
            "countdown under no slot": {"timers": moved},
            "two countdowns under one slot": {"timers": [TIMERS[0], ("19:10:50", [1159, 225, 76, 21])]},
            "a countdown that is no time": {"timers": [("19:70:52", TIMERS[0][1])]},
            "a countdown beside the harvest button": {"button": CAPTION},
            "harvest-like text": {"harvest": ("可收获",)},
            "a counter at 0": {"count": "(0/4)"},
            "another total": {"count": "(4/8)"},
        }
        for name, changes in cases.items():
            with self.subTest(name):
                game = Game(**{**RUNNING, **changes})
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, WAY)  # never a harvest tap either
                self.assertEqual(len(rt.logs), 1)
                self.assertIn("认不出挖掘队列的状态", rt.logs[0])
                self.assertEqual([c.args[0] for c in rt.diagnostic.call_args_list], ["android_dig_queue"])

    def test_digging_must_be_read_twice(self):
        # Then empty: another outcome, decided at once by that second frame.
        game = Game(**RUNNING)
        deciding = game.snapshot("dig", count="(0/4)", timers=(), busy_slots=())
        game.screens = {2: [game.snapshot("dig"), deciding]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        self.assertIn("认不出挖掘队列的状态", rt.logs[-1])
        queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
        self.assertEqual(len(queue), 1)
        self.assertIs(queue[0].kwargs["image"], deciding[1])
        # Then unknown (the countdowns no longer read) for the whole wait: the last unknown read decides.
        game = Game(**{**RUNNING, "timers": ()})
        first = game.snapshot("dig", timers=TIMERS)
        game.screens = {2: [first]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        self.assertIn("认不出挖掘队列的状态", rt.logs[-1])
        queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
        self.assertEqual(len(queue), 1)
        self.assertIsNot(queue[0].kwargs["image"], first[1])

    def test_harvest_evidence_on_the_way_back_overturns_digging(self):
        for name, changes in (("caption", {"button": CAPTION}), ("harvest text", {"harvest": ("可收获",)}),
                              ("counter", {"count": "(0/4)"})):
            with self.subTest(name):
                game = Game(**RUNNING)
                clean, busy = game.snapshot("dig"), game.snapshot("dig", **changes)
                game.screens = {2: [clean, clean, busy]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, WAY)
                queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
                self.assertEqual(len(queue), 1)
                self.assertIs(queue[0].kwargs["image"], busy[1])
                self.assertIn("认不出挖掘队列的状态", rt.logs[0])
        # A countdown seen on the way back is no evidence against digging; it is against an empty read.
        game = Game(**RUNNING)
        game.screens = {2: [game.snapshot("dig")] * 3}
        self.assertTrue(play(game)[0])
        game = Game()
        game.screens = {2: [game.snapshot("dig"), game.snapshot("dig"), game.snapshot("dig", timers=TIMERS[:1])]}
        self.assertFalse(play(game)[0])

    def test_an_empty_or_digging_queue_clears_a_recorded_harvest(self):
        for name, changes in (("empty", {}), ("digging", RUNNING)):
            with self.subTest(name):
                game = Game(**changes)
                path = pending_file(game)
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                                            "pending": {dig.HARVEST_KEY: {"sent_at": "x"}}}), encoding="utf-8")
                outcome, rt = play(game)
                self.assertTrue(outcome, rt.logs)
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["pending"], {})

    def test_the_record_is_kept_when_the_account_is_not_told_and_a_broken_one_fails(self):
        game = Game(**RUNNING)
        game.identify.side_effect = account.Unidentified("左下角没有读到 UID", [np.zeros((720, 1280, 3), np.uint8)])
        path = pending_file(game)
        path.parent.mkdir(parents=True)
        recorded = json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                               "pending": {dig.HARVEST_KEY: {"sent_at": "x"}}})
        path.write_text(recorded, encoding="utf-8")
        outcome, rt = play(game)
        self.assertTrue(outcome)  # the queue is still read and reported without the account
        self.assertEqual(rt.logs, [RUNNING_LOG])
        self.assertEqual(path.read_text(encoding="utf-8"), recorded)
        game = Game(**RUNNING)
        path = pending_file(game)
        path.parent.mkdir(parents=True)
        path.write_text("{", encoding="utf-8")
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(rt.logs, [f"美鸭梨挖掘：{dig.PENDING_BROKEN}，本项未完成。"])


class HarvestTests(unittest.TestCase):
    @patch.object(dig, "CHOICE_FITTED", False)  # the unfitted path: stop after the harvest tap
    def test_a_finished_queue_gets_one_harvest_tap_recorded_before_it_then_the_task_stops(self):
        game = Game(**FINISHED)
        seen = []
        game.on_tap = lambda what: seen.append((what, pending_file(game).exists() and dig.HARVEST_KEY in
                                                json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"]))
        outcome, rt = play(game)
        self.assertFalse(outcome)  # unfinished by design: what follows has never been seen
        self.assertEqual(game.touches, INTO + ["harvest"])  # no way back, nothing after the harvest tap
        self.assertEqual(seen[-1], ("harvest", True))
        self.assertEqual(game.where, "after")
        self.assertEqual(len(after_frames(rt)), len(dig.AFTER_HARVEST_GAPS))
        self.assertEqual(stops(rt), [])
        self.assertEqual(len(rt.logs), 1)
        self.assertIn("已点了一次「一键收获」", rt.logs[0])
        self.assertIn("之后的画面已保存", rt.logs[0])
        self.assertIn("本项未完成", rt.logs[0])
        self.assertIn(dig.HARVEST_KEY, json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])
        game.identify.assert_called_once()

    def test_a_recorded_harvest_is_not_sent_again(self):
        game = Game(**FINISHED)
        path = pending_file(game)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                                    "pending": {dig.HARVEST_KEY: {"sent_at": "x"}}}), encoding="utf-8")
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(len(refused(rt)), 1)
        self.assertIn("之前点过一次「一键收获」", rt.logs[0])

    def test_no_harvest_without_the_account(self):
        told = np.zeros((720, 1280, 3), np.uint8)
        game = Game(**FINISHED)
        game.identify.side_effect = account.Unidentified("左下角没有读到 UID", [told])
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        frames = [c.kwargs["image"] for c in refused(rt)]
        self.assertEqual(len(frames), 2)
        self.assertIs(frames[1], told)
        self.assertEqual(len(rt.logs), 1)
        self.assertIn("认不出现在登录的是哪个游戏账号", rt.logs[0])
        self.assertIn("没有点「一键收获」", rt.logs[0])
        self.assertFalse(pending_file(game).exists())

    def test_no_harvest_after_a_focus_change_since_the_account_was_told(self):
        class Void(account.Binding):
            def valid(self, rt):
                return False
        game = Game(**FINISHED)
        game.identify.side_effect = lambda rt: Void(KEY, np.zeros((1, 1, 3), np.uint8))
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        self.assertIn("焦点变过", rt.logs[0])
        self.assertFalse(pending_file(game).exists())

    def test_a_record_that_cannot_be_written_sends_nothing(self):
        game = Game(**FINISHED)
        with patch.object(dig.PendingHarvest, "mark", side_effect=dig.RecordError(dig.PENDING_BROKEN)):
            outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(rt.logs, [f"美鸭梨挖掘：{dig.PENDING_BROKEN}，本项未完成。"])

    def test_a_danger_word_near_the_button_refuses_it_and_takes_the_record_back(self):
        for name, at in (("deciding", 0), ("confirming", 1)):
            for word, box in (("再次挖掘", [1100, 610, 70, 30]), ("挖掘", [1180, 700, 40, 18]),
                              ("选择物资", [1150, 560, 90, 30]), ("键收获 消耗", [1166, 661, 120, 35])):
                with self.subTest(name=name, word=word):
                    game = Game(**FINISHED)
                    clean = game.snapshot("dig")
                    near = Game(**FINISHED, words={"dig": [(word, box)]}).snapshot("dig")
                    # the first read, then the two tap frames (only one of them with the word)
                    game.screens = {2: [clean, *([near, clean] if at == 0 else [clean, near])]}
                    outcome, rt = play(game)
                    self.assertFalse(outcome)
                    self.assertEqual(game.touches, INTO)
                    self.assertEqual(rt.logs, [f"美鸭梨挖掘：{pages.GUARD_TAP}，本项未完成。"])
                    self.assertIs(stops(rt)[0].kwargs["image"], near[1])
                    self.assertEqual(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"], {})

    def test_a_shared_forbidden_word_near_the_button_refuses_it(self):
        game = Game(**FINISHED)
        original = game.recognize

        def recognize(where, state, node):
            if node == pages.FORBIDDEN and where == "dig":
                return result([row("购买", [1150, 580, 50, 20])])
            return original(where, state, node)
        game.recognize = recognize
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO)
        self.assertEqual(rt.logs, [f"美鸭梨挖掘：{pages.GUARD_TAP}，本项未完成。"])

    def test_a_tap_frame_that_is_not_the_finished_queue_stops_without_the_tap(self):
        cases = {
            "a countdown": {"timers": TIMERS[:1]},
            "another harvest word": {"harvest": ("确认收获",)},
            "a reward layer": {"layer": True},
            "the queue read empty": {"count": "(0/4)", "button": None, "busy_slots": ()},
            "the queue read digging": {"timers": TIMERS, "button": None},
        }
        for name, changes in cases.items():
            with self.subTest(name):
                game = Game(**FINISHED)
                clean, other = game.snapshot("dig"), game.snapshot("dig", **changes)
                game.screens = {2: [clean, clean, other]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO)
                self.assertEqual(len(stops(rt)), 1)
                self.assertIs(stops(rt)[0].kwargs["image"], other[1])
                self.assertEqual(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"], {})
                self.assertTrue(rt.logs[0].endswith("本项未完成。"))
        # The caption gone or moved on every tap frame of the wait (not read once in its place: not settled yet, read
        # again within OPEN_WAIT; a few such frames: SettleTests): no tap, the record taken back.
        for name, button in (("caption gone", None), ("caption moved", ("键收获", [1100, 664, 81, 30]))):
            with self.subTest(name):
                game = Game(**FINISHED)
                game.screens = {2: [game.snapshot("dig")]}  # the first read: finished
                game.button = button  # every later frame
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO)
                self.assertEqual(len(stops(rt)), 1)
                self.assertEqual(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"], {})

    def test_only_the_whole_evidence_reads_harvestable(self):
        for name, changes in (("caption twice", {"harvest": ("一键收获",)}), ("a counter at 0", {"count": "(0/4)"}),
                              ("caption out of place", {"button": ("键收获", [1168, 600, 81, 30])}),
                              ("another total", {"count": "(4/8)"})):
            with self.subTest(name):
                game = Game(**{**FINISHED, **changes})
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, WAY)
                self.assertIn("认不出挖掘队列的状态", rt.logs[0])

    def test_a_stop_at_the_harvest_tap_reports_nothing_and_keeps_the_record(self):
        game = Game(**FINISHED, stop_on="harvest")
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest"])
        self.assertEqual(rt.logs, [])
        self.assertIn(dig.HARVEST_KEY, json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])

    def test_a_tap_call_that_sent_nothing_takes_the_record_back(self):
        game = Game(**FINISHED)
        original = game.action

        def unsent(name, target=None, source_frame=None, **fields):  # the runtime stopped before the contact went down
            if list(target) == HARVEST_TAP:
                game.rt.stopped = True
                return False
            return original(name, target=target, source_frame=source_frame, **fields)
        game.action = unsent
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO)
        self.assertEqual(rt.logs, [])
        self.assertEqual(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"], {})
        # The same with the count unreadable: the record stays (the tap may have gone out).
        game = Game(**FINISHED)
        original_b = game.action
        game.action = lambda name, target=None, source_frame=None, **fields: (
            setattr(game.rt, "stopped", True) or setattr(game, "sent", None) or False) \
            if list(target) == HARVEST_TAP else original_b(name, target=target, source_frame=source_frame, **fields)
        play(game)
        self.assertIn(dig.HARVEST_KEY, json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])

    @patch.object(dig, "CHOICE_FITTED", False)  # the unfitted path: stop after the harvest tap
    def test_the_report_after_the_tap_says_whether_the_frames_were_saved(self):
        game = Game(**FINISHED)
        rt = runtime(game)
        rt.diagnostic.return_value = {"image_status": "save_failed"}
        with patched(game):
            self.assertFalse(dig.run(rt))
        self.assertIn("之后的画面没能保存", rt.logs[0])


# The harvest choice as device slot 1 showed it (2026-12-05, game 3.0.1): the dialog's title 「挖掘产出」, 确认收获 left
# of 再次挖掘 on one row (boxes as the probe read them).
TITLE_BOX, CONFIRM_BOX, AGAIN_BOX = [568, 165, 138, 40], [437, 557, 132, 40], [708, 559, 132, 38]
CONFIRM_TAP, AGAIN_TAP = [502, 576], [773, 577]  # touch_point of each box
CHOICE = [("挖掘产出", TITLE_BOX), ("确认收获", CONFIRM_BOX), ("再次挖掘", AGAIN_BOX)]


class ChoiceGame(Game):
    """Game whose 一键收获 opens the choice (``choice_rows``: the harvest-like rows read on it, replacing the default
    pair), whose 确认收获 brings the reward layer (closed at redeem.DISMISS_POINT: the dig page with the queue empty)
    and whose 再次挖掘 brings the dig page back with the queue digging. ``layer``: False, 确认收获 goes straight back."""

    def __init__(self, *, choice_rows=None, choice_words=(), layer=True, again_lands=True, choice_screen=None,
                 forbidden=False, **kwargs):
        super().__init__(**{**FINISHED, **kwargs})
        self.choice_rows = list(choice_rows) if choice_rows is not None else list(CHOICE)
        self.choice_words, self.layer, self.again_lands = list(choice_words), layer, again_lands
        self.choice_screen, self.forbidden = choice_screen, forbidden  # how read_screen calls it ("unknown")
        self.recorded = []

    def snapshot(self, where, **changes):
        screen, frame, recognize = super().snapshot(where, **changes)
        if where == "choice" and self.choice_screen is not None:
            screen = self.choice_screen
        def with_override(node, override=None):
            self.override = override  # what the choice's wording read asks for
            return recognize(node, override)
        return screen, frame, with_override

    def recognize(self, where, state, node):
        if where == "choice":
            if node == actions.EXPOSED_TEXT and self.override != {"roi": dig.CHOICE_READ,
                                                                 "expected": dig.CHOICE_WORDING}:
                # the whole frame's rows (realm.frame_rows, the 再次挖掘 tap's positive check): by the region asked
                roi = (self.override or {}).get("roi", [0, 0, 1280, 720])
                return result([row(*item) for item in self.choice_rows + self.choice_words
                               if roi[0] <= item[1][0] < roi[0] + roi[2] and roi[1] <= item[1][1] < roi[1] + roi[3]])
            if node == actions.EXPOSED_TEXT:  # the dialog's wording (dig.CHOICE_WORDING in dig.CHOICE_READ)
                wording = re.compile(dig.CHOICE_WORDING)
                return result([row(*item) for item in self.choice_rows + self.choice_words
                               if wording.search(item[0])])
            if node == pages.FORBIDDEN:
                return result([row("购买", [600, 300, 60, 30])]) if self.forbidden else MISS
            if node == dig.HARVEST_LIKE:
                return result([row(*item) for item in self.choice_rows if "挖掘产出" not in item[0]])
            if node == dig.DIG_WORDS:
                return result([row(*item) for item in self.choice_rows + self.choice_words])
            if node in (dig.LAYER_TITLE, dig.LAYER_HINT, dig.HARVEST_ALL, dig.COUNTDOWN):
                return MISS
        return super().recognize(where, state, node)

    def action(self, name, target=None, source_frame=None, **fields):
        target = list(target)
        if self.where == "dig" and target == HARVEST_TAP and self.button:
            self.where, what = "choice", "harvest"
        elif self.where == "choice" and target in (CONFIRM_TAP, AGAIN_TAP):
            what = "confirm" if target == CONFIRM_TAP else "again"
            if what == "again":
                self.where, self.button = "dig", None
                if isinstance(self.again_lands, tuple):  # (count, timers, busy slots): some other digging queue
                    self.count, self.timers, self.busy_slots = self.again_lands
                else:
                    self.count, self.timers = ("(4/4)", TIMERS) if self.again_lands else ("(0/4)", ())
                    self.busy_slots = (1, 2, 4) if self.again_lands else ()
            else:
                self.where = "layer" if self.layer else "dig"
                self.count, self.button, self.busy_slots = "(0/4)", None, ()
        elif self.where == "layer":
            from android import redeem
            assert target == list(redeem.DISMISS_POINT), target
            self.where, what = "dig", "dismiss"
        else:
            return super().action(name, target=target, source_frame=source_frame, **fields)
        assert name == "Click" and source_frame is not None and type(fields.get("_not_after")) is float
        self.sends.append((target, source_frame is self.last_frame, fields.get("_not_after")))
        self.recorded.append((what, sorted(json.loads(pending_file(self).read_text(encoding="utf-8"))["pending"])
                              if pending_file(self).exists() else []))
        self.touches.append(what)
        self.sent += 1
        return True


def play_fitted(game, repeat=False):
    from android import realm
    game.end_run = Mock()
    with patch.object(dig, "CHOICE_FITTED", True), patch.object(realm, "end_run", game.end_run), \
            patch("android.options.switch_on", side_effect=lambda rt, node: repeat):
        return play(game)


class ChoiceTests(unittest.TestCase):
    def test_fitted_on_device_slot_1_and_unfitted_it_still_stops_right_after_the_harvest_tap(self):
        self.assertTrue(dig.CHOICE_FITTED)
        game = ChoiceGame()
        with patch.object(dig, "CHOICE_FITTED", False):
            outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest"])

    def test_the_device_path_confirms_and_reads_the_empty_queue_without_a_layer(self):
        # device slot 1: 确认收获 led straight back to the dig page, the queue (0/4)
        game = ChoiceGame(layer=False)
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm"] + WAY[2:])
        self.assertIn("美鸭梨挖掘：收获了挖掘（点了「一键收获」和「确认收获」）。挖掘队列现在是空的。", rt.logs)
        self.assertEqual(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"], {})

    def test_the_default_confirms_closes_the_layer_reads_the_empty_queue_and_clears_the_record(self):
        game = ChoiceGame()
        outcome, rt = play_fitted(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm", "dismiss"] + WAY[2:])
        self.assertIn("美鸭梨挖掘：收获了挖掘（点了「一键收获」和「确认收获」）。挖掘队列现在是空的。", rt.logs)
        self.assertEqual(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"], {})
        self.assertEqual(stops(rt), [])

    def test_without_a_layer_the_dig_page_after_the_confirm_is_read_too(self):
        game = ChoiceGame(layer=False)
        outcome, rt = play_fitted(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm"] + WAY[2:])

    def test_the_switch_on_taps_again_once_recorded_first_and_reads_the_queue_digging(self):
        game = ChoiceGame()
        outcome, rt = play_fitted(game, repeat=True)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, INTO + ["harvest", "again"] + WAY[2:])
        self.assertEqual(dict(game.recorded)["again"], [dig.AGAIN_KEY, dig.HARVEST_KEY])  # written before the tap
        self.assertTrue(any("收获并再次挖掘了" in line and "19:10:52" in line for line in rt.logs), rt.logs)
        game.end_run.assert_not_called()
        self.assertEqual(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"], {})

    def test_an_again_that_leaves_the_queue_empty_keeps_its_record_and_fails(self):
        game = ChoiceGame(again_lands=False)
        outcome, rt = play_fitted(game, repeat=True)
        self.assertFalse(outcome)
        self.assertEqual(list(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"]), [dig.AGAIN_KEY])

    def test_an_again_followed_by_a_digging_queue_that_is_not_the_harvested_one_keeps_its_record(self):
        # Codex p8-spend-r1, finding 2: one job started by hand (1 of 4) is not this dispatch's queue (4 of 4).
        for name, queue in (("another count", ("(1/4)", TIMERS[:1], (1,))),
                            ("other slots", ("(4/4)", TIMERS, (1, 2, 3)))):
            with self.subTest(name):
                game = ChoiceGame(again_lands=queue)
                outcome, rt = play_fitted(game, repeat=True)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO + ["harvest", "again"])  # stops on the dig page
                self.assertIn(dig.AGAIN_KEY, json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])
                self.assertTrue(any("对不上" in line for line in rt.logs), rt.logs)
                game.end_run.assert_called_once()  # Codex p8-spend-r2, 4: no later task starts from the dig page

    def test_round_3_the_mismatch_report_failing_still_ends_the_run(self):
        # Codex p8-spend-r3, 3: the stop is in a finally after the report.
        game = ChoiceGame(again_lands=("(1/4)", TIMERS[:1], (1,)))
        with patch.object(dig, "fail", side_effect=RuntimeError("delivery")):
            with self.assertRaises(RuntimeError):
                play_fitted(game, repeat=True)
        self.assertEqual(game.touches, INTO + ["harvest", "again"])
        game.end_run.assert_called_once()

    def test_round_3_after_again_other_busy_slots_on_the_way_back_contradict_the_settled_queue(self):
        # Codex p8-spend-r3, 2: after 再次挖掘 the busy slots are part of the result; elsewhere they are not.
        game = Game(**RUNNING)
        settled = dig.read_view(*game.snapshot("dig", count="(1/4)", timers=TIMERS[:1], busy_slots=(1,)))
        self.assertEqual((settled.kind, settled.busy_slots), (dig.RUNNING, (1,)))
        _screen, frame, recognize = game.snapshot("dig", count="(1/4)", timers=TIMERS[1:2], busy_slots=(2,))
        self.assertIsNone(dig.contradiction(settled, frame, recognize))
        self.assertIsNone(dig.contradiction(settled, frame, recognize, slots=False, exact=True))
        self.assertIsNotNone(dig.contradiction(settled, frame, recognize, exact=True))
        _s, same, same_recognize = game.snapshot("dig", count="(1/4)", timers=TIMERS[:1], busy_slots=(1,))
        self.assertIsNone(dig.contradiction(settled, same, same_recognize, exact=True))
        with patch.object(dig, "save_queue", return_value=True):
            later = dig.Later(None, settled, exact=True)
            later(frame, recognize)
        self.assertIs(later.frame, frame)

    def test_risk_382_after_again_a_frame_with_other_slots_between_the_reads_is_not_waited_through(self):
        # Codex p8-spend-r4, 2: the countdowns unread and other busy slots between the two reads of the digging queue
        game = ChoiceGame()
        good = game.snapshot("dig", count="(4/4)", timers=TIMERS, busy_slots=(1, 2, 4), button=None)
        between = game.snapshot("dig", count="(4/4)", timers=(), busy_slots=(1, 2, 3), button=None)
        game.screens = {4: [good, between]}  # after 再次挖掘 (touch 4): the first read, then the frame between
        outcome, rt = play_fitted(game, repeat=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest", "again"])
        self.assertIn(dig.AGAIN_KEY, json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])
        game.end_run.assert_called()

    def test_risk_381_after_again_a_way_back_that_fails_or_raises_ends_the_run(self):
        # Codex p8-spend-r4, 1: the queue read digging, then the way back to the HUD does not get there
        real = dig.to_hud
        for name, outcome_of in (("fails", lambda: False), ("stops", lambda: (_ for _ in ()).throw(dig.Stop("x", []))),
                                 ("raises", lambda: (_ for _ in ()).throw(RuntimeError("delivery")))):
            with self.subTest(name):
                calls = []

                def to_hud(rt, what, **kwargs):
                    calls.append(what)
                    return real(rt, what, **kwargs) if len(calls) == 1 else outcome_of()
                game = ChoiceGame()
                with patch.object(dig, "to_hud", side_effect=to_hud):
                    if name == "raises":
                        with self.assertRaises(RuntimeError):
                            play_fitted(game, repeat=True)
                    else:
                        outcome, _rt = play_fitted(game, repeat=True)
                        self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO + ["harvest", "again"])
                game.end_run.assert_called_once()
        game = ChoiceGame()  # the confirm path's failing way back does not end the run
        calls = []
        with patch.object(dig, "to_hud", side_effect=lambda rt, what, **kw: calls.append(what) or (
                real(rt, what, **kw) if len(calls) == 1 else False)):
            outcome, _rt = play_fitted(game)
        self.assertFalse(outcome)
        game.end_run.assert_not_called()

    def test_again_needs_its_choice_recognised_positively(self):
        # Codex p8-spend-r1, finding 1: each veto alone keeps 再次挖掘 from being tapped (the record taken back).
        class Odd(ChoiceGame):
            nodes = {}

            def recognize(self, where, state, node):
                if where == "choice" and node in self.nodes:
                    return self.nodes[node]
                return super().recognize(where, state, node)
        cases = {
            "another unknown screen": {"choice_screen": Screen("unknown", reason=actions.CONFIRM_LIKE)},
            "an offer word away from the buttons": {"choice_words": [("使用花露", [1000, 300, 120, 30])]},
            "a danger row away from the buttons": {"choice_words": [("前往", [1000, 300, 60, 30])]},
            "a close mark": {"nodes": {actions.MODAL_CLOSE: result([row("", [1000, 120, 40, 40])])}},
            "the close-mark check not run": {"nodes": {actions.MODAL_CLOSE: None}},
            "the duplicate-login check not run": {"nodes": {actions.DUPLICATE_LOGIN: None}},
            "the duck matched (with the arrow: the same reason)": {"nodes": {actions.HUD_DUCK: result([row("", DUCK)])}},
            "the back arrow matched": {"nodes": {actions.BACK_ARROW: result([row("", BACK)])}},
            # Codex p8-spend-r3, 1: a shared forbidden word the whole-frame rows read and the FORBIDDEN read missed
            "a forbidden word only the rows read": {"choice_words": [("删除", [1000, 300, 60, 30])],
                                                   "nodes": {pages.FORBIDDEN: result([])}},
        }
        for name, kwargs in cases.items():
            with self.subTest(name):
                nodes = kwargs.pop("nodes", {})
                game = Odd(**kwargs)
                game.nodes = nodes
                outcome, _rt = play_fitted(game, repeat=True)
                self.assertFalse(outcome)
                self.assertNotIn("again", game.touches)
                pending = json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"]
                self.assertNotIn(dig.AGAIN_KEY, pending)

    def test_with_again_to_follow_the_harvest_tap_frames_must_read_the_inspected_queue(self):
        # Codex p8-spend-r2, 5: the count of total on both tap frames (the slots: tap_on_layer's verify).
        game = ChoiceGame()
        screen, _frame, recognize = game.snapshot("dig")
        binding = SimpleNamespace(valid=lambda rt: True)
        self.assertTrue(dig.harvest_ready(None, binding)(screen, recognize))
        self.assertTrue(dig.harvest_ready(None, binding, (4, 4, (1, 2, 4)))(screen, recognize))
        self.assertFalse(dig.harvest_ready(None, binding, (1, 4, (1,)))(screen, recognize))

    def test_a_later_run_clears_an_again_record_only_on_an_empty_queue(self):
        for name, state, kept in (("digging", RUNNING, True), ("empty", {}, False)):
            with self.subTest(name):
                game = Game(**state)
                path = pending_file(game)
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                                            "pending": {dig.AGAIN_KEY: {"sent_at": "x"}}}), encoding="utf-8")
                outcome, rt = play(game)
                self.assertTrue(outcome, rt.logs)
                pending = json.loads(path.read_text(encoding="utf-8"))["pending"]
                self.assertEqual(dig.AGAIN_KEY in pending, kept)

    def test_a_choice_that_does_not_read_whole_is_never_tapped(self):
        title = ("挖掘产出", TITLE_BOX)
        cases = {
            "only 确认收获": [title, ("确认收获", CONFIRM_BOX)],
            "only 再次挖掘": [title, ("再次挖掘", AGAIN_BOX)],
            "确认收获 twice": [*CHOICE, ("确认收获", [437, 600, 132, 40])],
            "a merged row": [*CHOICE, ("确认收获再次挖掘", [437, 620, 400, 36])],
            "no title": [("确认收获", CONFIRM_BOX), ("再次挖掘", AGAIN_BOX)],
            "the title twice": [*CHOICE, ("挖掘产出", [568, 300, 138, 40])],
            "the title elsewhere": [("挖掘产出", [568, 230, 138, 40]), ("确认收获", CONFIRM_BOX), ("再次挖掘", AGAIN_BOX)],
            "the title with more text": [("挖掘产出预览", TITLE_BOX), ("确认收获", CONFIRM_BOX), ("再次挖掘", AGAIN_BOX)],
            "a 取消 row": [*CHOICE, ("取消", [300, 450, 100, 36])],
            "a 确定 row": [*CHOICE, ("确定", [800, 450, 100, 36])],
            "another 确认 row": [*CHOICE, ("确认", [600, 450, 100, 36])],
            "确认收获 out of place": [title, ("确认收获", [437, 520, 132, 40]), ("再次挖掘", AGAIN_BOX)],
            "再次挖掘 out of place": [title, ("确认收获", CONFIRM_BOX), ("再次挖掘", [740, 559, 132, 38])],
            "确认收获 narrower": [title, ("确认收获", [437, 557, 100, 40]), ("再次挖掘", AGAIN_BOX)],
            # the same button read twice at its place (two overlapping boxes): read once only
            "确认收获 twice at its place": [*CHOICE, ("确认收获", [440, 560, 128, 38])],
            # each within its place, yet the centres 41 px apart vertically: not one row
            "not on one row": [title, ("确认收获", [437, 537, 132, 40]), ("再次挖掘", [708, 579, 132, 38])],
        }
        for what, rows in cases.items():
            for repeat in (False, True):
                with self.subTest(what, repeat=repeat):
                    game = ChoiceGame(choice_rows=rows)
                    outcome, rt = play_fitted(game, repeat=repeat)
                    self.assertFalse(outcome)
                    self.assertEqual(game.touches, INTO + ["harvest"])
                    self.assertEqual(len(stops(rt)), 1)
                    if pending_file(game).exists():  # the again record never written
                        self.assertNotIn(dig.AGAIN_KEY,
                                         json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])

    def test_the_choice_is_read_only_on_an_unknown_frame_or_over_the_dig_page(self):
        for name, screen, tapped in (
                ("over the dig page", Screen("page", {"back": BACK}, title="美鸭梨挖掘"), True),
                ("a modal", Screen("modal", {"close": CLOSE}, title="兑换奖励"), False),
                ("another page", Screen("page", {"back": BACK}, title="美鸭梨挖掘商城"), False),
                ("the HUD", HUD, False),
                ("the quit dialog", Screen("quit_dialog", {"cancel": [440, 400, 120, 40]}), False)):
            with self.subTest(name):
                game = ChoiceGame(layer=False, choice_screen=screen)
                outcome, rt = play_fitted(game)
                if tapped:
                    self.assertTrue(outcome, rt.logs)
                    self.assertEqual(game.touches, INTO + ["harvest", "confirm"] + WAY[2:])
                else:
                    self.assertFalse(outcome)
                    self.assertEqual(game.touches, INTO + ["harvest"])

    def test_a_forbidden_word_anywhere_on_the_choice_refuses_it(self):
        game = ChoiceGame(forbidden=True)
        outcome, rt = play_fitted(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest"])

    def test_an_unrecognised_queue_after_the_harvest_stops_on_the_dig_page(self):
        # plan risk 302: after the harvest only an empty or a digging queue goes back; nothing more is tapped
        game = ChoiceGame(layer=False)
        original = game.action

        def confirm_then_odd(name, target=None, source_frame=None, **fields):
            sent = original(name, target=target, source_frame=source_frame, **fields)
            if game.touches[-1] == "confirm":
                game.count, game.busy_slots = "(2/4)", ()  # a counter and slots that disagree
            return sent
        game.action = confirm_then_odd
        outcome, rt = play_fitted(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm"])  # no back arrow
        self.assertTrue(any("收获之后认不出挖掘队列的状态" in line for line in rt.logs), rt.logs)
        self.assertIn(dig.HARVEST_KEY, json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])
        self.assertTrue(any(call.args[0] == "android_dig_queue" for call in rt.diagnostic.call_args_list))

    def test_a_cost_or_danger_word_by_the_button_refuses_it(self):
        for words, repeat in (([("消耗", [700, 545, 60, 24])], True), ([("消耗", [460, 545, 60, 24])], False),
                              ([("小时", [830, 505, 30, 20])], True)):
            with self.subTest(words=words, repeat=repeat):
                game = ChoiceGame(choice_words=words)
                outcome, rt = play_fitted(game, repeat=repeat)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO + ["harvest"])
                pending = json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"]
                self.assertNotIn(dig.AGAIN_KEY, pending)  # taken back: nothing went down

    def test_an_again_recorded_and_not_seen_to_land_is_never_sent_again(self):
        game = ChoiceGame()
        pending = dig.PendingHarvest(game.root, account.Binding(KEY, None))
        pending.mark(dig.AGAIN_KEY)
        outcome, rt = play_fitted(game, repeat=True)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest"])

    def test_an_unexpected_screen_after_the_harvest_stops_there(self):
        for shown in ("popup", "layer", "quit"):
            with self.subTest(shown):
                game = ChoiceGame()
                game.screens = {3: [game.snapshot(shown)]}
                outcome, rt = play_fitted(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO + ["harvest"])
                self.assertEqual(len(stops(rt)), 1)


class ReviewRound1Tests(unittest.TestCase):
    """Codex p7-dig round 1."""

    def record(self, game):
        path = pending_file(game)
        path.parent.mkdir(parents=True)
        text = json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                           "pending": {dig.HARVEST_KEY: {"sent_at": "x"}}})
        path.write_text(text, encoding="utf-8")
        return path, text

    def test_the_caption_between_two_digging_reads_stops_and_keeps_the_record(self):
        game = Game(**RUNNING)
        path, text = self.record(game)
        between = game.snapshot("dig", count=None, button=CAPTION)
        game.screens = {2: [game.snapshot("dig"), between, game.snapshot("dig")]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO)
        self.assertIs(stops(rt)[0].kwargs["image"], between[1])
        self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_the_counter_and_the_countdowns_must_agree(self):
        game = Game(**{**RUNNING, "count": "(1/4)"})  # four countdowns for one dig
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertIn("认不出挖掘队列的状态", rt.logs[0])
        game = Game(**RUNNING)  # the counter changes between the two reads
        game.screens = {2: [game.snapshot("dig"), game.snapshot("dig", count="(3/4)", timers=TIMERS[:3])]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertIn("认不出挖掘队列的状态", rt.logs[0])
        for name, changes in (("a countdown out of place", {"timers": [("19:10:52", [1159, 251, 76, 21])]}),
                              ("another counter", {"count": "(3/4)", "timers": TIMERS[:3]})):
            with self.subTest(name):  # on the way back: overturns, and the record stays
                game = Game(**RUNNING)
                path, text = self.record(game)
                game.screens = {2: [game.snapshot("dig"), game.snapshot("dig"), game.snapshot("dig", **changes)]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, WAY)
                self.assertIn("认不出挖掘队列的状态", rt.logs[0])
                self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_a_harvest_choice_on_screen_is_never_tapped_through(self):
        for name, words in (("both", ("确认收获", "再次挖掘")), ("one", ("确认收获",)), ("the other", ("再次挖掘",))):
            with self.subTest(name):  # what a run stopped after the tap may leave over the dig page
                game = Game(start="dig", harvest=words)
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, [])
                self.assertEqual(len(stops(rt)), 1)

    def test_a_stop_requested_while_the_record_is_cleared_reports_nothing(self):
        game = Game(**RUNNING)
        self.record(game)
        original = dig.PendingHarvest.clear

        def clear(pending, key):
            original(pending, key)
            game.requested = True
        with patch.object(dig.PendingHarvest, "clear", clear):
            outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(rt.logs, [])

    @patch.object(dig, "CHOICE_FITTED", False)  # the unfitted path: stop after the harvest tap
    def test_a_sent_harvest_is_reported_even_when_no_frame_follows(self):
        game = Game(**FINISHED)
        game.screens = {3: [(None, None, None)]}  # the first capture after the tap fails, no stop
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(len(rt.logs), 1)
        self.assertIn("已点了一次「一键收获」", rt.logs[0])
        self.assertIn("之后的画面没能保存", rt.logs[0])

    def test_the_harvest_tap_carries_the_confirming_frame_and_a_finite_deadline(self):
        import math
        game = Game(**FINISHED)
        play(game)
        target, latest, deadline = game.sends[-1]
        self.assertEqual(target, HARVEST_TAP)
        self.assertTrue(latest)
        self.assertTrue(isinstance(deadline, float) and math.isfinite(deadline))




class ReviewRound2Tests(unittest.TestCase):
    """Codex p7-dig round 2."""

    def test_an_unsettled_frame_between_the_reads_that_contradicts_the_first_stops(self):
        cases = (("caption read only in its own roi", RUNNING, {"count": None, "button": CAPTION, "caption_full": False}),
                 ("a countdown between empty reads", {}, {"count": None, "timers": TIMERS[:1]}),
                 ("a countdown out of place", RUNNING, {"count": None, "timers": [("19:10:52", [1159, 251, 76, 21])]}))
        for name, start, between in cases:
            with self.subTest(name):
                game = Game(**start)
                path = pending_file(game)
                path.parent.mkdir(parents=True)
                text = json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                                   "pending": {dig.HARVEST_KEY: {"sent_at": "x"}}})
                path.write_text(text, encoding="utf-8")
                odd = game.snapshot("dig", **between)
                game.screens = {2: [game.snapshot("dig"), odd, game.snapshot("dig")]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO)
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])
                self.assertEqual(path.read_text(encoding="utf-8"), text)
        # Nothing contradicting on an unsettled frame (the counter not read yet): waited through as before.
        game = Game(**RUNNING)
        game.screens = {2: [game.snapshot("dig"), game.snapshot("dig", count=None), game.snapshot("dig")]}
        self.assertTrue(play(game)[0])

    def test_a_harvest_choice_on_any_frame_of_the_way_stops_there(self):
        # on the start look only (the tap frames would not show it), on the duck tap frames (after the start look and
        # tap_duck's own look), while waiting
        for name, start, at, index in (("start look", "dig", 0, 0), ("duck deciding frame", "hud", 0, 2),
                                       ("duck confirming frame", "hud", 0, 3), ("menu wait", "hud", 1, 0)):
            with self.subTest(name):
                game = Game(start=start)
                where = "menu" if name == "menu wait" else start
                odd = game.snapshot(where, choice=True)
                game.screens = {at: [game.snapshot(where) for _ in range(index)] + [odd]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, ["duck"] if at == 1 else [])
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])




def bare(shown):
    """``shown`` (a dig-page snapshot) as a frame on which nothing is recognised (no title, no back arrow) while its
    queue evidence still reads."""
    _screen, frame, recognize = shown
    return UNKNOWN, frame, lambda node, override=None: MISS if node == actions.BACK_ARROW else recognize(node)


class ReviewRound3Tests(unittest.TestCase):
    """Codex p7-dig round 3."""

    def record(self, game):
        path = pending_file(game)
        path.parent.mkdir(parents=True)
        text = json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                           "pending": {dig.HARVEST_KEY: {"sent_at": "x"}}})
        path.write_text(text, encoding="utf-8")
        return path, text

    def test_two_different_counters_are_no_counter_and_contradict(self):
        for order in (["(4/4)", "(0/4)"], ["(0/4)", "(4/4)"]):
            with self.subTest(order=order):
                game = Game(**FINISHED)  # a clean first read, then tap frames with both counters: no harvest
                odd = game.snapshot("dig", counts=order)
                game.screens = {2: [game.snapshot("dig"), odd, odd]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO)
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])
                game = Game()  # an empty first read, then such a frame between the reads: stops, the record stays
                path, text = self.record(game)
                odd = game.snapshot("dig", counts=order)
                game.screens = {2: [game.snapshot("dig"), odd, game.snapshot("dig")]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])
                self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_queue_evidence_on_a_frame_with_nothing_recognised_is_not_waited_past(self):
        cases = (("caption in its roi", RUNNING, {"count": None, "button": CAPTION, "caption_full": False}),
                 ("a countdown on empty", {}, {"count": None, "timers": TIMERS[:1]}),
                 ("a countdown out of place", RUNNING, {"count": None, "timers": [("19:10:52", [1159, 251, 76, 21])]}),
                 ("another counter", RUNNING, {"count": "(2/4)", "timers": TIMERS[:2]}))
        for name, start, changes in cases:
            for where in ("between the reads", "after the back arrow"):
                with self.subTest(name=name, where=where):
                    game = Game(**start)
                    path, text = self.record(game)
                    odd = bare(game.snapshot("dig", **changes))
                    if where == "between the reads":
                        game.screens = {2: [game.snapshot("dig"), odd, game.snapshot("dig")]}
                    else:
                        game.screens = {3: [odd]}  # right after the dig page's back arrow
                    outcome, rt = play(game)
                    self.assertFalse(outcome)
                    images = [c.kwargs["image"] for c in rt.diagnostic.call_args_list]
                    self.assertTrue(any(image is odd[1] for image in images))
                    self.assertEqual(path.read_text(encoding="utf-8"), text)
        # A bare frame without queue evidence is a transition as before, also for an empty result (no slot check).
        game = Game(**RUNNING)
        game.screens = {3: [bare(game.snapshot("dig", count=None, timers=()))]}
        self.assertTrue(play(game)[0])

    def test_the_duck_first_look_is_checked_too(self):
        for name, changes in (("harvest choice", {"choice": True}), ("reward layer", {"layer": True})):
            with self.subTest(name):
                game = Game()
                odd = game.snapshot("hud", **changes)
                game.screens = {0: [game.snapshot("hud"), odd]}  # the start look, then tap_duck's own look
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, [])
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    def test_a_displaced_or_doubled_caption_is_evidence_even_while_opening(self):
        game = Game(**FINISHED)
        for name, rows in (("doubled", [CAPTION, ("一键收获", [1168, 630, 81, 30])]),
                           ("displaced", [("键收获", [1100, 664, 81, 30])])):
            with self.subTest(name):
                _screen, _frame, recognize = game.snapshot("dig", caption_full=False)
                fake = lambda node, override=None, r=recognize, rows=rows: (  # noqa: E731
                    result([row(*item) for item in rows]) if node == dig.HARVEST_ALL else r(node))
                self.assertTrue(dig.evidence(fake, caption=True))
        _screen, _frame, recognize = game.snapshot("dig", caption_full=False)
        self.assertFalse(dig.evidence(recognize, caption=True))  # once, in its place: the page's own
        self.assertTrue(dig.evidence(recognize))




class NarrowReviewTests(unittest.TestCase):
    """Codex p7-dig narrow review (after round 3)."""

    def test_two_counters_on_the_opening_frame_stop_there(self):
        for order in (["(4/4)", "(0/4)"], ["(0/4)", "(4/4)"]):
            with self.subTest(order=order):
                game = Game()
                odd = game.snapshot("dig", counts=order)
                game.screens = {2: [odd]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO)
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    def test_a_plausible_other_counter_beside_a_junk_row_contradicts(self):
        for where in ("between the reads", "on the way back"):
            with self.subTest(where):
                game = Game(**RUNNING)
                path = pending_file(game)
                path.parent.mkdir(parents=True)
                text = json.dumps({"schema_version": 1, "scope": "android_game_account", "account": KEY,
                                   "pending": {dig.HARVEST_KEY: {"sent_at": "x"}}})
                path.write_text(text, encoding="utf-8")
                odd = game.snapshot("dig", counts=["(2/4)", "(9/4)"], timers=TIMERS[:2])
                game.screens = {2: [game.snapshot("dig"), odd, game.snapshot("dig")]} if where.startswith("between") \
                    else {2: [game.snapshot("dig"), game.snapshot("dig"), odd]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertTrue(any(c.kwargs["image"] is odd[1] for c in rt.diagnostic.call_args_list))
                self.assertEqual(path.read_text(encoding="utf-8"), text)




def masked(shown, *nodes):
    """``shown`` with ``nodes`` not read on it (OCR flicker beside a scene particle)."""
    screen, frame, recognize = shown
    return screen, frame, lambda node, override=None: MISS if node in nodes else recognize(node, override)


def titled(shown, screen):
    """``shown`` classified as ``screen`` instead (a title not read, or read as another one)."""
    return screen, shown[1], shown[2]


TITLE_UNREAD = Screen("unknown", reason=actions.TITLE_UNREAD)
HUD_UNREAD = Screen("unknown", reason=actions.HUD_TEXT_UNREAD)
FADING = Screen("unknown", reason="返回箭头被压暗了，前面可能有认不出的弹窗")


def fading_page(harvest=()):
    """A page fading in (pages.fading): only the back arrow matched, dimmed (its lit check misses); ``harvest``:
    harvest-like texts read on it too."""
    def recognize(node, override=None):
        if node == dig.HARVEST_LIKE:
            return result([row(text, [1150, 200, 90, 30]) for text in harvest])
        return result([row("", BACK)]) if node == actions.BACK_ARROW else MISS
    return FADING, np.zeros((720, 1280, 3), np.uint8), recognize


def moved(shown, node, box):
    """``shown`` with ``node`` read at ``box`` instead."""
    screen, frame, recognize = shown
    return screen, frame, lambda n, override=None: result([row("美鸭梨挖掘", box)]) if n == node \
        else recognize(n, override)


def choice_frame(game, rows):
    """A frame of ``game``'s choice on which only ``rows`` (of the choice's wording) are read, the dig page's back
    arrow matched beneath it (dimmed: something is recognised, so the frame is no mere transition)."""
    screen, frame, recognize = game.snapshot("choice")

    def read(node, override=None):
        if node == actions.BACK_ARROW:
            return result([row("", BACK)])
        saved, game.choice_rows = game.choice_rows, list(rows)
        try:
            return recognize(node, override)
        finally:
            game.choice_rows = saved
    return screen, frame, read


class SettleTests(unittest.TestCase):
    """A frame on which what a step needs is not read (OCR flicker beside a scene particle, a page fading in) is read
    again within the step's own wait; a tap still needs everything on both of its own frames; another screen, a layer,
    a harvest choice, a contradicting read or a guard refusal still stops at once; a flicker that outlasts the wait
    stops with nothing sent. 再次挖掘 (it spends) stays as strict as before."""

    def test_the_menu_fading_in_or_its_title_unread_is_waited_through(self):
        game = Game()
        menu = game.snapshot("menu")
        # at touch 1 (after the duck): the menu's wait, then the entry's tap frames
        game.screens = {1: [fading_page(), titled(menu, TITLE_UNREAD), titled(game.snapshot("hud"), HUD_UNREAD), menu]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(game.screens[1], [])

    def test_a_page_fading_past_the_allowance_stops(self):
        game = Game()
        game.screens = {1: [fading_page() for _ in range(12)] + [game.snapshot("menu")]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck"])
        self.assertEqual(len(stops(rt)), 1)
        self.assertTrue(game.screens[1])
        game = Game()  # with harvest-like text on it (positive evidence): no transition, it stops at once
        odd = fading_page(("可收获",))
        game.screens = {1: [odd, game.snapshot("menu")]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck"])
        self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    def test_the_entry_unread_on_tap_frames_is_read_again_and_tapped_on_two_frames_that_read_it(self):
        game = Game()
        menu = game.snapshot("menu")
        flicker = masked(menu, dig.MENU_DIG)
        # the menu's wait; a deciding frame without the entry; a confirming one without it; then both with it
        game.screens = {1: [menu, flicker, menu, flicker, menu, menu]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(game.screens[1], [])

    def test_another_screen_layer_or_guard_while_the_entry_is_unread_stops_at_once(self):
        cases = {"another page": lambda g: g.snapshot("mail"), "a layer": lambda g: g.snapshot("menu", layer=True),
                 "a harvest choice": lambda g: g.snapshot("menu", choice=True),
                 "a dig word by the entry": lambda g: Game(words={"menu": [("选择物资", [330, 380, 100, 30])]})
                 .snapshot("menu")}
        for name, odd in cases.items():
            with self.subTest(name):
                game = Game()
                menu = game.snapshot("menu")
                game.screens = {1: [menu, masked(menu, dig.MENU_DIG), odd(game)] + [menu] * 4}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, ["duck"])
                self.assertEqual(len(game.screens[1]), 4)  # stopped on that frame
                self.assertEqual(len(stops(rt)), 1)

    def test_a_layer_or_harvest_choice_with_the_entry_unread_stops_at_once(self):
        # The entry unread on that frame too: only the layer or the choice tells it from a flicker.
        for name, changes in (("a layer", {"layer": True}), ("a harvest choice", {"choice": True})):
            with self.subTest(name):
                game = Game()
                menu = game.snapshot("menu")
                odd = masked(game.snapshot("menu", **changes), dig.MENU_DIG)
                game.screens = {1: [menu, odd] + [menu] * 4}  # the menu's wait, then the entry's deciding frame
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, ["duck"])
                self.assertEqual(len(game.screens[1]), 4)  # stopped on that frame, no tap on the good ones after
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    def test_the_entry_read_out_of_place_on_its_confirming_frame_is_no_flicker(self):
        game = Game()
        menu = game.snapshot("menu")
        game.screens = {1: [menu, menu, moved(menu, dig.MENU_DIG, [326, 420, 108, 25])] + [menu] * 4}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck"])
        self.assertEqual(len(game.screens[1]), 4)

    def test_the_dig_page_whose_queue_or_title_is_not_read_yet_is_waited_through_while_opening(self):
        game = Game()
        unsettled = game.snapshot("dig", count=None)
        # past TRANSITION_ALLOWANCE: the dig page without its counter, and with its title not read
        game.screens = {2: [unsettled] * 6 + [titled(unsettled, TITLE_UNREAD)] * 2}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        # With harvest-like text on it (evidence), such a frame stops with that frame.
        game = Game()
        odd = game.snapshot("dig", count=None, harvest=("可收获",))
        game.screens = {2: [game.snapshot("dig", count=None), odd] + [game.snapshot("dig")] * 3}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO)
        self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    def test_an_unknown_first_read_is_read_again(self):
        game = Game()  # a bright slot beside the empty counter on the first frame: unknown, then empty twice
        game.screens = {2: [game.snapshot("dig", busy_slots=(2,))]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(rt.logs, ["美鸭梨挖掘：没有可收获的挖掘。"])
        rt.diagnostic.assert_not_called()

    def test_an_unknown_second_read_that_agrees_is_read_again_and_one_that_differs_decides(self):
        game = Game(**RUNNING)  # a countdown not read on the second frame
        game.screens = {2: [game.snapshot("dig"), game.snapshot("dig", timers=TIMERS[:0])]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(rt.logs, [RUNNING_LOG])
        game = Game(**RUNNING)  # another counter: decided at once by that frame, as unknown
        odd = game.snapshot("dig", count="(3/4)", timers=TIMERS[:3])
        game.screens = {2: [game.snapshot("dig"), odd]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
        self.assertIs(queue[0].kwargs["image"], odd[1])

    def test_the_dig_page_back_arrow_unread_landmarks_are_read_again(self):
        game = Game()
        clean, flicker = game.snapshot("dig"), game.snapshot("dig", count=None)
        # two reads, the way back's look, a deciding frame without the counter, a confirming one without it, then two
        game.screens = {2: [clean, clean, clean, flicker, clean, flicker, clean, clean]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(game.screens[2], [])
        game = Game()  # the menu's back arrow not read on its deciding frame
        menu = game.snapshot("menu")
        game.screens = {3: [menu, masked(menu, actions.BACK_ARROW), menu, menu]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(game.screens[3], [])

    def test_a_back_arrow_out_of_place_is_read_again_on_the_menu_only(self):
        # The dig page with its landmarks read: no flicker, it stops; the menu (no landmarks): read again.
        game = Game()
        clean = game.snapshot("dig")
        game.screens = {2: [clean] * 4 + [moved(clean, actions.BACK_ARROW, [37, 90, 40, 40])] + [clean] * 4}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO)
        self.assertEqual(len(game.screens[2]), 4)
        game = Game()
        menu = game.snapshot("menu")
        game.screens = {3: [menu, menu, moved(menu, actions.BACK_ARROW, [37, 90, 40, 40]), menu, menu]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(game.screens[3], [])

    def test_a_layer_or_harvest_choice_with_the_dig_landmarks_unread_stops_the_back_arrow(self):
        # The counter unread on that frame too: only the layer or the choice tells it from a flicker.
        for name, changes in (("a layer", {"layer": True}), ("a harvest choice", {"choice": True})):
            with self.subTest(name):
                game = Game()
                clean = game.snapshot("dig")
                odd = game.snapshot("dig", count=None, **changes)
                # two reads, the way back's look, then the back arrow's deciding frame
                game.screens = {2: [clean, clean, clean, odd] + [clean] * 4}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO)
                self.assertEqual(len(game.screens[2]), 4)
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    def test_the_dig_page_landmarks_never_read_stop_the_way_back_with_nothing_sent(self):
        game = Game()
        clean = game.snapshot("dig")
        game.screens = {2: [clean, clean, clean] + [game.snapshot("dig", count=None) for _ in range(60)]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO)
        self.assertTrue(game.screens[2])
        self.assertEqual(len(stops(rt)), 1)

    def test_a_contradicting_frame_while_the_back_arrow_is_read_again_still_overturns_or_stops(self):
        game = Game()
        clean = game.snapshot("dig")
        busy = game.snapshot("dig", count=None, harvest=("可收获",))  # Later sees it on the refusing frame
        game.screens = {2: [clean, clean, clean, busy, clean, clean]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
        self.assertIs(queue[0].kwargs["image"], busy[1])
        game = Game()
        game.screens = {2: [clean, clean, clean, game.snapshot("dig", count=None), game.snapshot("dig", choice=True)]
                        + [clean] * 4}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO)
        self.assertEqual(len(game.screens[2]), 4)

    def test_after_a_back_arrow_frames_whose_title_flickered_are_waited_through(self):
        game = Game()
        dig_page = game.snapshot("dig")
        misread = titled(dig_page, Screen("page", {"back": BACK}, title="美鸭梨挖"))
        menu, hud = game.snapshot("menu"), game.snapshot("hud")
        game.screens = {3: [misread, titled(dig_page, TITLE_UNREAD), titled(menu, TITLE_UNREAD), menu],
                        4: [titled(hud, HUD_UNREAD), hud]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, WAY)
        self.assertEqual(game.screens, {3: [], 4: []})

    def test_a_dig_page_with_its_title_misread_after_its_back_arrow_is_still_queue_evidence(self):
        game = Game()
        busy = titled(game.snapshot("dig", count="(1/4)"), Screen("page", {"back": BACK}, title="美鸭梨挖"))
        game.screens = {3: [busy]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, WAY)
        queue = [c for c in rt.diagnostic.call_args_list if c.args[0] == "android_dig_queue"]
        self.assertIs(queue[0].kwargs["image"], busy[1])
        self.assertIn("认不出挖掘队列的状态", rt.logs[0])

    def test_after_a_back_arrow_a_title_misread_without_the_dig_header_stops(self):
        for name, title in (("the menu misread", "美鸭梨。"), ("another page", "邮件8/300")):
            with self.subTest(name):
                game = Game()
                odd = titled(game.snapshot("menu"), Screen("page", {"back": BACK}, title=title))
                game.screens = {3: [odd]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, ["duck", "entry", "back"])
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    @patch.object(dig, "CHOICE_FITTED", False)  # the unfitted path: stop after the harvest tap
    def test_the_harvest_caption_unread_on_tap_frames_is_read_again_and_tapped_on_two_frames(self):
        game = Game(**FINISHED)
        clean = game.snapshot("dig")
        cases = {"caption": game.snapshot("dig", button=None), "counter": game.snapshot("dig", count=None)}
        for name, flicker in cases.items():
            with self.subTest(name):
                game = Game(**FINISHED)
                # the first read, a deciding frame without it, a confirming one without it, then two frames with it
                game.screens = {2: [clean, flicker, clean, flicker, clean, clean]}
                outcome, rt = play(game)
                self.assertFalse(outcome)  # unfinished by design after the tap
                self.assertEqual(game.touches, INTO + ["harvest"])
                self.assertEqual(game.screens[2], [])
                self.assertEqual(stops(rt), [])
                self.assertIn(dig.HARVEST_KEY, json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])

    def test_another_screen_or_a_layer_on_a_harvest_tap_frame_stops_at_once(self):
        for name, odd in (("another page", lambda g: g.snapshot("mail")),
                          ("a layer over an unsettled queue", lambda g: g.snapshot("dig", count=None, layer=True))):
            with self.subTest(name):
                game = Game(**FINISHED)
                clean = game.snapshot("dig")
                game.screens = {2: [clean, clean, odd(game)] + [clean] * 4}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO)
                self.assertEqual(len(game.screens[2]), 4)
                self.assertEqual(json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"], {})

    def test_the_harvest_choice_not_read_whole_is_waited_through_and_confirmed_on_two_whole_frames(self):
        game = ChoiceGame(layer=False)
        title, confirm = ("挖掘产出", TITLE_BOX), ("确认收获", CONFIRM_BOX)
        part, part2 = choice_frame(game, [title, confirm]), choice_frame(game, [confirm])
        full = game.snapshot("choice")
        game.screens = {3: [part, part2, full,  # the choice's wait (after 一键收获)
                            part, full,  # 确认收获's first look, read again
                            part2,  # a deciding frame not read whole
                            full, part,  # a confirming frame not read whole
                            full, full],  # both tap frames whole: 确认收获
                        4: [part2, game.snapshot("dig", count="(0/4)", button=None, busy_slots=())]}
        outcome, rt = play_fitted(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm"] + WAY[2:])
        self.assertEqual(game.screens, {3: [], 4: []})

    def test_the_choice_never_read_whole_stops_without_the_confirm(self):
        game = ChoiceGame(layer=False)
        part = choice_frame(game, [("挖掘产出", TITLE_BOX), ("确认收获", CONFIRM_BOX)])
        game.screens = {3: [game.snapshot("choice")] + [part] * 60}
        outcome, rt = play_fitted(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest"])
        self.assertTrue(game.screens[3])
        self.assertEqual(len(stops(rt)), 1)

    def test_choice_wording_over_another_screen_or_beside_a_forbidden_word_stops_the_choice_wait(self):
        for name in ("over a modal", "beside a forbidden word"):
            with self.subTest(name):
                game = ChoiceGame(layer=False)
                full, part = game.snapshot("choice"), choice_frame(game, [("确认收获", CONFIRM_BOX)])
                if name == "over a modal":
                    odd = titled(part, Screen("modal", {"close": CLOSE}, title="兑换奖励"))
                else:
                    odd = (part[0], part[1], lambda node, override=None, r=part[2]: (
                        result([row("购买", [600, 300, 60, 30])]) if node == pages.FORBIDDEN else r(node, override)))
                game.screens = {3: [odd] + [full] * 4}  # the choice's wait right after 一键收获
                outcome, rt = play_fitted(game)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO + ["harvest"])
                self.assertEqual(len(game.screens[3]), 4)
                self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    def test_again_is_as_strict_as_before(self):
        # 再次挖掘 spends: a first look or a deciding frame not read whole stops at once, the record taken back
        for name, before in (("first look", 1), ("deciding frame", 2)):
            with self.subTest(name):
                game = ChoiceGame()
                full = game.snapshot("choice")
                part = choice_frame(game, [("挖掘产出", TITLE_BOX), ("再次挖掘", AGAIN_BOX)])
                game.screens = {3: [full] * before + [part] + [full] * 4}
                outcome, rt = play_fitted(game, repeat=True)
                self.assertFalse(outcome)
                self.assertEqual(game.touches, INTO + ["harvest"])
                self.assertEqual(len(game.screens[3]), 4)  # stopped on that frame
                self.assertNotIn(dig.AGAIN_KEY, json.loads(pending_file(game).read_text(encoding="utf-8"))["pending"])

    def test_another_dialog_while_the_choice_is_not_read_whole_still_stops_at_once(self):
        for name, rows in (("a 取消 row", [("确认收获", CONFIRM_BOX), ("取消", [300, 450, 100, 36])]),
                           ("a row out of place", [("确认收获", [437, 500, 132, 40])]), ("no wording at all", [])):
            for when in ("wait", "first look"):
                with self.subTest(name, when=when):
                    game = ChoiceGame(layer=False)
                    full, part = game.snapshot("choice"), choice_frame(game, [("确认收获", CONFIRM_BOX)])
                    lead = [part] if when == "wait" else [full, part]
                    game.screens = {3: lead + [choice_frame(game, rows)] + [full] * 4}
                    outcome, rt = play_fitted(game)
                    self.assertFalse(outcome)
                    self.assertEqual(game.touches, INTO + ["harvest"])
                    self.assertEqual(len(game.screens[3]), 4)

    def test_after_the_confirm_the_choice_leaving_is_waited_through_and_a_choice_over_the_page_stops(self):
        game = ChoiceGame(layer=False)
        game.screens = {4: [choice_frame(game, [("确认收获", CONFIRM_BOX)])]}
        outcome, rt = play_fitted(game)
        self.assertTrue(outcome, rt.logs)
        game = ChoiceGame(layer=False)  # the queue readable beneath, but a harvest choice on the frame: not read
        odd = game.snapshot("dig", count="(0/4)", button=None, busy_slots=(), choice=True)
        game.screens = {4: [odd]}
        outcome, rt = play_fitted(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm"])
        self.assertIs(stops(rt)[0].kwargs["image"], odd[1])

    def test_the_layer_leaving_after_it_was_closed_is_waited_through_but_not_before(self):
        game = ChoiceGame()
        leaving = game.snapshot("dig", count="(0/4)", button=None, busy_slots=(), layer=True)
        game.screens = {5: [leaving, leaving]}  # after the dismiss
        outcome, rt = play_fitted(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm", "dismiss"] + WAY[2:])
        game = ChoiceGame()  # right after 确认收获 (the layer may come): the page with the layer's texts stops
        game.screens = {4: [leaving]}
        outcome, rt = play_fitted(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm"])

    def test_the_layer_not_read_whole_on_tap_frames_is_read_again_before_its_dismiss(self):
        game = ChoiceGame()
        layer = game.snapshot("layer")
        part = masked(layer, dig.LAYER_HINT)
        # settle_dig's frame (the layer), a deciding frame not whole, a confirming one not whole, then two whole
        game.screens = {4: [layer, part, layer, part, layer, layer]}
        outcome, rt = play_fitted(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm", "dismiss"] + WAY[2:])
        self.assertEqual(game.screens[4], [])
        game = ChoiceGame()  # never whole: no dismiss
        game.screens = {4: [layer] + [part] * 60}
        outcome, rt = play_fitted(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm"])
        self.assertTrue(game.screens[4])
        game = ChoiceGame()  # no layer text at all on a tap frame: another screen, stops at once
        blank = (UNKNOWN, np.zeros((720, 1280, 3), np.uint8), lambda node, override=None: MISS)
        game.screens = {4: [layer, blank] + [layer] * 4}
        outcome, rt = play_fitted(game)
        self.assertFalse(outcome)
        self.assertEqual(len(game.screens[4]), 4)
        game = ChoiceGame()  # the whole layer with something at the point: no flicker, stops at once
        screen, frame, recognize = layer
        busy = (screen, frame, lambda node, override=None: result([row("前往", [600, 600, 60, 30])])
                if node == actions.PAGE_TITLE else recognize(node, override))
        game.screens = {4: [layer, busy] + [layer] * 4}
        outcome, rt = play_fitted(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, INTO + ["harvest", "confirm"])
        self.assertEqual(len(game.screens[4]), 4)


class ClassifyTests(unittest.TestCase):
    def test_countdowns_and_the_harvest_aim(self):
        self.assertEqual(dig.countdowns(result([row(*item) for item in TIMERS])), [69052] * 4)
        self.assertEqual(dig.countdowns(MISS), [])
        self.assertIsNone(dig.countdowns(result([row("19:10:52", [1159, 120, 76, 21])])))  # above slot 1
        self.assertIsNone(dig.countdowns(result([row("19:10", TIMERS[0][1])])))
        self.assertEqual(dig.clock(69052), "19:10:52")
        self.assertEqual(dig.clock(59), "0:00:59")
        point, around = dig.harvest_aim(CAPTION[1])
        self.assertEqual(point, HARVEST_TAP)
        self.assertEqual(around, [1164, 601, 85, 93])
        self.assertEqual(dig.harvest_aim(CAPTION_FULL[1])[0], [1197, 636])
        self.assertTrue(dig.own_row("键收获", CAPTION_FULL[1], CAPTION[1]))
        self.assertTrue(dig.own_row("一键 收获", CAPTION_FULL[1], CAPTION[1]))
        self.assertFalse(dig.own_row("键收获 消耗", CAPTION_FULL[1], CAPTION[1]))
        self.assertFalse(dig.own_row("键收获", [1150, 661, 83, 35], CAPTION[1]))
        self.assertIsNone(dig.harvest_button(result([row(*CAPTION), row(*CAPTION_FULL)])))

    def test_classify(self):
        caption, timers = result([row(*CAPTION)]), result([row(*item) for item in TIMERS])
        full = result([row(*CAPTION_FULL)])
        self.assertEqual(dig.classify((4, 4), MISS, timers, MISS, (1,)), ("running", 69052, None))
        self.assertEqual(dig.classify((4, 4), full, MISS, caption, (1,)), ("harvest", None, tuple(CAPTION[1])))
        self.assertEqual(dig.classify((0, 4), MISS, MISS, MISS, ()), ("empty", None, None))
        for args in (((4, 4), full, timers, caption, ()), ((4, 4), MISS, timers, caption, ()),
                     ((0, 4), MISS, timers, MISS, ()), ((4, 4), MISS, MISS, MISS, ()), (None, MISS, timers, MISS, ()),
                     ((2, 3), MISS, timers, MISS, ())):
            self.assertEqual(dig.classify(*args)[0], "unknown", args)

    def test_the_caption_in_its_place_is_no_evidence_of_another_screen(self):
        game = Game(**FINISHED)
        _screen, _frame, recognize = game.snapshot("dig")
        self.assertFalse(dig.evidence(recognize, caption=True))
        self.assertTrue(dig.evidence(recognize))  # only while the page is being opened
        self.assertFalse(dig.harvest_choice(recognize))
        _screen, _frame, recognize = game.snapshot("dig", harvest=("确认收获",))
        self.assertTrue(dig.evidence(recognize, caption=True))
        self.assertTrue(dig.harvest_choice(recognize))
        _screen, _frame, recognize = game.snapshot("dig", button=None, harvest=("一键收获",))
        self.assertTrue(dig.evidence(recognize, caption=True))
        self.assertTrue(dig.harvest_choice(lambda node, override=None: None))  # a check that could not run

    def test_the_product_node_matches_the_survey_target(self):
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import probe  # noqa: E402
        if not (ROOT / "resource_android").is_dir():
            return
        nodes = json.loads((ROOT / "resource_android/pipeline/android_dig.json").read_text(encoding="utf-8"))
        survey = probe.SURVEY_OCR[probe.DIG_HARVEST_ALL]
        self.assertEqual(probe.DIG_HARVEST_ALL, dig.HARVEST_ALL)
        self.assertEqual((nodes[dig.HARVEST_ALL]["roi"], nodes[dig.HARVEST_ALL]["expected"]),
                         (survey["roi"], survey["expected"]))
        self.assertEqual(dig.HARVEST_LABEL.pattern, survey["expected"])
        self.assertEqual(dig.HARVEST_FROM_LABEL, probe.HARVEST_ICON_FROM_LABEL)
        countdown = re.compile(nodes[dig.COUNTDOWN]["expected"])
        for text, hit in (("19:10:52", True), ("0:00:59", True), ("19:10", False), ("挖掘", False)):
            self.assertEqual(bool(countdown.search(text)), hit, text)


class ViewTests(unittest.TestCase):
    def test_counter_text(self):
        for text, expected in (("(0/4)", (0, 4)), ("（1／4）", (1, 4)), ("2/4", (2, 4)), ("( 0 / 4 )", (0, 4)),
                               ("5/4", None), ("0/0", None), ("挖掘队列", None), ("(0/4) 1", None)):
            recognize = lambda node, override=None, t=text: result([row(t, COUNT)])  # noqa: E731
            self.assertEqual(dig.read_count(recognize), expected, text)

    def test_the_title_must_be_exact(self):
        game = Game()
        _screen, frame, recognize = game.snapshot("dig")
        for title in ("美鸭梨", "美鸭梨挖掘 1", "挖掘"):
            screen = Screen("page", {"back": BACK}, title=title)
            self.assertIsNone(dig.read_view(screen, frame, recognize), title)


class EntryTests(unittest.TestCase):
    def rt(self):
        rt = SimpleNamespace(stopped=False, logs=[], ui=SimpleNamespace(find_menu_entry=Mock(return_value=False)),
                             main=Mock(return_value=True), diagnostic=Mock(),
                             context=SimpleNamespace(get_node_data=Mock(return_value={})))
        rt.log = lambda text, **kwargs: rt.logs.append(text)
        return rt

    def test_android_never_reads_targets_or_sends_statistics(self):
        # Through the task's action (nikki.android.dig -> dig.run, the old Gameplay.dig's Android branch).
        from collection import statistics
        from android import task_actions
        refuse = Mock(side_effect=AssertionError("statistics on Android"))
        for name, changes in (("empty", {}), ("running", RUNNING), ("busy", {"count": "(2/4)"})):
            with self.subTest(name):
                game = Game(**changes)
                rt = runtime(game)
                rt.ui = SimpleNamespace(find_menu_entry=refuse)
                rt.main, rt.context = refuse, SimpleNamespace(get_node_data=refuse)
                with patch.object(task_actions, "_runtime", return_value=rt), \
                        patch.object(statistics, "upload", refuse), \
                        patch.object(statistics, "sync_task_stats", refuse), \
                        patch.object(statistics, "is_task_stats_enabled", refuse), patched(game):
                    outcome = task_actions.DigAction.run.__wrapped__(None, None, None)
                self.assertEqual(outcome, name != "busy")
                self.assertEqual(game.touches, WAY)
        refuse.assert_not_called()

    def test_the_module_imports_no_statistics_and_names_no_spending_node(self):
        tree = ast.parse((ROOT / "agent/android/dig.py").read_text(encoding="utf-8"))
        docstrings = {id(body[0].value) for node in ast.walk(tree)
                      if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and (body := node.body)
                      and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)}
        imported, names = set(), set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module or "")
            elif isinstance(node, ast.Name):
                names.add(node.id)
            elif isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                names.add(node.value)
        self.assertFalse({name for name in imported if "collection" in name or "statistics" in name}, imported)
        code = " ".join(names)  # identifiers and string constants, docstrings left out
        for name in ("observe_dig_targets", "_read_dig_target_names", "MaaNikki_Dig_Again", "MaaNikki_Dig_Gather",
                     "MaaNikki_Dig_GatherConfirm", "DigRepeat", "upload", "statistics", "get_node_data"):
            self.assertNotIn(name, code)


class ResourceTests(unittest.TestCase):
    def test_tier_note_nodes_and_words(self):
        task = overlay_task("MaaNikki_Android_Dig")
        self.assertEqual(task["controller"], ["nikki_android"])  # the old list's "experimental"
        self.assertTrue(task["label"].endswith("（预览）"))  # verified only after device runs
        note = task["description"]
        # The fact a user must not miss leads the note: no new dig unless the switch is on.
        self.assertTrue(note.startswith("美鸭梨挖掘默认从不开始新的挖掘；只有打开「收获后再次挖掘」才会点「再次挖掘」。"), note)
        # And what has never run is said plainly (CHOICE_FITTED: the task end to end, 再次挖掘 never).
        for words in ("没有可收获的挖掘", "「挖掘产出」", "点一次「确认收获」", "不上传挖掘统计", "还在挖就报告剩余时间",
                      "算未完成", "还没有用这个任务从头到尾跑过", "「再次挖掘」从没在安卓上点过"):
            self.assertIn(words, note)
        if not (ROOT / "resource_android").is_dir():  # the release source archive does not list it (plan risk 13)
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        nodes = json.loads((ROOT / "resource_android/pipeline/android_dig.json").read_text(encoding="utf-8"))
        self.assertEqual(set(nodes), set(dig.NODES))
        words = re.compile(nodes[dig.DIG_WORDS]["expected"])
        for text in ("挖掘", "挖 掘", "挖掘！", "挖掘!", "挖掘。", "！挖掘", "再次挖掘", "！选择物资", "选择物资", "消耗", "小时",
                     "4小时", "加速", "立即完成", "确认收获", "一键收获", "开始挖掘", "领取", "一键领取"):
            self.assertTrue(words.search(text), text)
        for text in ("美鸭梨挖掘", "挖掘队列", "美鸭梨挖掘！", "美鸭梨", "(0/4)", "返回", "心愿原野", "采集物资：32/56"):
            self.assertFalse(words.search(text), text)
        self.assertEqual(nodes[dig.DIG_WORDS]["roi"], [0, 0, 1280, 720])  # labels read whole, on the full frame
        entry = re.compile(nodes[dig.MENU_DIG]["expected"])
        self.assertTrue(entry.search("美鸭梨挖掘"))
        self.assertFalse(entry.search("美鸭梨快跑") or entry.search("挖掘"))
        harvest = re.compile(nodes[dig.HARVEST_LIKE]["expected"])
        for text in ("确认收获", "一键收获", "可收获", "领取", "已完成", "再次挖掘"):
            self.assertTrue(harvest.search(text), text)
        # The shared list stays as it is: 挖掘 in it would refuse the menu entry 「美鸭梨挖掘」 itself.
        shared = re.compile(json.loads((ROOT / "resource_android/pipeline/android_mailbox.json")
                                       .read_text(encoding="utf-8"))[pages.FORBIDDEN]["expected"])
        for text in ("美鸭梨挖掘", "挖掘", "挖掘队列"):
            self.assertFalse(shared.search(text), text)


FRAMEWORK_CHECK = r"""
import json, sys
from pathlib import Path
from types import SimpleNamespace
import cv2
import numpy as np
from maa.controller import CustomController
from maa.custom_action import CustomAction
from maa.resource import Resource
from maa.tasker import Tasker

repo = Path(sys.argv[1])
sys.path.insert(0, str(repo / "agent"))
from android import actions, dig, pages, touch_point

fixtures = repo / "scripts/fixtures/android"
crop = lambda name: cv2.imread(str(fixtures / name))
# UID-free crops of the saved frames (menu-p1, dig), put back where they were (1280x720).
menu_title, menu_row = crop("redeem_menu_title.png"), crop("menu_dig_row.jpg")
title, queue, controls, icon = crop("dig_title.png"), crop("dig_queue.jpg"), crop("dig_controls.jpg"), \
    crop("dig_material_icon.png")
# The queue column (x 1120-1280, y 70-710) of the 3.0.1 frames of 2026-12-05: digging (02:29), finished (01:05).
running, finished = crop("dig_column_running.jpg"), crop("dig_column_finished.jpg")

def compose(marks):
    frame = np.full((720, 1280, 3), (70, 62, 55), np.uint8)
    for image, x, y in marks:
        frame[y:y + image.shape[0], x:x + image.shape[1]] = image
    return frame

page = [(title, 0, 0), (queue, 1120, 70), (controls, 560, 100)]  # controls: the dial, 消耗, the hours, 挖掘
frames = {"menu": compose([(menu_title, 0, 0), (menu_row, 60, 280)]), "dig": compose(page),
          "dig slot 1 filled": compose(page + [(icon, 1159, 159)]),
          "dig running": compose([(title, 0, 0), (controls, 560, 100), (running, 1120, 70)]),
          "dig finished": compose([(title, 0, 0), (controls, 560, 100), (finished, 1120, 70)])}
current, results = {}, {}

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-dig-test"
    def screencap(self): return current["frame"]
    def refuse(self, *args): return False
    start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = refuse
    click_key = input_text = key_down = key_up = refuse

def gap(a, b):
    # How far apart two boxes are (0 when they touch or overlap): the larger of the x and y gaps.
    return max(b[0] - (a[0] + a[2]), a[0] - (b[0] + b[2]), b[1] - (a[1] + a[3]), a[1] - (b[1] + b[3]), 0)

class Judge(CustomAction):
    def run(self, context, argv):
        image = context.tasker.controller.post_screencap().wait().get()
        def recognize(node, override=None):
            return context.run_recognition(node, image, {node: override} if override else None)
        screen = actions.read_screen(recognize)
        out = {"kind": screen.kind, "title": screen.title}
        words = recognize(dig.DIG_WORDS)
        out["words"] = [[r.text, list(r.box)] for r in (words.filtered_results or [])] if actions._hit(words) else []
        targets = {"back": recognize(actions.BACK_ARROW), "entry": recognize(dig.MENU_DIG)}
        out["taps"] = {name: touch_point(list(r.box)) for name, r in targets.items() if actions._hit(r)}
        out["refused"] = {name: [dig.dig_word_near(recognize, list(r.box)), pages._forbidden_near(recognize, list(r.box))]
                          for name, r in targets.items() if actions._hit(r)}
        out["gaps"] = {name: min([gap(list(r.box), box) for _text, box in out["words"]] or [9999])
                       for name, r in targets.items() if actions._hit(r)}
        accept = dig.guarded(actions.BACK_ARROW, dig.dig_ready if screen.title == dig.DIG else None)
        out["back_accepted"] = bool(actions._hit(targets["back"]) and accept(image, recognize))
        out["entry_accepted"] = bool(actions._hit(targets["entry"]) and dig.guarded(dig.MENU_DIG)(image, recognize))
        view = dig.read_view(screen, image, recognize)
        out["view"] = view and [view.count, view.total, list(view.harvest), list(view.busy_slots), view.empty]
        out["queue"] = view and [view.kind, view.left, view.button and list(view.button)]
        out["harvest"] = [dig.harvest_point(screen, recognize), dig.harvest_guard(screen, recognize),
                          dig.harvest_ready(SimpleNamespace(), SimpleNamespace(valid=lambda rt: True))(screen, recognize),
                          dig.evidence(recognize, caption=True), dig.evidence(recognize)]
        out["slots"] = [round(dig._bright(image, centre), 3) for centre in dig.SLOTS]
        # Points next to the dig page's controls must be refused; the title row must not be.
        out["beside"] = {name: dig.dig_word_near(recognize, box) for name, box in
                         (("button", [835, 600, 1, 1]), ("select", [830, 455, 1, 1]), ("consume", [835, 500, 1, 1]),
                          ("title", [92, 25, 137, 33]), ("queue header", [1153, 88, 80, 19]))}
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
for name, frame in _selected(frames).items():
    current.update(name=name, frame=frame)
    tasker.post_task("Judge", entry).wait()
print(json.dumps(results, ensure_ascii=False))
"""


@unittest.skipUnless((ROOT / "maafw").exists(), "needs the MaaFramework runtime in ./maafw")
class FrameworkTests(unittest.TestCase):
    """The real nodes and OCR, both layers loaded, on frames composed from UID-free crops of the saved menu and dig
    frames (in a fresh interpreter, as in test_android_actions.py)."""

    # Each group is one child (scripts/android/framework_state.py), under the per-test limit on a slow CI runner.
    GROUPS = {"menu_and_page": ["menu", "dig", "dig slot 1 filled"], "queue": ["dig running", "dig finished"]}

    def run_group(self, group):
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import framework_state  # noqa: E402
        return framework_state.run_group(self, ROOT, FRAMEWORK_CHECK, self.GROUPS, group)

    def test_group_menu_and_page(self):
        got = self.run_group("menu_and_page")
        if got is None:
            return
        outcome, state = got
        menu, page, filled = outcome["menu"], outcome["dig"], outcome["dig slot 1 filled"]
        # The menu: exactly 美鸭梨, the entry's label found where the saved frame shows it, nothing in the way.
        self.assertEqual((menu["kind"], menu["title"]), ("page", "美鸭梨"), state)
        self.assertLessEqual(max(abs(menu["taps"]["entry"][0] - 379), abs(menu["taps"]["entry"][1] - 359)), 6)
        self.assertEqual(menu["words"], [])
        self.assertEqual(menu["refused"], {"back": [None, None], "entry": [None, None]})
        self.assertTrue(menu["entry_accepted"] and menu["back_accepted"])
        self.assertIsNone(menu["view"])
        # The dig page: its own title, an empty queue on the saved frame, every slot plain.
        self.assertEqual((page["kind"], page["title"]), ("page", "美鸭梨挖掘"))
        self.assertEqual(page["view"], [0, 4, [], [], True])
        self.assertLessEqual(max(page["slots"]), .2)
        self.assertLessEqual(max(abs(page["taps"]["back"][0] - 56), abs(page["taps"]["back"][1] - 41)), 6)
        self.assertNotIn("entry", page["taps"])
        # The guard reads the page's controls as whole labels; the back arrow is far from all of them.
        texts = {text for text, _box in page["words"]}
        self.assertTrue({"挖掘", "消耗"} <= texts, texts)
        self.assertTrue(any("选择物资" in text for text in texts), texts)
        self.assertEqual(page["refused"], {"back": [None, None]})
        self.assertGreaterEqual(page["gaps"]["back"], 400)
        self.assertTrue(page["back_accepted"])
        beside = page["beside"]
        self.assertEqual(beside["button"], "挖掘")
        self.assertIn("选择物资", beside["select"])
        self.assertIsNotNone(beside["consume"])
        self.assertIsNone(beside["title"])
        self.assertIsNone(beside["queue header"])
        # A material icon in the first slot (the queue still reading 0/4): not empty.
        self.assertEqual(filled["view"][3], [1])
        self.assertFalse(filled["view"][4])
        self.assertEqual(page["queue"], ["empty", None, None])
        self.assertEqual(page["harvest"], [None, "检查不了要点的地方附近有没有危险按钮", False, False, False])

    def test_group_queue(self):
        got = self.run_group("queue")
        if got is None:
            return
        outcome, _state = got
        # The 3.0.1 queue still digging: four times left under the slots, the longest 19:10:52; no harvest anywhere.
        digging, done = outcome["dig running"], outcome["dig finished"]
        self.assertEqual(digging["view"][:3], [4, 4, []])
        self.assertEqual(digging["queue"], ["running", 19 * 3600 + 10 * 60 + 52, None])
        self.assertEqual(digging["harvest"][0], None)
        self.assertFalse(digging["harvest"][2])
        # The finished queue: the caption once, the icon's point within a few px of (1197,636), nothing near it.
        kind, left, button = done["queue"]
        self.assertEqual((kind, left), ("harvest", None))
        point, guard, ready, evidence, strict = done["harvest"]
        self.assertLessEqual(max(abs(point[0] - 1197), abs(point[1] - 636)), 4, point)
        self.assertIsNone(guard)
        self.assertTrue(ready)
        self.assertFalse(evidence)  # while opening: the caption is the page's own, not evidence of a layer or a modal
        self.assertTrue(strict)  # between two reads and on the way back it counts
        self.assertEqual(done["refused"], {"back": [None, None]})



class GroupTests(unittest.TestCase):
    """Without the framework: every frame group of FrameworkTests has its test, and only one."""

    def test_every_group_runs_once(self):
        names = [name[len("test_group_"):] for name in vars(FrameworkTests) if name.startswith("test_group_")]
        self.assertEqual(sorted(names), sorted(FrameworkTests.GROUPS))
        listed = [frame for frames in FrameworkTests.GROUPS.values() for frame in frames]
        self.assertEqual(len(listed), len(set(listed)))


if __name__ == "__main__":
    unittest.main()
