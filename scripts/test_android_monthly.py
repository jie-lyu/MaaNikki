"""Android 奇迹之旅奖励 flow (agent/host/android/monthly.py): python scripts/test_android_monthly.py"""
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

import numpy as np  # noqa: E402

from android import actions, monthly, pages  # noqa: E402
from android.actions import Screen  # noqa: E402

GOLD, GREY, BLUE = (70, 150, 200), (150, 152, 155), (220, 60, 20)  # BGR: gold in both HSV ranges; grey; blue


def hit(box, text=""):
    return SimpleNamespace(hit=True, box=box, best_result=SimpleNamespace(text=text, box=box))


MISS = SimpleNamespace(hit=False, box=None, best_result=None)
HUD = Screen("hud", {"duck": [30, 18, 54, 54]})
PAGE = Screen("page", {"back": [37, 22, 40, 40]}, title="奇迹之旅")
TAB_BOXES = {monthly.TREASURE: [25, 200, 88, 30], monthly.TASK: [23, 313, 90, 31]}
CLAIM_BOX = [738, 635, 100, 38]  # where the real framework finds 「键领取」 on the saved frames
BACK_BOX = [37, 22, 40, 40]


def paint(frame, box, colour, fraction=1.0):
    x, y, w, h = box
    frame[y:y + h, x:x + round(w * fraction)] = colour


def view(tab, button, *, label=None, gold_tabs=None, content=True, extra=None):
    """``(screen, frame, recognize)`` for the 奇迹之旅 page on ``tab`` with the button ``enabled`` (gold, labelled),
    ``none`` (no button), ``grey`` (labelled, greyed), ``odd`` (a quarter gold), ``unlabelled`` (gold, no label) or
    ``blue`` (labelled, a saturated blue face); ``content=False`` hides the tab's content marker, ``extra`` adds nodes."""
    frame = np.zeros((720, 1280, 3), np.uint8)
    for gold_tab in gold_tabs or (tab,):
        paint(frame, monthly.TAB_LABELS[gold_tab], GOLD)
    face = {"enabled": (GOLD, 1), "unlabelled": (GOLD, 1), "grey": (GREY, 1), "odd": (GOLD, .25), "none": (GREY, 1),
            "blue": (BLUE, 1)}
    paint(frame, monthly.BUTTON_FACE, *face[button])
    label = button in ("enabled", "grey", "odd", "blue") if label is None else label
    nodes = {node: hit(TAB_BOXES[name]) for name, node in monthly.TAB_NODES.items()}
    nodes[actions.BACK_ARROW] = hit(BACK_BOX)
    if content:
        nodes[monthly.CONTENT_NODES[tab]] = hit([198, 215, 99, 32])
    if label:
        nodes[monthly.CLAIM_ALL] = hit(CLAIM_BOX, "键领取")
    nodes.update(extra or {})
    return PAGE, frame, lambda node, override=None: nodes.get(node, MISS)


def other(screen, nodes=None):
    nodes = nodes or {}
    return screen, np.zeros((720, 1280, 3), np.uint8), lambda node, override=None: nodes.get(node, MISS)


UNKNOWN = other(Screen("unknown", reason="认不出当前画面"))
SHOP = other(Screen("page", {"back": BACK_BOX}, title="商城"), {actions.BACK_ARROW: hit(BACK_BOX)})
_layer_nodes = {monthly.LAYER_TITLE: hit([570, 165, 136, 42], "恭喜获得"),
                monthly.LAYER_HINT: hit([569, 640, 140, 19], "点击空白区域继续"),
                monthly.LAYER_OVER_MONTHLY[0]: hit([20, 10, 200, 60]),
                monthly.LAYER_OVER_MONTHLY[1]: hit([315, 78, 108, 38])}
REWARD_LAYER = other(Screen("unknown", reason="认不出当前画面"), _layer_nodes)
# The layer's texts over another page (no 奇迹之旅 landmark beneath): not the layer this task may tap.
LAYER_ELSEWHERE = other(Screen("unknown", reason="认不出当前画面"),
                        {k: v for k, v in _layer_nodes.items() if k not in monthly.LAYER_OVER_MONTHLY})


def overlay_task(entry):
    """The Android task ``entry`` of build/android/interface-overlay.json: the old task list (agent/host/android/
    tasks.json, gone with the port) became these preview tasks, its notes their descriptions (step P3)."""
    data = json.loads((ROOT / "build/android/interface-overlay.json").read_text(encoding="utf-8"))
    return next(task for task in data["task"] if task["entry"] == entry)


class Game:
    """A scripted 奇迹之旅 page that reacts to the taps the real pages.tap_on_page / tap_on_layer send.

    ``buttons``: the 一键领取 state per tab. ``after_claim``: per tab, the frames shown (one per capture) after a
    claim tap before the page shows again; "layer" there means the reward layer stays until a tap on blank space.
    ``tabs_switch``: whether a tab tap changes the tab. ``dismiss_closes``: whether that blank tap closes the layer.
    ``sources``: the frame each tap was sent with (its confirming frame).
    ``script``: frames shown before the state, one per capture (e.g. a page still settling); ``after_entry``,
    ``after_tab`` and ``after_dismiss``: frames shown after the 奇迹之旅 shortcut, a tab tap or the blank tap."""

    def __init__(self, tab=monthly.TREASURE, buttons=None, after_claim=None, *, tabs_switch=True,
                 dismiss_closes=True, start="hud", extra=None, script=(), after_entry=(), after_tab=(),
                 after_dismiss=()):
        self.tab, self.where = tab, start
        self.after_entry, self.after_tab, self.after_dismiss = list(after_entry), list(after_tab), list(after_dismiss)
        self.buttons = {monthly.TASK: "none", monthly.TREASURE: "none", **(buttons or {})}
        self.after_claim, self.tabs_switch, self.dismiss_closes = after_claim or {}, tabs_switch, dismiss_closes
        self.extra, self.queue, self.taps, self.served, self.sources = extra or {}, list(script), [], [], []

    def frame(self):
        """The next capture, kept in ``served`` (which capture refused: its index there)."""
        self.served.append(self._frame())
        return self.served[-1]

    def _frame(self):
        if self.queue:
            item = self.queue.pop(0)
            if item == "layer":  # the reward layer stays from here on, until a tap on blank space
                self.where = "layer"
            elif not isinstance(item, str):
                return item
        if self.where == "hud":
            return other(HUD)
        if self.where == "layer":
            return REWARD_LAYER
        return view(self.tab, self.buttons[self.tab], extra=self.extra)

    def screen_now(self, rt):
        return self.frame()

    @staticmethod
    def boxes():
        return {"dismiss": list(monthly.DISMISS_POINT), "back": BACK_BOX, "claim": CLAIM_BOX, **TAB_BOXES}

    def key(self, name):
        assert name == "monthly" and self.where == "hud"
        self.where = "page"
        self.queue = list(self.after_entry) + self.queue
        return True

    on_tap = None  # on_tap(name): called as each tap is sent (e.g. to look at the records at that moment)
    sent = 0  # taps sent by every Game: monthly.sent_inputs in the record tests (DeviceInputState.inputs)

    def click(self, name, target, source_frame, _not_after=None):  # _not_after: the confirmation's deadline
        assert name == "Click"
        Game.sent += 1
        self.sources.append(source_frame)
        if self.on_tap is not None:
            self.on_tap(next((tap for tap, box in self.boxes().items() if box == target), None))
        if target == list(monthly.DISMISS_POINT):
            self.taps.append("dismiss")
            if self.dismiss_closes:
                self.where = "page"
            self.queue = list(self.after_dismiss) + self.queue
            return True
        if target == BACK_BOX:
            self.taps.append("back")
            self.where = "hud"
            return True
        if target == CLAIM_BOX:
            self.taps.append("claim")
            self.buttons[self.tab] = "none"
            self.queue = list(self.after_claim.get(self.tab, ()))
            return True
        for tab, box in TAB_BOXES.items():
            if target == box:
                self.taps.append(tab)
                if self.tabs_switch:
                    self.tab = tab
                self.queue = list(self.after_tab) + self.queue
                return True
        raise AssertionError(f"unexpected tap {target}")


class ViewTests(unittest.TestCase):
    def read(self, *args, **kwargs):
        _screen, frame, recognize = view(*args, **kwargs)
        return monthly.read_view(frame, recognize)

    def test_tabs_and_button_states(self):
        self.assertEqual((v := self.read(monthly.TASK, "enabled")).tab, monthly.TASK)
        self.assertEqual(v.button, "enabled")
        self.assertEqual(self.read(monthly.TREASURE, "none").button, "none")
        self.assertEqual(self.read(monthly.TASK, "grey").button, "none")  # greyed counts as nothing to claim
        self.assertEqual(self.read(monthly.TASK, "odd").button, "unknown")
        self.assertEqual(self.read(monthly.TASK, "unlabelled").button, "unknown")  # gold without its label
        # Review round 2: off is positively a low-saturation face; any other colour (e.g. blue) is unknown.
        self.assertEqual(self.read(monthly.TASK, "blue").button, "unknown")
        self.assertEqual(self.read(monthly.TASK, "blue", label=False).button, "unknown")

    def test_an_unsettled_page_has_no_view(self):
        # Both tabs gold (a switch in progress), or the selected tab without its own content (a layer over it).
        self.assertIsNone(self.read(monthly.TASK, "enabled", gold_tabs=(monthly.TASK, monthly.TREASURE)))
        _screen, frame, recognize = view(monthly.TASK, "enabled")
        without_content = lambda node, override=None: MISS if node in monthly.CONTENT_NODES.values() \
            else recognize(node)  # noqa: E731
        self.assertIsNone(monthly.read_view(frame, without_content))
        dimmed = (frame * .45).astype(np.uint8)  # a dim layer: the tab is no longer gold
        self.assertIsNone(monthly.read_view(dimmed, recognize))


KEY = "0123456789abcdef"  # a made-up account key (never derived from a UID here)


class RecordsMixin:
    """A fresh data folder per test (monthly.data_root) and the account told as KEY (account.identify, nothing
    captured), so that every run reads and writes its records there."""

    def setUp(self):
        from android import account
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.identify = Mock(side_effect=lambda rt: account.Binding(KEY, np.zeros((1, 1, 3), np.uint8)))
        for patcher in (patch.object(monthly, "data_root", return_value=self.root),
                        patch.object(account, "identify", self.identify),
                        patch.object(monthly, "sent_inputs", side_effect=lambda: Game.sent)):
            patcher.start()
            self.addCleanup(patcher.stop)

    @property
    def marker(self):
        return self.root / "config/android/monthly_layer_tap.json"

    @property
    def pending_file(self):
        from android.account import record_path
        return record_path(self.root, KEY, monthly.PENDING_NAME)

    def pending(self):
        return set(json.loads(self.pending_file.read_text(encoding="utf-8"))["pending"]) \
            if self.pending_file.exists() else set()

    def set_pending(self, *tabs):
        self.pending_file.parent.mkdir(parents=True, exist_ok=True)
        self.pending_file.write_text(json.dumps({"schema_version": 1, "scope": "android_game_account",
                                                 "account": KEY, "pending": {t: {"sent_at": "x"} for t in tabs}}),
                                     encoding="utf-8")

    def reset_records(self):
        """Empty records again (each subtest a first run)."""
        for path in (self.marker, self.pending_file):
            if path.exists():
                path.unlink()

    def set_marker(self):
        self.marker.parent.mkdir(parents=True, exist_ok=True)
        self.marker.write_text(json.dumps({"schema_version": 1, "tapped_at": "x"}), encoding="utf-8")


class FlowTests(RecordsMixin, unittest.TestCase):
    """monthly.run with the real page taps (decided and confirmed by read_view on both frames) over a Game."""

    def run_game(self, game, still_valid=None):
        rt = SimpleNamespace(stopped=False, logs=[], key=game.key, leave_page=Mock(return_value=True),
                             _frame_still_valid=Mock(side_effect=still_valid or (lambda frame: True)),
                             pause=Mock(return_value=True),
                             diagnostic=Mock(), TOUCH_KEY_ATTEMPTS=3, action=game.click)
        rt.log = rt.logs.append
        # The 奇迹之旅 shortcut: the strict HUD tap, scripted here (its own frames are tested in test_android_weekly.py
        # and below); the game answers as to a tap on the shortcut.
        with patch.object(pages, "screen_now", side_effect=game.screen_now), \
                patch.object(pages, "tap_shortcut", side_effect=lambda rt_, action: game.key(action)), \
                patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
            result = monthly.run(rt)
        return result, rt

    def test_a_quit_dialog_after_the_start_stops_with_its_frame_and_sends_nothing(self):
        # Review d2-mailstart-r2, 1: HUD (the start) -> quit dialog -> HUD -> HUD. The named action would cancel the
        # dialog and tap the shortcut; the strict shortcut tap stops on the dialog's frame. Review p6-monthly-r1, 2:
        # the dialog on the start frame itself (the one looked at for the reward layer) stops there too.
        quit_frame = other(Screen("quit_dialog", {"cancel": [430, 460, 130, 50]}))
        for refusing in (1, 0):
            frames = [other(HUD)] * 5
            frames[refusing] = quit_frame
            with self.subTest(refusing=refusing):
                self.quit_dialog_run(iter(frames), quit_frame)

    def quit_dialog_run(self, frames, quit_frame):
        clicks = []
        rt = SimpleNamespace(stopped=False, logs=[], key=Mock(return_value=True), _frame_still_valid=Mock(return_value=True),
                             pause=Mock(return_value=True), diagnostic=Mock(), TOUCH_KEY_ATTEMPTS=3,
                             action=lambda *a, **k: clicks.append(k) or True)
        rt.log = rt.logs.append
        with patch.object(pages, "screen_now", side_effect=lambda rt_: next(frames)), \
                patch("android.device.android_user_stop", return_value=False):
            self.assertFalse(monthly.run(rt))
        self.assertEqual(clicks, [])
        rt.key.assert_not_called()
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], quit_frame[1])
        self.assertEqual(len(rt.logs), 1)

    def test_a_top_banner_over_the_hud_stops_before_the_shortcut_with_nothing_sent(self):
        # Codex sync review round 1, finding 1 (safe-stop until the 3.0 re-survey): game 3.0's skip-tutorial banner
        # over a lit HUD with readable labels, through the real classification and the real strict shortcut tap. At
        # the start, on the shortcut's deciding frame or only on its confirming frame: the run stops with that frame
        # and never taps (the probe had emitted Click [797, 40], in the banner's strip). The confirming frame is not
        # classified (actions.confirm_shortcut): its own banner check refuses it.
        from test_android_actions import BANNER_TEXT, Scripted
        plain = lambda: Scripted(duck=True)  # noqa: E731
        layer_nodes = {monthly.LAYER_TITLE, monthly.LAYER_HINT, *monthly.LAYER_OVER_MONTHLY}

        class Banner(Scripted):  # the start look also asks for the reward layer's texts: none on this screen
            def __call__(self, node, override=None):
                return MISS if node in layer_nodes else super().__call__(node, override)
        banner = lambda: Banner(duck=True, banner=(BANNER_TEXT, [350, 4, 520, 52]))  # noqa: E731
        # Review p6-monthly-r1, 2: the start frame (looked at for the reward layer, then to_hud's first look) refuses
        # on its own: no second capture before the refusal.
        for name, recognizers, refusing in (("start", [banner()], 0), ("deciding", [plain(), banner()], 1),
                                            ("confirming", [plain(), plain(), banner()], 2)):
            with self.subTest(frame=name):
                served, recognizer_of = [], {}

                def capture(queue=list(recognizers), served=served, recognizer_of=recognizer_of):
                    frame = np.zeros((720, 1280, 3), np.uint8)
                    served.append(frame)
                    recognizer_of[id(frame)] = queue.pop(0)
                    return frame

                def screen_now(rt_, capture=capture, recognizer_of=recognizer_of):
                    frame = capture()
                    recognize = recognizer_of[id(frame)]
                    return actions.read_screen(recognize), frame, recognize
                clicks = []
                rt = SimpleNamespace(stopped=False, logs=[], key=Mock(return_value=True),
                                     _frame_still_valid=Mock(return_value=True), pause=Mock(return_value=True),
                                     diagnostic=Mock(), TOUCH_KEY_ATTEMPTS=3, _fresh_device_frame=capture,
                                     _recognizer_on=lambda frame, recognizer_of=recognizer_of: recognizer_of[id(frame)],
                                     action=lambda *a, **k: clicks.append((a, k)) or True)
                rt.log = rt.logs.append
                with patch.object(pages, "screen_now", side_effect=screen_now), \
                        patch("android.device.android_user_stop", return_value=False):
                    self.assertFalse(monthly.run(rt))
                self.assertEqual(clicks, [])
                rt.key.assert_not_called()
                self.assertEqual(len(served), len(recognizers))
                self.assertIs(rt.diagnostic.call_args.kwargs["image"], served[refusing])
                self.assertIn("不是大世界" if name == "deciding" else "横幅", rt.diagnostic.call_args.args[1])
                self.assertEqual(len(rt.logs), 1)

    def test_a_gold_claim_on_the_task_tab_is_claimed_and_checked_on_settled_frames(self):
        game = Game(buttons={monthly.TASK: "enabled"})
        result, rt = self.run_game(game)
        self.assertTrue(result)
        self.assertEqual(game.taps, [monthly.TASK, "claim", monthly.TREASURE, "back"])
        self.assertIn("旅行任务奖励已领取。", rt.logs)
        self.assertIn("旅行秘宝没有可领取的奖励。", rt.logs)
        rt.diagnostic.assert_not_called()

    def test_nothing_to_claim_taps_only_the_tabs_and_the_way_back(self):
        game = Game()
        result, rt = self.run_game(game)
        self.assertTrue(result)
        self.assertEqual(game.taps, [monthly.TASK, monthly.TREASURE, "back"])
        self.assertIn("旅行任务没有可领取的奖励。", rt.logs)

    def test_the_reward_layer_gets_one_tap_on_blank_space_then_the_page_is_checked(self):
        # Run 1: the 旅行秘宝 claim brought up 「恭喜获得」; a tap on blank space closes it.
        game = Game(tab=monthly.TASK, buttons={monthly.TREASURE: "enabled"}, after_claim={monthly.TREASURE: ["layer"]})
        result, rt = self.run_game(game)
        self.assertTrue(result)
        self.assertEqual(game.taps, [monthly.TREASURE, "claim", "dismiss", "back"])
        self.assertIn("旅行秘宝奖励已领取。", rt.logs)

    def test_a_layer_still_there_after_one_tap_stops(self):
        game = Game(buttons={monthly.TASK: "enabled"}, after_claim={monthly.TASK: ["layer"]}, dismiss_closes=False)
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [monthly.TASK, "claim", "dismiss"])  # one, no more, no way back
        self.assertTrue(any("仍然没有关闭" in text for text in rt.logs))
        rt.diagnostic.assert_called()

    def test_the_first_unexpected_frame_after_a_claim_stops_with_nothing_more_sent(self):
        # Review round 1: claim -> another page -> reward layer must not get the dismissal tap. (A frame on which
        # nothing at all is recognised is not settled yet and is waited through: SettleTests.)
        popup = other(Screen("unknown", reason="画面上有弹窗"), {actions.MODAL_CLOSE: hit([929, 177, 36, 36])})
        for frames in ([popup, "layer"], [SHOP, "layer"], [view(monthly.TASK, "none"), popup],
                       [view(monthly.TREASURE, "none")]):
            with self.subTest(frames=frames):
                self.reset_records()
                game = Game(buttons={monthly.TASK: "enabled"}, after_claim={monthly.TASK: frames})
                result, rt = self.run_game(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, [monthly.TASK, "claim"])
                rt.leave_page.assert_not_called()
                saved = [call.kwargs["image"] for call in rt.diagnostic.call_args_list]
                self.assertEqual(len(saved), 1)
                self.assertTrue(isinstance(saved[0], np.ndarray))
                self.assertNotIn("旅行任务奖励已领取。", rt.logs)

    def test_a_layer_not_over_this_page_is_not_tapped(self):
        game = Game(buttons={monthly.TASK: "enabled"}, after_claim={monthly.TASK: [LAYER_ELSEWHERE]})
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [monthly.TASK, "claim"])

    def test_a_layer_gone_before_the_tap_needs_a_recognised_return_to_the_tab(self):
        # The layer is seen once, then the page is back on the very next frames: no tap, success.
        game = Game(buttons={monthly.TASK: "enabled"}, after_claim={monthly.TASK: [REWARD_LAYER]})
        result, rt = self.run_game(game)
        self.assertTrue(result)
        self.assertEqual(game.taps, [monthly.TASK, "claim", monthly.TREASURE, "back"])

    def test_a_wrong_frame_on_either_dismissal_frame_is_saved_and_stops(self):
        # Review round 2: 商城 on the dismissal's deciding frame (then the tab), or on its confirming frame (then the
        # layer again): no dismissal, no tab switch, the 商城 frame itself is saved.
        for frames in ([REWARD_LAYER, SHOP], [REWARD_LAYER, REWARD_LAYER, SHOP, "layer"]):
            with self.subTest(frames=len(frames)):
                self.reset_records()
                game = Game(buttons={monthly.TASK: "enabled"}, after_claim={monthly.TASK: frames})
                result, rt = self.run_game(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, [monthly.TASK, "claim"])
                saved = [call.kwargs["image"] for call in rt.diagnostic.call_args_list]
                self.assertEqual(len(saved), 1)
                self.assertIs(saved[0], SHOP[1])

    def test_an_unknown_button_after_the_claim_stops(self):
        # Review round 2: claim -> quarter-gold (or gold without its label) -> reward layer: stop at the first.
        for state in ("odd", "unlabelled", "blue"):
            with self.subTest(state=state):
                self.reset_records()
                odd = view(monthly.TASK, state)
                game = Game(buttons={monthly.TASK: "enabled"}, after_claim={monthly.TASK: [odd, "layer"]})
                result, rt = self.run_game(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, [monthly.TASK, "claim"])
                self.assertIs(rt.diagnostic.call_args.kwargs["image"], odd[1])

    def test_a_blue_button_before_the_claim_stops(self):
        # Review round 2 (risk 35): an unseen non-gold face is not "nothing to claim"; 旅行秘宝 is never claimed.
        game = Game(buttons={monthly.TASK: "blue", monthly.TREASURE: "enabled"})
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [monthly.TASK])

    def test_an_unexpected_screen_while_opening_the_page_or_a_tab_stops(self):
        # Review round 2: one 商城 frame right after the shortcut, or while the tab settles.
        for game, taps in ((Game(buttons={monthly.TASK: "enabled"}, after_entry=[SHOP]), []),
                           (Game(buttons={monthly.TASK: "enabled"}, after_tab=[SHOP]), [monthly.TASK])):
            with self.subTest(taps=taps):
                result, rt = self.run_game(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, taps)
                self.assertIs(rt.diagnostic.call_args.kwargs["image"], SHOP[1])

    def test_brief_transition_frames_are_waited_through_but_not_for_long(self):
        unsettled = view(monthly.TREASURE, "none", content=False)
        game = Game(after_entry=[UNKNOWN, unsettled], after_tab=[unsettled])
        result, rt = self.run_game(game)
        self.assertTrue(result)
        self.assertEqual(game.taps, [monthly.TASK, monthly.TREASURE, "back"])
        game = Game(after_entry=[UNKNOWN] * 10)
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [])
        rt.diagnostic.assert_called()

    def test_a_button_that_stays_gold_after_the_claim_is_not_success(self):
        game = Game(buttons={monthly.TASK: "enabled"},
                    after_claim={monthly.TASK: [view(monthly.TASK, "enabled")] * 40})
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [monthly.TASK, "claim"])

    def test_an_unclear_button_stops_before_any_claim(self):
        for state in ("odd", "unlabelled"):
            with self.subTest(state=state):
                game = Game(buttons={monthly.TASK: state})
                result, rt = self.run_game(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, [monthly.TASK])
                rt.diagnostic.assert_called()

    def test_the_claim_needs_the_whole_view_on_both_tap_frames(self):
        # Review round 1: the first look is a valid enabled view, then the tab content is gone on the tap frames (the
        # face still gold: not settled yet, read again within OPEN_WAIT; client run 5, 2026-12-07): gone for longer,
        # no claim, the last refusing frame saved.
        nocontent = view(monthly.TASK, "enabled", content=False)
        game = Game(tab=monthly.TASK, buttons={monthly.TASK: "enabled"},
                    script=["", "", view(monthly.TASK, "enabled"), view(monthly.TASK, "enabled")] + [nocontent] * 40)
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertNotIn("claim", game.taps)
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], nocontent[1])
        # Captures: the start, the page opened, the tab check, the claim's look, its deciding frames (all refused).
        self.assertGreater(len(game.served), 6)
        self.assertTrue(all(frame is nocontent for frame in game.served[4:]))
        # Review round 3: 商城 only on the confirming frame: no second attempt, that frame is saved.
        for wrong in (SHOP,):
            with self.subTest(confirming=wrong[0].title):
                game = Game(tab=monthly.TASK, buttons={monthly.TASK: "enabled"},
                            script=["", "", view(monthly.TASK, "enabled"), view(monthly.TASK, "enabled"),
                                    view(monthly.TASK, "enabled"), wrong])
                result, rt = self.run_game(game)
                self.assertFalse(result)
                self.assertNotIn("claim", game.taps)
                self.assertIs(rt.diagnostic.call_args.kwargs["image"], wrong[1])
                self.assertEqual(len(game.served), 6)  # ... the claim's deciding frame, its confirming frame
                self.assertIs(game.served[-1], wrong)

    def test_a_tab_tap_does_not_retry_either(self):
        game = Game(script=["", "", view(monthly.TREASURE, "none"), view(monthly.TREASURE, "none"), SHOP])
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [])
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], SHOP[1])
        # Captures: the start, the page opened, the tab check, the tab tap's deciding frame, its confirming frame.
        self.assertEqual(len(game.served), 5)
        self.assertIs(game.served[-1], SHOP)

    def test_a_recognised_other_screen_is_not_waited_through(self):
        # Review round 3: the quit title alone, or an unknown popup's close mark, within the transition allowance.
        quit_title = other(Screen("unknown", reason="画面上像是有确认框"), {actions.QUIT_TITLE: hit([560, 180, 160, 40])})
        popup = other(Screen("unknown", reason="画面上有弹窗"), {actions.MODAL_CLOSE: hit([929, 177, 36, 36])})
        for wrong in (quit_title, popup):
            for game, taps in ((Game(buttons={monthly.TASK: "enabled"}, after_entry=[wrong]), []),
                               (Game(buttons={monthly.TASK: "enabled"}, after_tab=[wrong]), [monthly.TASK])):
                with self.subTest(screen=wrong[0].reason, taps=taps):
                    result, rt = self.run_game(game)
                    self.assertFalse(result)
                    self.assertEqual(game.taps, taps)
                    self.assertIs(rt.diagnostic.call_args.kwargs["image"], wrong[1])

    def test_a_start_that_is_not_the_hud_saves_that_frame(self):
        # Review round 3: a start screen it would not leave (the 「恭喜获得」 texts over another page, an unknown
        # screen, a modal): no tap, that frame is saved.
        modal = other(Screen("modal", {"close": [929, 177, 36, 36]}, title="兑换奖励"))
        for start in (LAYER_ELSEWHERE, UNKNOWN, modal):
            with self.subTest(start=start[0].kind):
                game = Game(script=[start] * 10)
                result, rt = self.run_game(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, [])
                rt.diagnostic.assert_called_once()
                self.assertIs(rt.diagnostic.call_args.kwargs["image"], start[1])

    def test_a_start_on_the_reward_layer_closes_it_with_one_tap_then_claims_on_the_page(self):
        # Session 3b (game 3.0): the run stopped on the layer and left the game there. A re-run closes it with one
        # blank tap (decided and confirmed on the layer), needs the settled page, then goes on from the page.
        # Review p6-monthly-r1, 1: the marker is written before that tap; the page is then left by its back arrow and
        # the account told on the HUD (so the claim is checked against its record) before the normal start.
        game = Game(start="layer", buttons={monthly.TASK: "enabled"})
        seen = []
        game.on_tap = lambda tap: seen.append((tap, self.marker.exists(), self.identify.call_count, self.pending()))
        result, rt = self.run_game(game)
        self.assertTrue(result)
        self.assertEqual(game.taps, ["dismiss", "back", monthly.TASK, "claim", monthly.TREASURE, "back"])
        self.assertEqual(seen[0], ("dismiss", True, 0, set()))
        self.assertEqual(seen[1], ("back", False, 0, set()))  # the page seen without the layer: cleared
        self.assertEqual(seen[3], ("claim", False, 1, {monthly.TASK}))  # told, and recorded before the claim
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.pending(), set())  # seen off
        self.assertIn("旅行任务奖励已领取。", rt.logs)
        self.assertIn("旅行秘宝没有可领取的奖励。", rt.logs)
        rt.diagnostic.assert_not_called()
        # The page coming back through a brief transition frame is waited through.
        game = Game(start="layer", after_dismiss=[UNKNOWN])
        result, rt = self.run_game(game)
        self.assertTrue(result)
        self.assertEqual(game.taps, ["dismiss", "back", monthly.TASK, monthly.TREASURE, "back"])

    def test_a_start_on_a_layer_already_tapped_once_refuses(self):
        # Review p6-monthly-r1, 1: run 1's one tap did not close the layer (it stopped); run 2 finds it still up.
        game = Game(start="layer", dismiss_closes=False)
        result, _rt = self.run_game(game)
        self.assertFalse(result)
        self.assertTrue(self.marker.exists())
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["dismiss"])  # across both runs
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], REWARD_LAYER[1])
        self.assertTrue(any("已经点过一次" in text and "手动关闭" in text for text in rt.logs), rt.logs)
        # An unreadable marker refuses the tap too.
        self.marker.write_text("{", encoding="utf-8")
        result, rt = self.run_game(Game(start="layer"))
        self.assertFalse(result)
        self.assertTrue(any("monthly_layer_tap.json" in text and "删掉这个文件" in text for text in rt.logs), rt.logs)

    def test_no_dismissal_tap_when_the_marker_cannot_be_written(self):
        for start, buttons, after in (("layer", {}, {}), ("hud", {monthly.TASK: "enabled"}, {monthly.TASK: ["layer"]})):
            with self.subTest(start=start), \
                    patch.object(monthly.LayerTapMarker, "set", side_effect=monthly.RecordError(monthly.MARKER_BROKEN)):
                game = Game(start=start, buttons=buttons, after_claim=after)
                result, rt = self.run_game(game)
                self.assertFalse(result)
                self.assertNotIn("dismiss", game.taps)
                self.assertTrue(any(monthly.MARKER_BROKEN in text for text in rt.logs), rt.logs)

    def test_the_hud_or_the_page_without_the_layer_clears_the_marker(self):
        for start in ("hud", "page"):
            with self.subTest(start=start):
                self.set_marker()
                result, _rt = self.run_game(Game(start=start))
                self.assertTrue(result)
                self.assertFalse(self.marker.exists())

    def test_a_claim_sent_but_not_seen_off_is_not_sent_again(self):
        # Review p6-monthly-r1, 1: run 1 claims 旅行任务 and stops before seeing the button off (another screen);
        # run 2 finds the button gold: no second claim. The record is written before the tap.
        game = Game(buttons={monthly.TASK: "enabled"}, after_claim={monthly.TASK: [SHOP]})
        seen = []
        game.on_tap = lambda tap: seen.append((tap, self.pending()))
        result, _rt = self.run_game(game)
        self.assertFalse(result)
        self.assertIn(("claim", {monthly.TASK}), seen)
        self.assertEqual(self.pending(), {monthly.TASK})
        game = Game(buttons={monthly.TASK: "enabled"})
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [monthly.TASK])
        self.assertTrue(any("为免重复领取" in text and "请手动领取一次，之后会自动恢复" in text for text in rt.logs),
                        rt.logs)
        self.assertIsInstance(rt.diagnostic.call_args.kwargs["image"], np.ndarray)
        # Seen off on a later run: cleared, and the run goes on.
        result, _rt = self.run_game(Game())
        self.assertTrue(result)
        self.assertEqual(self.pending(), set())

    def test_no_claim_when_the_record_cannot_be_read_or_written_or_the_account_not_told(self):
        from android import account
        with patch.object(monthly.PendingClaims, "mark", side_effect=monthly.RecordError(monthly.PENDING_BROKEN)):
            game = Game(buttons={monthly.TASK: "enabled"})
            result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [monthly.TASK])
        self.set_pending()
        self.pending_file.write_text("[]", encoding="utf-8")
        game = Game(buttons={monthly.TASK: "enabled"})
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [])  # read before the shortcut
        self.assertTrue(any("monthly_pending.json" in text and "删掉这个文件" in text and KEY not in text
                            for text in rt.logs), rt.logs)
        self.pending_file.unlink()
        self.identify.side_effect = account.Unidentified("左下角没有读到 UID", [np.zeros((720, 1280, 3), np.uint8)])
        game = Game(buttons={monthly.TASK: "enabled"})
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [])
        self.assertTrue(any("认不出现在登录的是哪个游戏账号" in text for text in rt.logs), rt.logs)

    def test_a_stop_before_the_send_takes_the_record_back_and_one_after_it_keeps_it(self):
        # Review p6-monthly-r2, 1: decided by the input count (DeviceInputState.inputs), not by the return value.
        def stopped(send):
            def tap(*args, **kwargs):
                if send:
                    Game.sent += 1  # the touch went down, then the run stopped
                return False
            return tap
        for send in (False, True):
            with self.subTest(sent=send):
                self.reset_records()
                with patch.object(pages, "tap_on_page", side_effect=stopped(send)):
                    result, _rt = self.run_game(Game(tab=monthly.TASK, buttons={monthly.TASK: "enabled"}))
                self.assertFalse(result)
                self.assertEqual(self.pending(), {monthly.TASK} if send else set())
                with patch.object(pages, "tap_on_layer", side_effect=stopped(send)):
                    result, _rt = self.run_game(Game(start="layer"))
                self.assertFalse(result)
                self.assertEqual(self.marker.exists(), send)
                # The next start: claims (and dismisses) normally when nothing went out, refuses when it did.
                game = Game(start="layer", buttons={monthly.TASK: "enabled"})
                result, _rt = self.run_game(game)
                self.assertEqual(result, not send)
                self.assertEqual(game.taps, [] if send else ["dismiss", "back", monthly.TASK, "claim",
                                                            monthly.TREASURE, "back"])
        # An exception during the send: kept when the count moved, taken back when it did not.
        for send in (False, True):
            with self.subTest(raised_after_send=send):
                self.reset_records()

                def broken(*args, send=send, **kwargs):
                    if send:
                        Game.sent += 1
                    raise RuntimeError("the device stopped answering")
                with patch.object(pages, "tap_on_page", side_effect=broken), self.assertRaises(RuntimeError):
                    self.run_game(Game(tab=monthly.TASK, buttons={monthly.TASK: "enabled"}))
                self.assertEqual(self.pending(), {monthly.TASK} if send else set())

    def test_the_account_must_still_hold_on_both_claim_frames_and_before_any_clear(self):
        # Review p6-monthly-r2, 2: a focus change after the account was told voids it (another account may be in).
        told = self.identify.side_effect(None)
        self.identify.side_effect = lambda rt: told
        valid = {"account": True}
        original_mark = monthly.PendingClaims.mark

        def mark_then_focus_change(record, tab):  # the focus changes right after the record is written
            original_mark(record, tab)
            valid["account"] = False
        game = Game(tab=monthly.TASK, buttons={monthly.TASK: "enabled"})
        with patch.object(monthly.PendingClaims, "mark", mark_then_focus_change):
            result, rt = self.run_game(game, still_valid=lambda f: f is not told.frame or valid["account"])
        self.assertFalse(result)
        self.assertNotIn("claim", game.taps)  # refused on its tap frames
        self.assertEqual(self.pending(), set())  # nothing went out: taken back
        # A pending claim seen off while the account no longer holds: kept, and the run stops.
        self.set_pending(monthly.TASK)
        game = Game(tab=monthly.TASK)
        result, rt = self.run_game(game, still_valid=lambda f: f is not told.frame)
        self.assertFalse(result)
        self.assertEqual(self.pending(), {monthly.TASK})
        self.assertTrue(any("焦点变过" in text for text in rt.logs), rt.logs)

    def test_the_way_back_after_the_start_dismissal_taps_only_the_monthly_arrow(self):
        # Review p6-monthly-r2, 3: another page right after the recovered 奇迹之旅 page is not left by its arrow.
        settings = other(Screen("page", {"back": BACK_BOX}, title="设置"), {actions.BACK_ARROW: hit(BACK_BOX)})
        game = Game(start="layer", after_dismiss=[view(monthly.TREASURE, "none"), settings, settings, settings])
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["dismiss"])
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], settings[1])

    def test_a_claim_tap_that_was_not_sent_takes_its_record_back(self):
        nocontent = view(monthly.TASK, "enabled", content=False)
        game = Game(tab=monthly.TASK, buttons={monthly.TASK: "enabled"},
                    script=["", "", view(monthly.TASK, "enabled"), view(monthly.TASK, "enabled"), nocontent, SHOP])
        result, _rt = self.run_game(game)
        self.assertFalse(result)
        self.assertNotIn("claim", game.taps)
        self.assertEqual(self.pending(), set())

    def test_a_start_layer_that_stays_after_its_tap_stops_without_a_second_tap(self):
        game = Game(start="layer", dismiss_closes=False)
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, ["dismiss"])
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], REWARD_LAYER[1])
        self.assertTrue(any("关闭奖励层后回到奇迹之旅页面" in text for text in rt.logs), rt.logs)

    def test_another_screen_after_the_start_layer_tap_stops_with_its_frame(self):
        # Review p6-monthly-r1 (record): the layer's texts over another page right after the tap are a positively
        # recognised foreign layer, not a frame in transition, even with nothing else recognised on it.
        for wrong in (SHOP, LAYER_ELSEWHERE):
            with self.subTest(screen=wrong[0].kind):
                self.reset_records()
                game = Game(start="layer", after_dismiss=[wrong])
                result, rt = self.run_game(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, ["dismiss"])
                self.assertIs(rt.diagnostic.call_args.kwargs["image"], wrong[1])

    def test_a_start_layer_gone_before_its_tap_needs_the_page_and_sends_nothing_for_it(self):
        # The layer on the start frame only: the page on the dismissal's deciding frame continues without that tap;
        # 商城 there stops with its frame.
        game = Game(script=[REWARD_LAYER], start="page")
        result, rt = self.run_game(game)
        self.assertTrue(result)
        self.assertEqual(game.taps, ["back", monthly.TASK, monthly.TREASURE, "back"])
        self.assertFalse(self.marker.exists())  # taken back: nothing was sent
        game = Game(script=[REWARD_LAYER, SHOP], start="page")
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [])
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], SHOP[1])

    def test_no_tab_is_tapped_without_a_recognised_view_of_the_page(self):
        game = Game(script=["", ""] + [view(monthly.TREASURE, "none", content=False)] * 40)
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [])
        rt.diagnostic.assert_called()

    def test_a_tab_that_does_not_settle_stops(self):
        game = Game(tabs_switch=False)
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [monthly.TASK])
        self.assertTrue(any("旅行任务" in text for text in rt.logs))

    def test_a_guard_refusal_ends_all_input(self):
        game = Game(buttons={monthly.TASK: "enabled"}, extra={pages.FORBIDDEN: hit([850, 640, 100, 30], "购买")})
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [monthly.TASK])
        # The user reads a fixed refusal; the OCR'd row is in the saved scene only (review d2-mailstart-r1, 6).
        self.assertFalse(any("购买" in text for text in rt.logs), rt.logs)
        self.assertTrue(any("危险按钮" in text for text in rt.logs), rt.logs)
        self.assertTrue(any("购买" in call.args[1] for call in rt.diagnostic.call_args_list))

    def test_a_modal_at_the_start_sends_nothing(self):
        game = Game(script=[other(Screen("modal", {"close": [929, 177, 36, 36]}, title="兑换奖励"))] * 10)
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [])

    def test_a_fatal_device_error_sends_nothing_more(self):
        from android.device import DeviceUnreachable
        with patch.object(monthly, "claim", side_effect=DeviceUnreachable("ADB 没有回应")):
            with self.assertRaises(DeviceUnreachable):
                self.run_game(Game())

    def test_the_way_back_leaves_only_the_monthly_page(self):
        rt = SimpleNamespace(stopped=False, _frame_still_valid=Mock(return_value=True))
        with patch.object(pages, "screen_now", return_value=SHOP), patch.object(pages, "tap_on_page") as tap:
            self.assertFalse(pages.back_through(rt, (monthly.TITLE,)))
        tap.assert_not_called()


def unread(page_, *nodes):
    """``page_`` (a screen tuple) with ``nodes`` not read on a copy of its frame: the same state with some text OCR
    flickered on (a scene particle beside it; client run 5, 2026-12-07)."""
    screen, frame, recognize = page_
    return screen, frame.copy(), lambda node, override=None: MISS if node in nodes else recognize(node, override)


POPUP = other(Screen("unknown", reason="画面上有弹窗"), {actions.MODAL_CLOSE: hit([929, 177, 36, 36])})


class SettleTests(RecordsMixin, unittest.TestCase):
    """A frame of the expected state with the needed text unread is not settled yet: each tap is decided again on
    fresh frames within its own wait and still goes out only on two frames that read the whole state; a flicker that
    outlasts the wait stops with nothing sent; another screen stops at once (client run 5, 2026-12-07)."""

    run_game = FlowTests.run_game

    def saved(self, rt):
        return [call.kwargs["image"] for call in rt.diagnostic.call_args_list]

    def test_the_page_unsettled_is_waited_through_for_the_whole_wait(self):
        # Past TRANSITION_ALLOWANCE while the page opens and while a tab settles: waited through.
        treasure = view(monthly.TREASURE, "none", content=False)
        task = view(monthly.TASK, "none", content=False)
        for game in (Game(after_entry=[treasure] * 6), Game(after_tab=[task] * 6)):
            with self.subTest(entry=bool(game.after_entry)):
                result, rt = self.run_game(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, [monthly.TASK, monthly.TREASURE, "back"])
        # Past OPEN_WAIT: stop with that frame, nothing (more) tapped.
        for game, taps in ((Game(after_entry=[treasure] * 40), []), (Game(after_tab=[task] * 40), [monthly.TASK])):
            with self.subTest(entry_for_long=bool(game.after_entry)):
                result, rt = self.run_game(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, taps)
                self.assertIs(self.saved(rt)[0], (treasure if game.after_entry else task)[1])
                self.assertTrue(any("超时" in text for text in rt.logs), rt.logs)
        # Another screen after unsettled frames stops at once.
        for game, taps in ((Game(after_entry=[treasure, treasure, SHOP]), []),
                           (Game(after_tab=[task, task, SHOP]), [monthly.TASK])):
            with self.subTest(other_after_entry=bool(game.after_entry)):
                result, rt = self.run_game(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, taps)
                self.assertIs(self.saved(rt)[0], SHOP[1])

    def test_the_tab_label_or_view_unread_on_a_tap_frame_is_read_again(self):
        # Captures after the shortcut: the page opened, the tab check, then the tab tap's deciding and confirming.
        source = view(monthly.TREASURE, "none")
        label = unread(source, monthly.TAB_NODES[monthly.TASK])
        content = unread(source, monthly.CONTENT_NODES[monthly.TREASURE])  # no view
        for flicker in ([label], [source, label], [content], [source, content], [label, source, content]):
            with self.subTest(frames=len(flicker), label=flicker[-1] is label):
                frames = [source, source] + flicker + [source] * 2
                game = Game(after_entry=frames)
                result, rt = self.run_game(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, [monthly.TASK, monthly.TREASURE, "back"])
                self.assertIs(game.sources[0], source[1])
        game = Game(after_entry=[source, source] + [label] * 40)
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [])
        self.assertIs(self.saved(rt)[0], label[1])
        # The asked tab already selected, or another page, on a tap frame stops at once.
        target = view(monthly.TASK, "none")
        for wrong in (target, SHOP):
            for frames in ([source, source, label, wrong], [source, source, source, wrong]):
                with self.subTest(wrong=wrong[0].title, confirming=frames[2] is source):
                    game = Game(after_entry=frames + [source] * 4)
                    result, rt = self.run_game(game)
                    self.assertFalse(result)
                    self.assertEqual(game.taps, [])
                    self.assertIs(self.saved(rt)[0], wrong[1])

    def claim_game(self, frames, **kwargs):
        # Captures after the shortcut: the page opened, the tab check (already 旅行任务), the claim's first look,
        # then the claim tap's deciding and confirming frames.
        enabled = view(monthly.TASK, "enabled")
        return Game(tab=monthly.TASK, buttons={monthly.TASK: "enabled"},
                    after_entry=[enabled] * 3 + list(frames), **kwargs), enabled

    def test_the_claim_label_or_view_unread_on_a_tap_frame_is_read_again(self):
        enabled = view(monthly.TASK, "enabled")
        label = view(monthly.TASK, "unlabelled")  # the gold face, 「键领取」 not read
        content = view(monthly.TASK, "enabled", content=False)  # the gold face, no view
        for flicker in ([label], [enabled, label], [content], [enabled, content], [label, enabled, content]):
            with self.subTest(frames=len(flicker), label=flicker[-1] is label):
                self.reset_records()
                game = Game(tab=monthly.TASK, buttons={monthly.TASK: "enabled"},
                            after_entry=[enabled] * 3 + flicker + [enabled] * 2)
                result, rt = self.run_game(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, ["claim", monthly.TREASURE, "back"])
                self.assertIs(game.sources[0], enabled[1])
                self.assertEqual(self.pending(), set())
        for flicker in (label, content):
            with self.subTest(persistent=flicker is label):
                self.reset_records()
                game = Game(tab=monthly.TASK, buttons={monthly.TASK: "enabled"},
                            after_entry=[enabled] * 3 + [flicker] * 40)
                result, rt = self.run_game(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, [])
                self.assertIs(self.saved(rt)[0], flicker[1])
                self.assertEqual(self.pending(), set())  # nothing went out: taken back
        # The face off (claimed elsewhere), the other tab, or another page on a tap frame stops at once.
        for wrong in (view(monthly.TASK, "none"), view(monthly.TREASURE, "enabled"), SHOP):
            for frames in ([label, wrong], [enabled, wrong]):
                with self.subTest(wrong=wrong[0].title, button=wrong[2](monthly.CLAIM_ALL).hit,
                                  confirming=frames[0] is enabled):
                    self.reset_records()
                    game = Game(tab=monthly.TASK, buttons={monthly.TASK: "enabled"},
                                after_entry=[enabled] * 3 + frames + [enabled] * 4)
                    result, rt = self.run_game(game)
                    self.assertFalse(result)
                    self.assertEqual(game.taps, [])
                    self.assertIs(self.saved(rt)[0], wrong[1])
                    self.assertEqual(self.pending(), set())
        # The account binding void (a focus change right after the record was written): the deciding frame refuses
        # and nothing is read again (captures: the start, the page opened, the tab check, the look, the deciding).
        self.reset_records()
        told = self.identify.side_effect(None)
        self.identify.side_effect = lambda rt: told
        valid = {"account": True}
        original_mark = monthly.PendingClaims.mark

        def mark_then_focus_change(record, tab):
            original_mark(record, tab)
            valid["account"] = False
        game = Game(tab=monthly.TASK, buttons={monthly.TASK: "enabled"})
        with patch.object(monthly.PendingClaims, "mark", mark_then_focus_change):
            result, rt = self.run_game(game, still_valid=lambda f: f is not told.frame or valid["account"])
        self.assertFalse(result)
        self.assertEqual(game.taps, [])
        self.assertEqual(len(game.served), 5)

    def test_the_first_look_reads_a_button_not_drawn_yet_again(self):
        enabled, off = view(monthly.TASK, "enabled"), view(monthly.TASK, "none")
        unknown, unsettled = view(monthly.TASK, "unlabelled"), view(monthly.TASK, "enabled", content=False)
        # Captures after the shortcut: the page opened, the tab check (already 旅行任务), then the first look.
        for look in ([off], [unsettled, unsettled], [unknown, unknown], [off, unknown, off], [off, unsettled, off]):
            with self.subTest(look=len(look), first_off=look[0] is off):
                self.reset_records()
                game = Game(tab=monthly.TASK, buttons={monthly.TASK: "enabled"}, after_entry=[enabled] * 2 + look)
                result, rt = self.run_game(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, ["claim", monthly.TREASURE, "back"])
        # Off on two frames SETTLE_SECONDS apart: nothing to claim.
        game = Game(tab=monthly.TASK, buttons={monthly.TASK: "enabled"}, after_entry=[enabled] * 2 + [off] * 2)
        result, rt = self.run_game(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, [monthly.TREASURE, "back"])
        self.assertIn("旅行任务没有可领取的奖励。", rt.logs)
        # Not settled for longer than OPEN_WAIT, or the other tab at once: stop with that frame, nothing tapped.
        for look, words in (([unsettled] * 40, "没有停稳"), ([unknown] * 40, "状态认不出"),
                            ([unsettled, view(monthly.TREASURE, "none")], "没有停稳"), ([unsettled, SHOP], "没有停稳")):
            with self.subTest(words=words, last=look[-1][0].title):
                self.reset_records()
                game = Game(tab=monthly.TASK, buttons={monthly.TASK: "enabled"},
                            after_entry=[enabled] * 2 + look + [enabled] * 4)
                result, rt = self.run_game(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, [])
                self.assertIs(self.saved(rt)[0], look[-1][1])
                self.assertTrue(any(words in text for text in rt.logs), rt.logs)
        # Off read once as the time runs out (four unknown faces, 1 s each on the test clock, then off): not nothing to
        # claim, and no claim either.
        game = Game(tab=monthly.TASK, buttons={monthly.TASK: "enabled"},
                    after_entry=[enabled] * 2 + [unknown] * 4 + [off] + [enabled] * 4)
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [])
        self.assertIs(self.saved(rt)[0], off[1])
        self.assertTrue(any("一直没有停稳" in text for text in rt.logs), rt.logs)

    def test_nothing_to_claim_needs_captures_a_second_apart(self):
        # Two off frames captured 0.40 s apart (the second read slowly, 0.70 s) are not enough; a third captured later
        # is (SETTLE_SECONDS from the end of the first one's reading to the request of the later one).
        clock = {"now": 0.}
        reads = iter([.06, .70, .06, .06])
        looks = []
        off = monthly.View(monthly.TASK, "none", 0.)

        def look(rt_):
            looks.append(clock["now"])
            clock["now"] += next(reads)
            return "view", off, np.zeros((720, 1280, 3), np.uint8), None, None

        def pause(seconds):
            clock["now"] += seconds
            return True
        rt = SimpleNamespace(stopped=False, pause=pause)
        with patch.object(monthly, "look", side_effect=look), patch("time.monotonic", side_effect=lambda: clock["now"]):
            kind, view_, _frame, settled = monthly.first_look(rt, monthly.TASK)
        self.assertEqual((kind, view_, settled), ("view", off, True))
        self.assertEqual(len(looks), 3)
        self.assertGreaterEqual(looks[2] - (looks[0] + .06), monthly.SETTLE_SECONDS)

    def test_a_layer_text_unread_is_waited_through_and_never_tapped_on(self):
        title_only, hint_only = unread(REWARD_LAYER, monthly.LAYER_HINT), unread(REWARD_LAYER, monthly.LAYER_TITLE)
        self.assertTrue(monthly.partial_layer(title_only[0], title_only[2]))
        self.assertTrue(monthly.partial_layer(hint_only[0], hint_only[2]))
        self.assertFalse(monthly.partial_layer(*REWARD_LAYER[::2]))  # both read: the layer itself
        elsewhere = unread(LAYER_ELSEWHERE, monthly.LAYER_HINT)
        self.assertFalse(monthly.partial_layer(*elsewhere[::2]))  # no 奇迹之旅 beneath
        one_mark = unread(title_only, monthly.LAYER_OVER_MONTHLY[1])
        self.assertFalse(monthly.partial_layer(*one_mark[::2]))
        for node, result in ((actions.MODAL_CLOSE, hit([929, 177, 36, 36])), (actions.QUIT_TITLE, None)):
            changed = (lambda node_, override=None, node=node, result=result:
                       result if node_ == node else title_only[2](node_, override))
            self.assertFalse(monthly.partial_layer(title_only[0], changed))
        self.assertFalse(monthly.partial_layer(Screen("page", title="奇迹之旅"), title_only[2]))
        cases = {"deciding": ([REWARD_LAYER, hint_only, "layer"], ()),
                 "confirming": ([REWARD_LAYER, REWARD_LAYER, title_only, "layer"], ()),
                 "before the tap": ([title_only, hint_only, title_only, "layer"], ()),
                 "after the tap": (["layer"], [hint_only, title_only, hint_only])}
        for name, (after_claim, after_dismiss) in cases.items():
            with self.subTest(case=name):
                self.reset_records()
                game = Game(buttons={monthly.TASK: "enabled"}, after_claim={monthly.TASK: after_claim},
                            after_dismiss=after_dismiss)
                result, rt = self.run_game(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, [monthly.TASK, "claim", "dismiss", monthly.TREASURE, "back"])
                self.assertIs(game.sources[2], REWARD_LAYER[1])
                self.assertFalse(self.marker.exists())
        # Unread past the dismissal's wait: no blank tap, the marker taken back, the claim's record kept, that frame
        # saved; and past the claim's wait before the layer showed whole.
        for after_claim, words in (([REWARD_LAYER] + [hint_only] * 40, "在点之前变了"),
                                   ([hint_only] * 40, "没有回到")):
            with self.subTest(words=words):
                self.reset_records()
                game = Game(buttons={monthly.TASK: "enabled"}, after_claim={monthly.TASK: after_claim})
                result, rt = self.run_game(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, [monthly.TASK, "claim"])
                self.assertIs(self.saved(rt)[0], hint_only[1])
                self.assertTrue(any(words in text for text in rt.logs), rt.logs)
                self.assertFalse(self.marker.exists())
                self.assertEqual(self.pending(), {monthly.TASK})
        # Another screen on a tap frame, or the layer's text over another page, stops at once.
        for after_claim, stop in (([REWARD_LAYER, hint_only, SHOP, "layer"], SHOP[1]),
                                  ([hint_only, elsewhere, "layer"], elsewhere[1])):
            with self.subTest(stop=len(after_claim)):
                self.reset_records()
                game = Game(buttons={monthly.TASK: "enabled"}, after_claim={monthly.TASK: after_claim})
                result, rt = self.run_game(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, [monthly.TASK, "claim"])
                self.assertIs(self.saved(rt)[0], stop)

    def test_the_page_not_settled_after_the_claim_is_waited_for_until_the_deadline(self):
        unsettled = view(monthly.TASK, "none", content=False)
        for frames in ([unsettled] * 6, [UNKNOWN] * 6, [UNKNOWN, unsettled] * 3):
            with self.subTest(first=frames[0][0].kind, frames=len(frames)):
                self.reset_records()
                game = Game(buttons={monthly.TASK: "enabled"}, after_claim={monthly.TASK: frames})
                result, rt = self.run_game(game)
                self.assertTrue(result, rt.logs)
                self.assertEqual(game.taps, [monthly.TASK, "claim", monthly.TREASURE, "back"])
        # Settling starts over: one off frame, then an unsettled one, then off again needs two more off frames.
        off = view(monthly.TASK, "none")
        game = Game(buttons={monthly.TASK: "enabled"}, after_claim={monthly.TASK: [off, unsettled, off, POPUP]})
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertIs(self.saved(rt)[0], POPUP[1])
        for frames in ([unsettled] * 40, [UNKNOWN] * 40):
            with self.subTest(persistent=frames[0][0].kind):
                self.reset_records()
                game = Game(buttons={monthly.TASK: "enabled"}, after_claim={monthly.TASK: frames})
                result, rt = self.run_game(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, [monthly.TASK, "claim"])
                self.assertIs(self.saved(rt)[0], frames[0][1])
                self.assertTrue(any("没有回到" in text for text in rt.logs), rt.logs)
                self.assertEqual(self.pending(), {monthly.TASK})
        for wrong in (POPUP, SHOP, LAYER_ELSEWHERE):
            with self.subTest(wrong=wrong[0].reason or wrong[0].title):
                self.reset_records()
                game = Game(buttons={monthly.TASK: "enabled"}, after_claim={monthly.TASK: [UNKNOWN, unsettled, wrong]})
                result, rt = self.run_game(game)
                self.assertFalse(result)
                self.assertEqual(game.taps, [monthly.TASK, "claim"])
                self.assertIs(self.saved(rt)[0], wrong[1])

    def test_a_start_on_the_layer_with_a_text_unread_reads_it_again(self):
        title_only = unread(REWARD_LAYER, monthly.LAYER_HINT)
        game = Game(start="page", script=[title_only, title_only, "layer"])
        result, rt = self.run_game(game)
        self.assertTrue(result, rt.logs)
        self.assertEqual(game.taps, ["dismiss", "back", monthly.TASK, monthly.TREASURE, "back"])
        game = Game(start="page", script=[title_only] * 40)
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [])
        self.assertIs(self.saved(rt)[0], title_only[1])
        game = Game(start="page", script=[title_only, POPUP, "layer"])
        result, rt = self.run_game(game)
        self.assertFalse(result)
        self.assertEqual(game.taps, [])
        self.assertIs(self.saved(rt)[0], POPUP[1])


class LayerTests(unittest.TestCase):
    def test_the_layer_is_recognised_only_positively(self):
        screen, _frame, recognize = REWARD_LAYER
        self.assertTrue(monthly.is_reward_layer(screen, recognize))
        only_title = lambda node, override=None: recognize(node) if node == monthly.LAYER_TITLE else MISS  # noqa
        self.assertFalse(monthly.is_reward_layer(screen, only_title))
        self.assertFalse(monthly.is_reward_layer(*LAYER_ELSEWHERE[::2]))  # no 奇迹之旅 page beneath
        for kind in ("page", "hud", "modal", "quit_dialog"):
            self.assertFalse(monthly.is_reward_layer(Screen(kind), recognize))
        not_run = lambda node, override=None: None if node == actions.MODAL_CLOSE else recognize(node)  # noqa
        self.assertFalse(monthly.is_reward_layer(screen, not_run))  # a guard check that did not run
        with_close = lambda node, override=None: hit([929, 177, 36, 36]) if node == actions.MODAL_CLOSE \
            else recognize(node)  # noqa: E731
        self.assertFalse(monthly.is_reward_layer(screen, with_close))


class DismissPointTests(unittest.TestCase):
    def test_the_dismissal_point_clears_every_screen_border(self):
        # Review p6-monthly-r1, 3: the 40 px blank margin holds from all four borders of the 1280x720 frame too.
        x, y = monthly.DISMISS_POINT
        self.assertGreaterEqual(monthly.DISMISS_CLEARANCE, 40)
        self.assertGreaterEqual(min(x, y, 1279 - x, 719 - y), monthly.DISMISS_CLEARANCE)


class LayerTapTests(unittest.TestCase):
    """pages.tap_on_layer: decided and confirmed on fresh frames, forbidden-word check, the confirming frame."""

    def rt(self, frames):
        rt = SimpleNamespace(TOUCH_KEY_ATTEMPTS=3, clicks=[], _frame_still_valid=Mock(return_value=True),
                             pause=Mock(return_value=True))
        frames = list(frames)
        rt.action = lambda name, target, source_frame, **_: rt.clicks.append((name, target, source_frame)) or True
        return rt, (lambda rt_: frames.pop(0) if len(frames) > 1 else frames[0])

    def test_the_point_is_tapped_on_the_confirming_frame(self):
        confirming = (REWARD_LAYER[0], np.ones((720, 1280, 3), np.uint8), REWARD_LAYER[2])
        rt, source = self.rt([REWARD_LAYER, confirming])
        with patch.object(pages, "screen_now", side_effect=source):
            self.assertTrue(pages.tap_on_layer(rt, "奖励层", monthly.is_reward_layer, monthly.DISMISS_POINT))
        self.assertEqual(len(rt.clicks), 1)
        name, target, frame = rt.clicks[0]
        self.assertEqual((name, target), ("Click", list(monthly.DISMISS_POINT)))
        self.assertIs(frame, confirming[1])

    def test_nothing_is_tapped_off_the_layer_or_next_to_a_forbidden_word(self):
        rt, source = self.rt([UNKNOWN])
        with patch.object(pages, "screen_now", side_effect=source), self.assertRaises(pages.PageMismatch):
            pages.tap_on_layer(rt, "奖励层", monthly.is_reward_layer, monthly.DISMISS_POINT)
        nodes = dict(_layer_nodes, **{pages.FORBIDDEN: hit([450, 645, 30, 20], "购买")})
        near = (REWARD_LAYER[0], REWARD_LAYER[1], lambda node, override=None: nodes.get(node, MISS))
        rt, source = self.rt([near])
        with patch.object(pages, "screen_now", side_effect=source), self.assertRaises(pages.GuardRefusal):
            pages.tap_on_layer(rt, "奖励层", monthly.is_reward_layer, monthly.DISMISS_POINT)
        self.assertEqual(rt.clicks, [])

    def test_a_tap_frame_that_is_not_the_layer_goes_back_to_the_caller_without_a_second_attempt(self):
        # Review round 2: 商城 on the confirming frame, then the layer again: no retry, the 商城 frame is handed back.
        rt, source = self.rt([REWARD_LAYER, SHOP, REWARD_LAYER, REWARD_LAYER])
        with patch.object(pages, "screen_now", side_effect=source), self.assertRaises(pages.LayerMismatch) as caught:
            pages.tap_on_layer(rt, "奖励层", monthly.is_reward_layer, monthly.DISMISS_POINT)
        self.assertEqual(rt.clicks, [])
        self.assertIs(caught.exception.frame, SHOP[1])
        self.assertEqual(caught.exception.screen.title, "商城")


class ResourceTests(unittest.TestCase):
    def test_nodes_tier_and_forbidden_words(self):
        task = overlay_task("MaaNikki_Android_MonthlyPass")
        self.assertEqual(task["controller"], ["nikki_android"])  # the old list's "experimental"
        self.assertTrue(task["description"])  # the old note
        self.assertTrue(task["label"].endswith("（预览）"))  # verified only after device runs
        if not (ROOT / "resource_android").is_dir():  # the release source archive does not list it (plan risk 13)
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        nodes = json.loads((ROOT / "resource_android/pipeline/android_monthly.json").read_text(encoding="utf-8"))
        self.assertEqual(set(nodes), {monthly.CLAIM_ALL, *monthly.TAB_NODES.values(), *monthly.CONTENT_NODES.values(),
                                      monthly.LAYER_TITLE, monthly.LAYER_HINT, *monthly.LAYER_OVER_MONTHLY})
        for name in monthly.LAYER_OVER_MONTHLY:
            self.assertTrue((ROOT / "resource_android/image" / nodes[name]["template"]).is_file(), name)
            self.assertGreaterEqual(nodes[name]["threshold"], .9)
        claim = re.compile(nodes[monthly.CLAIM_ALL]["expected"])
        self.assertTrue(claim.search("键领取") and claim.search("一键领取"))  # OCR drops 「一」
        self.assertFalse(claim.search("领取") or claim.search("领取全部"))
        mail = json.loads((ROOT / "resource_android/pipeline/android_mailbox.json").read_text(encoding="utf-8"))
        forbidden = re.compile(mail[pages.FORBIDDEN]["expected"])
        for text in ("解锁悠远颂歌", "查看悠远颂歌", "购买等级", "全部恢复默认", "恢复默认图像", "¥6", "￥396¥298", "星石获取",
                     "品获取萦雪", "兑换钻石", "开通", "删除已读", "共鸣"):
            self.assertTrue(forbidden.search(text), text)
        for text in ("键领取", "一键领取", "旅行任务", "旅行秘宝", "本周任务", "领取全部", "奇迹之旅", "乐园构想",
                     "尚未解锁"):  # 尚未解锁 on the calendar: bare 解锁 would block calendar taps later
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
from android import actions, monthly, pages, touch_point

fixtures = repo / "scripts/fixtures/android"
crop = lambda name: cv2.imread(str(fixtures / name))
# UID-free crops of device frames, put back where they were (1280x720).
title, subtabs, rows = crop("monthly_title.png"), crop("monthly_task_subtabs.png"), crop("monthly_treasure_rows.png")
tabs = {"task": crop("monthly_tabs_task.png"), "treasure": crop("monthly_tabs_treasure.png")}
bottom = {"gold": crop("monthly_bottom_task.png"), "none": crop("monthly_bottom_treasure.png"),
          "gold 3.0": crop("monthly_bottom_task_30.png")}  # game 3.0 (session 2): 「查看悠远颂歌」 at the bottom right
layer_title, layer_hint = crop("reward_layer_title.png"), crop("reward_layer_hint.png")  # 「恭喜获得」, device run 1
templates = repo / "resource_android/image/android"
under_title = cv2.imread(str(templates / "monthly_layer_title.png"))    # the page blurred under the layer, run 1
under_header = cv2.imread(str(templates / "monthly_layer_header.png"))  # its header text, session 3b (3.0)
settings = crop("page_title.png")                                       # back arrow and 设置 title
strip = crop("hud_top_strip_30.png")  # the HUD: the top 95 rows of a game 3.0 frame (duck, shortcut icons, labels)
# The same HUD on 2026-12-05 (device session 7): the 奇迹之旅 icon in its other look (the lower middle of the icon
# differs; it scores 0.83 on the first template), matched by hud_icon_monthly_2nd.png.
strip_2nd = crop("hud_top_strip_2nd.png")
paid = bottom["gold"][17:59, 338:540]                                    # 「解锁悠远颂歌」 off the 奇迹之旅 page
frames = {}
for name, tab, button in (("task claimable", "task", "gold"), ("treasure nothing", "treasure", "none"),
                          ("task button gone", "task", "none"), ("treasure with gold", "treasure", "gold"),
                          ("dimmed task", "task", "gold"), ("reward layer", "treasure", "gold"),
                          ("task claimable 3.0", "task", "gold 3.0")):
    frame = np.full((720, 1280, 3), 90, np.uint8)
    marks = [(title, 0, 0), (tabs[tab], 0, 120), (bottom[button], 640, 615)]
    marks.append((subtabs, 170, 195) if tab == "task" else (rows, 160, 290))
    for image, x, y in marks:
        frame[y:y + image.shape[0], x:x + image.shape[1]] = image
    if name in ("dimmed task", "reward layer"):
        frame = (frame * 0.45).astype(np.uint8)
    if name == "reward layer":  # the layer over the page, where run 1 saw it
        frame[140:220, 540:740], frame[620:680, 520:760] = layer_title, layer_hint
        frame[10:70, 20:220], frame[78:116, 315:423] = under_title, under_header
    frames[name] = frame
# Review round 1: the layer's texts over the dimmed 设置 page (with and without the header text) must be refused.
for name, header in (("layer over settings", False), ("layer over settings with header", True)):
    frame = np.full((720, 1280, 3), 90, np.uint8)
    frame[10:10 + settings.shape[0], 0:settings.shape[1]] = settings
    frame = (frame * 0.45).astype(np.uint8)
    frame[140:220, 540:740], frame[620:680, 520:760] = layer_title, layer_hint
    if header:
        frame[78:116, 315:423] = under_header
    frames[name] = frame
# Review round 2: the HUD, and the HUD with the paid-pass label over the 奇迹之旅 shortcut icon (its label visible).
# Review round 3: the 共鸣 glyphs (x 713-742 in the label row) moved 23 px right, their visible edge then 37 px from
# the 奇迹之旅 target: OCR merges them into the next label and the word cannot be read on its own.
row = strip[50:95, 600:1280]
moved = strip.copy()
moved[50:95, 708:731], moved[50:95, 731:768] = row[:, 80:103], row[:, 108:145]
for name, over, top in (("hud", False, strip), ("hud with paid label over the shortcut", True, strip),
                        ("hud with 共鸣 moved right", False, moved), ("hud 2nd", False, strip_2nd),
                        ("hud 2nd with paid label over the shortcut", True, strip_2nd)):
    frame = np.full((720, 1280, 3), 90, np.uint8)
    frame[0:95, 0:1280] = top
    if over:
        frame[10:52, 707:909] = paid
    frames[name] = frame
current, results = {}, {}

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-monthly-test"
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
        if screen.kind == "hud":
            # Where each tap would land (the shortcut found by its label) and the forbidden-word guard there, and
            # whether the tap is planned at all (plan_tap: the control must also be exposed, plan risk 158).
            plans = {"menu": screen.targets["duck"]}
            for name in ("monthly", "shop"):
                found = actions.locate_shortcut(recognize, actions.HUD_SHORTCUTS[name])
                plans[name] = found and found[0]
            exposed = {}
            for name in plans:
                try:
                    exposed[name] = actions.plan_tap(name, screen, recognize).target
                except actions.ScreenUnrecognised:
                    exposed[name] = "refused"
            results[current["name"]] = {"kind": "hud", "plans": plans, "exposed": exposed, "refused": {
                name: pages.forbidden_word_near(recognize, target) for name, target in plans.items() if target}}
            return CustomAction.RunResult(success=True)
        out = {"kind": screen.kind, "title": screen.title, "layer": monthly.is_reward_layer(screen, recognize),
               "dismiss_refused": pages._forbidden_near(recognize, [*monthly.DISMISS_POINT, 1, 1])}
        hint = recognize(monthly.LAYER_HINT)
        out["hint"] = list(hint.box) if actions._hit(hint) else None
        if screen.kind == "page":
            view = monthly.read_view(image, recognize)
            out["view"] = view and [view.tab, view.button]
            targets = {name: recognize(node) for name, node in
                       (("task_tab", monthly.TAB_NODES["task"]), ("treasure_tab", monthly.TAB_NODES["treasure"]),
                        ("claim", monthly.CLAIM_ALL))}
            out["taps"] = {name: touch_point(list(r.box)) for name, r in targets.items() if actions._hit(r)}
            out["refused"] = {name: pages._forbidden_near(recognize, list(r.box))
                              for name, r in targets.items() if actions._hit(r)}
            forbidden = recognize(pages.FORBIDDEN)
            out["forbidden"] = [r.text for r in (forbidden.filtered_results or [])] if actions._hit(forbidden) else []
            # A point just left of 解锁悠远颂歌 (its box starts at x 985) must be refused.
            out["beside_unlock"] = pages._forbidden_near(recognize, [950, 645, 20, 20])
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
class FrameworkTests(unittest.TestCase):
    """The real nodes and OCR, both layers loaded, on frames composed from UID-free crops of the saved 奇迹之旅
    frames (in a fresh interpreter, as in test_android_actions.py)."""

    def test_the_monthly_page_targets_states_and_guard(self):
        if not (ROOT / "resource_android").is_dir():
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        env = {**os.environ, "MAAFW_BINARY_PATH": str(ROOT / "maafw")}
        # -X utf8: the child prints Chinese text, and -I ignores PYTHONUTF8 (Windows consoles default to cp1252).
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import framework_state  # noqa: E402
        result = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", "-c",
                                 FRAMEWORK_CHECK + framework_state.CHILD, str(ROOT)],
                                capture_output=True, text=True, encoding="utf-8", timeout=300, env=env,
                                cwd=tempfile.gettempdir())
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        outcome = json.loads(result.stdout.strip().splitlines()[-1])
        state = framework_state.describe(result.stderr)
        hud, covered = outcome.pop("hud"), outcome.pop("hud with paid label over the shortcut")
        shifted = outcome.pop("hud with 共鸣 moved right")
        hud_2nd, covered_2nd = outcome.pop("hud 2nd"), outcome.pop("hud 2nd with paid label over the shortcut")
        self.assertLessEqual(abs(shifted["plans"]["monthly"][0] - 800), 6, state)  # the entry is still found ...
        self.assertEqual(shifted["refused"]["monthly"], "共鸣")              # ... and refused
        self.assertEqual(hud["refused"], {"menu": None, "monthly": None, "shop": None}, state)  # 共鸣 not in the way
        # Every control exposed: planned on its verified artwork (the tap region's centre in the icon above the
        # label found; the duck's below its eyes).
        self.assertEqual(hud["exposed"]["menu"], [70, 58])
        for name in ("monthly", "shop"):
            point, found = hud["exposed"][name], hud["plans"][name]
            self.assertLessEqual(abs(point[0] - found[0]), 25, name)
            self.assertTrue(12 <= point[1] < found[1], name)
        self.assertEqual(covered["refused"]["monthly"], "解锁悠远颂歌")
        self.assertEqual(covered["exposed"]["monthly"], "refused")  # the label over its icon: not exposed either
        self.assertIsNone(covered["refused"]["menu"])
        # 2026-12-05: the 奇迹之旅 icon's other look is exposed at the same point; covered, it still refuses.
        self.assertEqual(hud_2nd["refused"], {"menu": None, "monthly": None, "shop": None}, state)
        self.assertEqual(hud_2nd["exposed"]["monthly"], hud["exposed"]["monthly"], state)
        self.assertNotEqual(hud_2nd["exposed"]["shop"], "refused", state)
        self.assertEqual(covered_2nd["exposed"]["monthly"], "refused")
        self.assertEqual(covered_2nd["refused"]["monthly"], "解锁悠远颂歌")
        self.assertEqual({name: value.get("view") for name, value in outcome.items()},
                         {"task claimable": ["task", "enabled"], "treasure nothing": ["treasure", "none"],
                          "task button gone": ["task", "none"], "treasure with gold": ["treasure", "enabled"],
                          "dimmed task": None, "reward layer": None, "layer over settings": None,
                          "layer over settings with header": None, "task claimable 3.0": ["task", "enabled"]})
        self.assertEqual({name: value["layer"] for name, value in outcome.items()},
                         {name: name == "reward layer" for name in outcome})
        self.assertEqual({value["dismiss_refused"] for value in outcome.values()}, {None})
        x, y = monthly.DISMISS_POINT
        hx, hy, hw, hh = outcome["reward layer"]["hint"]
        self.assertGreaterEqual(max(hx - x, x - (hx + hw), hy - y, y - (hy + hh)), 40)  # not on the hint
        cx, cy = outcome["task claimable"]["taps"]["claim"]
        self.assertGreaterEqual(abs(cx - x), 150)  # far from 一键领取 underneath
        self.assertEqual(outcome["dimmed task"]["kind"], "unknown")  # the dim layer hides the page itself
        claimable = outcome["task claimable"]
        self.assertEqual((claimable["kind"], claimable["title"]), ("page", "奇迹之旅"))
        for name, (x, y) in {"claim": (788, 654), "task_tab": (67, 330), "treasure_tab": (68, 212)}.items():
            tap = claimable["taps"][name]
            self.assertLessEqual(max(abs(tap[0] - x), abs(tap[1] - y)), 6, (name, tap))
        self.assertEqual(claimable["refused"], {"claim": None, "task_tab": None, "treasure_tab": None})
        self.assertIn("解锁悠远颂歌", claimable["forbidden"])
        self.assertEqual(claimable["beside_unlock"], "解锁悠远颂歌")
        self.assertNotIn("claim", outcome["treasure nothing"]["taps"])
        # Game 3.0 (session 2): the paid pass's button reads 「查看悠远颂歌」; the guard still sees it, not the claim.
        claimable = outcome["task claimable 3.0"]
        self.assertIn("查看悠远颂歌", claimable["forbidden"])
        self.assertEqual(claimable["beside_unlock"], "查看悠远颂歌")
        self.assertEqual(claimable["refused"], {"claim": None, "task_tab": None, "treasure_tab": None})
        tap = claimable["taps"]["claim"]
        self.assertLessEqual(max(abs(tap[0] - 788), abs(tap[1] - 654)), 6, tap)


if __name__ == "__main__":
    unittest.main()
