"""Offline tests of the Android probe (scripts/android/probe.py): the guarded layer tap (sign-in, detail, 秘境 dialogs,
crown list, reward layer) and the dig guards (entry, 一键收获, dig-confirm).
python/python.exe -B scripts/test_android_probe_layertap.py

No device, adb or game: the controller is a fake that records what the probe would send. Split from
test_android_probe.py (refactor lead 125); the fakes, the probe loaded by path and the guarded-tap mixin
these files share are in android_test_support/probe_fakes.py.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

if str(Path(__file__).resolve().parent) not in sys.path:  # android_test_support beside this file, also under -I
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from android_test_support.probe_fakes import (DIG_ENTRY, DUCK, SECRET, FakeFrame, GuardedTapCase, probe)  # noqa: E402


# The dig page with finished digs (p7 survey frames): 「一键收获」's label as OCR reads it (「键收获」), the 挖掘 button's
# label. The choice modal (never seen on Android): 确认收获 left of 再次挖掘 on one row, as on PC.
HARVEST_LABEL, DIG_BUTTON = [1166, 661, 83, 35], [797, 639, 73, 39]
CHOICE_CONFIRM, CHOICE_AGAIN = [437, 557, 132, 40], [708, 559, 132, 38]  # device slot 1, 2026-12-05 21:46
CHOICE_TITLE = ("挖掘产出", [568, 165, 138, 40])


class LayerTapTests(GuardedTapCase, unittest.TestCase):
    """layertap: sign-in, detail close, 秘境 cancel/overflow, the crown list close, the reward layer."""

    # -- the daily sign-in screen (lead 32, 2026-12-07: one frame, game 3.0, 05:00:05)

    SIGNIN_ROW = ("点击领取今日奖励", [568, 571, 142, 23])
    SIGNIN_GRAPHIC = ("NNN", [730, 158, 100, 131])  # the large graphic's glyphs as OCR read them

    def signin_frame(self, kind="unknown", blocks=None, nodes=None, **kw):
        """The sign-in screen as the device frame read: the prompt at its place and the graphic's non-CJK glyphs."""
        a = self.actions
        shown = [self.SIGNIN_ROW, self.SIGNIN_GRAPHIC] if blocks is None else blocks
        return FakeFrame(a.Screen(kind, {}), blocks=shown, nodes={a.HUD_DUCK: None, **(nodes or {})}, **kw)

    def test_signin_taps_the_prompt(self):
        status = self.layertap([self.signin_frame(), self.signin_frame()], ["--signin"], "signin ok")
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 568 + 70, 571 + 11, 0)])
        self.assertEqual((self.record["args"], self.record["guard"]), ({"mode": "signin"}, [None, None]))
        self.assert_no_ocr_text("点击领取今日奖励")
        # within the place tolerance on the confirming frame (OCR boxes vary by a few pixels)
        moved = self.signin_frame(blocks=[("点击领取今日奖励", [572, 569, 138, 25]), self.SIGNIN_GRAPHIC])
        self.assertEqual(self.layertap([self.signin_frame(), moved], ["--signin"], "signin moved a little"), 0,
                         self.stderr)

    def test_signin_refused_on_either_frame(self):
        a, reward_layer = self.actions, probe._android().reward_layer
        once = "not read exactly once at its place"
        row = self.SIGNIN_ROW
        self.run_refusals(self.signin_frame, lambda frames, name: self.layertap(frames, ["--signin"], name), {
            "no prompt": (dict(blocks=[self.SIGNIN_GRAPHIC]), once),
            "nothing read": (dict(blocks=[]), "could not run or read nothing"),
            "the prompt twice": (dict(blocks=[row, ("点击领取今日奖励", [568, 400, 142, 23])]), once),
            "the prompt elsewhere": (dict(blocks=[("点击领取今日奖励", [568, 620, 142, 23])]), once),
            "the prompt with more": (dict(blocks=[("点击领取今日奖励1", [568, 571, 150, 23])]), once),
            "a second day's text": (dict(blocks=[row, ("第2天", [600, 300, 60, 30])]), "other text is read"),
            "an offer": (dict(blocks=[row, ("限时礼包", [600, 300, 120, 30])]), "other text is read"),
            "the HUD": (dict(kind="hud"), "recognised as hud"),
            "a page": (dict(kind="page"), "recognised as page"),
            "a modal": (dict(kind="modal"), "recognised as modal"),
            "the duplicate-login screen": (dict(kind=a.DUPLICATE_LOGIN_KIND), "recognised as duplicate_login"),
            "the duplicate-login header": (dict(nodes={a.DUPLICATE_LOGIN: [500, 150, 280, 40]}), "duplicate-login"),
            "a close mark": (dict(nodes={a.MODAL_CLOSE: [929, 177, 36, 36]}), a.MODAL_CLOSE),
            "a back arrow": (dict(nodes={a.BACK_ARROW: [37, 22, 40, 40]}), a.BACK_ARROW),
            "the duck": (dict(nodes={a.HUD_DUCK: DUCK}), a.HUD_DUCK),
            "the quit title": (dict(nodes={a.QUIT_TITLE: [560, 200, 160, 40]}), a.QUIT_TITLE),
            "the quit 取消": (dict(nodes={a.QUIT_CANCEL: [446, 483, 72, 41]}), a.QUIT_CANCEL),
            "the redeem modal": (dict(nodes={a.REDEEM_TITLE: [560, 160, 160, 40]}), a.REDEEM_TITLE),
            "a reward layer": (dict(nodes={reward_layer.LAYER_TITLE: [500, 140, 280, 90]}), "reward layer"),
            "购买 anywhere": (dict(word=f"{SECRET}购买"), "forbidden word"),
            "a check that could not run": (dict(failed={a.MODAL_CLOSE}), "could not run"),
            "the duplicate-login check could not run": (dict(failed={a.DUPLICATE_LOGIN}), "duplicate-login"),
            # far from the prompt: the guard around it is clear, the frame-wide check still refuses
            "a forbidden word far away": (dict(rows={probe._android().pages.FORBIDDEN: [("购买", [100, 100, 60, 30])]}),
                                          "forbidden word"),
        }, ("点击领取今日奖励", SECRET))

    # the second state after one tap on the prompt (05:05:34, four frames): the monthly subscription's daily return
    SIGNIN_OPENED = [("闪闪宝藏罐已开启", [462, 166, 484, 74]), ("90", [714, 345, 20, 11]),
                     ("满月回馈剩余58天", [620, 414, 178, 26]), ("点击领取今日奖励", [569, 573, 140, 18])]

    def signin_opened(self, change=None, drop=(), blocks=(), **kw):
        rows = {i: row for i, row in enumerate(self.SIGNIN_OPENED)}
        rows.update(change or {})
        shown = [row for i, row in rows.items() if i not in drop]
        return self.signin_frame(blocks=[*shown, *blocks], **kw)

    def test_signin_taps_the_prompt_on_the_opened_jar(self):
        frames = [self.signin_opened(), self.signin_opened(change={2: ("满月回馈剩余57天", [621, 413, 178, 26])})]
        self.assertEqual(self.layertap(frames, ["--signin"], "signin opened"), 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 569 + 69, 573 + 8, 0)])
        self.assert_no_ocr_text("点击领取今日奖励", "闪闪宝藏罐已开启", "满月回馈")
        frame = self.signin_opened()
        self.assertEqual(probe._android().signin.read(frame.screen, frame)[0], "opened")
        frame = self.signin_frame()
        self.assertEqual(probe._android().signin.read(frame.screen, frame)[0], "closed")

    def test_signin_state_must_not_change_between_the_frames(self):
        # Codex p8-unit7-r1, finding 3: closed on the deciding frame, opened on the confirming one (the prompt within
        # tolerance): refused, nothing sent
        status = self.layertap([self.signin_frame(), self.signin_opened()], ["--signin"], "signin state changed")
        self.assert_refused(status, "confirm", None)
        self.assertIn("state changed", self.record["outcome"])
        self.assertEqual(self.clicks(), [])
        # both states come from one reading of each frame (Codex p8-unit7-r2): the signin_row result carries it
        frame = self.signin_opened()
        self.assertEqual(probe.signin_row(frame.screen, frame)[3], "opened")
        frame = self.signin_frame()
        self.assertEqual(probe.signin_row(frame.screen, frame)[3], "closed")
        frame = self.signin_frame(kind="hud")
        self.assertEqual(probe.signin_row(frame.screen, frame)[1:], ("the frame is recognised as hud", None, None))

    def test_signin_opened_refused_on_either_frame(self):
        once, place = "not read once each", "not at their places"
        self.run_refusals(self.signin_opened, lambda frames, name: self.layertap(frames, ["--signin"], name), {
            "no jar text": (dict(drop=(0,)), once),
            "no days text": (dict(drop=(2,)), once),
            "no number": (dict(drop=(1,)), once),
            "two numbers": (dict(blocks=[("30", [400, 345, 20, 11])]), once),
            "the jar text twice": (dict(blocks=[("闪闪宝藏罐已开启", [462, 300, 484, 74])]), once),
            "the days text twice": (dict(blocks=[("满月回馈剩余3天", [620, 470, 178, 26])]), once),
            "the jar text elsewhere": (dict(change={0: ("闪闪宝藏罐已开启", [462, 230, 484, 74])}), place),
            "the days text elsewhere": (dict(change={2: ("满月回馈剩余58天", [620, 470, 178, 26])}), place),
            "the number elsewhere": (dict(change={1: ("90", [714, 420, 20, 11])}), place),
            "the number not digits": (dict(change={1: ("90钻", [714, 345, 30, 11])}), once),
            "the days text other": (dict(change={2: ("满月回馈已结束", [620, 414, 178, 26])}), once),
            "the jar text with more": (dict(change={0: ("闪闪宝藏罐已开启了", [462, 166, 500, 74])}), once),
            "no prompt": (dict(drop=(3,)), "prompt is not read exactly once"),
            "a renewal offer": (dict(blocks=[("续费", [600, 480, 80, 30])]), "purchase, renewal or price"),
            "a subscription offer": (dict(blocks=[("开通满月回馈", [560, 480, 160, 30])]), "purchase, renewal or price"),
            "a price": (dict(blocks=[("¥30", [600, 480, 60, 30])]), "purchase, renewal or price"),
            "a price in 元": (dict(blocks=[("30元", [600, 480, 60, 30])]), "purchase, renewal or price"),
            "a top-up": (dict(blocks=[("充值", [600, 480, 60, 30])]), "purchase, renewal or price"),
            "other text": (dict(blocks=[("第2天", [600, 300, 60, 30])]), "other text is read"),
            "a close mark": (dict(nodes={self.actions.MODAL_CLOSE: [929, 177, 36, 36]}), self.actions.MODAL_CLOSE),
        }, ("点击领取今日奖励", "闪闪宝藏罐已开启", "满月回馈", SECRET))

    def test_signin_closed_refuses_purchase_wording(self):
        row = self.SIGNIN_ROW
        self.run_refusals(self.signin_frame, lambda frames, name: self.layertap(frames, ["--signin"], name), {
            "a renewal offer": (dict(blocks=[row, ("续费", [600, 480, 80, 30])]), "purchase, renewal or price"),
            "a price": (dict(blocks=[row, ("¥30", [600, 480, 60, 30])]), "purchase, renewal or price"),
        }, ("点击领取今日奖励", SECRET))

    # -- the weekly gift's 商品详情 popup's close mark (lead 32, 2026-12-07 05:25, one frame)

    DETAIL = [("商品详情", [581, 97, 111, 34]), ("虹迹赠礼", [328, 391, 104, 33]), ("免费", [350, 443, 63, 36]),
              ("合计0", [604, 506, 65, 31]), ("确认", [600, 546, 72, 40]), ("商城", [89, 23, 64, 36]),
              ("虹迹赠礼", [1073, 510, 88, 28])]

    def detail_popup(self, kind="unknown", rows=None, close=(1022, 96, 36, 36), nodes=None, **kw):
        a, shop = self.actions, probe._android().shop
        return FakeFrame(a.Screen(kind, {}, title="商城" if kind == "page" else ""),
                         rows={shop.DETAIL_TEXT: self.DETAIL if rows is None else rows},
                         nodes={a.MODAL_CLOSE: list(close) if close else None, **(nodes or {})}, **kw)

    def test_detail_close_taps_the_popups_close_mark(self):
        frames = [self.detail_popup(), self.detail_popup(close=(1024, 97, 36, 36))]
        self.assertEqual(self.layertap(frames, ["--detail-close"], "detail close"), 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 1024 + 17, 97 + 17, 0)])
        self.assertEqual(self.record["args"], {"mode": "detail-close"})
        self.assert_no_ocr_text("商品详情", "虹迹赠礼")
        # over the 商城 page read beneath (its title and back arrow read through the dim)
        frames = [self.detail_popup(kind="page"), self.detail_popup(kind="page")]
        self.assertEqual(self.layertap(frames, ["--detail-close"], "detail close over the page"), 0, self.stderr)

    def test_detail_close_refused_on_either_frame(self):
        a, reward_layer = self.actions, probe._android().reward_layer
        title = "not read exactly once inside its panel"
        detail = self.DETAIL
        self.run_refusals(self.detail_popup, lambda frames, name: self.layertap(frames, ["--detail-close"], name), {
            "no title": (dict(rows=detail[1:]), title),
            "the title twice": (dict(rows=[*detail, ("商品详情", [581, 300, 111, 34])]), title),
            "the title outside the panel": (dict(rows=[("商品详情", [1000, 97, 111, 34]), *detail[1:]]), title),
            "no close mark": (dict(close=None), "close mark is not at its place"),
            "the close mark elsewhere": (dict(close=(929, 177, 36, 36)), "close mark is not at its place"),
            "the HUD": (dict(kind="hud"), "recognised as a hud"),
            "the quit dialog": (dict(kind="quit_dialog"), "recognised as a quit_dialog"),
            "the duplicate-login screen": (dict(kind=a.DUPLICATE_LOGIN_KIND), "recognised as a duplicate_login"),
            "the duplicate-login header": (dict(nodes={a.DUPLICATE_LOGIN: [500, 150, 280, 40]}), "duplicate-login"),
            "the quit title": (dict(nodes={a.QUIT_TITLE: [560, 200, 160, 40]}), "quit dialog"),
            "the quit 取消": (dict(nodes={a.QUIT_CANCEL: [446, 483, 72, 41]}), "quit dialog"),
            "the redeem modal": (dict(nodes={a.REDEEM_TITLE: [560, 160, 160, 40]}), "redeem modal"),
            "a reward layer": (dict(nodes={reward_layer.LAYER_TITLE: [500, 140, 280, 90]}), "reward layer"),
            "the text check failed": (dict(failed={probe._android().shop.DETAIL_TEXT}), "could not run"),
            "a forbidden word by the mark": (dict(word=f"{SECRET}购买"), ("guard", "购买")),
        }, ("商品详情", "虹迹赠礼", SECRET))

    # -- the realm survey (lead 18)

    TRIAL = {"title": ("试炼奖励", [581, 163, 116, 35]), "line": ("注入活跃能量换取试炼奖励", [482, 225, 304, 28]),
             "count": ("换取次数", [590, 276, 102, 31]), "cost": ("消耗40活跃能量，领取奖励1次", [496, 422, 293, 28]),
             "badge": ("2倍", [896, 454, 49, 32]), "cancel": ("取消", [446, 483, 72, 41]),
             "commit": ("注入活跃能量", [697, 483, 188, 37])}

    def realm_dialog(self, kind="unknown", title="", drop=(), change=None, blocks=(), **kw):
        """The 试炼奖励 dialog as device slot 2 read it (12-06 00:32): ``drop`` leaves rows out, ``change`` replaces
        rows (name: (text, box)), ``blocks`` adds rows."""
        rows = {**self.TRIAL, **(change or {})}
        shown = [row for name, row in rows.items() if name not in drop]
        return FakeFrame(self.actions.Screen(kind, {}, title=title), blocks=[*shown, *blocks], **kw)

    def test_realm_cancel_taps_the_trial_dialogs_cancel(self):
        status = self.layertap([self.realm_dialog(), self.realm_dialog()], ["--realm-cancel"], "realm ok")
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 446 + 35, 483 + 20, 0)])
        self.assertEqual((self.record["args"], self.record["guard"]), ({"mode": "realm-cancel"}, [None, None]))
        self.assert_no_ocr_text("取消", "试炼奖励", "注入活跃能量")
        # over its page; and the quit dialog's lone 取消 node matching this 取消 (device slot 2) does not veto it
        a = self.actions
        frames = [self.realm_dialog(kind="page", title="祝福闪光幻境"),
                  self.realm_dialog(nodes={a.QUIT_CANCEL: [446, 483, 72, 41]})]
        self.assertEqual(self.layertap(frames, ["--realm-cancel"], "over its page, the quit 取消 node"), 0, self.stderr)

    OVERFLOW = [("祝福闪光数量溢出", [527, 180, 222, 30]), ("当前祝福闪光数量已超过容量上限。", [437, 280, 392, 32]),
                ("容量：1043/1000", [540, 325, 199, 29]), ("是否前往消耗?", [549, 356, 167, 29]),
                ("取消", [460, 461, 72, 41]), ("确认", [745, 461, 72, 41]), ("快速挑战", [707, 648, 127, 34])]

    def overflow_dialog(self, blocks=(), drop=()):
        """The 祝福闪光数量溢出 dialog as the device read it 12-10 00:46."""
        a = self.actions
        shown = [row for row in self.OVERFLOW if row[0] not in drop]
        return FakeFrame(a.Screen("unknown", {}, reason=a.CONFIRM_LIKE), blocks=[*shown, *blocks])

    def test_realm_overflow_taps_its_cancel_and_never_confirm(self):
        status = self.layertap([self.overflow_dialog(), self.overflow_dialog()], ["--realm-overflow"], "overflow ok")
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 460 + 35, 461 + 20, 0)])
        self.assertEqual((self.record["args"], self.record["guard"]), ({"mode": "realm-overflow"}, [None, None]))

    def test_realm_overflow_refused_on_either_frame(self):
        whole = "not recognised whole"
        self.run_refusals(self.overflow_dialog,
                          lambda frames, name: self.layertap(frames, ["--realm-overflow"], name), {
                              "no title": (dict(drop=("祝福闪光数量溢出",)), whole),
                              "no 确认": (dict(drop=("确认",)), whole),
                              "a second button row": (dict(blocks=[("确定", [600, 600, 60, 30])]), whole)},
                          ("祝福闪光数量溢出", "容量", "是否前往消耗"))

    def test_realm_cancel_refused_on_either_frame(self):
        a = self.actions
        near = [446, 540, 80, 24]  # 16 px below 取消: inside the margin
        own = "dialog's own rows are not each read once"
        other = "other dialog wording"
        self.run_refusals(self.realm_dialog, lambda frames, name: self.layertap(frames, ["--realm-cancel"], name), {
            "no title": (dict(drop=("title",)), own),
            "the title twice": (dict(blocks=[("试炼奖励", [581, 300, 116, 35])]), own),
            "the title elsewhere": (dict(change={"title": ("试炼奖励", [581, 200, 116, 35])}), own),
            "no line": (dict(drop=("line",)), own),
            "the line elsewhere": (dict(change={"line": ("注入活跃能量换取试炼奖励", [482, 260, 304, 28])}), own),
            "no 取消": (dict(drop=("cancel",)), own),
            "取消 twice": (dict(blocks=[("取消", [900, 300, 72, 41])]), own),
            "取消 elsewhere": (dict(change={"cancel": ("取消", [300, 483, 72, 41])}), own),
            "no commit": (dict(drop=("commit",)), own),
            "the commit twice": (dict(blocks=[("注入活跃能量", [697, 560, 188, 37])]), own),
            "the commit elsewhere": (dict(change={"commit": ("注入活跃能量", [760, 483, 188, 37])}), own),
            "a 确认 row": (dict(blocks=[("确认", [900, 560, 100, 40])]), other),
            "a 提示 title": (dict(blocks=[("提示", [600, 100, 80, 35])]), other),
            "取消 with more text": (dict(blocks=[("确认取消", [100, 560, 140, 40])]), other),
            "a second commit wording": (dict(blocks=[("注入", [100, 560, 60, 40])]), other),
            # each within its place, the centres 44 px apart vertically
            "not on one row": (dict(change={"cancel": ("取消", [446, 461, 72, 41]),
                                            "commit": ("注入活跃能量", [697, 505, 188, 37])}), "not on one row"),
            "a badge by 取消": (dict(change={"badge": ("2倍", [540, 460, 49, 32])}), "badge lies within 100 px"),
            "the quit dialog's title": (dict(nodes={a.QUIT_TITLE: [560, 200, 160, 40]}), "part of the quit dialog"),
            "the duplicate-login stop screen": (dict(kind="duplicate_login"), "recognised as a duplicate_login"),
            "nothing read": (dict(drop=tuple(self.TRIAL)), "read nothing"),
            "商城 beneath": (dict(rows={a.PAGE_TITLE: [("商城", [94, 25, 80, 33])]}), "another page's title"),
            "another page": (dict(kind="page", title="幻境挑战"), "recognised as a page"),
            "the HUD": (dict(kind="hud"), "recognised as a hud"),
            "购买 anywhere": (dict(word=f"{SECRET}购买"), "forbidden word is read on the frame"),
            "reward layer": (dict(nodes={probe._android().reward_layer.LAYER_TITLE: [500, 140, 280, 90]}), "reward layer"),
            "the cost line moved": (dict(change={"cost": ("消耗40活跃能量，领取奖励1次", [496, 450, 293, 28])}),
                                    ("guard", probe.REALM_GUARD)),
            "the cost line with more": (dict(change={"cost": ("消耗40活跃能量，领取奖励1次钻石", [496, 422, 293, 28])}),
                                        ("guard", probe.REALM_GUARD)),
            # Codex p8-unit1-r1, 7: a second, different cost line by the first: neither is skipped
            "two cost lines": (dict(blocks=[("消耗80活跃能量，领取奖励2次", [496, 440, 293, 28])]),
                               ("guard", probe.REALM_GUARD)),
            "开始挑战 near": (dict(blocks=[("开始挑战", near)]), ("guard", probe.REALM_GUARD)),
            "补充能量 near": (dict(blocks=[("补充活跃能量", near)]), ("guard", probe.REALM_GUARD)),
        }, ("取消", "试炼奖励", "注入", "开始挑战", "消耗", "购买", "补充", "提示"))

    def test_crown_list_closed_only_on_the_list(self):
        # 12-08 19:19-19:21: the 赛事嘉奖 list, a modal titled 「献予胜者的嘉奖」, closed by the x-shaped star at its corner
        import numpy as np
        image = np.zeros((720, 1280, 3), np.uint8)
        x, y, w, h = probe.CROWN_X_BOX
        image[y + 10:y + 30, x + 10:x + 30] = 255  # 400 bright pixels: the star
        title = [("献予胜者的嘉奖", list(probe.CROWN_LIST_PLACE)), ("24/24", [909, 147, 97, 29])]
        unknown = self.actions.Screen("unknown", reason="")
        for name, extra, blocks, img, outcome in (
                ("star", ["--crown-x"], title, image, (1064, 130)),
                ("star missing", ["--crown-x"], title, np.zeros((720, 1280, 3), np.uint8), "star"),
                ("star, title moved", ["--crown-x"], [("献予胜者的嘉奖", [522, 300, 182, 33])], image, "title"),
                ("star, text by it", ["--crown-x"], title + [("领取", [1040, 140, 40, 20])], image, "text"),
                ("star under 速报", ["--crown-x"], title + [("巅峰赛速报", [560, 400, 160, 40])], image, "速报"),
                ("star with a dialog button", ["--crown-x"], title + [("确定", [600, 500, 80, 30])], image, "速报")):
            with self.subTest(case=name):
                frame = FakeFrame(unknown, blocks=blocks, image=img)
                status = self.layertap([frame, frame], extra, f"crown-layer-{name}")
                if isinstance(outcome, tuple):
                    self.assertEqual(status, 0, self.stderr)
                    self.assertEqual(self.clicks(), [("click", *outcome, 0)])
                else:
                    self.assert_refused(status, "decide")
                    self.assertIn({"star": "star", "title": "title", "text": "near", "速报": "速报"}[outcome],
                                  self.record["outcome"])
        page = FakeFrame(self.actions.Screen("page", {"back": [37, 22, 40, 40]}, title="奇迹之冠"), blocks=title,
                         image=image)
        self.assert_refused(self.layertap([page, page], ["--crown-x"], "crown-layer-page"), "decide")

    def reward_layer(self, kind="unknown", layer=True, blocks=(), **kw):
        """The shared 「恭喜获得」 layer (its title and hint, as daily.is_reward_layer reads them; boxes as monthly's),
        on plain pixels unless ``image`` is given."""
        reward_layer = probe._android().reward_layer
        nodes = {reward_layer.LAYER_TITLE: [560, 160, 160, 40], reward_layer.LAYER_HINT: [569, 640, 140, 19]} if layer else {}
        nodes.update(kw.pop("nodes", {}))
        texts = [("恭喜获得", [560, 160, 160, 40]), ("点击空白区域继续", [569, 640, 140, 19]), (SECRET, [300, 400, 100, 30])]
        return FakeFrame(self.actions.Screen(kind, {}), nodes=nodes, blocks=[*texts, *blocks], **kw)

    def test_reward_layer_tap_on_blank_space(self):
        for extra, point in (([], [600, 705]), (["--point", "800,705"], [800, 705]),
                             (["--point", "480,660"], [480, 660]), (["--point", "602,703"], [602, 703])):
            with self.subTest(extra=extra):
                frames = [self.reward_layer(), self.reward_layer()]
                status = self.layertap(frames, ["--reward", *extra], str(point))
                self.assertEqual(status, 0, self.stderr)
                self.assertEqual(self.clicks(), [("click", *point, 0)])
                self.assertEqual(self.record["args"], {"mode": "reward", "point": point})
                self.assertEqual(self.record["patch"], [{"std": 0.0, "edges": 0}] * 2)
                self.assert_no_ocr_text("恭喜获得", "点击空白区域继续")
                for frame in frames:  # the blank check reads the whole frame but never the UID corner
                    self.assertEqual(frame.rois, probe.ocr_rects())
        self.assertEqual(probe.dismiss_points(), {"redeem": (600, 705), "daily": (800, 705), "monthly": (480, 660)})

    def test_reward_layer_tap_refused_on_either_frame(self):
        dig, a, reward_layer = probe._android().dig, self.actions, probe._android().reward_layer
        layer, text = "reward layer is not recognised", "text is read within the guard margin"
        hit = [500, 300, 200, 40]
        icon = np.full((720, 1280, 3), 40, np.uint8)
        cv2.circle(icon, (600, 705), 12, (230, 230, 230), -1)  # a solid icon drawn at the point (Codex p7-probe-r1, 3)
        outline = np.full((720, 1280, 3), 40, np.uint8)
        cv2.rectangle(outline, (585, 690), (640, 730), (110, 110, 110), 1)  # a dim button's outline over the point
        texture = np.random.default_rng(7).integers(0, 255, (720, 1280, 3), dtype=np.uint8)  # busy pixels
        self.run_refusals(self.reward_layer, lambda frames, name: self.layertap(frames, ["--reward"], name), {
            "no layer": (dict(layer=False), layer),
            "only the title": (dict(layer=False, nodes={reward_layer.LAYER_TITLE: [560, 160, 160, 40]}), layer),
            "a page": (dict(kind="page"), "recognised as a page"),
            "a modal": (dict(kind="modal"), "recognised as a modal"),
            "a quit dialog title": (dict(nodes={a.QUIT_TITLE: hit}), "part of the quit dialog"),
            "the duplicate-login header": (dict(nodes={a.DUPLICATE_LOGIN: hit}), "duplicate-login stop screen"),
            "duplicate-login check failed": (dict(failed={a.DUPLICATE_LOGIN}), "duplicate-login check could not run"),
            "quit check failed": (dict(failed={a.QUIT_CANCEL}), "quit dialog check could not run"),
            "modal check failed": (dict(failed={a.MODAL_CLOSE}), layer),  # daily.is_reward_layer's own check
            "a solid icon at the point": (dict(image=icon), "pixels around the point are not plain"),
            "a button outline over the point": (dict(image=outline), "pixels around the point are not plain"),
            "busy pixels at the point": (dict(image=texture), "pixels around the point are not plain"),
            "text at the point": (dict(blocks=[("确定", [570, 690, 60, 30])]), text),
            "one character within the margin": (dict(blocks=[("1", [620, 670, 12, 20])]), text),
            "text check failed": (dict(failed={a.EXPOSED_TEXT}), "text check could not run"),
            "forbidden word": (dict(word=f"{SECRET}获取"), ("guard", "获取")),
            "dig word near": (dict(rows={dig.DIG_WORDS: [("领取", [630, 690, 40, 25])]}), ("guard", probe.DIG_GUARD)),
        }, ("确定", "领取"))
        # Text farther than the margin does not matter (the hint 46 px above the default point).
        self.assertEqual(self.layertap([self.reward_layer(blocks=[("1", [700, 690, 12, 20])])] * 2, ["--reward"], "far"),
                         0, self.stderr)
        self.assertTrue(probe.patch_plain(np.full((720, 1280, 3), 90, np.uint8), (600, 705))["plain"])
        gradient = np.tile(np.linspace(60, 110, 1280, dtype=np.uint8)[None, :, None], (720, 1, 3))  # a dimmed glow
        self.assertTrue(probe.patch_plain(gradient, (600, 705))["plain"])
        self.assertFalse(probe.patch_plain(None, (600, 705))["plain"])


class DigGuardTests(GuardedTapCase, unittest.TestCase):
    """The dig guards: the dig entry and back arrows, 一键收获, dig-confirm and its choice modal."""

    def dig_page(self, title="美鸭梨挖掘", **kw):
        """The dig page as dig.dig_ready reads it: the 「挖掘队列」 header and its counter (saved-frame boxes)."""
        dig = probe._android().dig
        rows = {dig.QUEUE_HEADER: [("挖掘队列", [1153, 88, 80, 19])], dig.QUEUE_COUNT: [("(0/4)", [1162, 107, 62, 23])]}
        return self.page(title=title, rows={**rows, **kw.pop("rows", {})}, **kw)

    def test_dig_guard_on_the_dig_entry_and_both_back_arrows_of_the_dig_path(self):
        dig, reward_layer = probe._android().dig, probe._android().reward_layer
        near_entry = [DIG_ENTRY[0], DIG_ENTRY[1] + DIG_ENTRY[3] + 30, 90, 30]  # 30 px below: inside the margin
        near_back = [90, 25, 80, 30]
        far = [797, 639, 73, 39]  # the dig button's row on the saved frame

        def entry(**kw):
            return self.page(title="美鸭梨", nodes={dig.MENU_DIG: DIG_ENTRY, **kw.pop("nodes", {})}, **kw)

        def menu(**kw):
            return self.page(title="美鸭梨", **kw)
        cases = (("entry", ["--node", dig.MENU_DIG], "美鸭梨", entry, near_entry),
                 ("dig back", ["--back"], "美鸭梨挖掘", self.dig_page, near_back),
                 ("dig back by prefix", ["--back"], "美鸭梨", self.dig_page, near_back),
                 ("menu back", ["--back"], "美鸭梨", menu, near_back))
        for name, extra, title, make, near in cases:
            for word in ("再次挖掘", "领取"):
                for stage in ("decide", "confirm"):
                    words = {dig.DIG_WORDS: [(word, near)]}
                    frames = [make(rows=words) if stage == "decide" else make(),
                              make(rows=words) if stage == "confirm" else make()]
                    with self.subTest(name=name, word=word, stage=stage):
                        self.out = self.root / f"{name}-{word}-{stage}"
                        self.assert_refused(self.pagetap(frames, extra, title=title), stage, probe.DIG_GUARD)
                        self.assert_no_ocr_text(word)
            with self.subTest(name=name, case="unchecked"):
                self.out = self.root / f"{name}-unchecked"
                status = self.pagetap([make(failed={dig.DIG_WORDS}), make()], extra, title=title)
                self.assert_refused(status, "decide", "unchecked")
            for layer in (reward_layer.LAYER_TITLE, reward_layer.LAYER_HINT):
                for stage in ("decide", "confirm"):
                    layered = make(nodes={layer: [560, 180, 160, 40]})
                    frames = [layered, make()] if stage == "decide" else [make(), layered]
                    with self.subTest(name=name, layer=layer, stage=stage):
                        self.out = self.root / f"{name}-{layer}-{stage}"
                        self.assert_refused(self.pagetap(frames, extra, title=title), stage)
                        self.assertIn("reward layer", self.record["outcome"])
            with self.subTest(name=name, case="far"):
                self.out = self.root / f"{name}-far"
                words = {dig.DIG_WORDS: [("挖掘", far)]}
                self.assertEqual(self.pagetap([make(rows=words), make(rows=words)], extra, title=title), 0, self.stderr)
        # The dig page's back arrow only with its landmarks (dig.dig_ready) on both frames, only titled exactly so.
        for name, bad in (("no header", self.dig_page(rows={dig.QUEUE_HEADER: []})),
                          ("no counter", self.dig_page(rows={dig.QUEUE_COUNT: []})),
                          ("counter unreadable", self.dig_page(rows={dig.QUEUE_COUNT: [("(0/", [1162, 107, 62, 23])]}))):
            for stage, frames in (("decide", [bad, self.dig_page()]), ("confirm", [self.dig_page(), bad])):
                with self.subTest(case=name, stage=stage):
                    self.out = self.root / f"{name}-{stage}"
                    self.assert_refused(self.pagetap(frames, ["--back"], title="美鸭梨挖掘"), stage)
                    self.assertIn("queue header", self.record["outcome"])
        for title in ("美鸭梨", "美鸭梨挖掘"):
            with self.subTest(suffixed=title):
                self.out = self.root / f"suffixed-{title}"
                suffixed = [self.dig_page(title="美鸭梨挖掘 2"), self.dig_page(title="美鸭梨挖掘 2")]
                self.assert_refused(self.pagetap(suffixed, ["--back"], title=title), "decide")
                self.assertIn("not exactly", self.record["outcome"])
        # Pages outside both tasks keep the shared guard only.
        self.out = self.root / "other"
        words = {dig.DIG_WORDS: [("领取", near_back)]}
        frames = [self.page(rows=words), self.page(rows=words)]
        self.assertEqual(self.pagetap(frames, ["--back"]), 0, self.stderr)

    # -- the dig harvest survey: 一键收获, the 确认收获 choice, the reward layer's blank tap

    def harvest_page(self, count="(4/4)", label=HARVEST_LABEL, **kw):
        """The dig page with finished digs as on the saved frames (p7): the 一键收获 label, the queue header and
        counter, the harvest-like text being that label only, the dig words of the page (the 挖掘 button's row far)."""
        dig = probe._android().dig
        rows = {dig.QUEUE_HEADER: [("挖掘队列", [1153, 88, 80, 19])], dig.QUEUE_COUNT: [(count, [1162, 107, 61, 23])],
                dig.HARVEST_LIKE: [("键收获", label)],
                dig.DIG_WORDS: [("！选择物资", [780, 406, 109, 32]), ("挖掘", DIG_BUTTON), ("消耗", [813, 537, 47, 20]),
                                ("小时", [1053, 427, 28, 16]), ("键收获", [label[0], label[1] + 2, label[2], label[3] - 2])]}
        for node, extra in kw.pop("more", {}).items():
            rows[node] = rows.get(node, []) + extra
        rows.update(kw.pop("rows", {}))
        nodes = {probe.DIG_HARVEST_ALL: list(label), **kw.pop("nodes", {})}
        return self.page(title=kw.pop("title", "美鸭梨挖掘"), rows=rows, nodes=nodes, **kw)

    def harvest(self, frames, name):
        self.out = self.root / name
        return self.pagetap(frames, ["--node", probe.DIG_HARVEST_ALL], title="美鸭梨挖掘")

    def test_harvest_all_taps_the_icon_above_its_label(self):
        status = self.harvest([self.harvest_page(), self.harvest_page(label=[1166, 663, 83, 33])], "ok")
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 1197, 636, 0)])  # the round icon's centre on the saved frames
        self.assertEqual((self.record["target"], self.record["point"], self.record["guard"]),
                         ([1197, 636, 1, 1], [1197, 636], [None, None]))
        self.assert_no_ocr_text("键收获", "选择物资")
        self.assertEqual(probe.harvest_aim([1146, 661, 103, 35])[0], [1197, 636, 1, 1])  # 「一键收获」 read whole
        for count in ("(1/4)", "（2／4）", "3/4"):
            with self.subTest(count=count):
                self.assertEqual(self.harvest([self.harvest_page(count), self.harvest_page(count)], count), 0)

    def test_harvest_all_refused_on_either_frame(self):
        dig, reward_layer = probe._android().dig, probe._android().reward_layer
        near = [1100, 650, 40, 30]  # 26 px left of the label: inside the margin
        modal = "harvest-like text besides"
        counter = "does not read a finished or running dig"
        landmarks = "queue header and counter are not read"
        self.run_refusals(self.harvest_page, self.harvest, {
            "再次挖掘 anywhere": (dict(more={dig.HARVEST_LIKE: [("再次挖掘", [700, 500, 120, 40])]}), modal),
            "确认收获 anywhere": (dict(more={dig.HARVEST_LIKE: [("确认收获", [460, 500, 120, 40])]}), modal),
            "领取 anywhere": (dict(more={dig.HARVEST_LIKE: [("领取", [100, 100, 60, 30])]}), modal),
            "counter 0/4": (dict(count="(0/4)"), counter),
            "counter of another queue": (dict(count="(2/3)"), counter),
            "counter unreadable": (dict(count="(4/"), landmarks),
            "no counter": (dict(rows={dig.QUEUE_COUNT: []}), landmarks),
            "no header": (dict(rows={dig.QUEUE_HEADER: []}), landmarks),
            "label twice": (dict(rows={probe.DIG_HARVEST_ALL: [("键收获", HARVEST_LABEL), ("一键收获", [400, 300, 90, 30])]}),
                            "not read exactly once"),
            # on the confirming frame a label outside the region has also moved from the deciding frame's
            "outside the region": (dict(label=[1000, 661, 83, 35]), {"decide": "not where", "confirm": "moved"}),
            "harvest check failed": (dict(failed={dig.HARVEST_LIKE}), "check could not run"),
            "reward layer": (dict(nodes={reward_layer.LAYER_HINT: [569, 640, 140, 19]}), "reward layer"),
            "layer check failed": (dict(failed={reward_layer.LAYER_TITLE}), "reward layer"),
            "another title": (dict(title="美鸭梨挖掘 2"), {"decide": "not the page", "confirm": "not the same page"}),
            "挖掘 within the margin": (dict(rows={dig.DIG_WORDS: [("键收获", HARVEST_LABEL), ("挖掘", near)]}),
                                    ("guard", probe.DIG_GUARD)),
            "加速 over the icon": (dict(more={dig.DIG_WORDS: [("加速", [1180, 600, 40, 20])]}), ("guard", probe.DIG_GUARD)),
            "dig words unchecked": (dict(failed={dig.DIG_WORDS}), ("guard", "unchecked")),
            "forbidden word": (dict(word=f"{SECRET}购买"), ("guard", "购买")),
            # the label's own row only by its exact text and its box (Codex p7-probe-r1, 1)
            "a merged row over the icon": (dict(rows={dig.DIG_WORDS: [("消耗 键收获", [1120, 620, 129, 76])]}),
                                          ("guard", probe.DIG_GUARD)),
            "a merged harvest-like row": (dict(rows={dig.HARVEST_LIKE: [("消耗 键收获", [1120, 620, 129, 76])]}),
                                         "harvest-like text besides"),
            "the label's text on another box": (dict(rows={dig.DIG_WORDS: [("键收获", [1150, 640, 99, 56])]}),
                                                ("guard", probe.DIG_GUARD)),
            "a 消耗 box on the label": (dict(more={dig.DIG_WORDS: [("消耗", [1180, 665, 40, 25])]}),
                                     ("guard", probe.DIG_GUARD)),
        }, ("再次挖掘", "确认收获", "领取", "键收获", "消耗"))
        self.assert_refused(self.harvest([self.harvest_page(), self.harvest_page(label=[1180, 661, 83, 35])], "moved"),
                            "confirm")
        self.assertIn("moved", self.record["outcome"])

    def choice(self, confirm=CHOICE_CONFIRM, again=CHOICE_AGAIN, kind="unknown", title="", **kw):
        """The PC flow's choice modal as it might read on Android: 确认收获 left of 再次挖掘 on one row (``title``: of the
        page read beneath, with kind="page")."""
        dig = probe._android().dig
        rows = {probe.DIG_CHOICE_TEXT: [CHOICE_TITLE] + ([("确认收获", confirm)] if confirm else []),
                probe.DIG_GATHER_CONFIRM: [("确认收获", confirm)] if confirm else [],
                probe.DIG_AGAIN: [("再次挖掘", again)] if again else [],
                dig.DIG_WORDS: [(t, b) for t, b in (("确认收获", confirm), ("再次挖掘", again)) if b]}
        for node, extra in kw.pop("more", {}).items():
            rows[node] = rows.get(node, []) + extra
        rows.update(kw.pop("rows", {}))
        return FakeFrame(self.actions.Screen(kind, {}, title=title), rows=rows, **kw)

    def test_dig_confirm_over_the_dig_page_itself(self):
        # The choice modal may read over the dig page titled exactly so (and nothing else).
        frames = [self.choice(kind="page", title="美鸭梨挖掘"), self.choice(kind="page", title="美 鸭梨挖掘")]
        self.assertEqual(self.layertap(frames, ["--dig-confirm"], "over the dig page"), 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 437 + 65, 557 + 19, 0)])

    def test_dig_confirm_never_reads_the_dimmed_title_of_an_unknown_frame(self):
        # tonight's frames: the dig page's title under the dim OCRs differently every time; it is not judged
        for read in ("美梨控掘", "美考梨控掘", "美的梨控掘", "anything"):
            with self.subTest(read=read):
                beneath = {"rows": {self.actions.PAGE_TITLE: [(read, [80, 15, 300, 55])]}}
                status = self.layertap([self.choice(**beneath), self.choice(**beneath)], ["--dig-confirm"], read)
                self.assertEqual(status, 0, self.stderr)

    def test_dig_confirm_taps_the_confirm_button_of_the_choice_modal(self):
        status = self.layertap([self.choice(), self.choice()], ["--dig-confirm"], "ok")
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", 437 + 65, 557 + 19, 0)])
        self.assertEqual((self.record["command"], self.record["args"], self.record["guard"]),
                         ("layertap", {"mode": "dig-confirm"}, [None, None]))
        self.assert_no_ocr_text("确认收获", "再次挖掘")
        # a whole-frame read of 确认收获 a few px off its own read is still its own row
        own = [CHOICE_CONFIRM[0] - 3, CHOICE_CONFIRM[1] + 2, CHOICE_CONFIRM[2] + 5, CHOICE_CONFIRM[3] - 4]
        frames = [self.choice(rows={probe._android().dig.DIG_WORDS: [("确认 收获", own)]})] * 2
        self.assertEqual(self.layertap(frames, ["--dig-confirm"], "own row"), 0, self.stderr)

    def test_dig_confirm_refused_on_either_frame(self):
        dig, a, reward_layer = probe._android().dig, self.actions, probe._android().reward_layer
        near = [CHOICE_CONFIRM[0], CHOICE_CONFIRM[1] + 60, 80, 24]  # 20 px below 确认收获: inside the margin
        hit = [500, 300, 200, 40]
        self.run_refusals(self.choice, lambda frames, name: self.layertap(frames, ["--dig-confirm"], name), {
            "only 确认收获": (dict(again=None), "again button is read 0 times"),
            "only 再次挖掘": (dict(confirm=None), "confirm button is read 0 times"),
            "neither": (dict(confirm=None, again=None), "read 0 times"),
            "确认收获 twice": (dict(more={probe.DIG_GATHER_CONFIRM: [("确认收获", [420, 300, 160, 40])]}),
                           "confirm button is read 2 times"),
            "再次挖掘 twice": (dict(more={probe.DIG_AGAIN: [("再次挖掘", [700, 300, 160, 40])]}), "again button is read 2 times"),
            # the buttons only at their places (a row apart or within 100 px of the point is then out of place too)
            "再次挖掘 a row below": (dict(again=[708, 620, 132, 38]), "not where the choice modal shows them"),
            "再次挖掘 under it": (dict(again=[437, 610, 132, 38]), "not where the choice modal shows them"),
            "再次挖掘 within 100 px": (dict(again=[580, 559, 132, 38]), "not where the choice modal shows them"),
            "确认收获 displaced": (dict(confirm=[437, 600, 132, 40]), "not where the choice modal shows them"),
            # the dialog's own title, once, in its place; no other dialog wording
            "no dialog title": (dict(rows={probe.DIG_CHOICE_TEXT: [("确认收获", CHOICE_CONFIRM)]}), "own title is not read"),
            "the title twice": (dict(more={probe.DIG_CHOICE_TEXT: [("挖掘产出", [568, 300, 138, 40])]}),
                                "own title is not read"),
            "the title displaced": (dict(rows={probe.DIG_CHOICE_TEXT: [("挖掘产出", [568, 230, 138, 40]),
                                                                       ("确认收获", CHOICE_CONFIRM)]}),
                                    "own title is not read"),
            "a 取消 row": (dict(more={probe.DIG_CHOICE_TEXT: [("取消", [500, 640, 60, 30])]}), "other dialog wording"),
            "a 确定 row": (dict(more={probe.DIG_CHOICE_TEXT: [("确定", [700, 640, 60, 30])]}), "other dialog wording"),
            "another 确认 row": (dict(more={probe.DIG_CHOICE_TEXT: [("确认购买", [500, 640, 120, 30])]}),
                                 "other dialog wording"),
            "dialog wording check failed": (dict(failed={probe.DIG_CHOICE_TEXT}), "dialog wording check could not run"),
            "reward layer": (dict(nodes={reward_layer.LAYER_TITLE: [500, 140, 280, 90]}), "reward layer"),
            # never another screen, whatever labels it shows (Codex p7-probe-r1, 2)
            "the HUD": (dict(kind="hud"), "recognised as a hud"),
            "the quit dialog": (dict(kind="quit_dialog"), "recognised as a quit_dialog"),
            "the duplicate-login stop screen": (dict(kind="duplicate_login"), "recognised as a duplicate_login"),
            "a page (another title than the dig page's)": (dict(kind="page"), "recognised as a page"),
            "a page titled like the dig page but not exactly": (dict(kind="page", title="美鸭梨挖掘 2"),
                                                               "recognised as a page"),
            "the redeem modal": (dict(kind="modal"), "recognised as a modal"),
            "商城 with 购买 and both labels": (dict(kind="page", word=f"{SECRET}购买"), "recognised as a page"),
            "购买 anywhere on an unknown frame": (dict(word=f"{SECRET}购买"), "forbidden word is read on the frame"),
            "退出游戏 with 取消 unread": (dict(nodes={a.QUIT_TITLE: hit}), "part of the quit dialog"),
            "取消 alone": (dict(nodes={a.QUIT_CANCEL: hit}), "part of the quit dialog"),
            "the redeem modal's title": (dict(nodes={a.REDEEM_TITLE: hit}), "part of the redeem modal"),
            "the duplicate-login header": (dict(nodes={a.DUPLICATE_LOGIN: hit}), "duplicate-login stop screen"),
            "duplicate-login check failed": (dict(failed={a.DUPLICATE_LOGIN}), "duplicate-login check could not run"),
            "quit title check failed": (dict(failed={a.QUIT_TITLE}), "quit dialog check could not run"),
            "quit cancel check failed": (dict(failed={a.QUIT_CANCEL}), "quit dialog check could not run"),
            "redeem title check failed": (dict(failed={a.REDEEM_TITLE}), "redeem modal check could not run"),
            "forbidden-word check failed": (dict(failed={probe._android().pages.FORBIDDEN}),
                                            "forbidden-word check could not run"),
            "confirm check failed": (dict(failed={probe.DIG_GATHER_CONFIRM}), "confirm button's check could not run"),
            "again check failed": (dict(failed={probe.DIG_AGAIN}), "again button's check could not run"),
            "消耗 near": (dict(more={dig.DIG_WORDS: [("消耗", near)]}), ("guard", probe.DIG_GUARD)),
            "开始挖掘 near": (dict(more={dig.DIG_WORDS: [("开始挖掘", near)]}), ("guard", probe.DIG_GUARD)),
            # a 消耗 box over the confirm point, overlapping 确认收获's box (Codex p7-probe-r1, 1)
            "消耗 over the confirm point": (dict(more={dig.DIG_WORDS: [("消耗", [480, 562, 40, 24])]}),
                                       ("guard", probe.DIG_GUARD)),
            "a merged row over 确认收获": (dict(rows={dig.DIG_WORDS: [("消耗确认收获", [380, 557, 200, 40]),
                                                                ("再次挖掘", CHOICE_AGAIN)]}), ("guard", probe.DIG_GUARD)),
            "dig words unchecked": (dict(failed={dig.DIG_WORDS}), ("guard", "unchecked")),
        }, ("确认收获", "再次挖掘", "消耗", "购买"))
        status = self.layertap([self.choice(), self.choice(confirm=[449, 557, 132, 40], again=[720, 559, 132, 38])],
                               ["--dig-confirm"], "moved")
        self.assert_refused(status, "confirm")
        self.assertIn("moved", self.record["outcome"])
        # the shared forbidden-word guard near the target (frame.word also reads anywhere: patched here to near only)
        with mock.patch("probe_layers.foreign_layer", return_value=None):
            status = self.layertap([self.choice(word=f"{SECRET}充值"), self.choice()], ["--dig-confirm"], "near")
        self.assert_refused(status, "decide", "充值")

    def test_dig_confirm_refuses_when_again_lies_within_the_clearance_of_the_tap_point(self):
        """Unreachable with the real constants (the place check keeps 再次挖掘 farther): the clearance is patched."""
        # The check is defence in depth, so the clearance is set around the standard frame's own distance to pin the
        # check and its boundary on both sides: one px more than the distance refuses, the distance itself taps.
        point = probe._android().touch_point(list(CHOICE_CONFIRM))
        distance = probe._box_distance(point, CHOICE_AGAIN)  # 206 px on the standard frame
        with mock.patch("probe_layers.CHOICE_AGAIN_CLEAR", distance + 1):
            status = self.layertap([self.choice(), self.choice()], ["--dig-confirm"], "again near")
        self.assert_refused(status, "decide")
        self.assertIn("the again button lies within", self.record["outcome"])
        with mock.patch("probe_layers.CHOICE_AGAIN_CLEAR", distance):
            status = self.layertap([self.choice(), self.choice()], ["--dig-confirm"], "again at the clearance")
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", *point, 0)])

    def test_the_place_tolerance_alone_keeps_again_beyond_the_clearance(self):
        # dig_choice's clearance check is redundant while this holds: over every confirm and again box the place
        # check (CHOICE_PLACE_TOLERANCE per coordinate) lets through, the nearest 再次挖掘 lies at least
        # CHOICE_AGAIN_CLEAR from the point to be tapped (146 px against 100 with the constants of 2026-12-14). Widen
        # the tolerance or move a box until this fails and the clearance check becomes the only one.
        tolerance, touch = probe.CHOICE_PLACE_TOLERANCE, probe._android().touch_point
        def span(value): return range(value - tolerance, value + tolerance + 1)
        cx, cy, cw, ch = probe.CHOICE_CONFIRM_BOX
        ax, ay, aw, ah = probe.CHOICE_AGAIN_BOX
        xs = {touch([x, 0, w, 1])[0] for x in span(cx) for w in span(cw)}
        ys = {touch([0, y, 1, h])[1] for y in span(cy) for h in span(ch)}
        dx = min(probe._box_distance([p, 0], [x, 0, w, 1]) for p in xs for x in span(ax) for w in span(aw))
        dy = min(probe._box_distance([0, p], [0, y, 1, h]) for p in ys for y in span(ay) for h in span(ah))
        self.assertGreaterEqual((dx * dx + dy * dy) ** 0.5, probe.CHOICE_AGAIN_CLEAR)


if __name__ == "__main__":
    unittest.main()
