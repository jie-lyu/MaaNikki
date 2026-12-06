"""Android 邮件 flow (agent/host/android/mailbox.py) and page taps (pages.py): python scripts/test_android_mailbox.py"""
from __future__ import annotations

import itertools
from pathlib import Path
import json
import os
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

from android import actions, mailbox, pages  # noqa: E402
from android.actions import Screen  # noqa: E402

KEY = "0123456789abcdef"  # a made-up account key (never derived from a UID here)


def drawn_at_point(isoluminant=False):
    """A frame with a small outlined 「>」 button drawn over redeem.DISMISS_POINT (OCR may read nothing there);
    ``isoluminant``: in an orange as bright as the grey background, so the grey image shows no edge."""
    import cv2
    frame = np.full((720, 1280, 3), 150 if isoluminant else 200, np.uint8)
    colour = (40, 140, 212) if isoluminant else (40, 40, 40)
    cv2.rectangle(frame, (588, 695), (612, 715), colour, 2)
    cv2.line(frame, (596, 699), (604, 705), colour, 2)
    cv2.line(frame, (604, 705), (596, 711), colour, 2)
    return frame


def below(rows):
    """An OCR result that missed (nothing over the threshold) but read ``rows`` (text, box, score) in all_results."""
    return SimpleNamespace(hit=False, box=None, best_result=None, filtered_results=[],
                           all_results=[SimpleNamespace(text=t, box=b, score=sc) for t, b, sc in rows])


def hit(box, text=""):
    return SimpleNamespace(hit=True, box=box, best_result=SimpleNamespace(text=text, box=box))


MISS = SimpleNamespace(hit=False, box=None, best_result=None)
# On a HUD frame the duck is exposed unless a frame says otherwise (actions.duck_exposed: its own template in place,
# lit, no other text in its box).
EXPOSED = {actions.DUCK_EXPOSED: hit([30, 18, 54, 54]), actions.HUD_DUCK_LIT: hit([30, 18, 54, 54]),
           actions.DUCK.tap: hit([60, 50, 20, 16])}  # the tap region: the duck is tapped at its centre (70,58)


def page(title):
    return Screen("page", {"back": [37, 22, 40, 40]}, title=title)


def overlay_task(entry):
    """The Android task ``entry`` of build/android/interface-overlay.json: the old task list (agent/host/android/
    tasks.json, gone with the port) became these preview tasks, its notes their descriptions (step P3)."""
    data = json.loads((ROOT / "build/android/interface-overlay.json").read_text(encoding="utf-8"))
    return next(task for task in data["task"] if task["entry"] == entry)


class Rt:
    """A runtime whose frames are scripted (screen, nodes) or (screen, nodes, image) entries (the last one repeats);
    taps, served frames and saved failure scenes are recorded."""
    TOUCH_KEY_ATTEMPTS = 3

    def __init__(self, frames):
        self.frames, self.clicks, self.logs, self.stopped, self.valid = list(frames), [], [], False, True
        self.served, self.diagnostic, self.key, self.sources = [], Mock(), Mock(return_value=True), []

    def _fresh_device_frame(self):
        entry = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        screen, nodes = entry[:2]
        frame = entry[2] if len(entry) > 2 else np.zeros((720, 1280, 3), np.uint8)
        self.current = (frame, screen, nodes)
        self.served.append((frame, screen))
        return frame

    def _recognizer_on(self, frame):
        _f, screen, nodes = self.current
        defaults = EXPOSED if screen is not None and screen.kind == "hud" else {}
        return lambda node, override=None: nodes.get(node, defaults.get(node, MISS))

    def _frame_still_valid(self, frame):
        return self.valid

    def action(self, name, target, source_frame, **_fields):
        self.clicks.append((name, target))
        self.sources.append(source_frame)
        return True

    def pause(self, seconds):
        return True

    def log(self, text):
        self.logs.append(text)

    def frame_of(self, kind):
        """The (first) frame served with a screen of ``kind``."""
        return next(frame for frame, screen in self.served if screen.kind == kind)


def scripted(rt):
    """read_screen answers with the scripted screen of the frame being recognised."""
    return patch.object(pages.actions, "read_screen", side_effect=lambda recognize: rt.current[1])


HUD = Screen("hud", {"duck": [30, 18, 54, 54]})
QUIT = Screen("quit_dialog", {"cancel": [430, 460, 130, 50]})
BLANK = Screen("unknown", reason="认不出当前画面")  # with no node recognised on it: a transition
ARROW = {actions.BACK_ARROW: hit([37, 22, 40, 40])}
# A page fading in (game 3.0, session 2: the 美鸭梨 menu ~0.6 s after the duck tap): its back arrow matched but dimmed
# (BACK_ARROW_LIT misses), nothing else recognised.
FADING = (Screen("unknown", reason="返回箭头被压暗了"), ARROW)
# The start's look at the HUD, then the strict duck tap's look, deciding and confirming frames (all the HUD).
DUCK = [(HUD, {})] * 4


class PageTapTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(pages.actions, "read_screen", side_effect=lambda recognize: self.rt.current[1])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_target_on_the_expected_page_is_tapped_on_the_confirming_frame(self):
        nodes = {"Target": hit([530, 645, 55, 50])}
        self.rt = Rt([(page("美鸭梨"), nodes), (page("美鸭梨"), nodes)])
        self.assertTrue(pages.tap_on_page(self.rt, "美鸭梨", "Target"))
        self.assertEqual(self.rt.clicks, [("Click", [530, 645, 55, 50])])

    def test_nothing_is_tapped_off_the_page_or_without_the_target(self):
        for frames in ([(page("设置"), {"Target": hit([1, 1, 5, 5])})],
                       [(page("美鸭梨"), {})],
                       [(Screen("hud", {"duck": [30, 18, 54, 54]}), {"Target": hit([1, 1, 5, 5])})]):
            with self.subTest(frames=frames):
                self.rt = Rt(frames)
                with self.assertRaises(pages.PageMismatch):
                    pages.tap_on_page(self.rt, "美鸭梨", "Target")
                self.assertEqual(self.rt.clicks, [])

    def test_a_point_next_to_a_forbidden_word_is_not_tapped(self):
        # The whole label is read on the full frame: 删除已读 ending 25 px left of the envelope still vetoes it.
        delete = hit([380, 655, 125, 30], "删除已读")
        nodes = {"Target": hit([530, 645, 55, 50]), pages.FORBIDDEN: delete}
        self.rt = Rt([(page("美鸭梨"), nodes)])
        with self.assertRaises(pages.GuardRefusal) as caught:
            pages.tap_on_page(self.rt, "美鸭梨", "Target")
        # A fixed message for the user; the OCR'd row only in the diagnostic, with the frame it was read on.
        self.assertEqual(str(caught.exception), pages.GUARD_TAP)
        self.assertIn("删除已读", pages.diagnostic_reason(caught.exception))
        self.assertIs(caught.exception.frame, self.rt.served[0][0])
        self.assertEqual(self.rt.clicks, [])
        far = {"Target": hit([311, 650, 132, 41]), pages.FORBIDDEN: hit([60, 652, 170, 30], "删除已读")}
        self.rt = Rt([(page("邮件"), far), (page("邮件"), far)])
        self.assertTrue(pages.tap_on_page(self.rt, "邮件", "Target"))  # 81 px away: allowed

    def test_verify_must_hold_on_both_frames(self):
        nodes = {"Target": hit([311, 650, 132, 41])}
        self.rt = Rt([(page("邮件"), nodes)] * 8)
        states = iter([True, False, True, False, True, False])
        with self.assertRaises(pages.PageMismatch):
            pages.tap_on_page(self.rt, "邮件", "Target", verify=lambda frame: next(states))
        self.assertEqual(self.rt.clicks, [])

    def test_a_target_that_moved_on_the_same_page_is_decided_again(self):
        first = {"Target": hit([530, 645, 55, 50])}
        moved = {"Target": hit([600, 645, 55, 50])}
        self.rt = Rt([(page("美鸭梨"), first), (page("美鸭梨"), moved), (page("美鸭梨"), moved),
                      (page("美鸭梨"), moved)])
        self.assertTrue(pages.tap_on_page(self.rt, "美鸭梨", "Target"))
        self.assertEqual(self.rt.clicks, [("Click", [600, 645, 55, 50])])


    def test_a_recognised_other_screen_on_the_confirming_frame_ends_the_tap_with_that_frame(self):
        # Review d2-mailstart-r1, 2: the quit dialog (or a popup, another page) on the confirming frame used to be
        # decided past; the next two mail frames then sent the tap.
        target = {"Target": hit([37, 22, 40, 40])}
        others = ((QUIT, {}), (Screen("modal", {"close": [929, 177, 36, 36]}, title="兑换奖励"), {}),
                  (page("设置"), target), (page("美鸭梨挖掘"), target),
                  (Screen("unknown", reason="弹窗"), {actions.MODAL_CLOSE: hit([900, 100, 30, 30])}))
        for other, nodes in others:
            with self.subTest(other=other):
                self.rt = Rt([(page("美鸭梨"), target), (other, nodes), (page("美鸭梨"), target), (page("美鸭梨"), target)])
                with self.assertRaises(pages.FrameMismatch) as caught:
                    pages.tap_on_page(self.rt, "美鸭梨", "Target")
                self.assertIs(caught.exception.frame, self.rt.served[1][0])  # that frame, not the page before it
                self.assertIs(caught.exception.screen, other)
                self.assertEqual(self.rt.clicks, [])

    def test_a_frame_with_nothing_recognised_yet_is_decided_past(self):
        target = {"Target": hit([37, 22, 40, 40])}
        self.rt = Rt([(page("美鸭梨"), target), (BLANK, {}), (page("美鸭梨"), target), (page("美鸭梨"), target)])
        self.assertTrue(pages.tap_on_page(self.rt, "美鸭梨", "Target"))
        self.assertEqual(self.rt.clicks, [("Click", [37, 22, 40, 40])])

    def test_a_deciding_frame_that_is_not_the_page_is_carried_out(self):
        # Review d2-mailstart-r1, 3: the refusing frame goes out with the refusal (the caller saves it).
        self.rt = Rt([(QUIT, {})])
        with self.assertRaises(pages.FrameMismatch) as caught:
            pages.tap_on_page(self.rt, "邮件", actions.BACK_ARROW)
        self.assertIs(caught.exception.frame, self.rt.served[0][0])
        self.assertEqual(self.rt.clicks, [])

    def test_an_observed_title_is_left_whole_whitespace_aside(self):
        # The live mail page's three readings are one page; a longer title on the same arrow is not.
        self.rt = Rt([(page("邮件7/300 i"), ARROW), (page("邮件7/300i"), ARROW)])
        self.assertTrue(pages.tap_on_page(self.rt, "邮件 7/300 i", actions.BACK_ARROW, exact=True))
        self.assertEqual(len(self.rt.clicks), 1)
        self.rt = Rt([(page("美鸭梨挖掘"), ARROW)])
        with self.assertRaises(pages.FrameMismatch):
            pages.tap_on_page(self.rt, "美鸭梨", actions.BACK_ARROW, exact=True)
        self.assertEqual(self.rt.clicks, [])


class MailboxTests(unittest.TestCase):
    """mailbox.run on scripted frames: the real waits and page taps (pages.py), only read_screen scripted."""

    def frame_with_button(self, state):
        frame = np.zeros((720, 1280, 3), np.uint8)
        x, y, w, h = mailbox.BUTTON_FACE
        colour = {"disabled": (150, 152, 155), "enabled": (40, 140, 200), "odd": (90, 60, 30)}[state]
        frame[y:y + h, x:x + w] = colour
        return frame

    def test_button_states(self):
        self.assertEqual(mailbox.button_state(self.frame_with_button("disabled"))[0], "disabled")
        self.assertEqual(mailbox.button_state(self.frame_with_button("enabled"))[0], "enabled")
        self.assertEqual(mailbox.button_state(self.frame_with_button("odd"))[0], "unknown")
        # A gold strip over part of a grey button is not lit (each third needs gold, little grey: Codex p7-mail r1).
        strip = self.frame_with_button("disabled")
        x, y, w, h = mailbox.BUTTON_FACE
        strip[y:y + h, x:x + int(w * .45)] = (40, 140, 200)
        self.assertNotEqual(mailbox.button_state(strip)[0], "enabled")

    MAIL_NODES = {mailbox.CLAIM_ALL: hit([311, 650, 132, 41], "领取全部"), **ARROW}
    MENU_NODES = {mailbox.MENU_MAIL: hit([530, 645, 55, 50]), **ARROW}

    def mail(self, state, title="邮件7/300 i"):
        return page(title), self.MAIL_NODES, self.frame_with_button(state)

    def menu(self):
        return page("美鸭梨"), self.MENU_NODES

    def play(self, frames, told="binding", on_click=None, user_stop=lambda: False):
        """mailbox.run on ``frames``; ``told``: what the account check at the start gives (a Binding by default);
        the data folder is a fresh temporary one (self.root), kept across plays of one test."""
        from android import account
        if not hasattr(self, "root"):
            folder = tempfile.TemporaryDirectory()
            self.addCleanup(folder.cleanup)
            self.root = Path(folder.name)
        if told == "binding":
            told = account.Binding(KEY, np.zeros((1, 1, 3), np.uint8))
        self.rt = rt = Rt(frames)
        if on_click is not None:
            original = rt.action

            def action(name, target, source_frame, **fields):
                on_click(target)
                return original(name, target, source_frame, **fields)
            rt.action = action
        with scripted(rt), patch("android.device.android_user_stop", side_effect=lambda **_: user_stop()), \
                patch.object(mailbox, "tell_account", return_value=told), \
                patch.object(mailbox, "data_root", return_value=self.root), \
                patch.object(mailbox, "sent_inputs", side_effect=lambda: len(rt.clicks)):
            result = mailbox.run(rt)
        return result, rt

    def pending(self):
        from android import account
        return mailbox.PendingClaim(self.root, account.Binding(KEY, None))

    def taps(self, rt):
        return [tuple(target) for _name, target in rt.clicks]

    def test_a_disabled_button_means_nothing_to_claim(self):
        result, rt = self.play(DUCK + [self.menu(), self.menu(), self.menu(), self.mail("disabled"),
                                self.mail("disabled"), self.mail("disabled"), self.mail("disabled"),
                                self.mail("disabled"), self.menu(), self.menu(), self.menu(), (HUD, {})])
        self.assertTrue(result, rt.logs)
        rt.key.assert_not_called()  # the strict duck tap, not the named action
        # The envelope, then the way back (the arrow on the mail page, then on the menu); never claim or delete.
        self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50), (37, 22, 40, 40), (37, 22, 40, 40)])
        self.assertIn("邮箱没有可领取的附件。", rt.logs)

    CLAIM = (311, 650, 132, 41)  # 领取全部's label box: the claim tap's target

    def lit_run(self, mail_frames, **kwargs):
        """The duck, the envelope, then ``mail_frames`` (the mail page waited for, read, and the claim's two tap
        frames, then whatever follows)."""
        return self.play(DUCK + [self.menu(), self.menu(), self.menu()] + list(mail_frames), **kwargs)

    LAYER = (Screen("unknown", reason="认不出"), {mailbox.LAYER_TITLE: hit([570, 165, 135, 40], "恭喜获得"),
                                                mailbox.LAYER_HINT: hit([569, 638, 141, 20], "点击空白区域继续")})

    def claimed_frames(self):
        """The device run of 2026-12-05 13:50 as frames: the mail page lit (waited for, read, both tap frames), the
        layer (waited for, both tap frames of its close), the mail page grey (waited for, read again), the way back
        (the mail page's look and tap frames, the menu waited for and tapped, the HUD)."""
        lit, grey = self.mail("enabled"), self.mail("disabled")
        return [lit] * 4 + [self.LAYER] * 3 + [grey, grey] + [grey] * 3 + [self.menu()] * 3 + [(HUD, {})]

    def stopped_claim(self):
        """A claim tap after which a quit dialog shows where the layer should be: the task stops there, the record
        kept (a pending claim for the next run)."""
        return self.lit_run([self.mail("enabled")] * 4 + [(QUIT, {})])

    def test_a_lit_button_is_claimed_once_the_layer_closed_and_the_record_cleared_after_a_grey_way_back(self):
        from android import redeem
        seen = []
        result, rt = self.lit_run(self.claimed_frames(),
                                  on_click=lambda target: seen.append((tuple(target), set(self.pending().keys()))))
        self.assertTrue(result, rt.logs)
        dismiss = tuple(redeem.DISMISS_POINT)
        self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50), self.CLAIM, dismiss,
                                         (37, 22, 40, 40), (37, 22, 40, 40)])
        self.assertEqual(seen[2], (self.CLAIM, {mailbox.CLAIM_KEY}))  # the record was there before the claim tap
        self.assertEqual(seen[3], (dismiss, {mailbox.CLAIM_KEY}))  # and while the layer was closed
        self.assertEqual(self.pending().keys(), set())  # cleared only after the grey way back
        self.assertIn("邮箱领取：领取了邮件附件（点了一次「领取全部」，关掉了奖励层）。", rt.logs)

    def test_what_follows_the_claim_tap_must_be_the_layer_then_the_grey_mail_page(self):
        lit = self.mail("enabled")
        text_at_point = (self.LAYER[0], {**self.LAYER[1], actions.PAGE_TITLE: hit([560, 690, 90, 30], "前往查看")})
        cases = (("a quit dialog instead of the layer", [lit] * 4 + [(QUIT, {})], 3),
                 ("text at the blank point", [lit] * 4 + [self.LAYER, text_at_point, text_at_point], 3),
                 ("still lit after the close", [lit] * 4 + [self.LAYER] * 3 + [lit, lit], 4),
                 ("another page after the close", [lit] * 4 + [self.LAYER] * 3 + [(page("设置"), ARROW)], 4))
        for name, frames, taps in cases:
            with self.subTest(name):
                if hasattr(self, "root"):
                    del self.root  # a fresh record folder per case
                with patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):  # lit: waited out first
                    result, rt = self.lit_run(frames)
                self.assertFalse(result)
                self.assertEqual(len(rt.clicks), taps)  # never a second claim, nor a second close
                self.assertNotIn((37, 22, 40, 40), self.taps(rt))
                self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})  # sent: kept
                self.assertFalse(any("领取了邮件附件" in line for line in rt.logs), rt.logs)

    def test_the_layer_close_needs_the_plain_layer_on_both_of_its_tap_frames(self):
        # Codex p7-mailfit r1, findings 1 and 2: each veto on the confirming frame of the close alone.
        from android import redeem
        lit = self.mail("enabled")
        strip = np.zeros((720, 1280, 3), np.uint8)
        x, y, w, h = redeem.STRIP
        strip[y:y + h, x:x + w] = 255
        cases = {
            "a popup close mark": (self.LAYER[0], {**self.LAYER[1], actions.MODAL_CLOSE: hit([900, 150, 40, 40])}),
            "the duplicate-login check not run": (self.LAYER[0], {**self.LAYER[1], actions.DUPLICATE_LOGIN: None}),
            "one glyph at the point": (self.LAYER[0], {**self.LAYER[1],
                                                       actions.PAGE_TITLE: hit([590, 690, 18, 20], "前")}),
            "the input strip": (self.LAYER[0], self.LAYER[1], strip),
            "the HUD duck under a banner": (self.LAYER[0], {**self.LAYER[1], actions.HUD_DUCK: hit([30, 18, 54, 54])}),
            "a back arrow": (self.LAYER[0], {**self.LAYER[1], actions.BACK_ARROW: hit([37, 22, 40, 40])}),
            "前往 below the threshold": (self.LAYER[0], {**self.LAYER[1], actions.PAGE_TITLE: below(
                [("前往", [570, 690, 60, 26], .2)])}),
            "a whole-region read with CJK": (self.LAYER[0], {**self.LAYER[1], actions.PAGE_TITLE: below(
                [("前", [480, 662, 240, 58], .2)])}),
            "a whole-region read scored high": (self.LAYER[0], {**self.LAYER[1], actions.PAGE_TITLE: below(
                [("FE", [480, 662, 240, 58], .6)])}),
            "a drawn control at the point": (self.LAYER[0], self.LAYER[1], drawn_at_point()),
            "a control as bright as the background": (self.LAYER[0], self.LAYER[1], drawn_at_point(isoluminant=True)),
        }
        for name, confirming in cases.items():
            with self.subTest(name):
                if hasattr(self, "root"):
                    del self.root
                result, rt = self.lit_run([lit] * 4 + [self.LAYER, self.LAYER, confirming, self.mail("disabled")])
                self.assertFalse(result)
                self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50), self.CLAIM])  # no close
                self.assertIs(rt.diagnostic.call_args_list[0].kwargs["image"], rt.served[-1][0])
                self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})

    def test_the_empty_background_reading_at_the_point_is_blank(self):
        # The device run's layer frames: 「FE」 0.250, 「HME」 0.177, 「B」 0.167, boxed as the whole region.
        for text, score in (("FE", .25), ("HME", .177), ("B", .167)):
            with self.subTest(text=text):
                nodes = {actions.PAGE_TITLE: below([(text, [480, 662, 240, 58], score)])}
                self.assertTrue(mailbox.blank_at_point(lambda node, override=None: nodes.get(node, MISS)))
        self.assertFalse(mailbox.blank_at_point(lambda node, override=None: None))  # the check did not run

    def test_a_focus_change_on_the_second_grey_read_or_the_way_back_sends_nothing_more(self):
        # Codex p7-mailfit r2, finding 3 (r3: triggered by the frame served): the claim's account is checked on the
        # second grey read and on the menu arrow's confirming frame; that frame is saved, nothing more is sent.
        from android import account
        # served frames of claimed_frames (0-based): 14 the mail page after the close, 15 the second grey read, 16-18
        # the mail page's look and arrow frames, 19 the menu after it, 20-21 the menu arrow's tap frames, 22 the HUD.
        for name, frame_no, taps in (("second grey read", 15, 4), ("menu arrow's confirming frame", 21, 5)):
            with self.subTest(name):
                if hasattr(self, "root"):
                    del self.root
                binding = Mock(spec=account.Binding, key=KEY)
                binding.valid.side_effect = lambda rt_: len(self.rt.served) <= frame_no
                result, rt = self.lit_run(self.claimed_frames(), told=binding)
                self.assertFalse(result)
                self.assertEqual(len(rt.clicks), taps)  # nothing after the binding went void
                self.assertEqual(len(rt.served), frame_no + 1)  # stopped on that very frame
                self.assertIs(rt.diagnostic.call_args_list[0].kwargs["image"], rt.served[frame_no][0])
                self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})
                self.assertFalse(any("领取了邮件附件" in line for line in rt.logs), rt.logs)

    def test_the_close_vetoes_hold_on_the_deciding_frame_too(self):
        lit = self.mail("enabled")
        button = (self.LAYER[0], self.LAYER[1], drawn_at_point(isoluminant=True))
        result, rt = self.lit_run([lit] * 4 + [self.LAYER, button, self.LAYER, self.mail("disabled")])
        self.assertFalse(result)
        self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50), self.CLAIM])
        self.assertIs(rt.diagnostic.call_args_list[0].kwargs["image"], button[2])
        self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})

    def test_a_focus_change_while_the_menu_lingers_after_its_arrow_stops_on_that_frame(self):
        # Codex p7-mailfit r3 / narrow review: the account on every frame of the way back's waits.
        from android import account
        frames = self.claimed_frames()
        frames = frames[:-1] + [self.menu(), (HUD, {})]  # served 22: the menu still showing after its arrow
        binding = Mock(spec=account.Binding, key=KEY)
        binding.valid.side_effect = lambda rt_: len(self.rt.served) <= 22
        result, rt = self.lit_run(frames, told=binding)
        self.assertFalse(result)
        self.assertEqual(len(rt.clicks), 6)  # every tap before it; nothing after
        self.assertEqual(len(rt.served), 23)
        self.assertIs(rt.diagnostic.call_args_list[0].kwargs["image"], rt.served[22][0])
        self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})

    def test_a_focus_change_after_the_claim_closes_nothing_and_reports_no_success(self):
        # Codex p7-mailfit r1, finding 3: the claim's account binding is carried through the close and the report.
        from android import account
        flipped = []
        binding = Mock(spec=account.Binding, key=KEY)
        binding.valid.side_effect = lambda rt: not flipped

        def flip(target):
            if tuple(target) == self.CLAIM:
                flipped.append(True)
        result, rt = self.lit_run(self.claimed_frames(), told=binding, on_click=flip)
        self.assertFalse(result)
        self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50), self.CLAIM])
        self.assertFalse(any("领取了邮件附件" in line for line in rt.logs), rt.logs)
        self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})

    def test_a_claim_recorded_and_not_seen_to_land_is_not_tapped_again(self):
        self.stopped_claim()
        result, rt = self.lit_run([self.mail("enabled")] * 7)
        self.assertFalse(result)
        self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50)])
        self.assertTrue(any("之前点过一次「领取全部」" in line for line in rt.logs), rt.logs)
        self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})

    def grey_run(self, second="disabled", back="disabled"):
        """With a claim recorded: the mail page read grey, read again ``second``, then the way back with the mail
        page's frames ``back``."""
        grey = self.mail("disabled")
        return self.play(DUCK + [self.menu(), self.menu(), self.menu(), grey, grey, self.mail(second),
                                 self.mail(back), self.mail(back), self.mail(back), self.menu(), self.menu(),
                                 self.menu(), (HUD, {})])

    def test_a_grey_button_read_twice_and_on_the_way_back_clears_a_recorded_claim(self):
        self.stopped_claim()
        result, rt = self.grey_run()
        self.assertTrue(result, rt.logs)
        self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50), (37, 22, 40, 40), (37, 22, 40, 40)])
        self.assertEqual(self.pending().keys(), set())

    def test_a_grey_read_contradicted_later_keeps_the_record(self):
        # Codex p7-mail r1, finding 2: one transient grey frame must not rearm a second claim.
        for second, back, taps in (("enabled", "disabled", 2), ("disabled", "enabled", 2)):
            with self.subTest(second=second, back=back):
                self.stopped_claim()
                result, rt = self.grey_run(second, back)
                self.assertFalse(result)
                self.assertEqual(len(rt.clicks), taps)  # the duck and the envelope: no back arrow, no claim
                self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})

    def test_a_contradiction_on_the_way_back_keeps_the_record(self):
        # Codex p7-mail r2, findings 1 and 4: a lit first look on the way back, or a page that is not exactly 美鸭梨
        # stops with that frame; the record stays. (A grey mail frame without the label read is OCR flicker since the
        # settle sweep of 2026-12-07: test_an_unread_label_on_the_way_back_is_read_again_until_its_time_runs_out.)
        grey, lit = self.mail("disabled"), self.mail("enabled")
        dig_page = (page("美鸭梨挖掘"), ARROW)
        # (the way back's frames, the taps expected, the index in them of the frame that must be saved)
        for name, back, taps, saved in (("lit look", [lit, grey, grey], 2, 0),
                                        ("dig page", [grey, grey, grey, dig_page], 3, 3)):
            with self.subTest(name):
                self.stopped_claim()
                frames = DUCK + [self.menu(), self.menu(), self.menu(), grey, grey, grey] + back + [
                    self.menu(), self.menu(), self.menu(), (HUD, {})]  # a valid tail: a wrong continuation shows
                result, rt = self.play(frames)
                self.assertFalse(result)
                expected = [(70, 58), (530, 645, 55, 50), (37, 22, 40, 40)][:taps]
                self.assertEqual(self.taps(rt), expected)
                image = rt.diagnostic.call_args_list[0].kwargs["image"]
                want = back[saved][2] if len(back[saved]) > 2 else None
                if want is not None:
                    self.assertIs(image, want)
                self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})
                self.assertFalse(any("没有可领取" in line for line in rt.logs), rt.logs)

    def test_only_the_mail_page_itself_counts(self):
        # Codex p7-mail r3, finding 1: a page whose title merely starts with 邮件 is not the mail page.
        for title, real in (("邮件7/300 i", True), ("邮件 63/300 i", True), ("邮件7/300i", True),
                            ("邮件设置", False), ("邮件7/300 i 删除", False), ("邮件", False)):
            with self.subTest(title=title):
                self.assertEqual(mailbox.mail_page(page(title)), real)
        lit = self.mail("enabled")
        other = (page("邮件设置"), self.MAIL_NODES, lit[2])
        # on arrival, on the deciding tap frame alone, on the confirming tap frame alone (after a valid lit read)
        for frames in ([lit, other, other, other], [lit, lit, other, lit], [lit, lit, lit, other],
                       [lit, lit, other, other]):  # both tap frames another page after the lit read
            with self.subTest(at=frames.index(other)):
                result, rt = self.lit_run(frames)
                self.assertFalse(result)
                self.assertNotIn(self.CLAIM, self.taps(rt))
                self.assertEqual(self.pending().keys(), set())

    def test_the_label_must_be_tapped_inside_the_face(self):
        # Codex p7-mail r3, finding 2: the guard judges the very pixel the dispatch taps (touch_point).
        self.assertTrue(mailbox.label_in_face(hit([313, 653, 128, 36])))
        self.assertFalse(mailbox.label_in_face(hit([314, 640, 128, 24])))  # its tap pixel (377, 651) is above
        lit = self.mail("enabled")
        high = (lit[0], {**self.MAIL_NODES, mailbox.CLAIM_ALL: hit([314, 640, 128, 24], "领取全部")}, lit[2])
        with patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):  # decided again until it runs out
            result, rt = self.lit_run([lit, lit, high, high])
        self.assertFalse(result)
        self.assertNotIn((314, 640, 128, 24), self.taps(rt))

    def test_a_stop_right_before_the_record_is_cleared_keeps_it(self):
        # Codex p7-mail r3, finding 3: the stop is checked again under the record's lock: it is published while the
        # record is loaded inside that lock (the second load of the run; the first is the grey path's has_record).
        self.stopped_claim()
        original = mailbox.PendingClaim.load
        published, loads = [], []

        def load(pending):
            loads.append(1)
            if len(loads) == 2:
                published.append(True)
            return original(pending)
        with patch.object(mailbox.PendingClaim, "load", load):
            result, rt = self.grey_run_with_stop(published)
        self.assertFalse(result)
        self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})

    def grey_run_with_stop(self, published):
        grey = self.mail("disabled")
        return self.play(DUCK + [self.menu(), self.menu(), self.menu(), grey, grey, grey, grey, grey, grey,
                                 self.menu(), self.menu(), self.menu(), (HUD, {})], user_stop=lambda: bool(published))

    def test_a_lit_mail_frame_while_waiting_for_the_page_to_leave_keeps_the_record(self):
        # Narrow review, finding 1: the mail page still showing after its arrow must still read grey.
        self.stopped_claim()
        grey, lit = self.mail("disabled"), self.mail("enabled")
        result, rt = self.play(DUCK + [self.menu(), self.menu(), self.menu(), grey, grey, grey, grey, grey, grey,
                                       lit, self.menu(), self.menu(), self.menu(), (HUD, {})])
        self.assertFalse(result)
        self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50), (37, 22, 40, 40)])
        self.assertIs(rt.diagnostic.call_args_list[0].kwargs["image"], lit[2])
        self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})
        self.assertFalse(any("没有可领取" in line for line in rt.logs), rt.logs)

    def test_a_reward_layer_after_the_start_arrow_on_the_mail_page_stops(self):
        # Narrow review, finding 2: a run started on the mail page (e.g. after a claim stopped there) leaves it by
        # this task's own way back, with the reward veto on every frame of the wait.
        lit = self.mail("enabled")
        only_layer = (Screen("unknown", reason="认不出"), {mailbox.LAYER_TITLE: hit([560, 160, 160, 40], "恭喜获得")})
        result, rt = self.play([lit, lit, lit, only_layer, self.menu(), self.menu(), self.menu(), (HUD, {})])
        self.assertFalse(result)
        self.assertEqual(self.taps(rt), [(37, 22, 40, 40)])  # the mail page's arrow only, never the menu's
        self.assertTrue(any("奖励层" in str(c) for c in rt.diagnostic.call_args_list), rt.diagnostic.call_args_list)

    def test_a_page_that_stays_after_its_back_arrow_gets_no_second_arrow(self):
        # Codex p7-mail r3, finding 4: no second arrow on the same page; the wait times out and stops.
        grey = self.mail("disabled")
        with patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
            result, rt = self.play(DUCK + [self.menu(), self.menu(), self.menu()] + [grey] * 40)
        self.assertFalse(result)
        self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50), (37, 22, 40, 40)])

    def test_a_reward_layer_on_the_duck_or_envelope_tap_frames_sends_nothing(self):
        # Codex p7-mail r2, finding 2: the layer over a HUD or menu that still reads, on the confirming frame only.
        layer = {mailbox.LAYER_TITLE: hit([560, 160, 160, 40], "恭喜获得")}
        hud_layer = (HUD, layer)
        result, rt = self.play([(HUD, {}), (HUD, {}), (HUD, {}), hud_layer, (HUD, {})])
        self.assertFalse(result)
        self.assertEqual(rt.clicks, [])
        menu_layer = (page("美鸭梨"), {**self.MENU_NODES, **layer})
        result, rt = self.play(DUCK + [self.menu(), self.menu(), menu_layer, self.menu()])
        self.assertFalse(result)
        self.assertEqual(self.taps(rt), [(70, 58)])

    def test_a_stop_published_on_the_grey_path_neither_clears_nor_reports(self):
        # Codex p7-mail r2, finding 3: no "nothing to claim" and no clearing after a published stop.
        self.stopped_claim()
        grey = self.mail("disabled")
        published = []  # the stop is published with the mail page's back arrow, before the HUD is reached

        def publish(target):
            if tuple(target) == (37, 22, 40, 40):
                published.append(True)
        result, rt = self.play(DUCK + [self.menu(), self.menu(), self.menu(), grey, grey, grey, grey, grey, grey,
                                       self.menu(), self.menu(), self.menu(), (HUD, {})],
                               on_click=publish, user_stop=lambda: bool(published))
        self.assertFalse(result)
        self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})
        self.assertFalse(any("没有可领取" in line for line in rt.logs), rt.logs)

    def test_a_reward_layer_at_the_start_or_over_the_mail_page_stops_with_nothing_tapped(self):
        # Codex p7-mail r1, finding 1: after a claim tap the layer may sit over a page that still reads.
        layer = {mailbox.LAYER_TITLE: hit([560, 160, 160, 40], "恭喜获得"), **self.MAIL_NODES}
        over_mail = (page("邮件7/300 i"), layer, self.frame_with_button("disabled"))
        result, rt = self.play([over_mail] * 3)
        self.assertFalse(result)
        self.assertEqual(rt.clicks, [])
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], over_mail[2])
        self.assertTrue(any("奖励层" in line for line in rt.logs), rt.logs)
        result, rt = self.lit_run([self.mail("disabled"), over_mail])  # the button read through the layer
        self.assertFalse(result)
        self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50)])

    def test_no_claim_without_a_told_and_still_valid_account(self):
        from android import account
        frame = np.ones((1, 1, 3), np.uint8)
        void = Mock(spec=account.Binding, key=KEY)
        void.valid.return_value = False
        for told, words in ((account.Unidentified("左下角没有读到 UID", [frame]), "认不出现在登录的是哪个游戏账号"),
                            (void, "焦点变过")):
            with self.subTest(words=words):
                result, rt = self.lit_run([self.mail("enabled")] * 7, told=told)
                self.assertFalse(result)
                self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50)])
                self.assertTrue(any(words in line for line in rt.logs), rt.logs)
                self.assertFalse(self.pending().path.exists())

    def test_a_confirming_frame_that_is_not_lit_sends_nothing_and_takes_the_record_back(self):
        lit, grey = self.mail("enabled"), self.mail("disabled")
        result, rt = self.lit_run([lit, lit, lit, grey])
        self.assertFalse(result)
        self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50)])
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], grey[2])  # the frame that did not agree
        self.assertEqual(self.pending().keys(), set())  # nothing went down: taken back

    def test_a_forbidden_label_near_the_button_face_or_a_reward_layer_refuses(self):
        # [247, 655, 20, 30] ends 38 px left of the face (x 285) but 44 px left of the label (x 311): only the
        # whole-face guard refuses it. Each veto on the deciding frame and on the confirming frame alone.
        lit = self.mail("enabled")
        near = (lit[0], {**self.MAIL_NODES, pages.FORBIDDEN: hit([247, 655, 20, 30], "删除已读")}, lit[2])
        layer = (lit[0], {**self.MAIL_NODES, mailbox.LAYER_TITLE: hit([560, 160, 160, 40], "恭喜获得")}, lit[2])
        for frames, words in (([lit, lit, near, lit], "危险按钮"), ([lit, lit, lit, near], "危险按钮"),
                              ([lit, lit, layer, lit], "状态不对"), ([lit, lit, lit, layer], "状态不对")):
            with self.subTest(words=words):
                result, rt = self.lit_run(frames)
                self.assertFalse(result)
                self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50)])
                self.assertTrue(any(words in line for line in rt.logs), rt.logs)
                self.assertEqual(self.pending().keys(), set())

    def test_a_record_that_cannot_be_written_sends_nothing(self):
        from android.claim_records import RecordError
        with patch.object(mailbox.PendingClaim, "mark", side_effect=RecordError(mailbox.PENDING_BROKEN)):
            result, rt = self.lit_run([self.mail("enabled")] * 7)
        self.assertFalse(result)
        self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50)])
        self.assertTrue(any("读不出或写不进去" in line for line in rt.logs), rt.logs)

    def test_a_stop_published_before_the_tasker_stops_reports_nothing_more(self):
        # Codex p7-mail r1, finding 3: stop.request published (android_user_stop) while rt.stopped is still False.
        published = []

        def publish(target):
            if tuple(target) == self.CLAIM:
                published.append(True)
        result, rt = self.lit_run(self.claimed_frames(), on_click=publish, user_stop=lambda: bool(published))
        self.assertFalse(result)
        self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50), self.CLAIM])  # not even the layer's close
        self.assertEqual(rt.logs, [])
        self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})

    def test_a_stop_after_the_claim_tap_reports_nothing_more(self):
        def stop(target):
            if tuple(target) == self.CLAIM:
                self.rt.stopped = True
        result, rt = self.lit_run(self.claimed_frames(), on_click=stop)
        self.assertFalse(result)
        self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50), self.CLAIM])
        self.assertEqual(rt.logs, [])
        self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})  # sent: kept

    def test_an_unexpected_screen_while_opening_the_menu_or_the_mail_stops_with_that_frame(self):
        for frames in (DUCK + [(HUD, {}), (page("设置"), ARROW), self.menu()],
                       DUCK + [self.menu(), self.menu(), self.menu(), self.menu(), (QUIT, {}),
                               self.mail("disabled")]):
            with self.subTest(frames=len(frames)):
                result, rt = self.play(frames)
                self.assertFalse(result)
                self.assertLessEqual(len(rt.clicks), 2)  # at most the duck and the envelope
                image = rt.diagnostic.call_args.kwargs["image"]
                self.assertIs(image, rt.served[-1][0])  # the unexpected frame itself
                self.assertIn(rt.served[-1][1].kind, ("page", "quit_dialog"))
                self.assertTrue(any("不该出现的画面" in line for line in rt.logs), rt.logs)

    def test_the_menu_fading_in_after_the_duck_tap_is_waited_through_briefly(self):
        result, rt = self.play(DUCK + [FADING, FADING, self.menu(), self.menu(), self.menu(), self.mail("disabled"),
                                self.mail("disabled"), self.mail("disabled"), self.mail("disabled"),
                                self.mail("disabled"), self.menu(), self.menu(), self.menu(), (HUD, {})])
        self.assertTrue(result, rt.logs)
        self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50), (37, 22, 40, 40), (37, 22, 40, 40)])
        # Past pages.FADE_ALLOWANCE a dimmed page may be a dialog: it stops with that frame, nothing more sent.
        with patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
            result, rt = self.play(DUCK + [FADING] * 6 + [self.menu()])
        self.assertFalse(result)
        self.assertEqual(self.taps(rt), [(70, 58)])
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], rt.served[-1][0])
        self.assertEqual(rt.served[-1][1].kind, "unknown")
        # Opening the mail page allows no fade (none seen there): a dimmed frame stops at once.
        result, rt = self.play(DUCK + [self.menu(), self.menu(), self.menu(), FADING, self.mail("disabled")])
        self.assertFalse(result)
        self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50)])

    def test_an_unclear_button_stops_without_a_claim_or_navigation(self):
        result, rt = self.play(DUCK + [self.menu(), self.menu(), self.menu(), self.mail("odd")])
        self.assertFalse(result)
        self.assertEqual(len(rt.clicks), 2)  # duck and envelope
        rt.diagnostic.assert_called_once()

    def test_a_fatal_device_error_sends_nothing_more(self):
        from android.device import DeviceUnreachable
        with patch.object(mailbox, "claim", side_effect=DeviceUnreachable("ADB 没有回应")):
            with self.assertRaises(DeviceUnreachable):
                self.play(DUCK + [self.menu(), self.menu(), self.menu(), self.mail("disabled")])
        self.assertEqual(len(self.rt.clicks), 2)

    def test_a_guard_refusal_ends_all_input_with_a_fixed_message(self):
        delete = {pages.FORBIDDEN: hit([480, 655, 40, 30], "删除已读 奇迹之旅即将")}
        nodes = {**self.MENU_NODES, **delete}
        result, rt = self.play(DUCK + [self.menu(), (page("美鸭梨"), nodes)])
        self.assertFalse(result)
        self.assertEqual(self.taps(rt), [(70, 58)])  # the duck; the envelope is refused
        self.assertEqual(rt.logs, [f"邮箱领取：{pages.GUARD_TAP}，本项未完成。"])  # the row is not shown ...
        self.assertIn("删除已读 奇迹之旅即将", rt.diagnostic.call_args.args[1])  # ... it is in the saved scene

    def test_a_quit_dialog_after_the_start_stops_with_its_frame_and_sends_nothing(self):
        # Review d2-mailstart-r2, 1: HUD (the start) -> quit dialog -> HUD -> HUD. The named action would cancel the
        # dialog and tap the duck; the strict duck tap stops on the dialog's frame.
        result, rt = self.play([(HUD, {}), (QUIT, {}), (HUD, {}), (HUD, {}), (HUD, {})])
        self.assertFalse(result)
        self.assertEqual(rt.clicks, [])
        rt.key.assert_not_called()
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], rt.frame_of("quit_dialog"))
        self.assertEqual(len(rt.logs), 1)

    def test_starting_on_the_mail_page_leaves_it_through_its_back_arrow(self):
        # One live mail page read 「邮件 7/300 i」, 「邮件7/300 i」 and 「邮件7/300i」 on consecutive frames; the first
        # read used to be the title the next frame had to start with, so the task failed before any tap and the
        # failure message quoted that read.
        self.rt = Rt([(page("邮件 7/300 i"), ARROW), (page("邮件7/300 i"), ARROW), (page("邮件7/300i"), ARROW),
                      self.menu(), self.menu(), self.menu(), (HUD, {})])
        with scripted(self.rt):
            self.assertTrue(mailbox.to_hud(self.rt))
        self.assertEqual(self.rt.clicks, [("Click", [37, 22, 40, 40])] * 2)  # the mail page, then the menu

    def test_the_quit_dialog_on_the_confirming_frame_of_the_first_back_arrow_stops(self):
        # Review d2-mailstart-r1, 2: mail -> deciding mail -> confirming quit -> mail -> mail used to send the arrow.
        result, rt = self.play([(page("邮件 7/300 i"), ARROW), (page("邮件7/300 i"), ARROW), (QUIT, {}),
                                (page("邮件7/300i"), ARROW), (page("邮件7/300i"), ARROW), (HUD, {})])
        self.assertFalse(result)
        self.assertEqual(rt.clicks, [])
        rt.key.assert_not_called()
        self.assertEqual(rt.logs, ["邮箱领取：没能回到大世界，本项未完成。"])
        stage, reason = rt.diagnostic.call_args.args
        self.assertEqual(stage, "android_mailbox_start")
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], rt.frame_of("quit_dialog"))
        self.assertNotIn("7/300", reason)

    def test_a_refusal_at_the_start_saves_the_refusing_frame(self):
        # Review d2-mailstart-r1, 3: the opening look saw mail, the deciding frame the quit dialog: that one is saved.
        result, rt = self.play([(page("邮件 7/300 i"), ARROW), (QUIT, {}), (HUD, {})])
        self.assertFalse(result)
        self.assertEqual(rt.clicks, [])
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], rt.frame_of("quit_dialog"))

    def test_a_modal_at_the_start_sends_nothing(self):
        modal = Screen("modal", {"close": [929, 177, 36, 36]}, title="兑换奖励")
        result, rt = self.play([(modal, {})])
        self.assertFalse(result)
        self.assertEqual(rt.clicks, [])
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], rt.served[0][0])

    def test_the_way_back_only_leaves_mail_and_menu_pages(self):
        rt = Rt([(page("商城"), ARROW)])
        with scripted(rt), self.assertRaises(mailbox.Stop):  # stops with that frame (Codex p7-mail r2, finding 4)
            mailbox.back_from_mail(rt)
        self.assertEqual(rt.clicks, [])

    # ---- the settle sweep (2026-12-07): OCR flicker beside a scene particle is read again, never a stop ----

    UNREAD = (Screen("unknown", reason=actions.TITLE_UNREAD), ARROW)  # a lit arrow, the title not read
    HUD_UNREAD = (Screen("unknown", reason=actions.HUD_TEXT_UNREAD), {})  # the lit duck, its row not read

    def unlabelled(self, state="disabled", title="邮件7/300 i"):
        """The mail page with 领取全部's label not read (its own image: never a click's source)."""
        return page(title), dict(ARROW), self.frame_with_button(state)

    def assert_sources_read(self, rt, *unsettled):
        """No click carried a frame on which what it needed was not read."""
        for source in rt.sources:
            self.assertFalse(any(source is entry[2] for entry in unsettled))

    def test_flicker_on_the_way_in_and_back_is_read_again_and_each_tap_is_sent_on_two_frames_that_read_it(self):
        grey = self.mail("disabled")
        unl = [self.unlabelled() for _ in range(5)]
        bare_menu = (page("美鸭梨"), dict(ARROW))  # the envelope not read
        frames = DUCK + [
            self.HUD_UNREAD, self.UNREAD, self.menu(),  # the menu wait: the HUD row, then the title, unread
            bare_menu, self.menu(), self.menu(),  # the envelope tap: its deciding frame without it, then both
            (page("邮件7/30Oi"), ARROW), self.UNREAD, grey,  # the mail page wait: a misread count, an unread title
            unl[0], grey,  # the first look: the label unread, then grey
            unl[1], grey,  # the way back's look
            unl[2], grey, unl[3], grey, grey,  # its arrow: the deciding frame, then the confirming frame unread
            unl[4], self.UNREAD, FADING, self.menu(),  # the mail page lingering unread, an unread title, a fade
            self.UNREAD, self.menu(), self.menu(), (HUD, {})]  # the menu arrow's deciding frame unread
        result, rt = self.play(frames)
        self.assertTrue(result, rt.logs)
        self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50), (37, 22, 40, 40), (37, 22, 40, 40)])
        self.assert_sources_read(rt, *unl)
        self.assertEqual(len(rt.served), len(frames))  # every frame read, the HUD last
        rt.diagnostic.assert_not_called()

    def test_an_unread_label_on_the_way_back_is_read_again_until_its_time_runs_out(self):
        # Was "no label" in test_a_contradiction_on_the_way_back_keeps_the_record: still nothing sent and the record
        # kept, but only once pages.SETTLE_LOOK has run out (the look; the arrow's tap frames).
        grey = self.mail("disabled")
        for name, back in (("look", [self.unlabelled()]), ("tap frames", [grey, grey, self.unlabelled()])):
            with self.subTest(name):
                self.stopped_claim()
                frames = DUCK + [self.menu(), self.menu(), self.menu(), grey, grey, grey] + back
                with patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
                    result, rt = self.play(frames)
                self.assertFalse(result)
                self.assertEqual(len(rt.clicks), 2)  # the duck and the envelope: no back arrow
                self.assertIs(rt.diagnostic.call_args_list[0].kwargs["image"], back[-1][2])
                self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})
                self.assertFalse(any("没有可领取" in line for line in rt.logs), rt.logs)

    def test_a_flicker_never_hides_another_screen_or_a_lit_face_on_the_way_back(self):
        # The look, a tap frame or a lingering frame that reads lit, or a layer beside an unread title: at once.
        grey, lit = self.mail("disabled"), self.mail("enabled")
        layered = (self.UNREAD[0], {**ARROW, mailbox.LAYER_TITLE: hit([560, 160, 160, 40], "恭喜获得")})
        for name, back, taps in (("unread then lit look", [self.unlabelled(), lit], 2),
                                 ("unread then lit confirming frame", [grey, self.unlabelled(), grey, lit], 2),
                                 ("an unread title with a layer", [grey, grey, layered], 2),
                                 ("lit while lingering", [grey, grey, grey, self.unlabelled(), lit], 3)):
            with self.subTest(name):
                self.stopped_claim()
                result, rt = self.play(DUCK + [self.menu(), self.menu(), self.menu(), grey, grey, grey] + back
                                       + [self.menu()] * 3 + [(HUD, {})])
                self.assertFalse(result)
                self.assertEqual(len(rt.clicks), taps)
                self.assertIs(rt.served[-1][0], rt.diagnostic.call_args_list[0].kwargs["image"])
                self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})

    def test_an_unread_envelope_or_menu_title_past_its_time_stops_without_the_envelope(self):
        bare_menu = (page("美鸭梨"), dict(ARROW))
        for name, frames in (("menu wait", DUCK + [self.UNREAD]), ("envelope tap", DUCK + [self.menu(), bare_menu])):
            with self.subTest(name):
                with patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
                    result, rt = self.play(frames)
                self.assertFalse(result)
                self.assertEqual(self.taps(rt), [(70, 58)])
                self.assertIs(rt.diagnostic.call_args.kwargs["image"], rt.served[-1][0])
        # Another page on the envelope's tap frames, or a layer beside an unread title, stops at once.
        layered = (self.UNREAD[0], {**ARROW, mailbox.LAYER_TITLE: hit([560, 160, 160, 40], "恭喜获得")})
        for other in ((page("美鸭梨挖掘"), self.MENU_NODES), layered):
            with self.subTest(other=other[0]):
                result, rt = self.play(DUCK + [self.menu(), self.menu(), other, self.menu(), self.menu()])
                self.assertFalse(result)
                self.assertEqual(self.taps(rt), [(70, 58)])
                self.assertEqual(len(rt.served), len(DUCK) + 3)  # stopped on that frame

    def test_an_unclear_first_look_is_read_again_before_the_claim(self):
        lit = self.mail("enabled")
        odd = (lit[0], self.MAIL_NODES, self.frame_with_button("odd"))  # the label read, the colour neither
        unl = self.unlabelled("enabled")
        frames = self.claimed_frames()
        frames = frames[:1] + [unl, self.UNREAD, odd] + frames[1:]  # between the mail page wait and the first look
        result, rt = self.lit_run(frames)
        self.assertTrue(result, rt.logs)
        self.assertEqual(self.taps(rt).count(self.CLAIM), 1)
        self.assertEqual(self.pending().keys(), set())
        # Still unclear when its time runs out: stopped, nothing claimed, nothing recorded.
        for still in (unl, odd):
            with self.subTest(odd=still is odd):
                with patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
                    result, rt = self.lit_run([lit, still])
                self.assertFalse(result)
                self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50)])
                self.assertIs(rt.diagnostic.call_args.kwargs["image"], still[2])
                self.assertEqual(self.pending().keys(), set())

    def test_an_unread_label_on_the_claim_tap_frames_is_decided_again(self):
        lit = self.mail("enabled")
        unl = [self.unlabelled("enabled") for _ in range(2)]
        frames = self.claimed_frames()
        # the mail page wait, the first look, then: deciding unread, deciding and confirming unread, both read
        frames = frames[:2] + [unl[0], lit, unl[1], lit, lit] + frames[4:]
        result, rt = self.lit_run(frames)
        self.assertTrue(result, rt.logs)
        self.assertEqual(self.taps(rt).count(self.CLAIM), 1)
        self.assert_sources_read(rt, *unl)
        self.assertEqual(self.pending().keys(), set())
        # Never read again: no claim, the record taken back (nothing went down).
        with patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
            result, rt = self.lit_run([lit, lit, self.unlabelled("enabled")])
        self.assertFalse(result)
        self.assertNotIn(self.CLAIM, self.taps(rt))
        self.assertEqual(self.pending().keys(), set())
        # A tap frame that is grey, another mail title, or the label unread beside a layer: at once.
        layered = (lit[0], {**ARROW, mailbox.LAYER_HINT: hit([569, 638, 141, 20], "点击空白区域继续")}, lit[2].copy())
        for other in (self.unlabelled("disabled"), self.unlabelled("enabled", "邮件8/300 i"), layered):
            with self.subTest(other=other[0].title):
                result, rt = self.lit_run([lit, lit, lit, other, lit, lit])
                self.assertFalse(result)
                self.assertNotIn(self.CLAIM, self.taps(rt))
                self.assertIs(rt.diagnostic.call_args.kwargs["image"], other[2])
                self.assertEqual(self.pending().keys(), set())

    def test_a_flickering_layer_is_closed_only_on_two_frames_that_read_it_whole(self):
        from android import account, redeem
        dismiss = tuple(redeem.DISMISS_POINT)

        def partial(node):
            return self.LAYER[0], {node: self.LAYER[1][node]}, np.zeros((720, 1280, 3), np.uint8)
        only_title, only_hint = partial(mailbox.LAYER_TITLE), partial(mailbox.LAYER_HINT)
        frames = self.claimed_frames()
        # before the layer: the page under it read with a misread count, then dimming; the close: its deciding frame
        # with the title only, then its confirming frame with the hint only, then both whole
        frames = frames[:4] + [self.unlabelled("enabled", "邮件7/30Oi"), FADING, self.LAYER, only_title,
                               self.LAYER, only_hint, self.LAYER, self.LAYER] + frames[7:]
        result, rt = self.lit_run(frames)
        self.assertTrue(result, rt.logs)
        self.assertEqual(self.taps(rt).count(dismiss), 1)
        self.assert_sources_read(rt, only_title, only_hint)
        # Only one text ever read: no close; the claim record kept (the claim went down).
        del self.root
        lit = self.mail("enabled")
        with patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
            result, rt = self.lit_run([lit] * 4 + [self.LAYER, partial(mailbox.LAYER_TITLE)])
        self.assertFalse(result)
        self.assertNotIn(dismiss, self.taps(rt))
        self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})
        # A partial layer once the account is lost is no flicker: stopped on that very frame.
        del self.root
        binding = Mock(spec=account.Binding, key=KEY)
        binding.valid.side_effect = lambda rt_: len(self.rt.served) <= len(DUCK) + 3 + 5  # lost from that frame on
        lost = partial(mailbox.LAYER_HINT)
        result, rt = self.lit_run([lit] * 4 + [self.LAYER, lost, self.LAYER, self.LAYER], told=binding)
        self.assertFalse(result)
        self.assertNotIn(dismiss, self.taps(rt))
        self.assertEqual(len(rt.served), len(DUCK) + 3 + 6)
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], lost[2])
        # The whole layer with a control at the point stays a stop at once (no second look).
        del self.root
        control = (self.LAYER[0], self.LAYER[1], drawn_at_point())
        result, rt = self.lit_run([lit] * 4 + [self.LAYER, control, self.LAYER, self.LAYER])
        self.assertFalse(result)
        self.assertNotIn(dismiss, self.taps(rt))
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], control[2])

    def test_the_mail_page_after_the_close_may_take_a_moment_to_read_grey(self):
        grey, lit = self.mail("disabled"), self.mail("enabled")
        frames = self.claimed_frames()
        # after the close: the page with its label unread, then still lit, then grey
        frames = frames[:7] + [self.unlabelled("enabled"), lit] + frames[7:]
        result, rt = self.lit_run(frames)
        self.assertTrue(result, rt.logs)
        self.assertEqual(self.pending().keys(), set())
        # Another page there still stops at once (test_what_follows_the_claim_tap_must_be_the_layer_then_the_grey_
        # mail_page covers the lit page past AFTER_DISMISS_WAIT).
        del self.root
        other = (page("邮件设置"), ARROW, np.zeros((720, 1280, 3), np.uint8))
        result, rt = self.lit_run([lit] * 4 + [self.LAYER] * 3 + [lit, other, grey, grey])
        self.assertFalse(result)
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], other[2])
        self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})

    def test_an_unread_label_on_the_second_grey_read_is_read_again(self):
        self.stopped_claim()
        grey = self.mail("disabled")
        unl = self.unlabelled()
        result, rt = self.play(DUCK + [self.menu(), self.menu(), self.menu(), grey, grey, unl, self.UNREAD, grey,
                                       grey, grey, grey, self.menu(), self.menu(), self.menu(), (HUD, {})])
        self.assertTrue(result, rt.logs)
        self.assertEqual(self.pending().keys(), set())
        # Never read: the record kept, nothing sent past the envelope; an unread label on a lit face stops at once.
        for still, timed in ((unl, True), (self.unlabelled("enabled"), False)):
            with self.subTest(timed=timed):
                self.stopped_claim()
                frames = DUCK + [self.menu(), self.menu(), self.menu(), grey, grey, still]
                if timed:
                    with patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
                        result, rt = self.play(frames)
                else:
                    result, rt = self.play(frames + [grey])
                self.assertFalse(result)
                self.assertEqual(len(rt.clicks), 2)
                self.assertIs(rt.diagnostic.call_args.kwargs["image"], still[2])
                self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})

    # Unread frames as read_screen classifies them: the arrow (or the duck) matched and lit, so neither a transition
    # (pages.nothing_recognised) nor a fading page (pages.fading); only a half_read source lets them through.
    UNREAD_LIT = (Screen("unknown", reason=actions.TITLE_UNREAD),
                  {**ARROW, actions.BACK_ARROW_LIT: hit([37, 22, 40, 40])})
    HUD_UNREAD_LIT = (Screen("unknown", reason=actions.HUD_TEXT_UNREAD),
                      {actions.HUD_DUCK: hit([30, 18, 54, 54]), actions.HUD_DUCK_LIT: hit([30, 18, 54, 54])})

    def test_lit_unread_frames_are_waited_through_or_decided_again_on_the_way_in_and_back(self):
        grey = self.mail("disabled")
        frames = DUCK + [
            self.HUD_UNREAD_LIT, self.UNREAD_LIT, self.menu(),  # the menu wait: the HUD row, then the title, unread
            self.UNREAD_LIT, self.menu(), self.menu(),  # the envelope tap: its deciding frame with the title unread
            grey, grey,  # the mail page wait, the first look (nothing recorded: one read)
            self.UNREAD_LIT, grey, grey, grey,  # the way back's look with the title unread, then the arrow
            self.UNREAD_LIT, self.menu(),  # the wait for the mail page to leave: the title unread, then the menu
            self.menu(), self.menu(), (HUD, {})]  # the menu's arrow, then the HUD
        result, rt = self.play(frames)
        self.assertTrue(result, rt.logs)
        self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50), (37, 22, 40, 40), (37, 22, 40, 40)])
        self.assertEqual(len(rt.served), len(frames))
        rt.diagnostic.assert_not_called()

    def test_each_guard_of_the_way_back_stops_on_its_frame_though_good_frames_follow(self):
        grey = self.mail("disabled")
        unlabelled = self.unlabelled()
        layered = (self.UNREAD[0], {**ARROW, mailbox.LAYER_TITLE: hit([560, 160, 160, 40], "恭喜获得")},
                   np.zeros((720, 1280, 3), np.uint8))
        armless = (page("邮件7/300 i"), {}, self.frame_with_button("enabled"))  # lit, no arrow, no label read
        # (name, the way back's frames before the good ones, the guarded frame, monotonic patched)
        for name, back, guarded, timed in (
                ("a lit face with its label unread at the look", [self.unlabelled("enabled")], None, False),
                ("the label still unread when the look's time runs out", [unlabelled] * 8, unlabelled, True),
                ("a layer beside an unread title on the arrow's confirming frame", [grey, grey, layered], layered,
                 False),
                ("a lit face, no arrow and no label on the arrow's confirming frame", [grey, grey, armless], armless,
                 False)):
            with self.subTest(name):
                guarded = guarded or back[0]
                frames = DUCK + [self.menu(), self.menu(), self.menu(), grey, grey] + back + [grey] * 3 + [
                    self.menu()] * 3 + [(HUD, {})]
                if timed:  # the look reads at most 6 frames within pages.SETTLE_LOOK (0.5 s per reading)
                    with patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
                        result, rt = self.play(frames)
                else:
                    result, rt = self.play(frames)
                self.assertFalse(result)
                self.assertEqual(self.taps(rt), [(70, 58), (530, 645, 55, 50)])  # no back arrow
                self.assertIs(rt.diagnostic.call_args_list[0].kwargs["image"], guarded[2])

    def test_a_claim_tap_frame_whose_label_moved_within_the_face_stops_at_once(self):
        lit = self.mail("enabled")
        moved = (lit[0], {**self.MAIL_NODES, mailbox.CLAIM_ALL: hit([290, 655, 100, 30], "领取全部")},
                 self.frame_with_button("enabled"))  # its tap pixel (339, 669): inside the face, 37 px from the first
        result, rt = self.lit_run([lit, lit, lit, moved, lit, lit] + self.claimed_frames()[4:])
        self.assertFalse(result)
        self.assertNotIn(self.CLAIM, self.taps(rt))
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], moved[2])
        self.assertEqual(self.pending().keys(), set())  # nothing went down: taken back

    def test_one_layer_text_beside_another_close_mark_is_no_flicker(self):
        from android import redeem
        lit = self.mail("enabled")
        closing = (self.LAYER[0], {mailbox.LAYER_HINT: self.LAYER[1][mailbox.LAYER_HINT],
                                   actions.MODAL_CLOSE: hit([929, 177, 36, 36])}, np.zeros((720, 1280, 3), np.uint8))
        result, rt = self.lit_run([lit] * 4 + [self.LAYER, closing, self.LAYER, self.LAYER]
                                  + self.claimed_frames()[7:])
        self.assertFalse(result)
        self.assertNotIn(tuple(redeem.DISMISS_POINT), self.taps(rt))
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], closing[2])
        self.assertEqual(self.pending().keys(), {mailbox.CLAIM_KEY})  # the claim went down: kept


def priced(text="100", box=(170, 86, 40, 20)):
    """The weekly test's counterexample (test_android_weekly, Codex sync review round 2, finding 2): a bare 「100」 at
    [170,86,40,20] read as a price: its card's band covers the back arrow at (56,41); the danger words allow it."""
    row = SimpleNamespace(text=text, box=list(box))
    return SimpleNamespace(hit=True, box=list(box), best_result=row, filtered_results=[row])


class StartFromShopTests(unittest.TestCase):
    """Codex refit review round 1, finding 4: the weekly gifts stopped on 商城, then another task starts. Every task's
    way back at the start taps a 商城-like page's back arrow only with the shop's price check (shop.arrow_clear) on
    both tap frames; a price band over the arrow stops it with that frame saved and nothing sent."""

    def shop_frames(self, price, title="商城"):
        from android import shop
        nodes = {**ARROW, shop.PRICE_GUARD: priced()} if price else dict(ARROW)
        return [(page(title), nodes)] * 3 + [(HUD, {})]

    def run_task(self, name, rt):
        from android import daily, dig, monthly, redeem
        folder = tempfile.TemporaryDirectory()  # monthly's records: never the real data folder
        self.addCleanup(folder.cleanup)
        with scripted(rt), patch("android.device.android_user_stop", return_value=False), \
                patch.object(pages, "LEAVE_PAGE_WAIT", 1), \
                patch.object(monthly, "data_root", return_value=Path(folder.name)), \
                patch.object(pages, "tap_shortcut", return_value=False), \
                patch.object(pages, "tap_duck", return_value=False):
            if name == "mailbox":
                return mailbox.run(rt)
            if name == "monthly":
                return monthly.run(rt)
            if name == "daily":
                return daily.run(rt, daily.ZHAOXI)
            if name == "redeem":
                return redeem.guarded(rt, lambda: redeem.to_hud(rt, "开始前回到大世界", any_page=True))
            return dig.attempt(rt, lambda: dig.to_hud(rt, "开始前回到大世界", any_page=True))

    def test_a_price_band_over_the_shop_arrow_refuses_it_in_every_task(self):
        for name in ("mailbox", "monthly", "daily", "redeem", "dig"):
            for title in ("商城", "商域"):  # an OCR misread of the title is checked too
                with self.subTest(task=name, title=title):
                    rt = Rt(self.shop_frames(True, title))
                    self.assertFalse(self.run_task(name, rt))
                    self.assertEqual(rt.clicks, [])
                    self.assertIs(rt.diagnostic.call_args.kwargs["image"], rt.served[1][0])  # the deciding frame
                    self.assertTrue(rt.logs)

    def test_a_clear_shop_arrow_is_still_tapped(self):
        for name in ("mailbox", "monthly", "daily", "redeem", "dig"):
            with self.subTest(task=name):
                rt = Rt(self.shop_frames(False))
                self.run_task(name, rt)
                self.assertEqual(rt.clicks, [("Click", [37, 22, 40, 40])])
                self.assertEqual(rt.served[-1][1].kind, "hud")

    def test_only_shop_like_pages_get_the_price_check(self):
        for title in ("商城", "商 城", "商域", "·商城", "美鸭梨商城"):
            self.assertTrue(pages.shop_like(title), title)
        for title in ("美鸭梨", "邮件7/300 i", "奇迹之旅", "每日灵感"):
            self.assertFalse(pages.shop_like(title), title)
        # Another page's back arrow is not price-checked: the bare 「100」 by it does not stop the mail page's arrow.
        from android import shop
        rt = Rt([(page("邮件7/300 i"), {**ARROW, shop.PRICE_GUARD: priced()})] * 3 + [(HUD, {})])
        with scripted(rt):
            self.assertTrue(pages.back_through(rt, ("邮件",)))
        self.assertEqual(rt.clicks, [("Click", [37, 22, 40, 40])])

    def test_the_way_back_checks_prices_by_the_title_read_on_each_tap_frame(self):
        # Codex refit review round 2, finding 4: back_through accepts a page by its title's prefix (美鸭梨); a frame
        # whose own title reads 「美鸭梨商城」 is 商城-like, so the shop's price check decides its back arrow: the bare
        # 「100」 at [170,86,40,20] refuses it (GuardRefusal with that frame), on the deciding frame or on the
        # confirming frame alone; nothing is sent.
        from android import shop
        clear, priced_page = (page("美鸭梨商城"), dict(ARROW)), (page("美鸭梨商城"), {**ARROW, shop.PRICE_GUARD: priced()})
        for label, frames in (("deciding", [priced_page] * 3), ("confirming", [clear, clear, priced_page])):
            with self.subTest(label):
                rt = Rt(frames + [(HUD, {})])
                with scripted(rt), self.assertRaises(pages.GuardRefusal) as caught:
                    pages.back_through(rt, ("美鸭梨",))
                self.assertEqual(rt.clicks, [])
                self.assertIs(caught.exception.frame, rt.served[-1][0])
        rt = Rt([clear] * 3 + [(HUD, {})])  # no price by it: tapped as before
        with scripted(rt):
            self.assertTrue(pages.back_through(rt, ("美鸭梨",)))
        self.assertEqual(rt.clicks, [("Click", [37, 22, 40, 40])])


class DuplicateLoginTaskTests(unittest.TestCase):
    """The 「重复登录提醒」 (actions.DUPLICATE_LOGIN_KIND) wherever a task looks at the start: at its first look, on the
    back arrow's deciding or confirming frame, or after that tap. Every task fails at once (False, no second
    attempt): nothing more is sent, the dialog's frame is saved and the fixed message is logged."""

    DIALOG = (Screen(actions.DUPLICATE_LOGIN_KIND, reason=actions.DUPLICATE_LOGIN_STOP, title="重复登录提醒"),
              {actions.DUPLICATE_LOGIN: hit([555, 179, 168, 32], "重复登录提醒"),
               actions.MODAL_CLOSE: hit([929, 177, 36, 36]), **ARROW})
    TASKS = ("mailbox", "monthly", "daily", "redeem", "dig", "weekly")

    def run_task(self, name, rt):
        if name != "weekly":
            return StartFromShopTests.run_task(self, name, rt)
        from android import shop
        with scripted(rt), patch("android.device.android_user_stop", return_value=False), \
                patch.object(pages, "LEAVE_PAGE_WAIT", 1), patch.object(pages, "tap_shortcut", return_value=False):
            return shop.run(rt)

    def test_every_task_stops_on_it_at_once_and_reports_it(self):
        start = [(page("商城"), dict(ARROW))]
        for name in self.TASKS:
            for stage, before, clicks in (("start", [], []), ("deciding", start, []), ("confirming", start * 2, []),
                                          ("after the tap", start * 3, [("Click", [37, 22, 40, 40])])):
                with self.subTest(task=name, stage=stage):
                    rt = Rt(before + [self.DIALOG, (HUD, {})])
                    self.assertFalse(self.run_task(name, rt))
                    self.assertEqual(rt.clicks, clicks)  # never the dialog's ✕ or 确认
                    dialog = rt.frame_of(actions.DUPLICATE_LOGIN_KIND)
                    self.assertEqual(rt.served[-1][1].kind, actions.DUPLICATE_LOGIN_KIND)  # no look after it
                    self.assertIs(rt.diagnostic.call_args.kwargs["image"], dialog)
                    self.assertEqual([log for log in rt.logs if actions.DUPLICATE_LOGIN_STOP in log], rt.logs[-1:])


class FadingTests(unittest.TestCase):
    """pages.fading: only an unknown screen whose one landmark (back arrow or duck) is matched but dimmed."""

    def fading(self, screen, nodes):
        return pages.fading(screen, lambda node, override=None: nodes.get(node, MISS))

    def test_a_dimmed_arrow_or_duck_alone(self):
        unknown = Screen("unknown", reason="")
        duck = {actions.HUD_DUCK: hit([30, 18, 54, 54])}
        self.assertTrue(self.fading(unknown, ARROW))
        self.assertTrue(self.fading(unknown, duck))
        self.assertFalse(self.fading(unknown, {**ARROW, actions.BACK_ARROW_LIT: hit([37, 22, 40, 40])}))  # lit
        self.assertFalse(self.fading(unknown, {**duck, actions.HUD_DUCK_LIT: hit([30, 18, 54, 54])}))
        self.assertFalse(self.fading(unknown, {**ARROW, **duck}))  # both: not one page or the HUD
        self.assertFalse(self.fading(unknown, {}))                  # nothing: pages.nothing_recognised's case
        for node in (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE):  # a dialog's own mark
            self.assertFalse(self.fading(unknown, {**ARROW, node: hit([500, 200, 40, 40])}), node)
        self.assertFalse(self.fading(page("美鸭梨"), ARROW))       # a recognised screen is not fading
        self.assertFalse(pages.fading(unknown, lambda node, override=None: None))  # checks that could not run


class HudEntryTests(unittest.TestCase):
    """The strict HUD entries mail and monthly start with (review d2-mailstart-r3, 2 and 4)."""

    def test_the_duck_is_guarded_around_the_whole_icon_on_both_frames(self):
        # A paid label 44 px from the duck's centre but within the margin of the duck itself (the named action's
        # guard): refused on the deciding and on the confirming frame, with that frame and a fixed message.
        paid = {pages.FORBIDDEN: hit([100, 17, 205, 45], "解锁悠远颂歌")}
        for frames, refusing in (([(HUD, paid)], 0), ([(HUD, {}), (HUD, paid)], 1)):
            with self.subTest(refusing=refusing):
                rt = Rt([(HUD, {})] + frames)  # the look, then the tap frames
                with scripted(rt), self.assertRaises(pages.GuardRefusal) as caught:
                    pages.tap_duck(rt)
                self.assertEqual(rt.clicks, [])
                self.assertIs(caught.exception.frame, rt.served[1 + refusing][0])
                self.assertNotIn("解锁悠远颂歌", str(caught.exception))
        rt = Rt([(HUD, {pages.FORBIDDEN: hit([140, 17, 205, 45], "解锁悠远颂歌")})])  # beyond the margin
        with scripted(rt):
            self.assertTrue(pages.tap_duck(rt))
        self.assertEqual(rt.clicks, [("Click", [70, 58])])

    def test_a_quit_dialog_on_the_confirming_frame_stops_with_that_frame(self):
        # The confirming frame is not classified again (its screen is not read), but read_screen's quit-dialog and
        # modal vetoes still run there (actions.confirm_shortcut; Codex refit review round 1, finding 1): with the
        # banner check and the shortcut itself passing on that frame, 退出游戏 and 取消 readable refuse it, and the run
        # stops with that frame, nothing sent, never deciding again (the frame is classified only after the refusal, as
        # what it is: not the HUD, so tap_shortcut does not read again). The same frame without the dialog is tapped.
        plan = actions.Plan([785, 30, 30, 30], "label", True, "奇迹之旅", 800)
        quit_nodes = {actions.QUIT_TITLE: hit([560, 180, 160, 40], "退出游戏"),
                      actions.QUIT_CANCEL: hit([459, 461, 72, 40], "取消")}
        popup = Screen("unknown", reason="画面上有弹窗，但认不出是哪一个（没有确认过它的关闭按钮）")
        for nodes, refused, shown in ((quit_nodes, True, QUIT), ({actions.MODAL_CLOSE: hit([929, 177, 36, 36])}, True,
                                                                popup), ({}, False, HUD)):
            with self.subTest(nodes=sorted(nodes)):
                rt = Rt([(HUD, {}), (shown, nodes)])
                with scripted(rt) as read, patch.object(pages.actions, "plan_tap", return_value=plan), \
                        patch.object(pages.actions, "top_banner", return_value=""), \
                        patch.object(pages.actions, "shortcut_exposed", return_value=(plan.target, None)) as exposed:
                    if refused:
                        with self.assertRaises(pages.FrameMismatch) as caught:
                            pages.tap_shortcut(rt, "monthly")
                    else:
                        self.assertTrue(pages.tap_shortcut(rt, "monthly"))
                # the deciding frame, and a refusing confirming frame once after its refusal
                self.assertEqual(read.call_count, 2 if refused else 1)
                if refused:
                    exposed.assert_not_called()  # refused by the veto, before the shortcut is looked at
                    self.assertEqual(rt.clicks, [])
                    self.assertIs(caught.exception.frame, rt.served[1][0])
                    self.assertIs(caught.exception.screen, shown)
                    self.assertNotIn("退出游戏", str(caught.exception))
                else:
                    self.assertEqual(rt.clicks, [("Click", plan.target)])

class StartFromMailTests(unittest.TestCase):
    """The mail task stopped on the mail page, then another task started (review d2-mailstart-r1, 1): every task
    leaves the observed page by its whole title, whitespace aside, and names it without its OCR'd title."""

    MAIL = [(page("邮件 7/300 i"), ARROW), (page("邮件7/300 i"), ARROW), (page("邮件7/300i"), ARROW)]

    def frames(self):
        # Look, decide, confirm on the mail page; the mail page again while it goes (another reading), then the menu
        # (look, decide, confirm), then the HUD.
        menu = (page("美鸭梨"), ARROW)
        return self.MAIL + [(page("邮件 7/300i"), ARROW), menu, menu, menu, menu, (HUD, {})]

    def test_monthly_and_weekly_leave_the_mail_page_one_arrow_at_a_time(self):
        from android import account, monthly, shop
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        # monthly tells the account on the HUD before its shortcut (its claim record): a made-up key here.
        told = account.Binding("0123456789abcdef", np.zeros((1, 1, 3), np.uint8))
        for name, module, shortcut in (("monthly", monthly, "monthly"), ("weekly", shop, "shop")):
            with self.subTest(task=name):
                rt = Rt(self.frames())
                # The strict shortcut tap ends the run right after the start (False: as after a stop).
                with scripted(rt), patch("android.device.android_user_stop", return_value=False), \
                        patch.object(pages, "LEAVE_PAGE_WAIT", 1), \
                        patch.object(monthly, "data_root", return_value=Path(folder.name)), \
                        patch.object(account, "identify", return_value=told), \
                        patch.object(pages, "tap_shortcut", return_value=False) as tap:
                    module.run(rt)
                self.assertEqual(rt.clicks, [("Click", [37, 22, 40, 40])] * 2)
                self.assertEqual(rt.served[-1][1].kind, "hud")
                tap.assert_called_once_with(rt, shortcut)  # got past the start
                rt.key.assert_not_called()  # never the named action, which cancels a quit dialog and goes on
                rt.diagnostic.assert_not_called()

    def test_redeem_leaves_the_mail_page_and_its_messages_quote_no_title(self):
        from android import redeem
        rt = Rt(self.frames())
        with scripted(rt):
            self.assertTrue(redeem.to_hud(rt, "开始前回到大世界", any_page=True))
        self.assertEqual(rt.clicks, [("Click", [37, 22, 40, 40])] * 2)
        # A confirming frame that is the quit dialog stops, with that frame and a message without the title.
        rt = Rt(self.MAIL[:2] + [(QUIT, {})])
        with scripted(rt), patch("android.device.android_user_stop", return_value=False):
            self.assertFalse(redeem.guarded(rt, lambda: redeem.to_hud(rt, "开始前回到大世界", any_page=True)))
        self.assertEqual(rt.clicks, [])
        self.assertIs(rt.diagnostic.call_args.kwargs["image"], rt.frame_of("quit_dialog"))
        self.assertFalse(any("7/300" in line for line in rt.logs), rt.logs)
        self.assertTrue(rt.logs)

    def test_a_page_staying_up_under_another_spacing_is_not_left(self):
        # Review d2-mailstart-r1, 4: OCR spacing alone is the same page, so no second arrow is decided on it.
        rt = Rt(self.MAIL + [(page("邮件7/300i"), ARROW)])
        rejected = []
        with scripted(rt), patch.object(pages, "LEAVE_PAGE_WAIT", 0):
            self.assertFalse(pages.to_hud(rt, single=True, rejected=lambda f, r: rejected.append(r)))
        self.assertEqual(len(rt.clicks), 1)
        self.assertEqual(rejected, ["点了返回箭头之后，页面一直没有离开"])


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
from android import actions

fixtures = repo / "scripts/fixtures/android"
frames = {}
for name in ("mail_title_spaced", "mail_title_joined"):  # the top-left 400x80 of two live mail page frames
    crop = cv2.imread(str(fixtures / f"{name}.png"))
    frame = np.full((720, 1280, 3), 90, np.uint8)
    frame[:crop.shape[0], :crop.shape[1]] = crop
    frames[name] = frame
current, results = {}, {}

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-mailbox-test"
    def screencap(self): return current["frame"]
    def refuse(self, *args): return False
    start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = refuse
    click_key = input_text = key_down = key_up = refuse

class Classify(CustomAction):
    def run(self, context, argv):
        image = context.tasker.controller.post_screencap().wait().get()
        screen = actions.read_screen(lambda node, override=None: context.run_recognition(
            node, image, {node: override} if override else None))
        results[current["name"]] = [screen.kind, screen.title]
        return CustomAction.RunResult(success=True)

resource = Resource()
resource.use_cpu()
for bundle in (repo / "resource", repo / "resource_android"):
    assert resource.post_bundle(bundle).wait().succeeded, bundle
action = Classify()
assert resource.register_custom_action("classify", action)
controller = Frame()
assert controller.post_connection().wait().succeeded
tasker = Tasker()
assert tasker.bind(resource, controller)
entry = {"Classify": {"recognition": "DirectHit", "action": "Custom", "custom_action": "classify", "next": []}}
for name, frame in frames.items():
    current.update(name=name, frame=frame)
    tasker.post_task("Classify", entry).wait()
print(json.dumps(results, ensure_ascii=True))
"""


@unittest.skipUnless((ROOT / "maafw").exists(), "needs the MaaFramework runtime in ./maafw")
class FrameworkTests(unittest.TestCase):
    """The real nodes and OCR, both layers loaded, on UID-free crops of the live mail page (fresh interpreter)."""

    def test_the_mail_page_is_one_page_whatever_spacing_ocr_reads_in_its_title(self):
        if not (ROOT / "resource_android").is_dir():  # the release source archive does not list it (plan risk 13)
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        env = {**os.environ, "MAAFW_BINARY_PATH": str(ROOT / "maafw")}
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import framework_state  # noqa: E402
        result = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", "-c",
                                 FRAMEWORK_CHECK + framework_state.CHILD, str(ROOT)],
                                capture_output=True, text=True, encoding="utf-8", timeout=300, env=env,
                                cwd=tempfile.gettempdir())
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        outcome = json.loads(result.stdout.strip().splitlines()[-1])
        state = framework_state.describe(result.stderr)
        (kind_a, spaced), (kind_b, joined) = outcome["mail_title_spaced"], outcome["mail_title_joined"]
        self.assertEqual((kind_a, kind_b), ("page", "page"), state)
        self.assertTrue(pages.same_title(spaced, joined), (spaced, joined))
        self.assertTrue(pages.is_page(Screen("page", title=spaced), mailbox.MAIL))


class ResourceTests(unittest.TestCase):
    def test_nodes_and_tier(self):
        task = overlay_task("MaaNikki_Android_Mailbox")
        self.assertEqual(task["controller"], ["nikki_android"])  # the old list's "experimental"
        self.assertTrue(task["label"].endswith("（预览）"))  # verified only after device runs
        if not (ROOT / "resource_android").is_dir():  # the release source archive does not list it (plan risk 13)
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        nodes = json.loads((ROOT / "resource_android/pipeline/android_mailbox.json").read_text(encoding="utf-8"))
        self.assertEqual(set(nodes), {mailbox.MENU_MAIL, mailbox.CLAIM_ALL, pages.FORBIDDEN})
        self.assertTrue(nodes[mailbox.MENU_MAIL]["green_mask"])
        self.assertIn("删除", nodes[pages.FORBIDDEN]["expected"])


if __name__ == "__main__":
    unittest.main()
