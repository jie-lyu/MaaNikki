"""Android 兑换码 (agent/android/redeem.py, android.redeem_source): python scripts/test_android_redeem.py

pages.send_text / AndroidRuntime.input_text (the old TextInputTests here) are tested in test_android_core.py since P2.
"""
from __future__ import annotations

import itertools
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
# The entry test imports agent registration, which imports maa: Windows CI's embedded maa has no bin folder.
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np  # noqa: E402

from android import account, actions, pages, redeem  # noqa: E402
from android.actions import Screen  # noqa: E402

# Where the saved frames show things (1280x720).
BACK = [37, 22, 40, 40]
DUCK = [30, 18, 54, 54]
DUCK_POINT = [70, 58]  # the centre of the duck's tap region (actions.DUCK); device run 1 tapped the box centre (56,44)
GEAR = [610, 644, 47, 47]
OTHER = [79, 598, 55, 34]
IMAGE_HEADER = [282, 91, 98, 28]
HEADER = [260, 529, 100, 34]
HEADER_SCROLLED = [260, 510, 100, 34]
ROW_LABEL = [288, 569, 80, 36]
ROW_USE_FADED = [950, 587, 73, 27]
ROW_USE = [947, 567, 82, 38]
RESET = [1014, 655, 179, 37]
PLACEHOLDER = [416, 328, 205, 26]
CLEAR = [794, 329, 28, 28]
FIELD = [406, 328, 116, 27]
USE = [603, 480, 70, 39]
CLOSE = [929, 177, 36, 36]
BANNER = [569, 197, 137, 28]
GOLD = (40, 150, 220)  # BGR of the filled modal's 使用 face (HSV ~18, 208, 220)
PINK = (215, 190, 245)  # BGR of the result banner (HSV ~177, 57, 245)

HUD = Screen("hud", {"duck": DUCK})
MENU = Screen("page", {"back": BACK}, title="美鸭梨")
SETTINGS = Screen("page", {"back": BACK}, title="设置")
MODAL = Screen("modal", {"close": CLOSE}, title="兑换奖励")
UNKNOWN = Screen("unknown", reason="认不出当前画面")
BANNERS = {"already_used": "兑换码已使用", "expired": "兑换码已过期", "invalid": "兑换码无效",
           "cooldown": "操作过于频繁，请稍后再试", "other": "请输入兑换码"}


def row(text, box):
    return SimpleNamespace(text=text, box=list(box))


def result(rows):
    rows = list(rows)
    if not rows:
        return SimpleNamespace(hit=False, box=None, best_result=None, filtered_results=[])
    return SimpleNamespace(hit=True, box=rows[0].box, best_result=rows[0], filtered_results=rows)


MISS = result([])
QUIT = (Screen("quit_dialog", {"cancel": [494, 480, 20, 20]}), np.full((720, 1280, 3), 7, np.uint8),
        lambda node, override=None: result([row("退出游戏", [560, 200, 160, 40])])
        if node in (actions.QUIT_TITLE, actions.QUIT_CANCEL) else MISS)


def overlay_task(entry):
    """The Android task ``entry`` of build/android/interface-overlay.json: the old task list (agent/host/android/
    tasks.json, gone with the port) became these preview tasks, its notes their descriptions (step P3)."""
    data = json.loads((ROOT / "build/android/interface-overlay.json").read_text(encoding="utf-8"))
    return next(task for task in data["task"] if task["entry"] == entry)


class Game:
    """A scripted game: HUD -> 美鸭梨 -> 设置 (图像, or ``tab``) -> 其他 (row faded) -> swiped -> 兑换奖励 modal. ``results``:
    what each 使用 tap brings ("layer": a 「恭喜获得」 layer, a BANNERS key: that banner over the modal for
    ``banner_reads`` frames, then the modal again with the code still in the field, "nothing": no change, "popup": an
    unknown dialog). ``field``: what the modal's field holds when it opens. ``typed``: what the field reads after a text
    input (default: the text). ``screens``: frames shown instead, keyed by the number of touches sent. ``stop_on``: the
    touch after which the run is stopped. ``start``: where the game is when the task starts. ``settle_after``: the faded
    row settles by itself after that many 其他 frames. ``close_to``: where the modal's ✕ leads. ``fade_reads``: frames of a
    fading banner (pink band half gone, no text read, the modal's title readable again) after it. ``result_field``: what
    the field reads while the banner shows. ``with_banner``: what else shows with the banner ("layer": the reward
    layer's texts, "price": a 「¥6」 label, "close": another popup's close mark)."""

    def __init__(self, results=(), *, field="", typed=None, forbidden=(), screens=None, stop_on=None, start="hud",
                 banner_reads=2, tab="settings", settle_after=None, close_to="scrolled", fade_reads=0,
                 result_field=None, with_banner=None, layer_stays=False, dismiss_field=None, layer_text=False,
                 layer_strip=False, typed_lag=0, lag_strip=True, lag_modal=True, row_reads=()):
        self.where, self.field, self.focused, self.banner, self.banner_left = start, field, False, "", 0
        self.results, self.typed, self.forbidden = list(results), typed, list(forbidden)
        self.screens, self.stop_on, self.banner_reads, self.tab = dict(screens or {}), stop_on, banner_reads, tab
        self.settle_after, self.other_reads, self.close_to = settle_after, 0, close_to
        self.touches, self.texts, self.rt, self.sources = [], [], None, []
        self.fade_reads, self.fade_left, self.result_field, self.with_banner = fade_reads, 0, result_field, with_banner
        # The success layer: ``layer_stays`` (the dismissal tap does nothing), ``dismiss_field`` (what the field reads
        # once the modal is back), ``layer_text`` (text read around the dismissal point), ``layer_strip`` (the input
        # strip still open under the layer).
        self.layer_stays, self.dismiss_field, self.layer_text, self.layer_strip = (layer_stays, dismiss_field,
                                                                                   layer_text, layer_strip)
        # ``typed_lag``: frames after a text input on which the field shows the text with neither the placeholder nor
        # the clear X yet (the client run of 2026-12-06 19:26, code 11); ``lag_left`` counts them down.
        # lag_strip: the strip open then; lag_modal: the frames read as the modal (else another dialog)
        self.typed_lag, self.lag_left, self.lag_strip, self.lag_modal = typed_lag, 0, lag_strip, lag_modal
        self.in_lag = False  # the frame being shown is one of them
        # ``row_reads``: for the successive frames of 其他 (faded or swiped), whether the row's 使用 is read (False: OCR
        # flicker, as on client run 5's tap frame, which read 「使用.」); every later frame reads it.
        self.row_reads = list(row_reads)

    def frame(self):
        frame = np.zeros((720, 1280, 3), np.uint8)
        if self.where in ("modal", "banner", "fade"):
            if self.focused and (self.lag_strip or not self.in_lag):
                frame[665:720, :] = 255
            if self.field:
                x, y, w, h = redeem.USE_FACE
                frame[y:y + h, x:x + w] = GOLD
        if self.where == "layer" and self.layer_strip:
            frame[665:720, :] = 255
        if self.where == "banner":
            frame[192:232, 310:970] = PINK
        if self.where == "fade":  # about half the band still pink: neither a banner nor gone
            x, y, w, h = redeem.BANNER_BAND
            frame[y:y + h, x:x + w // 2] = PINK
        return frame

    def recognize(self, node, override=None):
        where = self.where
        modal, body = where in ("modal", "fade"), where in ("modal", "banner", "fade")
        settings = where in ("settings", "control", "other", "scrolled", "flicker", "oflicker") or body
        if node == pages.FORBIDDEN:
            rows = list(self.forbidden) + ([("全部恢复默认", RESET)] if settings else [])
            if where == "banner" and self.with_banner == "price":
                rows.append(("¥6", [700, 420, 60, 30]))
            expected = (override or {}).get("expected", pages.FORBIDDEN_WORDS)
            return result([row(text, box) for text, box in rows if re.search(expected, text)])
        if node in (actions.QUIT_TITLE, actions.QUIT_CANCEL):
            return MISS
        if node == actions.MODAL_CLOSE:
            if where == "banner" and self.with_banner == "close":
                return result([row("", [1100, 120, 36, 36])])
            return result([row("", CLOSE)]) if modal or where == "popup" else MISS
        if node in (actions.HUD_DUCK, actions.DUCK_EXPOSED, actions.HUD_DUCK_LIT):  # the duck, exposed (risk 158)
            return result([row("", DUCK)]) if where == "hud" else MISS
        if node == actions.DUCK.tap:  # its tap region, on its artwork
            return result([row("", [60, 50, 20, 16])]) if where == "hud" else MISS
        if node == actions.BACK_ARROW:
            return result([row("", BACK)]) if where in ("menu", "settings", "control", "other", "scrolled", "flicker",
                                                        "oflicker") else MISS
        if node == redeem.MENU_SETTINGS:
            return result([row("", GEAR)]) if where == "menu" else MISS
        if node == redeem.OTHER_TAB:
            return result([row("其他", OTHER)]) if settings else MISS
        if node == redeem.IMAGE_CONTENT:
            return result([row("基础设置", IMAGE_HEADER)]) if where == "settings" else MISS
        if node == redeem.ROW_LABEL:
            return result({"other": [row("兑换码", HEADER)], "oflicker": [row("兑换码", HEADER)],
                           "scrolled": [row("兑换码", HEADER_SCROLLED), row("兑换码", ROW_LABEL)],
                           "flicker": [row("兑换码", HEADER_SCROLLED), row("兑换码", ROW_LABEL)]}.get(where, []))
        if node == redeem.ROW_USE:
            return result({"other": [row("使用", ROW_USE_FADED)], "scrolled": [row("使用", ROW_USE)]}.get(where, []))
        if node == redeem.PLACEHOLDER:
            return result([row("点击此处输入兑换码", PLACEHOLDER)]) if body and not self.field and not self.in_lag else MISS
        if node == redeem.CLEAR:
            return result([row("", CLEAR)]) if body and self.field and not self.in_lag else MISS
        if node == redeem.FIELD:
            return result([row(self.field, FIELD)]) if body and self.field else MISS
        if node == redeem.USE:
            return result([row("使用", USE)]) if body else MISS
        if node == redeem.BANNER:
            return result([row(self.banner, BANNER)]) if where == "banner" else MISS
        if node == actions.PAGE_TITLE and (override or {}).get("roi") == redeem.DISMISS_CLEAR:
            return result([row("活动", [560, 670, 60, 24])]) if where == "layer" and self.layer_text else MISS
        if node in (redeem.LAYER_TITLE, redeem.LAYER_HINT):
            layer = where == "layer" or (where == "banner" and self.with_banner == "layer")
            return result([row("恭喜获得", [570, 165, 136, 42])]) if layer else MISS
        return MISS

    def snapshot(self, where):
        """The frame the game would show at ``where`` (for scripted screens)."""
        saved, self.where = self.where, where
        try:
            screen = {"hud": HUD, "menu": MENU, "settings": SETTINGS, "control": SETTINGS, "other": SETTINGS,
                      "scrolled": SETTINGS, "flicker": SETTINGS, "oflicker": SETTINGS, "modal": MODAL,
                      "fade": MODAL}.get(where, UNKNOWN)
            return screen, self.frame(), (lambda w: lambda node, override=None: self._at(w, node, override))(where)
        finally:
            self.where = saved

    def _at(self, where, node, override):
        saved, self.where = self.where, where
        try:
            return self.recognize(node, override)
        finally:
            self.where = saved

    def screen_now(self, rt):
        if rt.stopped:
            return None, None, None
        if self.screens.get(len(self.touches)):
            shown = self.screens[len(self.touches)].pop(0)
            return shown() if callable(shown) else shown  # a callable: built when shown (altered below)
        self.in_lag = self.lag_left > 0
        if self.in_lag:
            self.lag_left -= 1
            shown = self.snapshot(self.where)
            return shown if self.lag_modal else (UNKNOWN, *shown[1:])
        if self.where == "other":
            self.other_reads += 1
            if self.settle_after is not None and self.other_reads > self.settle_after:
                self.where = "scrolled"
        elif self.where == "banner":
            if self.banner_left <= 0:
                self.where, self.banner, self.fade_left = "fade", "", self.fade_reads
                self.field = self.restore_field
            self.banner_left -= 1
        if self.where == "fade":
            if self.fade_left <= 0:
                self.where = "modal"
            self.fade_left -= 1
        if self.where in ("other", "scrolled") and self.row_reads and not self.row_reads.pop(0):
            return self.snapshot({"other": "oflicker", "scrolled": "flicker"}[self.where])
        return self.snapshot(self.where)

    def touched(self, what):
        self.touches.append(what)
        if self.stop_on == what:
            self.rt.stopped = True

    def action(self, name, source_frame=None, **fields):
        assert source_frame is not None
        self.sources.append(source_frame)
        if name == "Swipe":
            assert self.where == "other" and fields["duration"] == redeem.SWIPE_MS
            self.where = "scrolled"
            self.touched(("swipe", tuple(fields["begin"]), tuple(fields["end"])))
            return True
        target = list(fields["target"])
        if target == DUCK_POINT and self.where == "hud":
            self.where, what = "menu", "duck"
        elif target == GEAR and self.where == "menu":
            self.where, what = self.tab, "gear"
        elif target == OTHER and self.where == "settings":
            self.where, what = "other", "other"
        elif target == ROW_USE and self.where == "scrolled":
            self.where, what = "modal", "row"
        elif target == PLACEHOLDER and self.where == "modal":
            self.focused, what = True, "field"
        elif target == CLEAR and self.where == "modal":
            self.field, self.focused, what = "", False, "clear"
        elif target == USE and self.where == "modal":
            what, outcome = "use", self.results.pop(0)
            if outcome in ("layer", "popup"):
                self.where = outcome
            elif outcome in BANNERS:
                self.where, self.banner, self.banner_left = "banner", BANNERS[outcome], self.banner_reads
                self.restore_field = self.field
                self.field = self.result_field or self.field
        elif target == list(redeem.DISMISS_POINT) and self.where == "layer":
            what = "dismiss"
            if not self.layer_stays:
                self.where = "modal"
                self.field = self.dismiss_field or self.field
        elif target == CLOSE and self.where == "modal":
            self.where, what = self.close_to, "close"
        elif target == BACK and self.where in ("scrolled", "menu"):
            self.where, what = {"scrolled": "menu", "menu": "hud"}[self.where], "back"
        else:
            raise AssertionError(f"unexpected tap {target} on {self.where}")
        self.touched(what)
        return True

    def send_text(self, rt, text, source_frame, *, not_after):
        # not_after: the confirming frame's deadline pages.input_text_on_screen passes since P2 (finite, required)
        assert self.where == "modal" and self.focused and not self.field and source_frame is not None
        assert isinstance(not_after, float) and math.isfinite(not_after)
        self.texts.append(text)
        self.field = self.typed or text
        self.lag_left = self.typed_lag
        return True


ACCOUNT = "0123456789abcdef"  # the account key identify() gives in these runs (android.account)
STARTED, CONFIRMED = object(), object()  # the frames the account was told and confirmed on


def play(game, codes=("ABC123",), record=None, identify=None, legacy=None, confirm=None, valid=None):
    """``identify`` / ``confirm``: replace android.account.identify and confirm (default: ACCOUNT, told on
    STARTED and confirmed on CONFIRMED); ``valid``: rt._frame_still_valid (default: every frame current);
    ``legacy``: a record written where the data directory kept it before the per-account split."""
    rt = SimpleNamespace(stopped=False, logs=[], key=Mock(side_effect=AssertionError("shared named action")),
                         _frame_still_valid=Mock(side_effect=valid or (lambda frame: True)),
                         pause=Mock(return_value=True),
                         diagnostic=Mock(), TOUCH_KEY_ATTEMPTS=3, action=game.action)
    rt.log = rt.logs.append
    game.rt = rt
    root = Path(tempfile.mkdtemp())
    for path, items, owner in ((redeem.Record(root, ACCOUNT).path, record, {"account": ACCOUNT}),
                               (root.joinpath(*redeem.LEGACY_RECORD_FILE), legacy, {})):
        if items:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({**owner, "items": {
                code: {"outcome": outcome, "confirmed_at": "2026-11-26T00:00:00+00:00"}
                for code, outcome in items.items()}}), encoding="utf-8")
    with patch.object(pages, "screen_now", side_effect=game.screen_now), \
            patch.object(pages, "send_text", side_effect=game.send_text), \
            patch.object(account, "identify",
                         side_effect=identify or (lambda rt_: account.Binding(ACCOUNT, STARTED))), \
            patch.object(account, "confirm",
                         side_effect=confirm or (lambda rt_, binding: account.Binding(binding.key, CONFIRMED))), \
            patch("android.paths.DATA_ROOT", root), \
            patch("time.monotonic", side_effect=itertools.count(0, .25).__next__):
        outcome = redeem.run(rt, [(code, False) for code in codes])
    rt.record = redeem.Record(root, ACCOUNT).outcomes()
    rt.root = root
    return outcome, rt


def stops(rt):
    return [c for c in rt.diagnostic.call_args_list if c.args[0].startswith("android_redeem_stop_")]


ENTRY = ["duck", "gear", "other", ("swipe", (700, 520), (700, 300)), "row", "field"]
TITLE_UNREAD = Screen("unknown", reason=actions.TITLE_UNREAD)  # a lit back arrow, the title not read (pages.half_read)
HUD_UNREAD = Screen("unknown", reason=actions.HUD_TEXT_UNREAD)  # the lit duck, the shortcut row not read


def altered(shot, *, screen=None, hide=(), read=None):
    """``shot`` (a snapshot) as OCR flicker beside a scene particle shows it: the nodes in ``hide`` not read, those in
    ``read`` read as given, classified as ``screen`` (when given)."""
    shown, frame, recognize = shot
    read = dict(read or {})

    def again(node, override=None):
        if node in hide:
            return MISS
        return read[node] if node in read else recognize(node, override)
    return (shown if screen is None else screen), frame, again


def later(game, where, **changes):
    """A scripted frame built when it is shown (the game's field and focus then), altered as ``changes`` say."""
    return lambda: altered(game.snapshot(where), **changes)


HOLDER = result([row("点击此处输入兑换码", PLACEHOLDER)])  # the placeholder read (scripted over another field)


def left(game):
    """The scripted frames not shown yet, by touch count."""
    return {n: len(frames) for n, frames in game.screens.items() if frames}


class FlowTests(unittest.TestCase):
    def test_each_code_is_typed_read_back_and_submitted_once_and_each_banner_is_recorded(self):
        codes = ("USED1", "OLD2", "BAD3", "BUSY4")
        game = Game(["already_used", "expired", "invalid", "cooldown"])
        outcome, rt = play(game, codes)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches[:6], ENTRY)
        self.assertEqual(game.texts, list(codes))
        self.assertEqual(game.touches.count("use"), len(codes))  # never a second submit, a cooldown included
        self.assertEqual(game.touches[-3:], ["close", "back", "back"])
        self.assertEqual(rt.record, {"USED1": "already_used", "OLD2": "expired", "BAD3": "expired",
                                     "BUSY4": "cooldown"})
        for words in ("兑换码「USED1」已使用过", "兑换码「OLD2」已过期或无效", "兑换码「BUSY4」提示操作太频繁，本次不再提交它",
                      "兑换码输入框读回「USED1」，与兑换码一致。"):
            self.assertTrue(any(words in line for line in rt.logs), (words, rt.logs))
        # Each later code: after the banner has gone, the field still holds the previous code: its X, then the field.
        uses = [i for i, t in enumerate(game.touches) if t == "use"]
        for before, after in zip(uses, uses[1:]):
            self.assertEqual(game.touches[before + 1:after], ["clear", "field"])
        self.assertEqual(stops(rt), [])
        rt.key.assert_not_called()  # the shared named action (which taps 取消 and tries again) is not used

    def test_the_device_run_banner_is_waited_out_before_the_next_code(self):
        game = Game(["already_used", "already_used"], banner_reads=8)
        outcome, rt = play(game, ("拾光二载暖赴新章", "NEXT"))
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(rt.record, {"拾光二载暖赴新章": "already_used", "NEXT": "already_used"})

    def test_a_banner_that_never_goes_stops_before_the_next_code(self):
        game = Game(["already_used", "already_used"], banner_reads=10 ** 6)
        outcome, rt = play(game, ("USED1", "NEXT"))
        self.assertFalse(outcome)
        self.assertEqual(game.touches.count("use"), 1)
        self.assertEqual(game.touches[-1], "use")
        self.assertEqual(len(stops(rt)), 1)

    def test_recorded_codes_are_skipped_as_on_the_pc(self):
        done = {"A": "redeemed", "B": "already_used", "C": "expired", "D": "cooldown"}
        self.assertEqual(redeem.pending_codes([("A", False), ("B", True), ("C", False), ("C2", False), ("D", False)],
                                              done), ["C2", "D"])
        self.assertEqual(redeem.pending_codes([("C", True)], done), ["C"])  # an expired code entered by hand
        game = Game()
        outcome, rt = play(game, ("A", "B"), record=done)
        self.assertTrue(outcome)
        self.assertEqual(game.touches, [])
        self.assertIn("兑换码领取：暂无待兑换的新兑换码，跳过。", rt.logs)

    def test_with_nothing_pending_a_leftover_modal_is_left_the_verified_way(self):
        game = Game(start="modal", field="USED1")
        outcome, rt = play(game, ("A",), record={"A": "already_used"})
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, ["close", "back", "back"])
        for start in ("layer", "popup"):
            with self.subTest(start=start):
                game = Game(start=start)
                outcome, rt = play(game, ("A",), record={"A": "already_used"})
                self.assertFalse(outcome)
                self.assertEqual(game.touches, [])
                self.assertEqual(len(stops(rt)), 1)

    def test_an_account_that_cannot_be_told_refuses_before_the_record_is_used(self):
        # Per-account records: the account from the HUD comes after the way back to it and before the record; when
        # it cannot be told nothing is submitted and nothing is skipped or recorded, the frames saved (UID masked).
        def unidentified(rt_):
            raise account.Unidentified("两张截图上读到的 UID 不一样", ["frame 1", "frame 2"])
        for start, touches in (("hud", []), ("modal", ["close", "back", "back"])):
            with self.subTest(start=start):
                game = Game(["already_used"], start=start, field="USED1" if start == "modal" else "")
                outcome, rt = play(game, ("A",), record={"A": "already_used"}, identify=unidentified)
                self.assertFalse(outcome)
                self.assertEqual((game.touches, game.texts, rt.record), (touches, [], {"A": "already_used"}))
                self.assertEqual([c.kwargs["image"] for c in stops(rt)], ["frame 1", "frame 2"])
                self.assertIn("认不出现在登录的是哪个游戏账号（两张截图上读到的 UID 不一样），不知道该用哪个账号的兑换码记录，没有兑换",
                              rt.logs[-1])
        game = Game(["already_used"])
        outcome, rt = play(game, ("A",), identify=lambda rt_: None)  # stopped while reading: no failure line
        self.assertFalse(outcome)
        self.assertEqual((game.touches, rt.logs), ([], []))

    def test_another_account_after_the_collection_is_never_given_the_first_ones_record(self):
        # Account review round 1, finding 2: the account is confirmed on a fresh HUD after the (blocking) collection
        # and before the record decides anything; another account there skips nothing and submits nothing.
        def other(rt_, binding):
            raise account.Unidentified("现在登录的不是开始时认出的那个游戏账号", ["fresh hud"])
        game = Game(["already_used"])
        outcome, rt = play(game, ("A", "B"), record={"A": "already_used"}, confirm=other)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.texts, rt.record), ([], [], {"A": "already_used"}))
        self.assertIn("现在登录的不是开始时认出的那个游戏账号", rt.logs[-1])
        self.assertNotIn("兑换码领取：暂无待兑换的新兑换码，跳过。", rt.logs)

    def test_a_focus_change_after_the_confirmation_stops_before_the_next_record_or_submit(self):
        # The modal shows no UID: a focus change (pause, resume, another account possibly) voids the confirmation;
        # the result in hand is not recorded and no further code is submitted.
        game = Game(["already_used", "already_used"])
        outcome, rt = play(game, ("A", "B"),
                           valid=lambda frame: frame is not CONFIRMED or game.touches.count("use") == 0)
        self.assertFalse(outcome)
        self.assertEqual((game.touches.count("use"), rt.record), (1, {}))
        self.assertIn("确认游戏账号之后焦点变过（可能换了账号），兑换码「A」的结果没有记录", rt.logs[-1])

    def test_the_field_between_empty_and_filled_after_the_text_is_waited_through(self):
        # The client run of 2026-12-06 19:26 stopped on code 11's first frame after the text: the text in the field,
        # neither the placeholder nor the clear X read yet, the strip open. Such frames are waited through; the code
        # is read back and submitted once.
        game = Game(["already_used", "already_used"], typed_lag=3)
        outcome, rt = play(game, ("USED1", "USED2"))
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches.count("use"), 2)
        self.assertEqual(stops(rt), [])
        # Still that state when FIELD_WAIT runs out: stopped, nothing submitted.
        game = Game(["already_used"], typed_lag=60)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertNotIn("use", game.touches)
        self.assertEqual([c.args[1] for c in stops(rt)], ["输入兑换码超时"])
        # The same field with the strip closed is no field being typed into: it stops at once, nothing submitted.
        game = Game(["already_used"], typed_lag=3, lag_strip=False)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertNotIn("use", game.touches)
        self.assertEqual([c.args[1] for c in stops(rt)], ["输入兑换码时出现了不该出现的画面"])
        # Nor is a frame that is not the recognised modal (another dialog over it), strip or not.
        game = Game(["already_used"], typed_lag=3, lag_modal=False)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertNotIn("use", game.touches)
        self.assertEqual([c.args[1] for c in stops(rt)], ["输入兑换码时出现了不该出现的画面"])

    def test_a_focus_change_while_the_code_is_typed_stops_before_the_submit(self):
        # P4 review round 1, finding 2: the binding checked before filling, lost while filling: the 使用 tap's frames
        # check it too, so nothing is submitted and nothing recorded.
        game = Game(["already_used"])
        outcome, rt = play(game, ("A",), valid=lambda frame: frame is not CONFIRMED or not game.texts)
        self.assertFalse(outcome)
        self.assertEqual(game.texts, ["A"])  # typed
        self.assertEqual((game.touches.count("use"), rt.record), (0, {}))  # never submitted, nothing recorded

    def test_only_the_classified_outcome_is_kept(self):
        game = Game(["already_used", "cooldown"])
        outcome, rt = play(game, ("A", "B"))
        self.assertTrue(outcome, rt.logs)
        data = json.loads(redeem.Record(rt.root, ACCOUNT).path.read_text(encoding="utf-8"))
        self.assertEqual({code: sorted(entry) for code, entry in data["items"].items()},
                         {"A": ["confirmed_at", "outcome"], "B": ["confirmed_at", "outcome"]})

    def test_the_record_kept_before_the_split_is_not_this_accounts(self):
        # The data directory's old un-keyed record belongs to an unknown account: its codes are tried again here,
        # and it is left as it was.
        game = Game(["already_used"])
        outcome, rt = play(game, ("A",), legacy={"A": "redeemed"})
        self.assertTrue(outcome, rt.logs)
        self.assertEqual((game.texts, rt.record), (["A"], {"A": "already_used"}))
        legacy = json.loads(rt.root.joinpath(*redeem.LEGACY_RECORD_FILE).read_text(encoding="utf-8"))
        self.assertEqual({code: v["outcome"] for code, v in legacy["items"].items()}, {"A": "redeemed"})

    def test_a_filled_field_is_cleared_by_its_x_before_the_field_is_tapped(self):
        game = Game(["already_used"], field="LEFTOVER")
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches[4:7], ["row", "clear", "field"])
        self.assertEqual(game.texts, ["ABC123"])

    def test_a_field_that_reads_other_text_is_never_submitted(self):
        for typed in ("ABCI23", "ABC 123"):  # inner whitespace is not stripped away either
            with self.subTest(typed=typed):
                game = Game(["already_used"], typed=typed)
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertNotIn("use", game.touches)
                self.assertEqual(game.touches[-1], "field")  # nothing after the input, not even the way back
                self.assertEqual(len(stops(rt)), 1)
                # What the field read is in the saved scene only, never in the user message.
                self.assertIn(f"输入框读回的不是兑换码「ABC123」，没有提交（读到「{typed}」）", stops(rt)[0].args[1])
                self.assertFalse(any(typed in line for line in rt.logs), rt.logs)
                self.assertEqual(rt.record, {})

    def test_an_unknown_result_or_a_reward_layer_stops_with_that_frame_and_records_nothing(self):
        for results, words in ((["nothing"], "没有看到认得的提示条"), (["other"], "提示条认不出（读到「请输入兑换码」）"),
                               (["popup"], "认不出的画面")):
            with self.subTest(results=results):
                game = Game(results)
                outcome, rt = play(game, ("ABC123", "NEXT"))
                self.assertFalse(outcome)
                self.assertEqual(game.touches[-1], "use")
                self.assertEqual(game.texts, ["ABC123"])
                self.assertEqual(len(stops(rt)), 1)
                self.assertIn(words, stops(rt)[0].args[1])
                self.assertIsNotNone(stops(rt)[0].kwargs["image"])
                self.assertEqual(rt.record, {})

    def test_a_stop_before_the_text_input_sends_no_text(self):
        game = Game(["already_used"], stop_on="field")
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.texts, [])
        self.assertEqual(game.touches[-1], "field")

    def test_a_uid_pasted_as_a_code_is_never_typed_journalled_or_recorded(self):
        # Account review round 2, finding 6: the manual parser accepts UID + digits, and the code's raw text went to
        # the input journal and became the record's key once the game answered 「无效」.
        fake = "123456789"  # the documented fake UID (scripts/check_uid_literals.py)
        game = Game(["invalid"])
        outcome, rt = play(game, (f"UID{fake}", "ABC1", fake))
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.texts, ["ABC1"])
        self.assertEqual(rt.record, {"ABC1": "expired"})
        items = json.loads(redeem.Record(rt.root, ACCOUNT).path.read_text(encoding="utf-8"))["items"]
        self.assertNotIn(fake, json.dumps(items))
        self.assertTrue(any("有 2 个候选兑换码像游戏 UID" in line for line in rt.logs), rt.logs)
        self.assertFalse(any(fake[:5] in line for line in rt.logs))
        kept, dropped = redeem.without_uids([(f"UID{fake}", True), ("NIKKI2025", True), (f"LID {fake}", False)])
        self.assertEqual((kept, dropped), ([("NIKKI2025", True)], 2))
        with self.assertRaises(ValueError):
            redeem.Record(rt.root, ACCOUNT).record(f"UID{fake}", "expired")

    def test_a_forbidden_word_next_to_the_row_refuses_the_tap_and_ends_all_input(self):
        game = Game(["already_used"], forbidden=[("退出登录", [940, 615, 100, 30])])
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertNotIn("row", game.touches)
        self.assertEqual(game.touches[-1], ("swipe", (700, 520), (700, 300)))
        self.assertFalse(any("退出登录" in line for line in rt.logs), rt.logs)  # a fixed refusal for the user
        self.assertTrue(any("危险按钮" in line for line in rt.logs), rt.logs)
        self.assertEqual(len(stops(rt)), 1)  # the refusing frame is saved, with the row that refused
        self.assertIn("退出登录", stops(rt)[0].args[1])
        self.assertIsNotNone(stops(rt)[0].kwargs["image"])

    def test_a_row_that_settles_before_the_swipe_is_tapped_without_a_swipe(self):
        game = Game(["already_used"], settle_after=1)
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches[:5], ["duck", "gear", "other", "row", "field"])

    def test_a_row_use_unread_on_tap_frames_is_read_again_and_tapped_only_on_two_frames_that_read_it(self):
        # Client run 5 (2026-12-07 00:55): the swiped row's 使用 read 「使用.」 beside a scene particle on the tap frame.
        # [the tab switch's wait, 其他 first look, swipe decide, swipe confirm, settle wait, row decide, row confirm, ...]
        for reads in ([True, True, True, True, True, False, False],  # the row tap's deciding frame twice
                      [True, True, True, True, True, True, False],  # its confirming frame
                      [True, True, True, True, False, False, True, False, True, False],  # the wait, then both kinds
                      [True, False, True, True, False, True, True]):  # the first look, the swipe's confirming frame
            game = Game(["already_used"], row_reads=reads)
            outcome, rt = play(game)
            self.assertTrue(outcome, (reads, rt.logs))
            self.assertEqual(game.touches[:6], ENTRY, reads)
            self.assertEqual(stops(rt), [])

    def test_a_row_use_that_never_reads_stops_within_the_wait_without_the_row_tap(self):
        game = Game(["already_used"], row_reads=[True] * 5 + [False] * 200)
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ENTRY[:4])
        self.assertEqual(len(stops(rt)), 1)
        self.assertGreater(len(game.row_reads), 150)  # stopped within the wait, not after reading every frame
        game = Game(["already_used"], row_reads=[False] * 200)  # the unswiped row never read: no swipe either
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ENTRY[:3])
        self.assertEqual(len(stops(rt)), 1)

    def test_another_screen_while_the_row_is_unread_still_stops_at_once(self):
        game = Game(["already_used"])  # after the swipe: the settled row, then the row tap's frames
        game.screens[4] = [game.snapshot("scrolled"), game.snapshot("flicker"), QUIT]
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ENTRY[:4])
        self.assertEqual(len(stops(rt)), 1)
        self.assertIs(stops(rt)[0].kwargs["image"], QUIT[1])

    def test_another_settings_tab_stops_on_its_first_frame(self):
        # 控制 (neither tab's content read) is waited through within OPEN_WAIT, then stops; 图像 after the ✕ at once.
        game = Game(["already_used"], tab="control")
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "gear"])
        self.assertEqual(len(stops(rt)), 1)
        game = Game(["already_used"], close_to="settings")  # the ✕ led to 图像, not 其他
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches[-1], "close")
        self.assertEqual(len(stops(rt)), 1)

    def test_a_quit_dialog_on_an_entry_or_return_tap_frame_stops_with_that_frame(self):
        game = Game(["already_used"])
        hud = game.snapshot("hud")
        game.screens = {0: [hud, hud, hud, QUIT]}  # the duck tap's confirming frame
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, [])
        self.assertIs(stops(rt)[0].kwargs["image"], QUIT[1])
        game = Game(["already_used"])
        scrolled = game.snapshot("scrolled")
        game.screens = {8: [scrolled, scrolled, scrolled, QUIT]}  # after the ✕: the back tap's confirming frame
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches[-1], "close")
        self.assertIs(stops(rt)[0].kwargs["image"], QUIT[1])

    def test_a_success_layer_is_dismissed_once_and_recorded_after_the_modal_shows_the_code_again(self):
        game = Game(["already_used", "layer", "expired"])
        outcome, rt = play(game, ("USED1", "为暖暖攒下生日祝福", "OLD3"))
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(rt.record, {"USED1": "already_used", "为暖暖攒下生日祝福": "redeemed", "OLD3": "expired"})
        self.assertEqual(game.touches.count("dismiss"), 1)
        at = game.touches.index("dismiss")
        self.assertEqual(game.touches[at - 1:at + 3], ["use", "dismiss", "clear", "field"])  # then the next code
        self.assertIn("兑换码「为暖暖攒下生日祝福」兑换成功。", rt.logs)
        self.assertIn("兑换码领取：成功兑换 1 个兑换码。", rt.logs)

    def test_a_success_layer_that_cannot_be_confirmed_records_nothing(self):
        for options, touched, words in (
                ({"layer_stays": True}, True, "关闭「恭喜获得」奖励层"),
                ({"dismiss_field": "OTHER"}, True, "不是刚提交的「ABC123」，没有记录"),
                ({"layer_text": True}, False, "奖励层在点空白处之前变了"),
                ({"layer_strip": True}, False, "奖励层在点空白处之前变了"),
                ({"with_banner": "layer"}, False, "奖励层和提示条同时出现")):
            with self.subTest(options=options):
                results = ["already_used"] if "with_banner" in options else ["layer"]
                game = Game(results, **options)
                outcome, rt = play(game, ("ABC123", "NEXT"))
                self.assertFalse(outcome)
                self.assertEqual(rt.record, {})
                self.assertEqual(game.touches.count("dismiss"), int(touched))
                self.assertEqual(game.touches[-1], "dismiss" if touched else "use")
                self.assertEqual(len(stops(rt)), 1)
                self.assertIn(words, stops(rt)[0].args[1])

    def test_a_fading_banner_is_waited_out_before_any_tap_on_the_modal(self):
        game = Game(["already_used", "expired"], fade_reads=3)  # the 「清空」 tap on a fading frame would raise
        outcome, rt = play(game, ("USED1", "OLD2"))
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(rt.record, {"USED1": "already_used", "OLD2": "expired"})
        tap = redeem.banner_pink
        half = np.zeros((720, 1280, 3), np.uint8)
        x, y, w, h = redeem.BANNER_BAND
        half[y:y + h, x:x + w // 2] = PINK
        self.assertFalse(redeem.quiet(half))  # 0.5: not a banner to read, not gone either
        self.assertLess(tap(half), redeem.BANNER_PINK)

    def test_the_pink_score_counts_both_hue_ranges_together(self):
        import cv2
        x, y, w, h = redeem.BANNER_BAND
        frame = np.zeros((720, 1280, 3), np.uint8)
        hsv = np.zeros((h, w, 3), np.uint8)
        hsv[:, :] = (100, 10, 120)  # grey
        hsv[:, :round(w * .28)] = (172, 80, 240)  # pink just below red's wrap-around
        hsv[:, round(w * .28):round(w * .54)] = (4, 80, 240)  # pink just above it
        frame[y:y + h, x:x + w] = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
        self.assertAlmostEqual(redeem.banner_pink(frame), .54, delta=.02)
        self.assertFalse(redeem.quiet(frame))  # each range alone (0.28, 0.26) would pass as gone

    def test_a_banner_is_recorded_only_with_the_submitted_code_still_in_the_field(self):
        game = Game(["already_used"], result_field="PROBE123")
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(rt.record, {})
        self.assertIn("不是刚提交的「ABC123」，没有记录", stops(rt)[0].args[1])

    def test_a_banner_with_a_reward_layer_another_popup_or_prices_is_not_recorded(self):
        for with_banner, words in (("close", "别的弹窗的关闭标记"), ("price", "价格或购买")):
            with self.subTest(with_banner=with_banner):
                game = Game(["already_used"], with_banner=with_banner)
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual(rt.record, {})
                self.assertEqual(game.touches[-1], "use")
                self.assertIn(words, stops(rt)[0].args[1])

    def test_the_first_settings_frame_with_a_tab_read_decides_the_tab(self):
        # 设置 with neither tab's content read (控制 looks the same as 图像 with its header not read) is waited through;
        # the 图像 frame after it decides.
        game = Game(["already_used"])
        control = game.snapshot("control")
        game.screens = {2: [control, control]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches[:6], ENTRY)
        # A 设置-like title that is not exactly 「设置」 still decides at once (refused with its title).
        game = Game(["already_used"])
        odd = (Screen("page", {"back": BACK}, title="设置 控制"), control[1], control[2])
        game.screens = {2: [odd, game.snapshot("settings")]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "gear"])
        self.assertIs(stops(rt)[0].kwargs["image"], odd[1])
        self.assertIn("「设置 控制」", stops(rt)[0].args[1])

    def test_a_settings_title_with_more_than_settings_is_refused(self):
        game = Game(["already_used"], start="control")
        _screen, frame, recognize = game.snapshot("control")
        odd = (Screen("page", {"back": BACK}, title="设置 控制"), frame, recognize)
        game.screens = {0: [odd]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, [])
        self.assertIn("「设置 控制」", stops(rt)[0].args[1])

    def test_a_user_stop_ends_the_task_without_a_failure_line(self):
        rt = SimpleNamespace(stopped=False, log=Mock())
        self.assertFalse(redeem.fail(rt, "没能回到大世界"))
        rt.log.assert_called_once()
        rt.log.reset_mock()
        with patch("android.device.android_user_stop", return_value=True):
            self.assertFalse(redeem.fail(rt, "没能回到大世界"))
        rt.log.assert_not_called()

    def test_an_unexpected_screen_while_opening_stops_with_that_frame(self):
        popup = (UNKNOWN, np.zeros((720, 1280, 3), np.uint8),
                 lambda node, override=None: result([row("", CLOSE)]) if node == actions.MODAL_CLOSE else MISS)
        game = Game(["already_used"], screens={2: [popup]})  # after the gear: an unknown dialog, not 设置
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "gear"])
        self.assertEqual(len(stops(rt)), 1)
        self.assertIs(stops(rt)[0].kwargs["image"], popup[1])


class SettleTests(unittest.TestCase):
    """OCR flicker beside a scene particle (client run 5, 2026-12-07): a step reads fresh frames within its own wait
    while what it needs is not read yet; a tap still needs it on both of its own frames; another screen, or a reading
    that differs from what was decided, still stops at once."""

    def test_the_way_back_reads_unsettled_looks_again_and_taps_only_on_two_frames_that_read_the_target(self):
        game = Game(start="modal", field="USED1")
        m = later(game, "modal")
        body = later(game, "modal", screen=UNKNOWN)  # the field read, the modal's title not: no modal recognised
        nolabel = later(game, "scrolled", hide=(redeem.ROW_LABEL,))  # 设置 (其他) with 「兑换码」 not read
        s, menu = later(game, "scrolled"), later(game, "menu")
        titleless = later(game, "menu", screen=TITLE_UNREAD)
        blank = (UNKNOWN, np.zeros((720, 1280, 3), np.uint8), lambda node, override=None: MISS)  # a transition
        game.screens = {
            # the look (a transition, body, then the modal); the ✕: refused on body as the deciding frame, then as the
            # confirming one
            0: [blank, body, m, body, m, body, m, m],
            # the close wait (body, 设置 without its label), the look, the back arrow: deciding, then confirming frame
            1: [body, nolabel, s, nolabel, s, nolabel, s, nolabel, s, s],
            # leaving 设置 (unread label, unread title), the look, the menu's back arrow likewise
            2: [nolabel, titleless, menu, titleless, menu, titleless, menu, titleless, menu, menu],
            3: [later(game, "hud", screen=HUD_UNREAD)],  # leaving 美鸭梨: the HUD with its row not read
        }
        outcome, rt = play(game, ("A",), record={"A": "already_used"})
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, ["close", "back", "back"])
        self.assertEqual((stops(rt), left(game)), ([], {}))

    def test_a_banner_wait_on_the_way_back_waits_through_the_modal_body(self):
        game = Game(start="modal", field="USED1")
        body = later(game, "modal", screen=UNKNOWN)
        game.screens = {0: [later(game, "banner"), body, body, later(game, "modal")]}  # a banner fading, no text read
        outcome, rt = play(game, ("A",), record={"A": "already_used"})
        self.assertTrue(outcome, rt.logs)
        self.assertEqual((game.touches, stops(rt), left(game)), (["close", "back", "back"], [], {}))

    def test_an_unsettled_look_or_close_past_its_wait_stops_with_nothing_sent(self):
        game = Game(start="modal", field="USED1")
        game.screens = {0: [later(game, "modal", screen=UNKNOWN)] * 100}
        outcome, rt = play(game, ("A",), record={"A": "already_used"})
        self.assertFalse(outcome)
        self.assertEqual((game.touches, len(stops(rt))), ([], 1))
        self.assertGreater(left(game)[0], 50)  # stopped within OPEN_WAIT
        game = Game(start="modal", field="USED1")
        game.screens = {0: [later(game, "modal")] + [later(game, "modal", screen=UNKNOWN)] * 100}
        outcome, rt = play(game, ("A",), record={"A": "already_used"})
        self.assertFalse(outcome)
        self.assertEqual((game.touches, len(stops(rt))), ([], 1))
        self.assertGreater(left(game)[0], 50)
        game = Game(start="scrolled")
        game.screens = {0: [later(game, "scrolled", hide=(redeem.ROW_LABEL,))] * 100}
        outcome, rt = play(game, ("A",), record={"A": "already_used"})
        self.assertFalse(outcome)
        self.assertEqual((game.touches, len(stops(rt))), ([], 1))
        self.assertIn("不在「其他」页签", stops(rt)[0].args[1])

    def test_another_screen_or_tab_on_the_way_back_still_stops_at_once(self):
        game = Game(start="modal", field="USED1")
        game.screens = {0: [later(game, "modal"), later(game, "modal", screen=UNKNOWN), QUIT, later(game, "modal"),
                            later(game, "modal")]}
        outcome, rt = play(game, ("A",), record={"A": "already_used"})
        self.assertFalse(outcome)
        self.assertEqual((game.touches, len(stops(rt)), left(game)), ([], 1, {0: 2}))
        self.assertIs(stops(rt)[0].kwargs["image"], QUIT[1])
        game = Game(start="modal", field="USED1")  # the quit dialog, a field's placeholder read on it
        game.screens = {0: [later(game, "modal"), altered(QUIT, read={redeem.PLACEHOLDER: HOLDER}),
                            later(game, "modal"), later(game, "modal")]}
        outcome, rt = play(game, ("A",), record={"A": "already_used"})
        self.assertFalse(outcome)
        self.assertEqual((game.touches, left(game)), ([], {0: 2}))
        game = Game(start="modal", field="USED1")  # a banner (not quiet) on the ✕'s deciding frame
        game.screens = {0: [later(game, "modal"), later(game, "banner"), later(game, "modal"), later(game, "modal")]}
        outcome, rt = play(game, ("A",), record={"A": "already_used"})
        self.assertFalse(outcome)
        self.assertEqual((game.touches, left(game)), ([], {0: 2}))
        game = Game(start="layer")  # the 「恭喜获得」 layer is decided on its first frame, not read again as a transition
        game.screens = {0: [later(game, "layer")] * 30}
        outcome, rt = play(game, ("A",), record={"A": "already_used"})
        self.assertFalse(outcome)
        self.assertEqual((game.touches, left(game)), ([], {0: 29}))
        game = Game(start="scrolled")
        image = game.snapshot("settings")  # 图像 read on the back arrow's deciding frame
        game.screens = {0: [game.snapshot("scrolled"), image, game.snapshot("scrolled"), game.snapshot("scrolled")]}
        outcome, rt = play(game, ("A",), record={"A": "already_used"})
        self.assertFalse(outcome)
        self.assertEqual((game.touches, left(game)), ([], {0: 2}))
        self.assertIs(stops(rt)[0].kwargs["image"], image[1])

    def test_the_way_in_waits_through_fading_and_unread_frames_and_taps_only_on_two_frames_that_read_the_target(self):
        game = Game(["already_used"])
        fade = (UNKNOWN, np.zeros((720, 1280, 3), np.uint8),  # the menu fading in: its arrow matched, not lit yet
                lambda node, override=None: result([row("", BACK)]) if node == actions.BACK_ARROW else MISS)
        # The menu with its title unread and its arrow lit (as read_screen classifies it): no fading page, so only the
        # menu wait's half_read source lets it through.
        menu = later(game, "menu")
        titleless = later(game, "menu", screen=TITLE_UNREAD, read={actions.BACK_ARROW_LIT: result([row("", BACK)])})
        st = later(game, "settings")
        noheader = later(game, "settings", hide=(redeem.IMAGE_CONTENT,))  # neither tab's content read
        game.screens = {
            1: [fade, titleless, menu, titleless, menu, titleless, menu, menu],  # the menu wait, then the gear
            # the first 设置 frames, then the 其他 tab: refused on its label unread, then on the 图像 header unread
            2: [noheader, later(game, "settings", screen=TITLE_UNREAD), st,
                later(game, "settings", hide=(redeem.OTHER_TAB,)), st, noheader, st, st],
            3: [later(game, "settings"), later(game, "other", hide=(redeem.ROW_LABEL,))],  # the switch
            5: [later(game, "scrolled", hide=(redeem.ROW_LABEL,)), later(game, "modal", screen=UNKNOWN)],  # opening
        }
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches[:6], ENTRY)
        self.assertEqual((stops(rt), left(game), rt.record), ([], {}, {"ABC123": "already_used"}))

    def test_the_way_in_past_its_waits_or_on_another_screen_stops_with_nothing_more_sent(self):
        game = Game(["already_used"])
        game.screens = {2: [later(game, "settings", hide=(redeem.IMAGE_CONTENT,))] * 100}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "gear"])
        self.assertEqual([c.args[1] for c in stops(rt)], ["打开设置超时"])
        game = Game(["already_used"])
        game.screens = {1: [later(game, "menu")] + [later(game, "menu", screen=TITLE_UNREAD)] * 100}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, len(stops(rt))), (["duck"], 1))
        self.assertGreater(left(game)[1], 50)
        game = Game(["already_used"])
        game.screens = {2: [later(game, "settings", hide=(redeem.IMAGE_CONTENT,)), QUIT]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck", "gear"])
        self.assertIs(stops(rt)[0].kwargs["image"], QUIT[1])
        # The menu fading in is waited through only within pages.FADE_ALLOWANCE.
        fade = (UNKNOWN, np.zeros((720, 1280, 3), np.uint8),
                lambda node, override=None: result([row("", BACK)]) if node == actions.BACK_ARROW else MISS)
        game = Game(["already_used"])
        game.screens = {1: [fade] * 20}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual(game.touches, ["duck"])
        self.assertEqual([c.args[1] for c in stops(rt)], ["打开美鸭梨菜单时出现了不该出现的画面"])
        self.assertGreater(left(game)[1], 10)

    def test_the_field_steps_read_unsettled_frames_again_and_send_only_on_two_frames_that_read_the_state(self):
        game = Game(["already_used"], field="LEFTOVER")
        m, body = later(game, "modal"), later(game, "modal", screen=UNKNOWN)
        noclear = later(game, "modal", hide=(redeem.CLEAR,))  # filled, its X not read: neither empty nor filled
        noholder = later(game, "modal", hide=(redeem.PLACEHOLDER,))
        misread = later(game, "modal", read={redeem.FIELD: result([row("ABCI23", FIELD)])})
        nouse = later(game, "modal", hide=(redeem.USE,))
        game.screens = {
            # the modal opening, the settle wait, the X: refused on the deciding frame, then on the confirming one
            5: [body, m, body, m, body, m, noclear, m, m],
            6: [noholder, m, body, m, noholder, m, m],  # the cleared field's wait, then the field likewise
            # the focus wait, the text input likewise, a misread read-back, then 使用 likewise
            7: [noholder, m, body, m, noholder, m, m,
                later(game, "modal", screen=UNKNOWN, hide=(redeem.CLEAR,), read={redeem.PLACEHOLDER: HOLDER}),
                misread, misread, m, nouse, m, nouse, m, m],
        }
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual(game.touches, ENTRY[:5] + ["clear", "field", "use", "close", "back", "back"])
        self.assertEqual((game.texts, rt.record), (["ABC123"], {"ABC123": "already_used"}))
        self.assertEqual((stops(rt), left(game)), ([], {}))

    def test_a_field_step_past_its_wait_stops_with_nothing_sent(self):
        game = Game(["already_used"], field="LEFTOVER")
        game.screens = {5: [later(game, "modal")] * 2 + [later(game, "modal", screen=UNKNOWN)] * 100}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.texts, len(stops(rt))), (ENTRY[:5], [], 1))
        self.assertGreater(left(game)[5], 50)
        game = Game(["already_used"])
        game.screens = {6: [later(game, "modal")] * 4 + [later(game, "modal", hide=(redeem.USE,))] * 100}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.texts, rt.record, len(stops(rt))), (ENTRY, ["ABC123"], {}, 1))
        self.assertGreater(left(game)[6], 50)

    def test_a_field_step_on_a_differing_reading_or_another_screen_stops_at_once(self):
        game = Game(["already_used"], field="LEFTOVER")
        empty = later(game, "modal", screen=UNKNOWN, hide=(redeem.CLEAR,),  # the field read empty on the X's frame
                      read={redeem.PLACEHOLDER: result([row("点击此处输入兑换码", PLACEHOLDER)])})
        game.screens = {5: [later(game, "modal")] * 2 + [empty] + [later(game, "modal")] * 2}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, len(stops(rt)), left(game)), (ENTRY[:5], 1, {5: 2}))
        # 使用 not read, then a frame that is not everything the submit needs: the body without the modal, a banner
        # fading, 使用 not gold, a misread field. Stopped there, nothing submitted.
        for odd in ("body", "fade", "grey", "misread"):
            with self.subTest(odd=odd):
                game = Game(["already_used"])
                m = later(game, "modal")
                frame = {"body": later(game, "modal", screen=UNKNOWN), "fade": later(game, "fade"),
                         "grey": lambda game=game: (MODAL, np.zeros((720, 1280, 3), np.uint8),
                                                    game.snapshot("modal")[2]),
                         "misread": later(game, "modal", read={redeem.FIELD: result([row("ABCI23", FIELD)])})}[odd]
                game.screens = {6: [m] * 4 + [later(game, "modal", hide=(redeem.USE,)), frame, m, m]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual((game.touches, rt.record, left(game)), (ENTRY, {}, {6: 2}))
        # The account no longer told on the submit's frames: stopped on the first one, not read again.
        game = Game(["already_used"])
        game.screens = {6: [later(game, "modal")] * 34}
        outcome, rt = play(game, valid=lambda frame: frame is not CONFIRMED or not game.texts)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, rt.record, left(game)), (ENTRY, {}, {6: 29}))
        # The field focused (the strip open) or filled on the field's deciding frame: stopped, the field not tapped.
        for odd in ("strip", "filled"):
            with self.subTest(odd=odd):
                game = Game(["already_used"])
                m = later(game, "modal")
                strip = np.zeros((720, 1280, 3), np.uint8)
                strip[665:720, :] = 255
                frame = {"strip": lambda game=game: (MODAL, strip, game.snapshot("modal")[2]),
                         "filled": later(game, "modal", hide=(redeem.PLACEHOLDER,),
                                         read={redeem.CLEAR: result([row("", CLEAR)]),
                                               redeem.FIELD: result([row("OLD", FIELD)])})}[odd]
                game.screens = {5: [m, m, frame, m, m]}
                outcome, rt = play(game)
                self.assertFalse(outcome)
                self.assertEqual((game.touches, left(game)), (ENTRY[:5], {5: 2}))
        # The strip closed on the text input's deciding frame: stopped, nothing typed.
        game = Game(["already_used"])
        game.screens = {6: [later(game, "modal"), lambda: (MODAL, np.zeros((720, 1280, 3), np.uint8),
                                                           game.snapshot("modal")[2]),
                            later(game, "modal"), later(game, "modal")]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, game.texts, left(game)), (ENTRY, [], {6: 2}))
        game = Game(["already_used"], field="LEFTOVER")
        game.screens = {5: [later(game, "modal")] * 2 + [later(game, "modal", screen=UNKNOWN), QUIT,
                                                         later(game, "modal"), later(game, "modal")]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((game.touches, left(game)), (ENTRY[:5], {5: 2}))
        self.assertIs(stops(rt)[0].kwargs["image"], QUIT[1])

    def test_a_partly_read_banner_or_misread_field_after_a_submit_is_read_again(self):
        game = Game(["already_used"])
        game.screens = {7: [later(game, "modal", screen=UNKNOWN),
                            later(game, "banner", read={redeem.BANNER: result([row("兑换码已", BANNER)])}),
                            later(game, "banner", read={redeem.FIELD: result([row("ABCI23", FIELD)])})]}
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual((rt.record, game.touches.count("use"), stops(rt), left(game)),
                         ({"ABC123": "already_used"}, 1, [], {}))
        # Prices beside a banner still stop at once, after such a frame too.
        game = Game(["already_used"])
        game.screens = {7: [later(game, "banner", read={redeem.BANNER: result([row("兑换码已", BANNER)])}),
                            later(game, "banner", read={pages.FORBIDDEN: result([row("¥6", [700, 420, 60, 30])])})]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((rt.record, game.touches[-1]), ({}, "use"))
        self.assertIn("价格或购买", stops(rt)[0].args[1])

    def test_a_partly_read_success_layer_is_dismissed_only_on_two_frames_that_read_it_whole(self):
        game = Game(["layer"])
        lay, half = later(game, "layer"), later(game, "layer", hide=(redeem.LAYER_HINT,))
        game.screens = {
            7: [lay, half, lay, half, lay, lay],  # the result, then the dismissal: refused deciding, then confirming
            # closing: the layer partly read past the transition allowance, the modal's body, a misread field
            8: [half] * 8 + [later(game, "modal", screen=UNKNOWN),
                             later(game, "modal", read={redeem.FIELD: result([row("ABCI23", FIELD)])})],
        }
        outcome, rt = play(game)
        self.assertTrue(outcome, rt.logs)
        self.assertEqual((rt.record, game.touches.count("dismiss")), ({"ABC123": "redeemed"}, 1))
        self.assertEqual((stops(rt), left(game)), ([], {}))

    def test_a_success_layer_never_read_whole_or_another_screen_records_nothing(self):
        game = Game(["layer"])
        game.screens = {7: [later(game, "layer")] + [later(game, "layer", hide=(redeem.LAYER_HINT,))] * 100}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((rt.record, game.touches[-1]), ({}, "use"))
        self.assertIn("奖励层在点空白处之前变了", stops(rt)[0].args[1])
        self.assertGreater(left(game)[7], 50)
        game = Game(["layer"])
        lay = later(game, "layer")
        game.screens = {7: [lay, later(game, "layer", hide=(redeem.LAYER_HINT,)), QUIT, lay, lay]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((rt.record, game.touches[-1], left(game)), ({}, "use", {7: 2}))
        self.assertIs(stops(rt)[0].kwargs["image"], QUIT[1])
        game = Game(["layer"], layer_strip=True)  # the strip open: decided on the first frame, not read again
        game.screens = {7: [later(game, "layer")] * 30}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((rt.record, game.touches[-1], left(game)), ({}, "use", {7: 28}))
        game = Game(["layer"])  # the modal (no strip) without the layer's texts on the dismissal's deciding frame
        lay = later(game, "layer")
        game.screens = {7: [lay, lambda: (MODAL, np.zeros((720, 1280, 3), np.uint8), game.snapshot("modal")[2]),
                            lay, lay]}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((rt.record, game.touches[-1], left(game)), ({}, "use", {7: 2}))
        game = Game(["layer"])
        game.screens = {8: [later(game, "layer", hide=(redeem.LAYER_HINT,))] * 100}
        outcome, rt = play(game)
        self.assertFalse(outcome)
        self.assertEqual((rt.record, game.touches[-1]), ({}, "dismiss"))
        self.assertEqual([c.args[1] for c in stops(rt)], ["关闭「恭喜获得」奖励层超时"])


class EntryTests(unittest.TestCase):

    def test_the_android_flow_never_uses_the_host_clipboard(self):
        refuse = Mock(side_effect=AssertionError("host clipboard"))
        with patch("daily.redeem_codes.get_clipboard_text", refuse), \
                patch("daily.redeem_codes.set_clipboard_text", refuse):
            outcome, _rt = play(Game(["already_used", "expired"]), ("A1", "B2"))
        self.assertTrue(outcome)
        refuse.assert_not_called()

    def test_the_codes_come_from_the_shared_collection_with_the_default_options(self):
        rt = SimpleNamespace(context=Mock(), log=Mock())
        with patch("client_config.node_action_params", return_value={}), \
                patch("android.redeem_source.collect_candidate_codes", return_value=[("X", False)]) as collect:
            self.assertEqual(redeem.candidates(rt), [("X", False)])
        collect.assert_called_once_with(online=True, extra_raw="", log=rt.log)


class ResourceTests(unittest.TestCase):
    def test_nodes_tier_and_guard_words(self):
        task = overlay_task("MaaNikki_Android_RedeemCodes")
        self.assertEqual(task["controller"], ["nikki_android"])  # the old list's "experimental"
        note = task["description"]
        # The task has no options on Android (an Android start submits none): the note says so first.
        self.assertTrue(note.startswith("安卓上这个任务还没有选项：总是联网同步公开的兑换码，不会加入手动填写的兑换码。"), note)
        for words in ("不碰电脑的剪贴板", "本次运行每个码最多提交一次", "停下并尝试保存截图"):
            self.assertIn(words, note)
        if not (ROOT / "resource_android").is_dir():  # the release source archive does not list it (plan risk 13)
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        nodes = json.loads((ROOT / "resource_android/pipeline/android_redeem.json").read_text(encoding="utf-8"))
        self.assertEqual(set(nodes), set(redeem.NODES))
        self.assertTrue(nodes[redeem.MENU_SETTINGS]["green_mask"])
        for name in ("menu_settings.png", "redeem_clear.png"):
            self.assertTrue((ROOT / "resource_android/image/android" / name).is_file())
        forbidden = json.loads((ROOT / "resource_android/pipeline/android_mailbox.json")
                               .read_text(encoding="utf-8"))[pages.FORBIDDEN]["expected"]
        self.assertEqual(forbidden, pages.FORBIDDEN_WORDS)
        import re
        for text in ("全部恢复默认", "恢复默认图像", "退出登录", "切换账号", "注销账号"):
            self.assertTrue(re.search(forbidden, text), text)
        for text in ("兑换码", "使用", "其他", "查看", "用户协议", "兑换奖励", "点击此处输入兑换码"):
            self.assertFalse(re.search(forbidden, text), text)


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
from android import actions, pages, redeem, touch_point

fixtures = repo / "scripts/fixtures/android"
crop = lambda name: cv2.imread(str(fixtures / name))
# UID-free crops of the saved frames (menu-p1, settings-other, settings-other-scrolled, c3-settings-open,
# redeem-modal, text-2-typed, device run 1's stop frame), put back where they were.
menu_title, bar, settings = crop("redeem_menu_title.png"), crop("redeem_menu_bar.png"), crop("page_title.png")
tabs_other, tabs_image, reset = crop("redeem_tabs_other.png"), crop("redeem_tabs_image.png"), crop("redeem_reset.png")
image_header = crop("redeem_image_header.png")  # 「基础设置」, the 图像 tab's first header (c3-settings-open)
faded, scrolled = crop("redeem_list.jpg"), crop("redeem_list_scrolled.jpg")
empty, typed = crop("redeem_modal_empty.jpg"), crop("redeem_modal_typed.jpg")
banner = crop("redeem_modal_banner.jpg")  # device run 1's stop frame: 「兑换码已使用」 over the modal's title bar
success = crop("redeem_success_layer.jpg")  # device run 2's stop frame, x >= 230, y >= 140: the 「恭喜获得」 layer
layer_title, layer_hint = crop("reward_layer_title.png"), crop("reward_layer_hint.png")

def compose(marks, dim=False, strip=False):
    frame = np.full((720, 1280, 3), (70, 62, 55), np.uint8)
    for image, x, y in marks:
        frame[y:y + image.shape[0], x:x + image.shape[1]] = image
    if dim:
        frame = (frame * 0.45).astype(np.uint8)
    if strip:
        frame[668:720, :] = 255
    return frame

page = [(settings, 0, 10), (reset, 990, 640)]
other = page + [(tabs_other, 0, 560)]
frames = {
    "menu": compose([(menu_title, 0, 0), (bar, 560, 620)]),
    "settings image": compose(page + [(tabs_image, 0, 560), (image_header, 262, 78)]),
    "other faded": compose(other + [(faded, 250, 500)]),
    "other scrolled": compose(other + [(scrolled, 250, 490)]),
    "reset under the row": compose(other + [(scrolled, 250, 490), (reset, 920, 612)]),
}
under = frames["other scrolled"]
frames["modal empty"] = compose([(under, 0, 0)], dim=True); frames["modal empty"][160:560, 300:980] = empty
frames["modal focused"] = frames["modal empty"].copy(); frames["modal focused"][668:720, :] = 255
frames["modal typed"] = compose([(under, 0, 0)], dim=True); frames["modal typed"][160:560, 300:980] = typed
frames["modal typed"][668:720, :] = 255
frames["modal banner"] = compose([(under, 0, 0)], dim=True); frames["modal banner"][160:560, 300:980] = banner
frames["success layer"] = compose([(success, 230, 140)])
frames["layer"] = (frames["modal typed"] * 0.45).astype(np.uint8)
frames["layer"][140:220, 540:740], frames["layer"][620:680, 520:760] = layer_title, layer_hint
current, results = {}, {}

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-redeem-test"
    def screencap(self): return current["frame"]
    def refuse(self, *args): return False
    start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = refuse
    click_key = input_text = key_down = key_up = refuse

def target(recognize, node):
    result = recognize(node)
    if not actions._hit(result):
        return None
    box = actions._box(result)
    return [touch_point(box), pages._forbidden_near(recognize, box)]

class Judge(CustomAction):
    def run(self, context, argv):
        image = context.tasker.controller.post_screencap().wait().get()
        def recognize(node, override=None):
            return context.run_recognition(node, image, {node: override} if override else None)
        screen = actions.read_screen(recognize)
        out = {"kind": screen.kind, "title": screen.title, "gear": target(recognize, redeem.MENU_SETTINGS),
               "other_view": redeem.other_view(screen, recognize), "other_tab": target(recognize, redeem.OTHER_TAB),
               "layer": redeem.is_reward_layer(screen, recognize), "image": redeem.image_view(screen, recognize),
               "banner": redeem.banner(screen, image, recognize), "blank": redeem.blank_at_dismiss(recognize),
               "dismiss": pages._forbidden_near(recognize, [*redeem.DISMISS_POINT, 1, 1])}
        use = redeem.row_use(recognize)
        out["row_use"] = use and [touch_point(use), pages._forbidden_near(recognize, use)]
        out["faded"] = redeem.faded_row(recognize)
        out["swipe"] = [pages._forbidden_near(recognize, [*p, 1, 1]) for p in redeem.LIST_SWIPE]
        if screen.kind == "modal" or out["banner"]:
            out.update(field=list(redeem.read_field(image, recognize)), strip=redeem.strip_open(image),
                       gold=round(redeem.use_gold(image), 3),
                       clear=target(recognize, redeem.CLEAR), placeholder=target(recognize, redeem.PLACEHOLDER),
                       use=target(recognize, redeem.USE), close=target(recognize, actions.MODAL_CLOSE))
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
    """The real nodes and OCR, both layers loaded, on frames composed from UID-free crops of the saved 设置 and 兑换奖励
    frames (in a fresh interpreter, as in test_android_weekly.py)."""

    # Each group is one child (scripts/android/framework_state.py), under the per-test limit on a slow CI runner.
    GROUPS = {"settings": ["menu", "settings image", "other faded", "other scrolled", "reset under the row"],
              "modal_and_layers": ["modal empty", "modal focused", "modal typed", "modal banner", "success layer",
                                   "layer"]}
    KINDS = {"menu": ("page", "美鸭梨"), "settings image": ("page", "设置"),
             "other faded": ("page", "设置"), "other scrolled": ("page", "设置"),
             "reset under the row": ("page", "设置"), "modal empty": ("modal", "兑换奖励"),
             "modal focused": ("modal", "兑换奖励"), "modal typed": ("modal", "兑换奖励"),
             "modal banner": ("unknown", ""), "success layer": ("unknown", ""),
             "layer": ("unknown", "")}

    def run_group(self, group):
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import framework_state  # noqa: E402
        return framework_state.run_group(self, ROOT, FRAMEWORK_CHECK, self.GROUPS, group)

    def check_every_frame(self, out, state):
        """The checks over every frame, on the frames of one group (each frame is in exactly one group): which frames
        show the gear, 图像, a result banner, a reward layer, and the dismissal point on the success layer and the
        frames beneath it."""
        only = lambda names: [name for name in names if name in out]  # noqa: E731
        kinds = {name: (value["kind"], value["title"]) for name, value in out.items()}
        self.assertEqual(kinds, {name: self.KINDS[name] for name in out}, state)
        # The gear only on the menu; 图像's content only on 图像.
        self.assertEqual([name for name, value in out.items() if value["gear"]], only(["menu"]))
        self.assertEqual([name for name, value in out.items() if value["image"]], only(["settings image"]))
        self.assertEqual([name for name, value in out.items() if value["banner"]], only(["modal banner"]))
        self.assertEqual([name for name, value in out.items() if value["layer"]], only(["success layer", "layer"]))
        # The success layer of device run 2: its dismissal point blank on it and on the modal and 其他 frames beneath.
        for name in only(("success layer", "modal empty", "modal banner", "other scrolled")):
            self.assertTrue(out[name]["blank"], name)
            self.assertIsNone(out[name]["dismiss"], name)

    def test_group_settings(self):
        got = self.run_group("settings")
        if got is None:
            return
        out, state = got
        self.check_every_frame(out, state)
        # The gear where the survey tapped (633,668).
        self.assertEqual(out["menu"]["gear"], [[633, 667], None])
        # 其他: its content only on that tab; the tab label tappable on 图像.
        self.assertFalse(out["settings image"]["other_view"])
        self.assertEqual(out["settings image"]["other_tab"][1], None)
        self.assertTrue(out["other faded"]["other_view"] and out["other scrolled"]["other_view"])
        # The row's 使用: not lined up while the list is faded (one swipe first), lined up after it; refused once a
        # forbidden label (全部恢复默认) comes within the margin below it.
        self.assertIsNone(out["other faded"]["row_use"])
        self.assertTrue(out["other faded"]["faded"])
        self.assertFalse(out["other scrolled"]["faded"])
        self.assertEqual(out["other faded"]["swipe"], [None, None])
        tap, refused = out["other scrolled"]["row_use"]
        self.assertLessEqual(max(abs(tap[0] - 987), abs(tap[1] - 588)), 8)  # phase A tapped (987,588)
        self.assertIsNone(refused)
        self.assertEqual(out["reset under the row"]["row_use"][1], "全部恢复默认")

    def test_group_modal_and_layers(self):
        got = self.run_group("modal_and_layers")
        if got is None:
            return
        out, state = got
        self.check_every_frame(out, state)
        # The modal: field states, focus by the strip, the gold 使用 once filled, no hint, targets and guards.
        empty, focused, typed = out["modal empty"], out["modal focused"], out["modal typed"]
        self.assertEqual((empty["field"], empty["strip"], empty["gold"]), (["empty", ""], False, 0.0))
        self.assertEqual((focused["field"], focused["strip"]), (["empty", ""], True))
        self.assertEqual((typed["field"], typed["strip"]), (["filled", "PROBE123"], True))
        self.assertGreaterEqual(typed["gold"], redeem.USE_GOLD)
        self.assertEqual(empty["placeholder"], [[518, 340], None])
        self.assertIsNone(empty["clear"])
        self.assertEqual(typed["clear"][1], None)
        self.assertLessEqual(max(abs(typed["clear"][0][0] - 808), abs(typed["clear"][0][1] - 342)), 3)
        for value in (empty, focused, typed):
            self.assertEqual(value["use"][1], None)
            self.assertLessEqual(max(abs(value["use"][0][0] - 637), abs(value["use"][0][1] - 499)), 3)
            self.assertEqual(value["close"][1], None)
        self.assertTrue(out["layer"]["layer"])
        # The result banner (device run 1): read over the modal's body, the field still holding the code.
        self.assertEqual(out["modal banner"]["banner"], "兑换码已使用")
        self.assertEqual(out["modal banner"]["field"], ["filled", "拾光二载暖赴新章"])



class GroupTests(unittest.TestCase):
    """Without the framework: every frame group of FrameworkTests has its test, and only one."""

    def test_every_group_runs_once(self):
        names = [name[len("test_group_"):] for name in vars(FrameworkTests) if name.startswith("test_group_")]
        self.assertEqual(sorted(names), sorted(FrameworkTests.GROUPS))
        listed = [frame for frames in FrameworkTests.GROUPS.values() for frame in frames]
        self.assertEqual(len(listed), len(set(listed)))


if __name__ == "__main__":
    unittest.main()
