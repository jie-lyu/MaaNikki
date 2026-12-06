"""The daily sign-in screen taken before an Android task (android.signin.take; lead 32, 2026-12-07): pure Python, no
MaaFramework. A scripted game answers each node per frame; read_screen is patched to each frame's declared kind (the
classifier itself is tested elsewhere). Rows are the device frames' OCR (05:00-05:09, game 3.0)."""
from __future__ import annotations

import itertools
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

import numpy as np  # noqa: E402

from android import actions, dig, mailbox, pages, redeem, signin, task_actions  # noqa: E402
from android.actions import Screen  # noqa: E402

PROMPT = ("点击领取今日奖励", [568, 571, 142, 23])
GRAPHIC = ("NNN", [730, 158, 100, 131])
OPENED = [("闪闪宝藏罐已开启", [462, 166, 484, 74]), ("90", [714, 345, 20, 11]),
          ("满月回馈剩余58天", [620, 414, 178, 26]), ("点击领取今日奖励", [569, 573, 140, 18])]
KIND = "TEST_SCREEN_KIND"  # asked by the patched read_screen


def result(rows):
    rows = [SimpleNamespace(text=t, box=list(b)) for t, b in rows]
    return SimpleNamespace(hit=bool(rows), box=rows[0].box if rows else None, best_result=rows[0] if rows else None,
                           filtered_results=rows, all_results=list(rows))


MISS = SimpleNamespace(hit=False, box=None, best_result=None, filtered_results=[], all_results=[])


class Frame(np.ndarray):
    """A 1280x720 flat frame carrying what the scripted game reads on it."""


def frame(kind="unknown", rows=(), nodes=None, forbidden=False):
    image = np.full((720, 1280, 3), 40, np.uint8).view(Frame)
    image.spec = {"kind": kind, "rows": list(rows), "nodes": dict(nodes or {}), "forbidden": forbidden}
    return image


def closed(**kw):
    return frame(rows=[PROMPT, GRAPHIC], **kw)


def opened(**kw):
    return frame(rows=OPENED, **kw)


def hud():
    return frame(kind="hud")


def layer():
    return frame(nodes={mailbox.LAYER_TITLE: [570, 165, 136, 42], mailbox.LAYER_HINT: [560, 640, 160, 30]})


def recognizer(spec):
    def recognize(node, override=None, image=None):
        if node == KIND:
            return SimpleNamespace(kind=spec["kind"])
        if node == actions.EXPOSED_TEXT:
            x, y, w, h = override["roi"]
            return result([(t, b) for t, b in spec["rows"]
                           if x <= b[0] and y <= b[1] and b[0] + b[2] <= x + w and b[1] + b[3] <= y + h])
        if node == pages.FORBIDDEN:
            if override:  # the frame's shared read: none here, so each node is read alone
                return MISS
            return result([("购买", [600, 600, 60, 30])]) if spec["forbidden"] else MISS
        if node in spec["nodes"]:
            return result([("", spec["nodes"][node])])
        return MISS
    return recognize


def read_screen(recognize):
    kind = recognize(KIND).kind
    return Screen(kind, {}, reason="" if kind == "hud" else "认不出当前画面")


class Game:
    """Frames by the number of taps sent so far (``script[n]``: the frames shown after n taps, the last one kept)."""
    TOUCH_KEY_ATTEMPTS = 3

    def __init__(self, script, stopped=False):
        self.script = {n: list(frames) for n, frames in script.items()}
        self.clicks, self.served, self.logs, self.stopped = [], [], [], stopped
        self.diagnostic = Mock()

    def _fresh_device_frame(self):
        frames = self.script[len(self.clicks)]
        image = frames.pop(0) if len(frames) > 1 else frames[0]
        self.served.append(image)
        return image

    def _recognizer_on(self, image):
        return recognizer(image.spec)

    def _frame_still_valid(self, image):
        return True

    def action(self, name, target, source_frame, **_fields):
        self.clicks.append((name, [int(v) for v in target]))
        return True

    def pause(self, seconds):
        return not self.stopped

    def log(self, text, **_kwargs):
        self.logs.append(text)


class SigninTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(actions, "read_screen", read_screen)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name, value in (("AFTER_TAP_WAIT", .3), ("AFTER_LAYER_WAIT", .3)):
            patcher = patch.object(signin, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def taps(self, game):
        return [target for _name, target in game.clicks]

    def stopped_with(self, game, outcome, words):
        self.assertFalse(outcome)
        self.assertTrue(game.logs and game.logs[-1].startswith(signin.STOP_PREFIX), game.logs)
        self.assertIn(words, game.logs[-1])
        game.diagnostic.assert_called_once()
        self.assertEqual(game.diagnostic.call_args.args[0], "android_signin_stop_0")

    def test_any_other_first_frame_sends_nothing(self):
        for name, first in (("the HUD", hud()), ("a page", frame(kind="page")), ("a layer", layer()),
                            ("an unknown screen", frame(rows=[("限时礼包", [600, 300, 120, 30])])),
                            ("the prompt with a price", closed(forbidden=True)),
                            ("the duplicate-login dialog", frame(kind=actions.DUPLICATE_LOGIN_KIND))):
            with self.subTest(case=name):
                game = Game({0: [first, hud()]})
                self.assertTrue(signin.take(game))
                self.assertEqual((game.clicks, len(game.served)), ([], 1))
                game.diagnostic.assert_not_called()

    def test_closed_then_opened_then_the_open_world(self):
        # as on the device: the first tap opens the jar, the second goes straight to the open world
        game = Game({0: [closed()], 1: [closed(), opened()], 2: [hud()]})
        self.assertTrue(signin.take(game))
        self.assertEqual(self.taps(game), [[638, 582], [638, 581]])
        self.assertIn("已回到大世界", game.logs[-1])
        game.diagnostic.assert_not_called()

    def test_each_state_alone(self):
        for name, script, taps in (("closed straight to the open world", {0: [closed()], 1: [hud()]}, 1),
                                   ("opened at the start", {0: [opened()], 1: [hud()]}, 1),
                                   ("a frame in transition after the tap", {0: [closed()], 1: [frame(), hud()]}, 1)):
            with self.subTest(case=name):
                game = Game(script)
                self.assertTrue(signin.take(game))
                self.assertEqual(len(game.clicks), taps)

    def test_a_reward_layer_is_closed_as_the_mail_closes_it(self):
        game = Game({0: [closed()], 1: [layer()], 2: [layer(), frame(), hud()]})
        self.assertTrue(signin.take(game))
        self.assertEqual(self.taps(game), [[638, 582], list(redeem.DISMISS_POINT)])
        self.assertIn("关掉奖励层", game.logs[-1])

    def test_anything_else_after_a_tap_stops_without_another_tap(self):
        offer = frame(rows=[("续费", [600, 480, 80, 30])], nodes={actions.MODAL_CLOSE: [929, 177, 36, 36]})
        for name, after, words in (("an offer with a close mark", offer, "没见过的画面"),
                                   ("a page", frame(kind="page"), "没见过的画面"),
                                   ("the closed state again", None, "画面没有变")):
            with self.subTest(case=name):
                game = Game({0: [closed()], 1: [after if after is not None else closed()]})
                self.stopped_with(game, signin.take(game), words)
                self.assertEqual(len(game.clicks), 1)
        # after the opened state's tap: the opened state staying, or the closed one coming back
        for name, after in (("opened stays", opened()), ("closed comes back", closed())):
            with self.subTest(case=name):
                game = Game({0: [opened()], 1: [after]})
                self.stopped_with(game, signin.take(game), "画面没有变" if name == "opened stays" else "退回了上一步")
                self.assertEqual(len(game.clicks), 1)

    def test_after_the_layer_anything_but_the_open_world_stops(self):
        game = Game({0: [closed()], 1: [layer()], 2: [frame(kind="page")]})
        self.stopped_with(game, signin.take(game), "没见过的画面")
        self.assertEqual(len(game.clicks), 2)

    def test_tap_frames_must_both_read_the_state(self):
        for name, frames, words in (
                ("the confirming frame is the HUD", [closed(), closed(), hud()], "不是每日签到画面"),
                ("the confirming frame changed state", [closed(), closed(), opened()], "不是每日签到画面"),
                ("the prompt moved on the confirming frame",
                 [closed(), closed(), frame(rows=[("点击领取今日奖励", [590, 590, 142, 23]), GRAPHIC])],
                 "不是每日签到画面")):
            with self.subTest(case=name):
                game = Game({0: frames})
                self.stopped_with(game, signin.take(game), words)
                self.assertEqual(game.clicks, [])

    def test_a_forbidden_word_near_the_prompt_stops(self):
        with patch.object(pages, "_forbidden_near", lambda recognize, box: "购买礼包" if box else None):
            game = Game({0: [closed()]})
            self.stopped_with(game, signin.take(game), "")
            self.assertEqual(game.clicks, [])
            self.assertNotIn("购买礼包", game.logs[-1])  # the OCR'd row only in the saved scene

    def test_voided_frames_after_a_tap_still_end_at_the_deadline(self):
        game = Game({0: [closed()], 1: [opened()]})
        game._frame_still_valid = lambda image: not game.clicks  # every frame after the tap voided
        self.stopped_with(game, signin.take(game), "画面没有变")
        self.assertEqual(len(game.clicks), 1)

    def test_no_stable_tap_frames_stop_without_a_tap(self):
        game = Game({0: [closed()]})
        valid = itertools.chain([True, True], itertools.repeat(False))  # the two looks, then every tap frame voided
        game._frame_still_valid = lambda image: next(valid)
        self.stopped_with(game, signin.take(game), "焦点在变")
        self.assertEqual(game.clicks, [])

    def test_a_stopped_run_sends_nothing(self):
        game = Game({0: [closed()]}, stopped=True)
        with patch.object(pages, "screen_now", lambda rt: (None, None, None)):
            self.assertFalse(signin.take(game))
        self.assertEqual(game.clicks, [])

    def test_every_task_action_takes_it_first(self):
        calls = []
        runtime = SimpleNamespace(stopped=False, log=Mock())
        with patch.object(task_actions, "_runtime", return_value=runtime), \
                patch.object(signin, "take", side_effect=lambda rt: calls.append("take") or False):
            flow = Mock(return_value=True)
            self.assertFalse(task_actions._gameplay(object(), flow))
            flow.assert_not_called()  # a stopped claim: the task does not start
        with patch.object(task_actions, "_runtime", return_value=runtime), \
                patch.object(signin, "take", side_effect=lambda rt: calls.append("take") or True):
            flow = Mock(return_value=True)
            self.assertTrue(task_actions._gameplay(object(), flow))
            flow.assert_called_once_with(runtime)
            from android import daily
            with patch.object(daily, "run", return_value=True) as run:
                self.assertTrue(task_actions._daily(object(), "zhaoxi"))
                run.assert_called_once_with(runtime, "zhaoxi")
        self.assertEqual(calls, ["take", "take", "take"])


if __name__ == "__main__":
    unittest.main()
