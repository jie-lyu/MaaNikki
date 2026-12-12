"""android.wish_scan: the 每日灵感 wishes read by their value labels and the plan reported (page track lead 60)."""
from __future__ import annotations

import itertools
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np  # noqa: E402

from android import actions, daily, pages, wish_rules, wish_scan  # noqa: E402

Z, X = daily.ZHAOXI, daily.XINGHAI
C, N = daily.CLAIMED, daily.LOCKED
VIEW = daily.View(Z, 200, (C, C, N, N, N))
FRAME = np.zeros((720, 1280, 3), np.uint8)


def result(blocks):
    rows = [SimpleNamespace(text=text, box=list(box)) for text, box in blocks]
    return SimpleNamespace(hit=bool(rows), box=rows[0].box if rows else None, best_result=rows[0] if rows else None,
                           filtered_results=rows)


def inside(box, roi):
    return box[0] >= roi[0] and box[1] >= roi[1] and box[0] + box[2] <= roi[0] + roi[2] \
        and box[1] + box[3] <= roi[1] + roi[3]


def recognizer(blocks=(), wish=None, words=(), fail=()):
    """A fake recognize: EXPOSED_TEXT answers the ``blocks`` inside the asked roi (the panel's ``wish`` rows in
    WISH_DETAIL); DAILY_WORDS answers ``words``; a node in ``fail`` answers None (the check could not run)."""
    def recognize(node, override=None):
        if node in fail:
            return None
        if node == daily.DAILY_WORDS:
            return result(words)
        if node == actions.EXPOSED_TEXT:
            roi = (override or {}).get("roi")
            if roi == list(daily.WISH_DETAIL):
                return result([(wish, (365, 599, 400, 24))] if wish else [])
            return result([(text, box) for text, box in blocks if inside(box, roi)])
        return result([])
    return recognize


class BoxTests(unittest.TestCase):
    def test_a_label_box_is_label_sized_in_the_row_and_clear_of_the_score_and_circles(self):
        self.assertTrue(wish_scan.allowed_box((600, 350, 40, 24), 200))
        self.assertFalse(wish_scan.allowed_box((700, 383, 120, 50), 300))
        self.assertFalse(wish_scan.allowed_box((700, 383, 60, 70), 300))
        self.assertFalse(wish_scan.allowed_box((600, 350, 10, 24), 200))
        self.assertFalse(wish_scan.allowed_box((600, 350, 40, 8), 200))
        self.assertFalse(wish_scan.allowed_box((600, 545, 40, 24), 200))  # into the panel
        self.assertFalse(wish_scan.allowed_box((250, 350, 40, 24), 200))  # the tabs' side
        self.assertFalse(wish_scan.allowed_box((1115, 420, 40, 24), 0))  # into the circle column
        # Beside the pointer's row (score 200: the 200 circle, y 359), not with the score elsewhere.
        self.assertFalse(wish_scan.allowed_box((1040, 340, 40, 24), 200))
        self.assertTrue(wish_scan.allowed_box((1040, 340, 40, 24), 300))
        self.assertTrue(wish_scan.allowed_box((1040, 340, 40, 24), 0))
        self.assertTrue(wish_scan.allowed_box((900, 340, 40, 24), 200))

    def test_labels_read_exactly_a_tier_value_once_per_place(self):
        roi = (540, 320, 140, 80)
        blocks = [("100", (570, 342, 71, 38)), ("100", (575, 345, 66, 34)), ("2200", (620, 365, 50, 24)),
                  ("20", (600, 360, 30, 30)), ("400", (620, 330, 40, 24))]
        found = wish_scan.labels_in(recognizer(blocks), roi, 200)
        self.assertEqual([(label.value, label.box, label.roi) for label in found], [(100, (570, 342, 71, 38), roi)])
        self.assertIsNone(wish_scan.labels_in(recognizer(fail=(actions.EXPOSED_TEXT,)), roi, 200))
        # A block the size of the box read in is the OCR's reading of the whole box, no label.
        small = (848, 383, 92, 55)
        self.assertEqual(wish_scan.labels_in(recognizer([("100", small)]), small, 300), [])

    def test_find_labels_reads_each_slot_then_the_row(self):
        xinghai = [("300", (616, 401, 42, 26)), ("100", (873, 400, 39, 24)), ("200", (1027, 386, 41, 29))]
        found = wish_scan.find_labels(recognizer(xinghai), X, 300)
        self.assertEqual([(label.value, label.box) for label in found], [(300, (616, 401, 42, 26)),
                                                                         (100, (873, 400, 39, 24)),
                                                                         (200, (1027, 386, 41, 29))])
        self.assertEqual([label.roi for label in found], list(wish_scan.SLOTS[X][1:]))
        # A label only the row read finds is tapped by its own box, widened.
        far = wish_scan.find_labels(recognizer([("300", (700, 470, 40, 24))]), X, 300)
        self.assertEqual([(label.value, label.roi) for label in far], [(300, (670, 452, 100, 60))])
        # Two labels in one slot's box: neither counts as that slot's (the row read still sees them apart).
        twins = [("100", (592, 388, 30, 20)), ("200", (650, 420, 30, 20))]
        found = wish_scan.find_labels(recognizer(twins), X, 300)
        self.assertEqual(len(found), 2)
        self.assertTrue(all(label.roi != wish_scan.SLOTS[X][1] for label in found))
        self.assertIsNone(wish_scan.find_labels(recognizer(fail=(actions.EXPOSED_TEXT,)), X, 300))

    def test_zhaoxi_labels_are_tapped_by_a_wide_box(self):
        zhaoxi = [("200", (369, 455, 75, 37)), ("100", (572, 342, 76, 39)), ("200", (777, 388, 67, 34))]
        found = wish_scan.find_labels(recognizer(zhaoxi), Z, 200)
        self.assertEqual([label.value for label in found], [200, 100, 200])
        self.assertEqual([label.roi for label in found], [(306, 408, 200, 130), (510, 300, 200, 130),
                                                          (710, 340, 200, 130)])
        self.assertEqual(wish_scan.wide_roi((1100, 520, 40, 30), (200, 130)), (960, 430, 200, 130))  # kept in ROW

    def test_the_shell_label_beside_the_score_is_read_in_its_own_box(self):
        # Page lead 65 (offline, the 15 saved 朝夕心愿 frames of 12-10 at the score 200): read in the SHELL box above the
        # score's digits, the right-hand shell's 「200」 reads alone at about [1040-1067, 330-332, 49-82, 19-21].
        shell_box = wish_scan.SHELL[Z][200]
        label = ("200", (1045, 330, 75, 21))
        zhaoxi = [("200", (369, 455, 75, 37)), ("100", (572, 342, 76, 39)), ("200", (777, 388, 67, 34)), label]
        found = wish_scan.find_labels(recognizer(zhaoxi), Z, 200)
        self.assertEqual([(item.value, item.box, item.shell) for item in found],
                         [(200, (369, 455, 75, 37), False), (100, (572, 342, 76, 39), False),
                          (200, (777, 388, 67, 34), False), (200, (1045, 330, 75, 21), True)])
        self.assertEqual(found[-1].roi, shell_box)  # tapped by the shell box itself, not a wide box
        # Beside the score's row the band keeps it out of any other read.
        self.assertFalse(wish_scan.allowed_box(label[1], 200))
        self.assertEqual(wish_scan.labels_in(recognizer([label]), wish_scan.ROW, 200), [])
        # Exactly one label in the box, at a label's size, short of the circle column, not the whole box.
        for name, blocks in {"two": [("200", (980, 299, 40, 20)), label], "the whole box": [("200", shell_box)],
                             "too wide": [("200", (1000, 310, 140, 30))], "too low": [("200", (1045, 340, 75, 8))],
                             "into the column": [("200", (1100, 330, 51, 21))],
                             "merged": [("20200", (1045, 330, 90, 21))], "a failed read": None}.items():
            with self.subTest(name):
                recognize = recognizer(fail=(actions.EXPOSED_TEXT,)) if blocks is None else recognizer(blocks)
                found = wish_scan.find_labels(recognize, Z, 200)
                self.assertTrue(found is None if blocks is None else not any(item.shell for item in found), found)
        self.assertEqual(wish_scan.labels_in(recognizer([("200", (1100, 330, 51, 21))]), shell_box, 200, True), [])
        # The shell box's read that cannot run fails the frame's reading, as any other read.
        plain = recognizer([label])
        self.assertIsNone(wish_scan.find_labels(
            lambda node, override=None: None if (override or {}).get("roi") == list(shell_box) else plain(node, override),
            Z, 200))
        # A label clear of the band that another read already found is not found twice.
        clear = wish_scan.find_labels(recognizer([("200", (970, 305, 40, 20))]), Z, 200)
        self.assertEqual([(item.box, item.shell) for item in clear], [((970, 305, 40, 20), False)])
        # Only 朝夕心愿 at the score 200: at 300 the band no longer covers the shell (the row reads it), and nothing
        # above the wish row is read.
        high = ("200", (1000, 299, 40, 20))
        self.assertTrue(any(item.shell for item in wish_scan.find_labels(recognizer([high]), Z, 200)))
        for mode, score in ((Z, 300), (Z, 100), (X, 200)):
            with self.subTest(mode=mode, score=score):
                self.assertEqual(wish_scan.find_labels(recognizer([high]), mode, score), [])
        at_300 = wish_scan.find_labels(recognizer([label]), Z, 300)
        self.assertEqual([(item.value, item.shell) for item in at_300], [(200, False)])

    def test_buttons_leave_out_the_description_panel(self):
        words = [("前往星海，放置0/1个心仪的摆饰。", (349, 597, 824, 28)), ("立即前往", (1076, 678, 105, 30)),
                 ("星光小铺", (37, 668, 75, 22))]
        self.assertEqual(wish_scan.buttons(recognizer(words=words)), ("星光小铺",))
        self.assertEqual(wish_scan.buttons(recognizer()), ())
        self.assertIsNone(wish_scan.buttons(recognizer(fail=(daily.DAILY_WORDS,))))

    def test_a_label_merged_with_the_score_is_noticed(self):
        self.assertTrue(wish_scan.beside_score(recognizer([("20200", (1037, 324, 139, 57))]), 200))
        self.assertFalse(wish_scan.beside_score(recognizer([("200", (1098, 345, 34, 24))]), 200))
        self.assertFalse(wish_scan.beside_score(recognizer([("20200", (1037, 324, 139, 57))]), 0))


def look(kind="view", view=VIEW, wish=None, words=(), blocks=()):
    return kind, view, FRAME, None, recognizer(blocks, wish, words)


CLOTHES = "如果有搭配师愿意亲手制作0/1件服装作为展示的话"
ENERGY = "流转之柱中开放了不少幻境，消耗0/150点活跃能量"
JIHUA = "可以试试去素材激化幻境里兑换0/1次"


class SelectionTests(unittest.TestCase):
    def read(self, answers):
        rt = SimpleNamespace(stopped=False, pause=Mock(return_value=True))
        with patch.object(daily, "look", side_effect=answers), \
                patch("time.monotonic", side_effect=itertools.count(0, .5).__next__):
            return wish_scan.read_selected(rt, Z, VIEW, ())

    def test_the_same_description_on_two_frames_a_second_apart(self):
        card, steady, _frame = self.read([look(wish=CLOTHES), look(wish=CLOTHES)])
        self.assertEqual((card.rule.key, card.remaining, steady), ("clothes", 1, True))
        card, steady, _ = self.read([look(wish=CLOTHES), look(wish=JIHUA), look(wish=JIHUA)])
        self.assertEqual(card.rule.key, "jihua")
        # Unsettled and voided frames are waited through.
        card, _, _ = self.read([look("unsettled"), look("invalid"), look(wish=ENERGY), look(wish=ENERGY)])
        self.assertEqual(card.rule.key, "energy")

    def test_two_reads_too_close_or_never_agreeing_read_nothing(self):
        with patch.object(daily, "SETTLE_SECONDS", 1.5):
            card, steady, _ = self.read([look(wish=CLOTHES), look(wish=CLOTHES)] + [look(wish=None)] * 4)
        self.assertIsNone(card)
        self.assertTrue(steady)
        card, steady, _ = self.read([look(wish=w) for w in (CLOTHES, JIHUA, CLOTHES, JIHUA, CLOTHES, JIHUA)])
        self.assertIsNone(card)

    def test_frames_with_other_buttons_do_not_count(self):
        card, steady, _ = self.read([look(wish=CLOTHES, words=[("购买", (600, 300, 60, 30))])] * 6)
        self.assertEqual((card, steady), (None, False))

    def test_any_change_of_the_page_is_told(self):
        cases = {"other": look("other"), "layer": look("layer"), "calendar": look("calendar"),
                 "mixed": look("mixed"), "score": look(view=daily.View(Z, 300, (C, C, C, N, N))),
                 "tab": look(view=daily.View(X, 200, (C, C, N, N, N)))}
        for name, answer in cases.items():
            with self.subTest(name), self.assertRaises(wish_scan.Changed) as caught:
                self.read([look(wish=CLOTHES), answer])
            self.assertIs(caught.exception.frame, FRAME)


class Binding:
    def __init__(self, valid=True):
        self.ok = valid

    def valid(self, rt):
        return self.ok


def fake_tap(frames):
    """pages.tap_on_page over two fixed (frame, recognize) pairs: accept on both, FrameMismatch when it refuses."""
    calls = []

    def tap(rt, title, node, *, override=None, retry=True, exact=False, accept=None, **_):
        calls.append((title, node, override, retry, exact))
        for frame, recognize in frames:
            if not accept(frame, recognize):
                raise pages.FrameMismatch("state", None, frame, recognize)
        return True
    return tap, calls


class TapTests(unittest.TestCase):
    LABEL = wish_scan.Label(100, (572, 342, 76, 39), (545, 325, 135, 75))

    def tap(self, recognize, view=VIEW, binding=True, after=None, inputs=(0, 0)):
        tap, calls = fake_tap([(FRAME, recognize)] * 2)
        rt = SimpleNamespace(stopped=False, log=Mock(), pause=Mock(return_value=True))
        after = after if isinstance(after, list) else [after or look()]
        with patch.object(pages, "tap_on_page", side_effect=tap), \
                patch.object(daily, "read_view", return_value=view), \
                patch.object(daily, "sent_inputs", side_effect=list(inputs)), \
                patch.object(daily, "look", side_effect=after) as looked:
            self.looks = looked
            return wish_scan.tap_label(rt, Z, self.LABEL, VIEW, (), Binding(binding)), calls

    def test_a_label_read_on_both_frames_of_the_unchanged_view_is_tapped(self):
        sent, calls = self.tap(recognizer([("100", (572, 342, 76, 39))]))
        self.assertTrue(sent)
        self.assertEqual(calls, [(daily.TITLE, wish_scan.LABEL, {"roi": [545, 325, 135, 75], "expected": "^100$"},
                                  True, True)])

    def test_a_label_not_read_on_the_unchanged_view_is_not_tapped(self):
        for name, blocks in {"missing": [], "other value": [("200", (572, 342, 76, 39))],
                             "two": [("100", (548, 330, 40, 24)), ("100", (630, 365, 40, 24))]}.items():
            with self.subTest(name):
                self.assertFalse(self.tap(recognizer(blocks))[0])
        self.assertFalse(self.tap(recognizer([("100", (572, 342, 76, 39))]), binding=False)[0])
        words = [("购买", (600, 200, 60, 30))]
        self.assertFalse(self.tap(recognizer([("100", (572, 342, 76, 39))], words=words))[0])

    def test_the_shell_label_is_tapped_by_its_box(self):
        shell = wish_scan.Label(200, (1045, 330, 75, 21), wish_scan.SHELL[Z][200], True)
        self.LABEL = shell
        sent, calls = self.tap(recognizer([("200", (1045, 330, 75, 21))]))
        self.assertTrue(sent)
        self.assertEqual(calls[0][2], {"roi": [960, 299, 190, 53], "expected": "^200$"})
        self.assertFalse(self.tap(recognizer([("200", (1045, 330, 75, 21)), ("200", (980, 299, 40, 20))]))[0])
        self.LABEL = wish_scan.Label(200, (1045, 330, 75, 21), wish_scan.SHELL[Z][200])  # not read as the shell's
        self.assertFalse(self.tap(recognizer([("200", (1045, 330, 75, 21))]))[0])

    def test_a_danger_word_beside_the_label_is_no_target(self):
        blocks = [("100", (572, 342, 76, 39))]
        with patch.object(daily, "daily_word_near", return_value="立即前往"):
            self.assertFalse(self.tap(recognizer(blocks))[0])

    def test_a_changed_page_is_told_nothing_sent(self):
        blocks = [("100", (572, 342, 76, 39))]
        other = daily.View(Z, 300, (C, C, C, N, N))
        with self.assertRaises(wish_scan.Changed):
            self.tap(recognizer(blocks), view=other, after=[look("other"), look()])
        self.assertEqual(self.looks.call_count, 1)  # at once, no waiting on another screen
        # Unsettled and voided frames are waited through to the unchanged view: unread, nothing sent.
        self.assertFalse(self.tap(recognizer(blocks), view=other, after=[look("unsettled"), look("invalid"), look()])[0])
        with self.assertRaises(wish_scan.Changed):
            self.tap(recognizer(blocks), view=other, after=look(view=other))
        with self.assertRaises(pages.FrameMismatch):  # an input went out meanwhile: not "unread"
            self.tap(recognizer(blocks), view=other, inputs=(0, 1))


def card(mode, text):
    return wish_rules.classify(mode, text, 0)


class ScanTests(unittest.TestCase):
    def scan(self, passes, selected, taps, sent=None, steady=None, beside=False):
        """wish_scan.scan with ``passes`` (find_labels answers), ``selected`` (the first description), ``taps`` (the
        description read after each tap)."""
        rt = SimpleNamespace(stopped=False, diagnostic=Mock(), log=Mock(), pause=Mock(return_value=True))
        sent = list(sent) if sent is not None else [True] * len(taps)
        steady = list(steady) if steady is not None else [True] * len(taps)
        reads = [(selected, True, FRAME)] + [(text, ok, FRAME) for text, ok in zip(taps, steady)]
        with patch.object(daily, "look", return_value=look()), \
                patch.object(wish_scan, "buttons", return_value=()), \
                patch.object(wish_scan, "beside_score", return_value=beside), \
                patch.object(wish_scan, "find_labels", side_effect=passes), \
                patch.object(wish_scan, "read_selected", side_effect=reads), \
                patch.object(wish_scan, "tap_label", side_effect=sent) as tap:
            reading = wish_scan.scan(rt, Z, VIEW, Binding())
        return reading, tap, rt

    def test_every_label_is_read_and_the_glowing_one_once_it_reads(self):
        a, b, c = (wish_scan.Label(200, (369, 455, 75, 37), ()), wish_scan.Label(100, (572, 342, 76, 39), ()),
                   wish_scan.Label(200, (777, 388, 67, 34), ()))
        energy, clothes, jihua = card(Z, ENERGY), card(Z, CLOTHES), card(Z, JIHUA)
        reading, tap, rt = self.scan([[b, c], [a, b, c]], energy, [clothes, jihua, energy])
        self.assertEqual([(e.value, e.card.rule.key) for e in reading.entries],
                         [(200, "energy"), (100, "clothes"), (200, "jihua")])
        self.assertEqual((reading.taps, reading.unread), (3, []))
        self.assertEqual([call.args[2] for call in tap.call_args_list], [b, c, a])
        rt.diagnostic.assert_not_called()

    def test_what_stays_unread_is_said(self):
        b, c = wish_scan.Label(100, (572, 342, 76, 39), ()), wish_scan.Label(200, (777, 388, 67, 34), ())
        energy, clothes = card(Z, ENERGY), card(Z, CLOTHES)
        reading, _, _ = self.scan([[b, c], []], energy, [energy], sent=[False, True], beside=True)
        self.assertEqual(reading.taps, 1)
        self.assertEqual(reading.entries[0].value, 200)  # the selected wish's own label
        self.assertEqual(len(reading.unread), 2)
        self.assertIn("要点的时候没读到", reading.unread[0])
        self.assertIn("连成一行", reading.unread[1])
        self.assertEqual(reading.refused, [100])
        reading, _, _ = self.scan([[b, c], []], energy, [clothes, clothes])
        self.assertIn("说明栏没有换", reading.unread[0])
        reading, _, _ = self.scan([[b], []], energy, [None])
        self.assertIn("说明栏读不稳", reading.unread[0])

    def test_the_merged_row_is_unread_only_while_the_shell_label_is_not_found(self):
        b = wish_scan.Label(100, (572, 342, 76, 39), ())
        shell = wish_scan.Label(200, (1045, 330, 75, 21), wish_scan.SHELL[Z][200], True)
        energy, clothes = card(Z, ENERGY), card(Z, CLOTHES)
        reading, _, _ = self.scan([[b], [shell]], energy, [clothes, card(Z, JIHUA)], beside=True)
        self.assertEqual((reading.taps, reading.unread), (2, []))
        reading, _, _ = self.scan([[b, shell], []], energy, [clothes], sent=[True, False], beside=True)
        self.assertEqual(reading.unread, [wish_scan.REFUSED_TEXT.format(200)])  # seen, its tap refused: said once
        reading, _, _ = self.scan([[b], []], energy, [clothes], beside=True)
        self.assertEqual(len(reading.unread), 1)
        self.assertIn("连成一行", reading.unread[0])
        reading, _, _ = self.scan([[b], []], energy, [clothes], beside=False)
        self.assertEqual(reading.unread, [])
        # The reading ended by a changed page still says it.
        with patch.object(wish_scan, "view_now", side_effect=[(FRAME, recognizer()), wish_scan.Changed("换了页签", FRAME)]):
            reading, _, _ = self.scan([], energy, [], beside=True)
        self.assertTrue(any("连成一行" in line for line in reading.unread), reading.unread)

    def test_after_a_selection_tap_only_a_plain_selection_goes_on(self):
        b = wish_scan.Label(100, (572, 342, 76, 39), ())
        with self.assertRaises(wish_scan.WishStop):
            self.scan([[b]], card(Z, ENERGY), [None], steady=[False])
        rt = SimpleNamespace(stopped=False, diagnostic=Mock(), log=Mock(), pause=Mock(return_value=True))
        reads = [(card(Z, ENERGY), True, FRAME), wish_scan.Changed("出现了奖励层", FRAME)]
        with patch.object(daily, "look", return_value=look()), patch.object(wish_scan, "buttons", return_value=()), \
                patch.object(wish_scan, "beside_score", return_value=False), \
                patch.object(wish_scan, "find_labels", return_value=[b]), \
                patch.object(wish_scan, "read_selected", side_effect=reads), \
                patch.object(wish_scan, "tap_label", return_value=True), self.assertRaises(wish_scan.WishStop) as caught:
            wish_scan.scan(rt, Z, VIEW, Binding())
        self.assertIn("出现了奖励层", str(caught.exception))
        self.assertEqual(caught.exception.frames, [FRAME])

    def test_a_page_changed_with_no_tap_waiting_ends_the_reading(self):
        b, c = wish_scan.Label(100, (572, 342, 76, 39), ()), wish_scan.Label(200, (777, 388, 67, 34), ())
        rt = SimpleNamespace(stopped=False, diagnostic=Mock(), log=Mock(), pause=Mock(return_value=True))
        with patch.object(daily, "look", return_value=look()), patch.object(wish_scan, "buttons", return_value=()), \
                patch.object(wish_scan, "beside_score", return_value=False), \
                patch.object(wish_scan, "find_labels", return_value=[b, c]), \
                patch.object(wish_scan, "read_selected", return_value=(card(Z, ENERGY), True, FRAME)), \
                patch.object(wish_scan, "tap_label", side_effect=wish_scan.Changed("换了页签", FRAME)) as tap:
            reading = wish_scan.scan(rt, Z, VIEW, Binding())
        tap.assert_called_once()
        self.assertEqual(reading.unread, ["读的时候页面换了页签，其余的心愿没有读"])
        self.assertEqual(reading.entries[0].card.rule.key, "energy")

    def test_taps_are_capped(self):
        labels = [wish_scan.Label(100, (300 + 60 * i, 342, 40, 24), ()) for i in range(wish_scan.MAX_TAPS + 2)]
        texts = [card(Z, f"拍下{i}/{i + 1}张照片") for i in range(wish_scan.MAX_TAPS)]
        reading, tap, _ = self.scan([labels, []], card(Z, ENERGY), texts)
        self.assertEqual(tap.call_count, wish_scan.MAX_TAPS)
        self.assertEqual(len(reading.unread), 2)

    def test_an_unknown_description_keeps_one_frame(self):
        b = wish_scan.Label(100, (572, 342, 76, 39), ())
        _, _, rt = self.scan([[b], []], card(Z, ENERGY), [card(Z, "一段新的描述")])
        self.assertEqual(rt.diagnostic.call_args.args[0], daily.WISH_UNKNOWN_STAGE)
        self.assertNotIn("一段新的描述", rt.diagnostic.call_args.args[1])

    def test_a_page_changed_before_the_reading_is_no_stop(self):
        rt = SimpleNamespace(stopped=False, diagnostic=Mock())
        rt.pause, rt.log = Mock(return_value=True), Mock()
        with patch.object(daily, "look", return_value=look("other")), \
                patch.object(wish_scan, "read_selected") as read:
            reading = wish_scan.scan(rt, Z, VIEW, Binding())
        self.assertEqual(reading.unread, ["读的时候页面不再是每日灵感，其余的心愿没有读"])
        read.assert_not_called()
        # The first description's frames never settled: stop before any tap.
        with patch.object(daily, "look", return_value=look()), patch.object(wish_scan, "buttons", return_value=()), \
                patch.object(wish_scan, "read_selected", return_value=(None, False, FRAME)), \
                patch.object(wish_scan, "tap_label") as tap:
            reading = wish_scan.scan(rt, Z, VIEW, Binding())
        tap.assert_not_called()
        self.assertEqual(reading.unread, ["页面一直没有稳定，心愿没有读"])


class ReportTests(unittest.TestCase):
    def test_the_plan_names_each_wish_and_the_switches(self):
        reading = wish_scan.Reading(Z, 200, [
            wish_scan.Entry(200, card(Z, ENERGY), selected_first=True), wish_scan.Entry(100, card(Z, CLOTHES)),
            wish_scan.Entry(200, card(Z, JIHUA)), wish_scan.Entry(100, card(Z, "拍下0/1张照片"))],
            ["100 分的标签（要点的时候没读到）"], 3)
        on = {"MaaNikki_Android_ZhaoxiPhoto"}
        text = "\n".join(wish_scan.report(reading, lambda node: node in on))
        self.assertIn("读到 4 个，读的时候点了 3 次", text)
        self.assertIn("· 200 分「消耗活跃能量」，还差 150：幻境任务的注入活跃能量开关 A", text)
        self.assertIn("这个任务看不到它开没开", text)
        self.assertIn("· 100 分「制作服装」，还差 1：安卓还不能做（上游也不做；要花材料，没有维护者批准）", text)
        self.assertIn("· 200 分「素材激化」，还差 1：本任务的素材激化开关（AndroidZhaoxiJihua；激化一份「闪亮泡泡」，10 活跃能量 + 一个纽扣松果或小绵菊），这次关着", text)
        self.assertIn("· 100 分「拍照」，还差 1：本任务的拍照开关 C（AndroidZhaoxiPhoto），这次开着", text)
        self.assertIn("没读到：100 分的标签（要点的时候没读到）", text)
        self.assertIn("积分现在 200；这次开着的开关能做到 300；再打开 A（200 分）、J（200 分），最多到 500", text)
        self.assertIn("安卓还做不了：制作服装（100 分）。", text)
        # The photo switch off: C joins the switches that would help.
        text = "\n".join(wish_scan.report(reading, lambda node: False))
        self.assertIn("这次开着的开关能做到 200；再打开 A（200 分）、J（200 分）、C（100 分），最多到 500", text)

    def test_done_unread_and_forbidden_wishes(self):
        reading = wish_scan.Reading(X, 500, [
            wish_scan.Entry(None, card(X, "前往星海，放置1/1个心仪的摆饰"), selected_first=True),
            wish_scan.Entry(100, card(X, "在聚会频道里聊天0/1次")), wish_scan.Entry(None, None, "说明栏读不稳"),
            wish_scan.Entry(None, card(X, "在星绘图册中为喜欢的作品点赞0/1次"))])
        text = "\n".join(wish_scan.report(reading, lambda node: True))
        self.assertIn("· 约 200 分（标签没读到，按上游的规则）「放置摆饰」，已完成", text)
        self.assertIn("「聚会聊天」，还差 1：安卓不做（聊天，我们的规则不许）", text)
        self.assertIn("说明栏读不稳", text)
        self.assertIn("本任务的点赞开关 D（AndroidXinghaiLike），这次开着", text)
        self.assertIn("积分现在 500；这次开着的开关能做到 500", text)
        reading.score = None
        self.assertIn("没有算能到多少分", wish_scan.report(reading, lambda node: True)[-1])

    def test_a_refused_label_of_the_glowing_selected_wish_is_named(self):
        unread = ["200 分的标签（要点的时候没读到）", "积分旁边一个心愿的分值标签和积分连成一行，读不出"]  # no strict match
        reading = wish_scan.Reading(X, 300, [wish_scan.Entry(None, card(X, "前往星海，放置0/1个心仪的摆饰"),
                                                             selected_first=True)], list(unread), 2, [200])
        text = "\n".join(wish_scan.report(reading, lambda node: False))
        self.assertIn("约 200 分（标签没读到，按上游的规则）「放置摆饰」", text)
        self.assertIn("200 分的标签（要点的时候没读到；多半就是一开始选中、标签发光的那个「放置摆饰」）", text)
        self.assertEqual(reading.unread, unread)  # the reading itself is not changed
        for other in (wish_scan.Reading(X, 300, [wish_scan.Entry(None, card(X, "前往星海，放置0/1个心仪的摆饰"),
                                                                 selected_first=True)], list(unread), 2, [300]),
                      wish_scan.Reading(X, 300, [wish_scan.Entry(200, card(X, "前往星海，放置0/1个心仪的摆饰"),
                                                                 selected_first=True)], list(unread), 2, [200])):
            self.assertNotIn("多半", "\n".join(wish_scan.report(other, lambda node: False)))


PHOTO_Z = "拍下0/1张照片"
PHOTO_X = "用相机拍下0/1张你的存在"
LIKE = "在星绘图册中为喜欢的作品点赞0/1次"
PLACE = "前往星海，放置0/1个心仪的摆饰"
FRAGMENT_PHOTO = "和星愿碎片拍0/1张照片"


def entries(mode, *texts):
    return [wish_scan.Entry(200, card(mode, text)) for text in texts]


class WantedTests(unittest.TestCase):
    """wish_scan.wanted: whether the photo (C) / like (D) switch, when on, acts (orchestrator 12-10)."""

    def test_an_unfinished_wish_it_fulfils_acts(self):
        for mode, code, text, label in ((Z, "C", PHOTO_Z, "拍照"), (X, "C", PHOTO_X, "拍照"), (X, "D", LIKE, "星绘图册点赞")):
            with self.subTest(code=code, mode=mode):
                reading = wish_scan.Reading(mode, 100, entries(mode, ENERGY if mode == Z else PLACE, text))
                act, line = wish_scan.wanted(reading, code)
                self.assertTrue(act)
                self.assertIn(f"今天有需要{wish_scan.ACTS[code][0]}的心愿（「{label}」），开关开着", line)
                reading.unread.append("100 分的标签（要点的时候没读到）")  # a wish read asking for it wins
                self.assertTrue(wish_scan.wanted(reading, code)[0])
        # Progress not read is no finished wish.
        reading = wish_scan.Reading(X, 100, entries(X, "在星绘图册中为喜欢的作品点赞"))
        self.assertTrue(wish_scan.wanted(reading, "D")[0])

    def test_every_wish_read_and_none_asking_skips(self):
        reading = wish_scan.Reading(X, 100, entries(X, PLACE, LIKE, FRAGMENT_PHOTO, "在聚会频道里聊天0/1次"))
        self.assertEqual(wish_scan.wanted(reading, "C"), (False, "星海拾光：今天没有需要拍照的心愿，没有拍。"))
        reading = wish_scan.Reading(X, 100, entries(X, PLACE, FRAGMENT_PHOTO))
        self.assertEqual(wish_scan.wanted(reading, "D"), (False, "星海拾光：今天没有需要点赞的心愿，没有点赞。"))
        # Group photos at a place (a route upstream) are not the plain photo either.
        reading = wish_scan.Reading(X, 100, entries(X, "在星愿瓶旁合影0/1次", "和星芒之翼合影0/1次"))
        self.assertFalse(wish_scan.wanted(reading, "C")[0])
        # A wish read and not classified, finished, asks for nothing; nothing read at all (every wish ticked) neither.
        reading = wish_scan.Reading(Z, 500, [wish_scan.Entry(None, card(Z, "完全不认识的心愿1/1"), selected_first=True)])
        self.assertFalse(wish_scan.wanted(reading, "C")[0])
        self.assertFalse(wish_scan.wanted(wish_scan.Reading(Z, 500), "C")[0])

    def test_a_finished_wish_it_fulfils_skips(self):
        reading = wish_scan.Reading(Z, 300, entries(Z, ENERGY, "拍下1/1张照片"), ["积分旁边一个心愿的分值标签和积分连成一行，读不出"])
        self.assertEqual(wish_scan.wanted(reading, "C"), (False, "朝夕心愿：今天需要拍照的心愿已经完成，没有拍。"))

    def test_a_wish_not_read_acts_as_before_and_says_why(self):
        shell = "积分旁边一个心愿的分值标签和积分连成一行，读不出"
        cases = (
            (wish_scan.Reading(Z, 200, entries(Z, ENERGY, JIHUA), [shell]), shell),
            (wish_scan.Reading(X, 100, [wish_scan.Entry(None, None, "说明栏读不稳", True)] + entries(X, PLACE)),
             "一开始选中的心愿说明栏没读到"),
            (wish_scan.Reading(X, 100, entries(X, PLACE, "完全不认识的心愿0/1")), "一个心愿认不出是哪一种"),
        )
        for reading, why in cases:
            for code in ("C", "D"):
                with self.subTest(why=why, code=code):
                    act, line = wish_scan.wanted(reading, code)
                    self.assertTrue(act)
                    self.assertIn(f"有心愿没读到（{why}），不知道它要不要{wish_scan.ACTS[code][0]}；开关开着，照常", line)


class MatchTests(unittest.TestCase):
    """wish_scan.matched: the first selected wish owns the one refused label only under the strict match."""

    def reading(self, first=None, others=None, unread=None, refused=(200,)):
        first = wish_scan.Entry(None, card(X, PLACE), selected_first=True) if first is None else first
        others = [wish_scan.Entry(300, card(X, "把星愿碎片投递0/1次")), wish_scan.Entry(100, card(X, "在聚会频道里聊天0/1次"))] \
            if others is None else others
        unread = [wish_scan.REFUSED_TEXT.format(value) for value in refused] if unread is None else unread
        return wish_scan.Reading(X, 300, [first] + others, unread, 4, list(refused))

    def test_the_strict_match_reads_the_page_whole(self):
        reading = self.reading()
        self.assertIs(wish_scan.matched(reading), reading.entries[0])
        self.assertEqual(wish_scan.wanted(reading, "C"), (False, "星海拾光：今天没有需要拍照的心愿，没有拍。"))
        self.assertFalse(wish_scan.wanted(reading, "D")[0])
        text = "\n".join(wish_scan.report(reading, lambda node: True))
        self.assertIn("· 200 分（分值按位置和上游规则对上）「放置摆饰」，还差 1", text)
        self.assertNotIn("没读到", text)
        self.assertEqual(reading.unread, [wish_scan.REFUSED_TEXT.format(200)])  # the reading itself is not changed

    def test_any_other_count_or_value_stays_unread(self):
        shell = "积分旁边一个心愿的分值标签和积分连成一行，读不出"
        cases = {
            "two refused labels": self.reading(refused=(200, 200)),
            "two refused labels, one said": self.reading(unread=[wish_scan.REFUSED_TEXT.format(200)], refused=(200, 300)),
            "another unread item": self.reading(unread=[wish_scan.REFUSED_TEXT.format(200), shell]),
            "the value differs": self.reading(refused=(300,)),
            "a second wish without its label": self.reading(others=[
                wish_scan.Entry(None, card(X, "把星愿碎片投递0/1次")), wish_scan.Entry(100, card(X, "在聊天"))]),
            "the unlabelled wish is not the selected one": self.reading(
                first=wish_scan.Entry(200, card(X, PLACE), selected_first=True),
                others=[wish_scan.Entry(None, card(X, FRAGMENT_PHOTO))]),  # upstream's 200 too
            "the selected wish's text not read": self.reading(
                first=wish_scan.Entry(None, None, "说明栏读不稳", True)),
            "the selected wish not classified": self.reading(
                first=wish_scan.Entry(None, card(X, "完全不认识的心愿0/1"), selected_first=True)),
            "the selected wish finished": self.reading(
                first=wish_scan.Entry(None, card(X, "前往星海，放置1/1个心仪的摆饰"), selected_first=True)),
        }
        for name, reading in cases.items():
            with self.subTest(name):
                self.assertIsNone(wish_scan.matched(reading))
                if name != "the selected wish finished":  # a finished, read page needs nothing either way
                    self.assertTrue(wish_scan.wanted(reading, "C")[0])
                self.assertNotIn("分值按位置", "\n".join(wish_scan.report(reading, lambda node: True)))


class CollectTests(unittest.TestCase):
    def run_collect(self, mode, switches, reading=None):
        records = Mock(keys=Mock(return_value=set()), load=Mock(return_value={"pending": {}}), binding=Binding())
        order = []
        rt = SimpleNamespace(stopped=False, log=Mock(side_effect=lambda text: order.append(("log", text))))
        view = daily.View(mode, 0, (N,) * 5)

        def mark(name, value=True):
            return Mock(side_effect=lambda *a, **k: order.append((name,)) or value)
        reading = reading or wish_scan.Reading(mode, 0)
        with patch.object(daily, "to_hud", return_value=True), patch.object(daily, "reconcile"), \
                patch.object(daily, "open_record", return_value=records), \
                patch.object(daily, "open_page", mark("open")), patch.object(daily, "open_tab", return_value=True), \
                patch.object(daily, "settle", mark("settle", (view, FRAME))), \
                patch.object(wish_scan, "scan", mark("scan", reading)), \
                patch.object(wish_scan, "report", return_value=["PLAN"]), \
                patch.object(daily, "photo_first", mark("photo")), patch.object(daily, "like_first", mark("like")), \
                patch.object(daily, "back_home", mark("back")), \
                patch("android.options.switch_on", side_effect=lambda rt_, node: node in switches):
            self.assertTrue(daily.collect(rt, mode))
        return [step[0] if step[0] != "log" else step[1] for step in order]

    def test_switches_off_one_visit_reads_then_claims(self):
        steps = self.run_collect(X, set())
        self.assertEqual(steps[:4], ["open", "settle", "scan", "PLAN"])
        self.assertEqual(steps.count("open"), 1)
        self.assertNotIn("photo", steps)
        self.assertEqual(steps[-1], "back")

    def test_a_switch_on_reads_first_then_acts_when_a_wish_asks(self):
        like = "MaaNikki_Android_XinghaiLike"
        photo = "MaaNikki_Android_XinghaiPhoto"
        asks = wish_scan.Reading(X, 0, entries(X, LIKE))
        steps = self.run_collect(X, {like}, asks)
        self.assertEqual(steps[:6], ["open", "settle", "scan", "PLAN", wish_scan.wanted(asks, "D")[1], "back"])
        self.assertEqual(steps[6:9], ["like", "open", "settle"])
        steps = self.run_collect(Z, {like}, wish_scan.Reading(Z, 0, entries(Z, PHOTO_Z)))  # 星海拾光's switch
        self.assertEqual(steps.count("open"), 1)
        self.assertFalse([step for step in steps if "需要" in step or "没读到" in step])  # no decision line either
        # Both switches on, only the like asked for: the photo is skipped, both say why.
        steps = self.run_collect(X, {like, photo}, asks)
        self.assertEqual(steps[4:8], ["星海拾光：今天没有需要拍照的心愿，没有拍。", wish_scan.wanted(asks, "D")[1],
                                      "back", "like"])
        self.assertNotIn("photo", steps)
        steps = self.run_collect(X, {like, photo}, wish_scan.Reading(X, 0, entries(X, PHOTO_X)))
        self.assertIn("photo", steps)
        self.assertNotIn("like", steps)

    def test_no_wish_asking_one_visit_and_the_reason(self):
        steps = self.run_collect(X, {"MaaNikki_Android_XinghaiLike", "MaaNikki_Android_XinghaiPhoto"},
                                 wish_scan.Reading(X, 0, entries(X, PLACE)))
        self.assertEqual(steps.count("open"), 1)
        self.assertEqual(steps[4:6], ["星海拾光：今天没有需要拍照的心愿，没有拍。", "星海拾光：今天没有需要点赞的心愿，没有点赞。"])
        for step in ("back", "photo", "like"):
            self.assertEqual(steps.count(step), 1 if step == "back" else 0, steps)

    def test_a_wish_not_read_acts_as_before(self):
        steps = self.run_collect(Z, {"MaaNikki_Android_ZhaoxiPhoto"},
                                 wish_scan.Reading(Z, 0, entries(Z, ENERGY), ["积分旁边一个心愿的分值标签和积分连成一行，读不出"]))
        self.assertEqual(steps[5:9], ["back", "photo", "open", "settle"])
        self.assertIn("有心愿没读到", steps[4])



class RunTests(unittest.TestCase):
    """daily.run after a WishStop: the page's own guarded way back (back_home), then the failure (rule 2)."""

    def run_task(self, back):
        rt = SimpleNamespace(stopped=False, log=Mock(), diagnostic=Mock())
        stop = wish_scan.WishStop("点了以后出现了奖励层", [FRAME])
        with patch.object(daily, "collect", side_effect=stop), patch.object(daily, "back_home", back), \
                patch("android.device.android_user_stop", return_value=False):
            self.assertFalse(daily.run(rt, Z))
        return rt

    def test_a_wish_stop_goes_back_by_the_page_back_arrows(self):
        back = Mock(return_value=True)
        rt = self.run_task(back)
        back.assert_called_once()
        self.assertIn("点了以后出现了奖励层，本项未完成", rt.log.call_args_list[-1].args[0])
        back = Mock(side_effect=daily.Stop("回去的时候画面不对", [FRAME]))
        rt = self.run_task(back)
        self.assertIn("没能安全地回到大世界", rt.log.call_args_list[-1].args[0])

    def test_other_stops_do_not_go_back(self):
        rt = SimpleNamespace(stopped=False, log=Mock(), diagnostic=Mock())
        with patch.object(daily, "collect", side_effect=daily.Stop("领取停下", [FRAME])), \
                patch.object(daily, "back_home") as back, patch("android.device.android_user_stop", return_value=False):
            self.assertFalse(daily.run(rt, Z))
        back.assert_not_called()


if __name__ == "__main__":
    unittest.main()
