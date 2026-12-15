"""Offline tests of the Android probe (scripts/android/probe.py): the guarded page tap (titles, nodes, survey targets,
back arrows, labels, redeem) and the tab and label guards (秘境, 共鸣商店, crown, lookbook, 快速挑战).
python/python.exe -B scripts/test_android_probe_pagetap.py

No device, adb or game: the controller is a fake that records what the probe would send. Split from
test_android_probe.py (refactor lead 125); the fakes, the probe loaded by path and the guarded-tap mixin
these files share are in android_test_support/probe_fakes.py.
"""
from __future__ import annotations

import sys
import importlib.util
import re
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

if str(Path(__file__).resolve().parent) not in sys.path:  # android_test_support beside this file, also under -I
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from android_test_support.probe_fakes import (DIG_ENTRY, MODAL_X, SECRET, FakeFrame, GuardedTapCase,  # noqa: E402
                                              probe)


TASK_TAB = [20, 310, 100, 30]  # 旅行任务 on the 奇迹之旅 page
# The survey targets' boxes on the saved frames (redeem.py, dig.py): the gear, the 其他 tab, the 兑换码 row's label and
# its 使用 (the section header 「兑换码」 58 px above), the 兑换奖励 modal's ✕, the menu's 「美鸭梨挖掘」 entry.
GEAR, OTHER_TAB = [610, 645, 46, 46], [82, 600, 55, 32]
ROW_LABEL, ROW_USE, ROW_HEADER = [289, 571, 77, 33], [949, 569, 79, 34], [289, 513, 77, 33]

REALM_CANCEL_BOX, REALM_CONFIRM_BOX = [440, 520, 120, 40], [720, 520, 120, 40]
REALM_LABEL_BOX = [700, 640, 110, 30]


class PageTapTests(GuardedTapCase, unittest.TestCase):
    """pagetap: titles, nodes, survey targets, back arrows, labels and the redeem targets on both frames."""

    # -- pagetap

    def test_pagetap_refuses_a_title_that_differs_on_the_confirming_frame(self):
        for name, fresh in (("same prefix, other title", self.page(title="奇迹之旅 8/300")),
                            ("another page", self.page(title="其他页面")),
                            ("the HUD", self.hud())):
            with self.subTest(name):
                self.out = self.root / name
                status = self.pagetap([self.page(title="奇迹之旅 7/300"), fresh], ["--back"])
                self.assertEqual(status, probe.STATUS_REFUSED)
                self.assertEqual(self.clicks(), [])
                self.assertEqual((self.record["refused_at"], self.record["title_match"]), ("confirm", [True, False]))
                self.assert_no_ocr_text("7/300", "8/300", "其他页面")

    def test_pagetap_text_takes_only_survey_labels_on_their_pages(self):
        for title, label in (("奇迹之旅", "领取"), ("商城", "旅行任务"), ("奇迹之旅", "一键领取")):
            with self.subTest(label=label), self.assertRaises(probe.ProbeError):
                probe.PageTap(title, False, label)
        for label, titles in probe.SURVEY_LABELS.items():
            if label != probe.RESONANCE_LABEL:  # the orchestrator's one exception (2026-12-10), its own test
                self.assertIsNone(re.search(self.pages.FORBIDDEN_WORDS, label), label)
            if label not in probe.EXCHANGE_LABELS:  # the 共鸣商店 page's survey labels: their own test
                self.assertIsNone(re.search("领取|购买|兑换|充值|抽|补签|一键", label), label)
            for title in titles:
                probe.PageTap(title, False, label)
        with self.assertRaises(probe.ProbeError):
            probe.PageTap("美鸭梨挖掘", False, None, node="MaaNikki_Android_MenuMail")  # only on 美鸭梨

    def test_paradise_entry_is_read_alone_in_the_corner(self):
        label = ("乐园构想", [61, 637, 109, 36])  # where the 3.0 page shows it
        below = ("UID:123456789", [4, 700, 90, 14])  # where the page shows the UID: never read
        icon = ("22", [15, 644, 28, 28])  # the ⇌ icon as OCR reads it
        frames = [self.page(blocks=[label, below, icon]), self.page(blocks=[label, below])]
        status = self.pagetap(frames, ["--text", "乐园构想"])
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 61 + 54, 637 + 17, 0)])
        for frame in frames:  # no read, the forbidden-word guard's included, reaches the corner's UID row (y >= 692)
            self.assertEqual(len(frame.rois), 3)  # the corner's read and the guard's two regions
            for x, y, w, h in frame.rois:
                self.assertFalse(x < probe.UID_CORNER_X and y + h > 692, [x, y, w, h])
        self.assert_no_ocr_text("123456789")
        for word, refused in (("删除", True), (None, False)):  # the guard really runs (frame.word: at [900,600])
            with self.subTest(word=word):
                self.out = self.root / f"guard-{word}"
                near = ("乐园构想", [880, 590, 109, 36])  # pretend the label sits by the word, inside the read
                with mock.patch("probe_taps.PARADISE_READ", [800, 560, 300, 140]), \
                        mock.patch("probe_taps.PARADISE_PLACE", [800, 560, 300, 140]), \
                        mock.patch("probe_taps.PARADISE_ICON", [0, 0, 1, 1]):
                    status = self.pagetap([self.page(blocks=[near], word=word), self.page(blocks=[near], word=word)],
                                          ["--text", "乐园构想"])
                self.assertEqual(status == 0, not refused, self.stderr)
        uid = ("UID:123456789", [4, 664, 90, 14])  # UID-like digits inside the read (the real UID row is below it)
        cases = {
            "a UID in the corner": ([label, uid], [label], "decide"),
            "another label in the corner": ([label, (SECRET, [170, 640, 80, 24])], [label], "decide"),
            "the label read twice": ([label, ("乐园构想", [140, 655, 100, 30])], [label], "decide"),
            "three characters at the icon": ([label, ("123", [15, 644, 28, 28])], [label], "decide"),
            "the icon read beyond its place": ([label, ("22", [90, 650, 28, 28])], [label], "decide"),
            "two icon blocks": ([label, ("2", [8, 644, 14, 28]), ("2", [50, 650, 14, 28])], [label], "decide"),
            "outside upstream's place": ([("乐园构想", [10, 617, 92, 24])], [label], "decide"),
            "gone on the confirming frame": ([label], [], "confirm"),
            "a UID on the confirming frame": ([label], [label, uid], "confirm"),
        }
        for name, (first, second, stage) in cases.items():
            with self.subTest(name):
                self.out = self.root / name
                status = self.pagetap([self.page(blocks=first), self.page(blocks=second)], ["--text", "乐园构想"])
                self.assert_refused(status, stage)
                self.assert_no_ocr_text("123456789", "UID")
                if "UID" in name or "another label" in name or "icon" in name and "two" not in name:
                    self.assertIn("text other than the 乐园构想 label", self.record["outcome"])
        for title in ("奇迹之旅 7/300", "乐园构想"):  # only on the page titled exactly 奇迹之旅
            with self.subTest(title=title):
                self.out = self.root / title
                status = self.pagetap([self.page(title=title, blocks=[label]), self.page(title=title, blocks=[label])],
                                      ["--text", "乐园构想"], title="奇迹之旅")
                self.assert_refused(status, "decide")
        with self.assertRaises(probe.ProbeError):
            probe.PageTap("奇迹之旅", False, "乐园构想", roi=[0, 600, 300, 120])
        with self.assertRaises(probe.ProbeError):
            probe.PageTap("美鸭梨", False, "乐园构想")

    def test_paradise_label_counts_raw_reads_below_the_threshold(self):
        from types import SimpleNamespace
        a = probe._android().actions
        hit = SimpleNamespace(text="乐园构想", box=[61, 637, 109, 36])

        def recognize(raw):
            return lambda node, override=None: SimpleNamespace(
                hit=True, box=hit.box, best_result=hit, filtered_results=[hit], all_results=[hit, *raw])
        self.assertEqual(probe.paradise_label(recognize([]))[0], hit.box)
        faint_label = lambda node, override=None: SimpleNamespace(  # noqa: E731 - the label only below the threshold
            hit=False, box=None, best_result=None, filtered_results=[], all_results=[hit])
        self.assertIsNone(probe.paradise_label(faint_label)[0])
        faint_uid = SimpleNamespace(text="UID:123456789", box=[2, 672, 88, 12], score=.2)
        box, why = probe.paradise_label(recognize([faint_uid]))
        self.assertIsNone(box)
        self.assertNotIn("1234", why)
        self.assertEqual(probe.paradise_label(lambda node, override=None: None)[0], None)
        self.assertEqual(a.EXPOSED_TEXT, probe.SURVEY_OCR_BASE)

    def test_pagetap_refuses_a_label_that_is_not_unique_on_the_whole_frame(self):
        twice = [("旅行任务", TASK_TAB), ("旅行 任务", [900, 300, 90, 30]), (SECRET, [100, 100, 80, 30])]
        for name, extra in (("whole frame", []), ("roi around one", ["--roi", "0,280,200,80"])):
            with self.subTest(name):
                self.out = self.root / name
                status = self.pagetap([self.page(blocks=twice), self.page(blocks=twice)], ["--text", "旅行任务", *extra])
                self.assertEqual(status, probe.STATUS_REFUSED)
                self.assertEqual(self.clicks(), [])
                self.assertEqual(self.record["refused_at"], "decide")
                self.assertIn("2 times", self.record["outcome"])
                self.assert_no_ocr_text()

    def test_pagetap_refuses_a_label_outside_the_roi(self):
        blocks = [("旅行任务", TASK_TAB)]
        status = self.pagetap([self.page(blocks=blocks), self.page(blocks=blocks)],
                              ["--text", "旅行任务", "--roi", "600,0,600,400"])
        self.assertEqual(status, probe.STATUS_REFUSED)
        self.assertIn("outside --roi", self.record["outcome"])

    def test_pagetap_refuses_a_label_that_moved_beyond_the_tolerance(self):
        first = self.page(blocks=[("旅行任务", TASK_TAB)])
        moved = self.page(blocks=[("旅行任务", [TASK_TAB[0] + self.actions.CONFIRM_TOLERANCE + 2, *TASK_TAB[1:]])])
        status = self.pagetap([first, moved], ["--text", "旅行任务"])
        self.assertEqual(status, probe.STATUS_REFUSED)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.record["refused_at"], "confirm")
        self.assertIn("moved", self.record["outcome"])

    def test_pagetap_taps_the_unique_label_and_never_reads_the_uid_corner(self):
        blocks = [("旅行任务", TASK_TAB), (SECRET, [100, 100, 80, 30])]
        frames = [self.page(title="奇迹之旅 7/300", blocks=blocks), self.page(title="奇迹之旅 7/300", blocks=blocks)]
        status = self.pagetap(frames, ["--text", "旅行任务"])
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", TASK_TAB[0] + 49, TASK_TAB[1] + 14, 0)])
        for frame in frames:
            self.assertTrue(frame.rois)
            for x, y, w, h in frame.rois:
                self.assertFalse(x < probe.UID_CORNER_X and y + h > probe.UID_CORNER_Y + 1, (x, y, w, h))
        self.assertEqual(self.record["args"], {"title": "奇迹之旅", "back": False, "text": "旅行任务", "roi": None})
        self.assert_no_ocr_text("7/300")

    def test_pagetap_node_on_its_exact_page(self):
        box = [480, 610, 60, 60]
        menu = {"MaaNikki_Android_MenuMail": box}
        status = self.pagetap([self.page(title="美鸭梨", nodes=menu), self.page(title="美鸭梨", nodes=menu)],
                              ["--node", "MaaNikki_Android_MenuMail"], title="美鸭梨")
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 480 + 29, 610 + 29, 0)])
        self.out = self.root / "prefix"
        status = self.pagetap([self.page(title="美鸭梨挖掘", nodes=menu), self.page(title="美鸭梨挖掘", nodes=menu)],
                              ["--node", "MaaNikki_Android_MenuMail"], title="美鸭梨")
        self.assertEqual((status, self.record["refused_at"]), (probe.STATUS_REFUSED, "decide"))

    # -- the 兑换码 and 美鸭梨挖掘 survey targets

    def survey_targets(self):
        """Each new SURVEY_NODES target as (node, title, make, box): ``make(**kwargs)`` a frame of its screen as the
        task code taps it there (saved-frame boxes, redeem.py and dig.py)."""
        m = probe._android()
        redeem, dig = m.redeem, m.dig
        image = [270, 80, 100, 30]  # 「基础设置」

        def row(**kwargs):
            rows = {redeem.ROW_USE: [("使用", ROW_USE)], redeem.ROW_LABEL: [("兑换码", ROW_HEADER), ("兑换码", ROW_LABEL)]}
            return self.page(title="设置", rows={**rows, **kwargs.pop("rows", {})}, **kwargs)
        return (
            (redeem.MENU_SETTINGS, "美鸭梨", lambda **kw: self.page(title="美鸭梨", nodes={redeem.MENU_SETTINGS: GEAR}, **kw),
             GEAR),
            (redeem.OTHER_TAB, "设置", lambda **kw: self.page(
                title="设置", nodes={redeem.OTHER_TAB: OTHER_TAB, redeem.IMAGE_CONTENT: image, **kw.pop("nodes", {})},
                **kw), OTHER_TAB),
            (redeem.ROW_USE, "设置", row, ROW_USE),
            (m.actions.MODAL_CLOSE, "兑换奖励", lambda **kw: self.modal(**kw), MODAL_X),
            (dig.MENU_DIG, "美鸭梨", lambda **kw: self.page(title="美鸭梨", nodes={dig.MENU_DIG: DIG_ENTRY}, **kw),
             DIG_ENTRY),
        )

    def modal(self, **kwargs):
        nodes = {self.actions.MODAL_CLOSE: MODAL_X, **kwargs.pop("nodes", {})}
        return FakeFrame(self.actions.Screen("modal", {"close": list(MODAL_X)}, title="兑换奖励"), nodes=nodes, **kwargs)

    def node_tap(self, frames, node, title, name):
        self.out = self.root / name
        return self.pagetap(frames, ["--node", node], title=title)

    def test_pagetap_nodes_are_the_tasks_own_each_only_on_its_screen(self):
        m = probe._android()
        redeem, dig = m.redeem, m.dig
        self.assertEqual(probe.SURVEY_NODES, {
            "MaaNikki_Android_MenuMail": "美鸭梨", redeem.MENU_SETTINGS: redeem.MENU, redeem.OTHER_TAB: redeem.SETTINGS,
            redeem.ROW_USE: redeem.SETTINGS, m.actions.MODAL_CLOSE: redeem.MODAL, dig.MENU_DIG: dig.MENU,
            probe.DIG_HARVEST_ALL: dig.DIG, probe.CROWN_SUMMIT_TAB: "奇迹之冠", probe.CROWN_AWARD_ICON: "奇迹之冠",
            probe.LOOKBOOK_LIKE: "星绘图册"})
        self.assertEqual(probe.SURVEY_MODALS, {m.actions.MODAL_CLOSE})
        titles = ("美鸭梨", "设置", "兑换奖励", "美鸭梨挖掘", "设置 其他", "奇迹之旅")
        for node, title in probe.SURVEY_NODES.items():
            probe.PageTap(title, False, None, node=node)
            for other in titles:
                if other != title:
                    with self.subTest(node=node, title=other), self.assertRaises(probe.ProbeError):
                        probe.PageTap(other, False, None, node=node)
        never = (redeem.USE, redeem.FIELD, redeem.CLEAR, redeem.PLACEHOLDER, redeem.BANNER, redeem.ROW_LABEL,
                 redeem.IMAGE_CONTENT, dig.QUEUE_HEADER, dig.QUEUE_COUNT, dig.DIG_WORDS, dig.HARVEST_LIKE,
                 m.actions.BACK_ARROW, m.actions.QUIT_CANCEL, probe.DIG_GATHER_CONFIRM, probe.DIG_AGAIN)
        for node in never:
            for title in titles:
                with self.subTest(node=node, title=title), self.assertRaises(probe.ProbeError):
                    probe.PageTap(title, False, None, node=node)
        help_text = probe.build_parser()._subparsers._group_actions[0].choices["pagetap"].format_help()
        for node in probe.SURVEY_NODES:
            self.assertIn(node, re.sub(r"\s", "", help_text))

    def test_pagetap_survey_targets_tap_on_their_screen(self):
        for node, title, make, (x, y, w, h) in self.survey_targets():
            with self.subTest(node):
                status = self.node_tap([make(), make()], node, title, node)
                self.assertEqual(status, 0, self.stderr)
                self.assertEqual(self.clicks(), [("click", x + (w - 1) // 2, y + (h - 1) // 2, 0)])
                self.assertEqual((self.record["args"]["node"], self.record["guard"]), (node, [None, None]))

    def test_pagetap_survey_targets_refused_on_another_screen(self):
        wrong = {"美鸭梨": "美鸭梨挖掘", "设置": "设置 控制"}
        for node, title, make, box in self.survey_targets():
            if title in wrong:
                other = self.page(title=wrong[title], nodes={node: box})
            else:  # the modal's close mark on a page titled like the modal
                other = self.page(title=title, nodes={node: box})
            for stage, frames in (("decide", [other, make()]), ("confirm", [make(), other])):
                with self.subTest(node=node, stage=stage):
                    self.assert_refused(self.node_tap(frames, node, title, f"{node}-{stage}"), stage)
                    self.assertFalse(self.record["title_match"][-1])
                    self.assert_no_ocr_text(wrong.get(title, title) if title in wrong else "控制")

    def test_pagetap_survey_targets_refused_by_a_forbidden_word_on_either_frame(self):
        for node, title, make, _box in self.survey_targets():
            for stage in ("decide", "confirm"):
                frames = [make(word=f"{SECRET}删除") if stage == "decide" else make(),
                          make(word=f"{SECRET}删除") if stage == "confirm" else make()]
                with self.subTest(node=node, stage=stage):
                    self.assert_refused(self.node_tap(frames, node, title, f"{node}-{stage}"), stage, "删除")
                    self.assert_no_ocr_text()

    def test_settings_back_arrow_only_from_the_other_tab(self):
        redeem = probe._android().redeem

        def other(title="设置", **kw):
            return self.page(title=title, nodes={redeem.ROW_LABEL: ROW_LABEL, **kw.pop("nodes", {})}, **kw)
        self.assertEqual(self.pagetap([other(), other()], ["--back"], title="设置"), 0, self.stderr)
        for name, bad in (("图像 tab", self.page(title="设置", nodes={redeem.IMAGE_CONTENT: [270, 80, 100, 30]})),
                          ("title with more", other(title="设置 控制")),
                          ("title not exactly", other(title="设 置"))):
            for stage, frames in (("decide", [bad, other()]), ("confirm", [other(), bad])):
                with self.subTest(case=name, stage=stage):
                    self.out = self.root / f"{name}-{stage}"
                    self.assert_refused(self.pagetap(frames, ["--back"], title="设置"), stage)

    def test_a_shop_like_back_arrow_needs_the_shop_price_check_on_the_observed_title(self):
        m = probe._android()
        shop = __import__("android.shop", fromlist=["shop"])
        arrow = {m.actions.BACK_ARROW: [37, 22, 40, 40]}

        def shop_page(title="美鸭梨商城", prices=(), **kw):
            return self.page(title=title, nodes=arrow, rows={shop.PRICE_GUARD: list(prices)}, **kw)
        price = [("100", [170, 86, 40, 20])]  # Codex sync review round 2: this price bands the arrow at (56,41)
        for given, title in (("美鸭梨", "美鸭梨商城"), ("美鸭梨商城", "美鸭梨商城"), ("商域", "商域")):
            for stage in ("decide", "confirm"):
                frames = [shop_page(title, price if stage == "decide" else ()),
                          shop_page(title, price if stage == "confirm" else ())]
                with self.subTest(given=given, title=title, stage=stage):
                    self.out = self.root / f"{given}-{title}-{stage}"
                    self.assert_refused(self.pagetap(frames, ["--back"], title=given), stage, probe.SHOP_GUARD)
                    self.assert_no_ocr_text("100")
        self.out = self.root / "unread"
        status = self.pagetap([shop_page(failed={shop.PRICE_GUARD}), shop_page()], ["--back"], title="美鸭梨")
        self.assert_refused(status, "decide", probe.SHOP_GUARD)
        self.out = self.root / "clear"
        self.assertEqual(self.pagetap([shop_page(), shop_page()], ["--back"], title="美鸭梨"), 0, self.stderr)

    def test_a_forbidden_word_is_judged_on_its_real_box_on_each_frame(self):
        """The shared guard unpatched: pages._forbidden_near over the 「全部恢复默认」 line read on each frame."""
        m = probe._android()
        redeem, real = m.redeem, self.real_guards[1]
        targets = {node: (title, make) for node, title, make, _box in self.survey_targets()}
        title, row = targets[redeem.ROW_USE]
        below = ROW_USE[1] + ROW_USE[3]
        clear = {m.pages.FORBIDDEN: [("全部恢复默认", [905, below + 45, 160, 30])]}  # 45 px below: outside the margin
        near = {m.pages.FORBIDDEN: [("全部恢复默认", [905, below + 30, 160, 30])]}  # 30 px below: inside it
        with mock.patch.object(m.pages, "_forbidden_near", side_effect=real):
            self.assertEqual(self.node_tap([row(rows=clear), row(rows=clear)], redeem.ROW_USE, title, "clear"), 0,
                             self.stderr)
            for stage, frames in (("decide", [row(rows=near), row(rows=clear)]),
                                  ("confirm", [row(rows=clear), row(rows=near)])):
                with self.subTest(stage=stage):
                    self.assert_refused(self.node_tap(frames, redeem.ROW_USE, title, f"near-{stage}"), stage,
                                        "恢复默认")
                    self.assert_no_ocr_text("全部恢复默认")

    def test_redeem_targets_take_the_tasks_page_state_on_both_frames(self):
        m = probe._android()
        redeem = m.redeem
        targets = {node: (title, make) for node, title, make, _box in self.survey_targets()}
        title, tab = targets[redeem.OTHER_TAB]
        on_other = {redeem.ROW_LABEL: ROW_LABEL}
        for name, bad in (("no image header", tab(nodes={redeem.IMAGE_CONTENT: None})),
                          ("already on 其他", tab(nodes=on_other)),
                          ("title not exactly 设置", self.page(title="设 置", nodes={  # redeem.settings_page
                              redeem.OTHER_TAB: OTHER_TAB, redeem.IMAGE_CONTENT: [270, 80, 100, 30]}))):
            for stage, frames in (("decide", [bad, tab()]), ("confirm", [tab(), bad])):
                with self.subTest(target="tab", case=name, stage=stage):
                    status = self.node_tap(frames, redeem.OTHER_TAB, title, f"tab-{name}-{stage}")
                    self.assert_refused(status, stage)
        title, row = targets[redeem.ROW_USE]
        faded = {redeem.ROW_LABEL: [("兑换码", ROW_HEADER)]}  # the row label cut by the fade: only the header reads
        for name, bad in (("faded row", row(rows=faded)),
                          ("two buttons", row(rows={redeem.ROW_USE: [("使用", ROW_USE), ("使用", [949, 300, 79, 34])]})),
                          ("no row label", row(rows={redeem.ROW_LABEL: []}))):
            for stage, frames in (("decide", [bad, row()]), ("confirm", [row(), bad])):
                with self.subTest(target="row", case=name, stage=stage):
                    status = self.node_tap(frames, redeem.ROW_USE, title, f"row-{name}-{stage}")
                    self.assertEqual(status, probe.STATUS_REFUSED, self.stderr)
                    self.assertEqual((self.clicks(), self.record["refused_at"]), ([], stage))
        title, modal = targets[m.actions.MODAL_CLOSE]
        banner = np.zeros((720, 1280, 3), np.uint8)
        x, y, w, h = redeem.BANNER_BAND
        pink = cv2.cvtColor(np.uint8([[[165, 100, 220]]]), cv2.COLOR_HSV2BGR)[0, 0]
        banner[y:y + h, x:x + w] = pink
        self.assertFalse(redeem.quiet(banner))
        def close_at(box):
            return FakeFrame(self.actions.Screen("modal", {"close": box}, title="兑换奖励"),
                             nodes={m.actions.MODAL_CLOSE: box})
        elsewhere = close_at([1100, 115, 36, 36])  # another popup's close mark, the modal's title still read behind it
        # The confirming box within the tolerance of the deciding one, which is itself just within the modal's ✕.
        edge, beyond = (close_at([MODAL_X[0] + d, *MODAL_X[1:]]) for d in (8, 16))
        for stage, frames in (("decide", [elsewhere, elsewhere]), ("confirm", [edge, beyond])):
            with self.subTest(target="close elsewhere", stage=stage):
                status = self.node_tap(frames, m.actions.MODAL_CLOSE, title, f"close-elsewhere-{stage}")
                self.assertEqual((status, self.clicks()), (probe.STATUS_REFUSED, []))
                self.assertEqual(self.record["refused_at"], stage)
        for stage, frames in (("decide", [modal(image=banner), modal()]), ("confirm", [modal(), modal(image=banner)])):
            with self.subTest(target="close", stage=stage):
                status = self.node_tap(frames, m.actions.MODAL_CLOSE, title, f"close-{stage}")
                self.assert_refused(status, stage)
                self.assertIn("banner", self.record["outcome"])

    def test_find_label_reads_a_bottom_row_whole_and_counts_a_block_once(self):
        bottom = [314, 655, 127, 27]  # a row right of the corner, crossing its top row
        frame = self.page(blocks=[("甄选礼包", bottom), ("旅行任务", [500, 300, 90, 30])])
        self.assertEqual(probe.find_label(frame, "甄选礼包"), (bottom, None))
        self.assertEqual(probe.find_label(frame, "旅行任务"), ([500, 300, 90, 30], None))  # read in both regions
        self.assertEqual(len(frame.rois), 4)

    def test_pagetap_back_arrow_is_compared_on_both_frames(self):
        status = self.pagetap([self.page(), self.page(back=(37, 40, 40, 40))], ["--back"])
        self.assertEqual(status, probe.STATUS_REFUSED)
        self.assertIn("moved", self.record["outcome"])
        self.out = self.root / "ok"
        self.assertEqual(self.pagetap([self.page(), self.page(back=(39, 23, 40, 40))], ["--back"]), 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 39 + 19, 23 + 19, 0)])  # the confirming frame's box

    def test_ocr_rects_leave_out_the_uid_corner(self):
        self.assertEqual(probe.ocr_rects(), [[0, 0, 1280, 661], [260, 0, 1020, 720]])
        self.assertEqual(probe.ocr_rects([1000, 600, 280, 120]), [[1000, 600, 280, 120]])
        self.assertEqual(probe.ocr_rects([0, 0, 300, 100]), [[0, 0, 300, 100]])
        self.assertEqual(probe.ocr_rects([0, 600, 400, 120]), [[0, 600, 400, 61], [260, 600, 140, 120]])
        with self.assertRaises(probe.ProbeError):
            probe.ocr_rects([0, 680, 200, 40])  # wholly inside the corner

    def test_guard_label_names_the_word_never_the_line(self):
        self.assertIsNone(probe.guard_label(None))
        self.assertEqual(probe.guard_label(f"{SECRET}删除"), "删除")
        self.assertEqual(probe.guard_label(f"解锁{SECRET}颂歌"), "解锁.*颂歌")
        self.assertEqual(probe.guard_label("危险按钮"), "unnamed")
        for guard in self.real_guards:  # what the agent's guards return when their OCR could not run
            self.assertEqual(probe.guard_label(guard(lambda *_args: None, [1, 2, 3, 4])), "unchecked")


class TabGuardTests(GuardedTapCase, unittest.TestCase):
    """The tab and label guards: 秘境, 共鸣商店, crown, lookbook like, 快速挑战."""

    def realm_page(self, title="祝福闪光幻境", label=REALM_LABEL_BOX, blocks=(), **kw):
        own = [("快速挑战", label)] if label else []
        return self.page(title=title, blocks=[*own, ("活跃能量", [1000, 30, 120, 30]), *blocks], **kw)

    def test_realm_labels_refused_on_either_frame(self):
        right = [830, 640, 110, 30]  # 20 px right of the label
        self.run_refusals(self.realm_page, lambda frames, name: self.realm_pagetap(frames, name), {
            "开始挑战 near": (dict(blocks=[("开始挑战", right)]), ("guard", probe.REALM_GUARD)),
            # Codex p8-probe-r1, 1: a merged row over the label, a spaced word
            "merged 快速挑战 挑战": (dict(blocks=[("快速挑战 挑战", [700, 640, 160, 30])]), ("guard", probe.REALM_GUARD)),
            # the same merged text read in the label's own place: only the exact label there is its own
            "merged row in the label's place": (dict(blocks=[("快速挑战挑战", [701, 641, 112, 29])]),
                                               ("guard", probe.REALM_GUARD)),
            "spaced 确 认 near": (dict(blocks=[("确 认", right)]), "a dialog's button"),
            "spaced 开始 挑战 near": (dict(blocks=[("开始 挑战", right)]), ("guard", probe.REALM_GUARD)),
            "补充能量 near": (dict(blocks=[("补充能量", right)]), ("guard", probe.REALM_GUARD)),
            # the 3.0 calendar's refill timer is no control, but only as the whole row
            "恢复 with more text": (dict(blocks=[("10:49:12后全部恢复体力", right)]), ("guard", probe.REALM_GUARD)),
            # Codex p8-probe-r1, 2 and 4
            "nothing read but the label's own crop": (dict(blocks=(), label=None), "label is not read"),
            "the label by the UID corner": (dict(label=[262, 668, 110, 30]), {"decide": "UID corner", "confirm": "moved"}),
            "a dialog open (取消 and 确认)": (dict(blocks=[("取消", [440, 400, 120, 40]), ("确认", [720, 400, 120, 40])]),
                                          "a dialog's button"),
            "a 确定 alone": (dict(blocks=[("确定", [440, 400, 120, 40])]), "a dialog's button"),
            "a prefixed page": (dict(title="祝福闪光幻境商城"), {"decide": "not the page with that title",
                                                              "confirm": "not the same page"}),
            "reward layer": (dict(nodes={probe._android().reward_layer.LAYER_TITLE: [500, 140, 280, 90]}), "reward layer"),
        }, ("开始挑战", "确认", "补充", "取消", "确定"))

    def realm_pagetap(self, frames, name):
        self.out = self.root / f"realm-{name}"
        return self.pagetap(frames, ["--text", "快速挑战"], title="祝福闪光幻境")

    def test_realm_label_refused_when_the_whole_frame_read_is_empty(self):
        # the label found, the guard's own read empty (a failed inference reads as a miss): refused
        frame = self.realm_page()
        actions = self.actions
        calls = {"n": 0}
        original = frame.__call__

        class Empty(FakeFrame):
            def __call__(self, node, override=None):
                if node == actions.EXPOSED_TEXT:
                    calls["n"] += 1
                    if calls["n"] > len(probe.ocr_rects()):  # find_label's reads pass, the guard's are empty
                        from types import SimpleNamespace
                        return SimpleNamespace(hit=False, box=None, filtered_results=[], best_result=None)
                return original(node, override)
        empty = Empty(frame.screen, blocks=frame.blocks)
        self.assert_refused(self.realm_pagetap([empty, self.realm_page()], "empty"), "decide")
        self.assertIn("read nothing", self.record["outcome"])

    def test_realm_labels_are_guarded_by_the_realm_words(self):
        label = [700, 640, 110, 30]
        for name, blocks, guard in (
                ("clear", [], None),
                ("开始挑战 near", [("开始挑战", [830, 640, 110, 30])], probe.REALM_GUARD),  # 20 px right of it
                ("确认挑战 near", [("确认挑战", [700, 690, 100, 24])], probe.REALM_GUARD),
                ("开始挑战 far", [("开始挑战", [300, 640, 110, 30])], None),
                ("the refill timer right above (game 3.0 calendar)", [("10:49:12后全部恢复", [700, 607, 204, 27])], None)):
            with self.subTest(case=name):
                self.out = self.root / f"realm-label-{name}"
                frame = self.page(title="祝福闪光幻境", blocks=[("快速挑战", label), *blocks])
                status = self.pagetap([frame, frame], ["--text", "快速挑战"], title="祝福闪光幻境")
                if guard is None:
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", 700 + 54, 640 + 14, 0)])
                else:
                    self.assert_refused(status, "decide", guard)
                self.assert_no_ocr_text("开始挑战", "确认")  # the label itself is the command's argument
        with self.assertRaises(probe.ProbeError):
            probe.PageTap("幻境挑战", False, "快速挑战")  # only on 祝福闪光幻境
        self.assertEqual(probe.REALM_LABELS, {label for label, titles in probe.SURVEY_LABELS.items()
                                              if any("幻境" in t for t in titles) or label == "幻境挑战"})

    def test_difficulty_tab_and_paradise_tab_are_danger_checked_on_their_exact_page(self):
        # lead 25: 普通 on 祝福闪光幻境 (risk 314's frames) and 乐园纪事 on 乐园构想 (its claims tab); the 构想契约 tab
        # beside it is a paid offer (「立即获得」 at ~[201,437], a price)
        normal, chronicle = [878, 335, 52, 26], [24, 291, 85, 28]
        for name, title, label, box, blocks, page, outcome in (
                ("普通 clear", "祝福闪光幻境", "普通", normal, [("困难", [1032, 335, 52, 26])], None, "tap"),
                ("普通 with 开始挑战 near", "祝福闪光幻境", "普通", normal, [("开始挑战", [878, 380, 110, 30])], None,
                 probe.REALM_GUARD),
                ("普通 on a prefixed page", "祝福闪光幻境", "普通", normal, [], "祝福闪光幻境商城", "title"),
                ("普通 with a dialog open", "祝福闪光幻境", "普通", normal, [("取消", [440, 400, 120, 40])], None, "dialog"),
                ("乐园纪事 clear", "乐园构想", "乐园纪事", chronicle,
                 [("构想契约", [26, 183, 83, 24]), ("构想百货", [25, 403, 85, 29]), ("立即获得", [201, 437, 120, 30]),
                  ("680", [300, 500, 60, 30])], None, "tap"),
                ("乐园纪事 with 立即获得 near", "乐园构想", "乐园纪事", chronicle, [("立即获得", [120, 291, 100, 28])],
                 None, probe.REALM_GUARD),
                ("乐园纪事 with 领取 near", "乐园构想", "乐园纪事", chronicle, [("一键领取", [24, 330, 100, 28])], None,
                 probe.REALM_GUARD),
                ("乐园纪事 with 购买等级 near", "乐园构想", "乐园纪事", chronicle, [("购买等级", [130, 300, 100, 28])], None,
                 probe.REALM_GUARD),
                ("乐园纪事 on a prefixed page", "乐园构想", "乐园纪事", chronicle, [], "乐园构想商城", "title"),
                ("乐园纪事 with a 确认 open", "乐园构想", "乐园纪事", chronicle, [("确认", [720, 400, 120, 40])], None,
                 "dialog"),
                ("乐园纪事 under a reward layer", "乐园构想", "乐园纪事", chronicle, [], None, "layer")):
            with self.subTest(case=name):
                self.out = self.root / f"tabs-{name}"
                nodes = {probe._android().reward_layer.LAYER_TITLE: [500, 140, 280, 90]} if outcome == "layer" else {}
                frame = self.page(title=page or title, blocks=[(label, box), *blocks], nodes=nodes)
                status = self.pagetap([frame, frame], ["--text", label], title=title)
                if outcome == "tap":
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", box[0] + (box[2] - 1) // 2, box[1] + (box[3] - 1) // 2, 0)])
                elif outcome in ("title", "dialog", "layer"):
                    self.assert_refused(status, "decide")
                    self.assertIn({"title": "not the page with that title", "dialog": "a dialog's button",
                                   "layer": "reward layer"}[outcome], self.record["outcome"])
                else:
                    self.assert_refused(status, "decide", outcome)
                self.assert_no_ocr_text("立即获得", "开始挑战", "领取", "购买", "680")
        for label, wrong in (("普通", "幻境挑战"), ("乐园纪事", "奇迹之旅"), ("乐园纪事", "乐园")):
            with self.subTest(label=label, title=wrong), self.assertRaises(probe.ProbeError):
                probe.PageTap(wrong, False, label)
        self.assertEqual(probe.DANGER_CHECKED, probe.REALM_LABELS | {"乐园纪事"} | probe.CROWN_LABELS)

    def test_resonance_shop_label_only_under_the_narrow_exception(self):
        # lead 52 (the orchestrator, 2026-12-10): 共鸣 stays a forbidden word except the 商城 page's left-column row that
        # reads exactly 共鸣商店 and is the tapped label itself; the gacha's 共鸣 anywhere near still refuses
        m = probe._android()
        forbidden = m.pages.FORBIDDEN
        label = [20, 386, 85, 26]
        guard = mock.patch.object(m.pages, "_forbidden_near", side_effect=self.real_guards[1])
        guard.start()
        self.addCleanup(guard.stop)
        for name, box, rows, page, outcome in (
                ("clear", label, [("共鸣商店", label)], None, "tap"),
                ("the label's own row read a few px off", label, [("共鸣商店", [22, 388, 84, 25])], None, "tap"),
                ("another 共鸣 row near", label, [("共鸣商店", label), ("共鸣", [20, 430, 60, 24])], None, "guard"),
                ("a 共鸣 row in the label's place but merged", label, [("共鸣商店 SHOP", label)], None, "guard"),
                ("a second 共鸣商店 row near, not the label", label,
                 [("共鸣商店", label), ("共鸣商店", [20, 420, 85, 26])], None, "guard"),
                ("another forbidden word near", label, [("共鸣商店", label), ("购买", [110, 386, 60, 26])], None,
                 "guard"),
                ("the label right of the rail", [60, 386, 85, 26], [("共鸣商店", [60, 386, 85, 26])], None, "rail"),
                ("the label below the tap zone", [20, 630, 85, 26], [("共鸣商店", [20, 630, 85, 26])], None, "zone"),
                ("a prefixed page", label, [("共鸣商店", label)], "商城共鸣", "title"),
                ("another page", label, [("共鸣商店", label)], "共鸣", "title")):
            with self.subTest(case=name):
                self.out = self.root / f"resonance-{name}"
                frame = self.page(title=page or "商城", blocks=[("共鸣商店", box), ("甄选礼包", [20, 295, 85, 26])],
                                  rows={forbidden: rows})
                status = self.pagetap([frame, frame], ["--text", "共鸣商店"], title="商城")
                if outcome == "tap":
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", box[0] + (box[2] - 1) // 2,
                                                      box[1] + (box[3] - 1) // 2, 0)])
                elif outcome == "guard":
                    self.assert_refused(status, "decide")
                    self.assertIn("forbidden word", self.record["outcome"])
                    self.assertEqual(self.clicks(), [])
                else:
                    self.assert_refused(status, "decide")
                    self.assertIn({"rail": "left column (x 0-130)", "zone": "tap zone",
                                   "title": "not the page with that title"}[outcome], self.record["outcome"])
                    self.assertEqual(self.clicks(), [])
        for wrong in ("美鸭梨", "奇迹之旅", "共鸣"):
            with self.subTest(title=wrong), self.assertRaises(probe.ProbeError):
                probe.PageTap(wrong, False, "共鸣商店")
        self.assertNotIn("共鸣商店", probe.DANGER_CHECKED)

    def test_resonance_shop_page_labels_only_with_the_tab_selected_and_no_surge_row_near(self):
        import numpy as np
        m = probe._android()
        rail = [8, 386, 100, 26]
        quiet = [150, 110, 120, 28]

        def frame(box, label, *, selected=True, extra=(), title="商城"):
            image = np.full((720, 1280, 3), 20, np.uint8)
            if selected:
                image[rail[1]:rail[1] + rail[3], rail[0]:rail[0] + rail[2]] = (60, 150, 210)  # gold (a selected 3.0 tab)
            return self.page(title=title, blocks=[(label, box), ("共鸣商店", rail), *extra],
                             rows={m.shop.RESONANCE_TAB: [("共鸣商店", rail)]}, image=image)
        for name, label, box, kwargs, outcome in (
                ("tab clear", "静谧水滴兑换", quiet, {"extra": [("澎湃浪花兑换", [150, 200, 120, 28])]}, "tap"),
                ("tab with the surge tab touching", "静谧水滴兑换", quiet,
                 {"extra": [("澎湃浪花兑换", [150, 145, 120, 28])]}, "SURGE"),
                ("tab not selected", "静谧水滴兑换", quiet, {"selected": False}, "selected tab"),
                ("tab on a prefixed page", "静谧水滴兑换", quiet, {"title": "商城活动"}, "not the page with that title"),
                ("tab out of place", "静谧水滴兑换", [600, 110, 120, 28], {}, "where the page shows it"),
                ("tab with a dialog open", "静谧水滴兑换", quiet, {"extra": [("确认", [700, 520, 80, 30])]},
                 "a dialog's button")):
            with self.subTest(case=name):
                self.out = self.root / f"exchange-{name}"
                shown = frame(box, label, **kwargs)
                status = self.pagetap([shown, shown], ["--text", label], title="商城")
                if outcome == "tap":
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", box[0] + (box[2] - 1) // 2,
                                                      box[1] + (box[3] - 1) // 2, 0)])
                elif outcome == "SURGE":
                    self.assert_refused(status, "decide", "SURGE")
                else:
                    self.assert_refused(status, "decide")
                    self.assertIn(outcome, self.record["outcome"])
        self.assertNotIn("澎湃浪花兑换", probe.SURVEY_LABELS)
        for card in ("启示水晶", "共鸣水晶"):
            with self.assertRaises(probe.ProbeError):
                probe.PageTap("商城", False, card)

    def test_crown_labels_lead_to_the_awards_list_reading_only(self):
        # lead 43: the 巅峰赛 survey. 奇迹之冠 on the menu (saved menu frames: [461,349,85,22]); the crown pages were never
        # seen on the phone, so their places here are upstream's PC ones. 开始挑战, 晶石兑换, 领取奖励 near a label refuse,
        # and so does a 速报 row anywhere (the 巅峰赛速报 layer: the survey stops there).
        menu, match, summit, award = [461, 349, 85, 22], [230, 410, 200, 30], [600, 20, 70, 28], [60, 580, 80, 24]
        match_point = (match[0] + (match[2] - 1) // 2, match[1] - probe.CROWN_MATCH_RISE)

        def centre(box):
            return box[0] + (box[2] - 1) // 2, box[1] + (box[3] - 1) // 2
        for name, title, page, label, box, blocks, outcome in (
                ("menu entry clear", "美鸭梨", "美鸭梨", "奇迹之冠", menu,
                 [("搭配势力", [338, 348, 86, 23]), ("美鸭梨挖掘", [572, 349, 104, 22]), ("共鸣", [114, 346, 47, 27])],
                 centre(menu)),
                ("menu entry on the dig page", "美鸭梨", "美鸭梨挖掘", "奇迹之冠", menu, [], "title"),
                ("menu entry with 前往 near", "美鸭梨", "美鸭梨", "奇迹之冠", menu, [("前往", [461, 380, 60, 24])],
                 probe.REALM_GUARD),
                ("match arena above its label", "奇迹之冠", "奇迹之冠", "奇迹之冠搭配赛", match,
                 [("奇迹之冠争锋赛", [880, 240, 200, 30])], match_point),
                ("match with 开始挑战 by the point above", "奇迹之冠", "奇迹之冠", "奇迹之冠搭配赛", match,
                 [("开始挑战", [match_point[0] + 20, match_point[1] - 10, 110, 30])], probe.REALM_GUARD),
                ("match on a page not titled 奇迹之冠", "奇迹之冠", "活动大厅", "奇迹之冠搭配赛", match, [], "title"),
                ("summit tab clear", "奇迹之冠", "奇迹之冠搭配赛", "巅峰赛", summit, [("搭配赛", [480, 20, 70, 28])],
                 centre(summit)),
                ("summit tab with 开始挑战 near", "奇迹之冠", "奇迹之冠搭配赛", "巅峰赛", summit,
                 [("开始挑战", [600, 60, 110, 30])], probe.REALM_GUARD),
                ("awards clear", "奇迹之冠", "奇迹之冠巅峰赛", "赛事嘉奖", award, [("晶石兑换", [60, 480, 80, 24])],
                 centre(award)),
                ("awards with 晶石兑换 near", "奇迹之冠", "奇迹之冠巅峰赛", "赛事嘉奖", award,
                 [("晶石兑换", [60, 545, 80, 24])], probe.REALM_GUARD),
                ("awards with 领取奖励 near", "奇迹之冠", "奇迹之冠巅峰赛", "赛事嘉奖", award,
                 [("领取奖励", [150, 580, 100, 30])], probe.REALM_GUARD),
                ("awards under the 速报 layer", "奇迹之冠", "奇迹之冠巅峰赛", "赛事嘉奖", award,
                 [("巅峰赛速报", [560, 170, 160, 40])], "report"),
                ("summit tab with a dialog open", "奇迹之冠", "奇迹之冠搭配赛", "巅峰赛", summit,
                 [("确认", [720, 400, 120, 40])], "dialog"),
                ("awards under a reward layer", "奇迹之冠", "奇迹之冠巅峰赛", "赛事嘉奖", award, [], "layer")):
            with self.subTest(case=name):
                self.out = self.root / f"crown-{name}"
                nodes = {probe._android().reward_layer.LAYER_TITLE: [500, 140, 280, 90]} if outcome == "layer" else {}
                frame = self.page(title=page, blocks=[(label, box), *blocks], nodes=nodes)
                status = self.pagetap([frame, frame], ["--text", label], title=title)
                if isinstance(outcome, tuple):
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", *outcome, 0)])
                elif outcome in ("title", "dialog", "layer", "report"):
                    self.assert_refused(status, "decide")
                    self.assertIn({"title": "not the page with that title", "dialog": "a dialog's button",
                                   "layer": "reward layer", "report": "速报"}[outcome], self.record["outcome"])
                else:
                    self.assert_refused(status, "decide", outcome)
                self.assert_no_ocr_text("开始挑战", "晶石兑换", "领取奖励", "巅峰赛速报", "前往")
        for label, wrong in (("奇迹之冠", "奇想日历"), ("巅峰赛", "奇想日历"), ("赛事嘉奖", "美鸭梨"),
                             ("奇迹之冠搭配赛", "美鸭梨")):
            with self.subTest(label=label, title=wrong), self.assertRaises(probe.ProbeError):
                probe.PageTap(wrong, False, label)
        self.assertEqual(probe.CROWN_LABELS, {"奇迹之冠", "奇迹之冠搭配赛", "巅峰赛", "赛事嘉奖"})
        self.assertLessEqual(probe.CROWN_LABELS, probe.DANGER_CHECKED)

    def test_crown_icon_targets_fitted_on_the_device(self):
        # 12-08 19:16-19:19: the 巅峰赛 tab is a crown icon in the 搭配赛 page's left column, the 赛事嘉奖 button the gift
        # icon above its caption, 29 px under the 晶石兑换 caption (the guard goes around the icon's centre)
        tab, icon, caption, exchange = [29, 444, 60, 60], [1187, 581, 40, 40], [1157, 632, 97, 28], [1160, 523, 96, 29]
        page = ("奇迹之冠", "西西亚·奇迹之冠巅峰赛", [216, 78, 313, 29])
        for name, node, box, blocks, title, outcome in (
                ("summit tab clear", probe.CROWN_SUMMIT_TAB, tab, [("搭配赛", [890, 600, 60, 20])], "奇迹之冠", (58, 473)),
                ("summit tab with 开始挑战 near", probe.CROWN_SUMMIT_TAB, tab, [("开始挑战", [95, 470, 110, 30])],
                 "奇迹之冠", probe.REALM_GUARD),
                ("summit tab under 速报", probe.CROWN_SUMMIT_TAB, tab, [("巅峰赛速报", [560, 170, 160, 40])], "奇迹之冠",
                 "速报"),
                ("summit tab on another page", probe.CROWN_SUMMIT_TAB, tab, [], "奇迹之冠商城", "title"),
                ("award icon clear", probe.CROWN_AWARD_ICON, icon, [("赛事嘉奖", caption), ("晶石兑换", exchange)],
                 "奇迹之冠", (1206, 600)),
                ("award icon without its caption", probe.CROWN_AWARD_ICON, icon, [("晶石兑换", exchange)], "奇迹之冠",
                 "caption"),
                ("award icon with the caption elsewhere", probe.CROWN_AWARD_ICON, icon,
                 [("赛事嘉奖", [1157, 690, 97, 28])], "奇迹之冠", "caption"),
                ("award icon with 晶石兑换 by its centre", probe.CROWN_AWARD_ICON, icon,
                 [("赛事嘉奖", caption), ("晶石兑换", [1160, 545, 96, 29])], "奇迹之冠", probe.REALM_GUARD),
                ("award icon with a dialog open", probe.CROWN_AWARD_ICON, icon,
                 [("赛事嘉奖", caption), ("确认", [720, 400, 120, 40])], "奇迹之冠", "dialog")):
            with self.subTest(case=name):
                self.out = self.root / f"crown-node-{name}"
                frame = self.page(title=title, blocks=[(page[1], page[2]), *blocks], nodes={node: box})
                status = self.pagetap([frame, frame], ["--node", node], title="奇迹之冠")
                if isinstance(outcome, tuple):
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", *outcome, 0)])
                elif outcome in ("title", "caption", "dialog", "速报"):
                    self.assert_refused(status, "decide")
                    self.assertIn({"title": "not the page with that title", "caption": "caption",
                                   "dialog": "a dialog's button", "速报": "速报"}[outcome], self.record["outcome"])
                else:
                    self.assert_refused(status, "decide", outcome)
                self.assert_no_ocr_text("开始挑战", "晶石兑换", "巅峰赛速报")

    def test_lookbook_like_only_on_the_unliked_first_thumb_with_the_numbers_alike(self):
        # D (orchestrator 12-10): the task's rule (lookbook.view_refusal): 星绘图册 as it opens (首页推荐 and 绘色橱窗
        # gold), 「剩余投票次数」 (any N: a tripwire) and the card's count read once each, the first card's thumb not liked
        # yet (made-up veiled glyph) and not red, the same numbers on both frames
        # loaded by path: the Windows CI's embedded Python does not put scripts/ on sys.path
        spec = importlib.util.spec_from_file_location("test_android_lookbook",
                                                      Path(__file__).with_name("test_android_lookbook.py"))
        helpers = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helpers)
        red_thumb, veiled = helpers.red_thumb, helpers.veiled
        from android import lookbook
        like = probe.LOOKBOOK_LIKE
        thumb = [463, 134, 32, 30]
        votes, count = ("剩余投票次数：52", [1000, 20, 200, 30]), ("131", [425, 139, 30, 20])

        def image(tabs=tuple(lookbook.TABS), veil=.65, red=False):
            pixels = red_thumb(veiled("light", 1.0)) if red else veiled("light", veil)
            for name in tabs:
                x, y, w, h = {**lookbook.TABS, **lookbook.OTHER_TABS}[name]
                pixels[y:y + h, x:x + w] = (40, 180, 230)  # gold
            return pixels

        def page(blocks=(votes, count), img=None, box=thumb, title="星绘图册"):
            return self.page(title=title, blocks=list(blocks), nodes={like: box},
                             image=image() if img is None else img)
        zero = ("剩余投票次数：0", votes[1])
        for name, frames, stage, outcome in (
                ("clear", [page(), page()], None, (478, 148)),
                ("no votes left is no bar", [page(blocks=(zero, count))] * 2, None, (478, 148)),
                ("not exactly 星绘图册", [page(title="星绘图册 首页推荐")] * 2, "decide", "not the page with that title"),
                ("流光相簿 selected", [page(img=image(tabs=(*lookbook.TABS, "流光相簿")))] * 2, "decide", "页签"),
                ("绘色橱窗 not selected", [page(img=image(tabs=("首页推荐",)))] * 2, "decide", "页签"),
                ("no veiled thumb", [page(img=image(veil=1.0))] * 2, "decide", "拇指"),
                ("an opaque thumb", [page(img=image(veil=.3))] * 2, "decide", "拇指"),
                ("a red thumb", [page(img=image(red=True))] * 2, "decide", "已经点过赞"),
                ("the node elsewhere", [page(box=[467, 134, 32, 30])] * 2, "decide", "not the first card's"),
                ("votes read twice", [page(blocks=(votes, ("剩余投票次数：52", [1000, 60, 200, 30]), count))] * 2,
                 "decide", "剩余投票次数"),
                ("no votes", [page(blocks=(count,))] * 2, "decide", "剩余投票次数"),
                ("no count", [page(blocks=(votes,))] * 2, "decide", "点赞数"),
                ("two counts", [page(blocks=(votes, count, ("12", [410, 150, 20, 10])))] * 2, "decide", "点赞数"),
                ("a dialog", [page(blocks=(votes, count, ("确认", [720, 400, 120, 40])))] * 2, "decide", "对话框"),
                ("votes changed", [page(), page(blocks=(("剩余投票次数：51", votes[1]), count))], "confirm", "differ"),
                ("count changed", [page(), page(blocks=(votes, ("132", count[1])))], "confirm", "differ"),
                ("thumb changed", [page(), page(img=image(veil=1.0))], "confirm", "拇指")):
            with self.subTest(case=name):
                self.out = self.root / f"like-{name}"
                status = self.pagetap(frames, ["--node", like], title="星绘图册")
                if isinstance(outcome, tuple):
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", *outcome, 0)])
                    self.assertEqual(len(self.record["like"]), 2)
                else:
                    self.assert_refused(status, stage)
                    self.assertIn(outcome, self.record["outcome"])

    def test_quick_challenge_passes_only_its_own_cost_label(self):
        # Device slot 1 (12-05): 快速挑战 at [706,648,129,34], 「收取奖励消耗：40」 at [805,603,196,27] above and right of it;
        # the maintainer allowed one look behind 快速挑战 (21:45). Only that one row, at that place, exactly so, passes.
        label, cost = [706, 648, 129, 34], [805, 603, 196, 27]
        moved = [cost[0] + 20, cost[1], cost[2], cost[3]]
        below = [cost[0], cost[1] + 90, cost[2], cost[3]]  # a second cost row under the button, inside the margin
        for name, target, blocks, guard in (
                ("its own cost label", "快速挑战", [("收取奖励消耗：40", cost)], None),
                ("an ASCII colon", "快速挑战", [("收取奖励消耗:40", cost)], None),
                ("the cost label and 开始挑战", "快速挑战", [("收取奖励消耗：40", cost), ("开始挑战", [850, 650, 110, 30])],
                 probe.REALM_GUARD),
                ("two cost rows", "快速挑战", [("收取奖励消耗：40", cost), ("收取奖励消耗：40", below)], probe.REALM_GUARD),
                # a second cost label anywhere else on the frame: a layout never seen, nothing is passed
                ("a second cost row far away", "快速挑战", [("收取奖励消耗：40", cost), ("收取奖励消耗：40", [100, 300, 196, 27])],
                 probe.REALM_GUARD),
                ("more text in the row", "快速挑战", [("收取奖励消耗：40钻石", cost)], probe.REALM_GUARD),
                ("the text split from its digits", "快速挑战", [("收取奖励消耗：", [805, 603, 160, 27]),
                                                         ("40", [968, 603, 30, 27])], probe.REALM_GUARD),
                ("four digits", "快速挑战", [("收取奖励消耗：4000", cost)], probe.REALM_GUARD),
                ("the row 20 px right", "快速挑战", [("收取奖励消耗：40", moved)], probe.REALM_GUARD),
                ("a row much wider", "快速挑战", [("收取奖励消耗：40", [805, 603, 260, 27])], probe.REALM_GUARD),
                ("another label (困难)", "困难", [("收取奖励消耗：40", cost)], probe.REALM_GUARD)):
            with self.subTest(case=name):
                self.out = self.root / f"realm-cost-{name}"
                frame = self.page(title="祝福闪光幻境", blocks=[(target, label), *blocks])
                status = self.pagetap([frame, frame], ["--text", target], title="祝福闪光幻境")
                if guard is None:
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", 770, 664, 0)])
                else:
                    self.assert_refused(status, "decide", guard)
                self.assert_no_ocr_text("收取奖励消耗")
        self.assertTrue(probe.cost_row_at(("收取奖励消耗：40", cost, [cost]), label))
        self.assertFalse(probe.cost_row_at(("收取奖励消耗：40", cost, [cost, moved]), label))  # every box counts


if __name__ == "__main__":
    unittest.main()
