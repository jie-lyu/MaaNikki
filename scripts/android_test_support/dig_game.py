"""The frame positions, the scripted games (Game, ChoiceGame) and the play helpers the 美鸭梨挖掘 test files
(scripts/test_android_dig_*.py) share: moved verbatim from test_android_dig.py (refactor lead 124)."""
from __future__ import annotations

import itertools
import json
from pathlib import Path
import re
import tempfile
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from android import account, actions, dig, pages, reward_layer
from android.actions import Screen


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
        if node == reward_layer.LAYER_TITLE:
            return result([row("恭喜获得", [560, 170, 160, 40])]) if layer else MISS
        if node == reward_layer.LAYER_HINT:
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


RUNNING_LOG = "美鸭梨挖掘：挖掘队列还在进行（队列 4/4），约 19:10:52 后挖完。"
INTO = ["duck", "entry"]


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
                # the whole frame's rows (screen_rows.frame_rows, the 再次挖掘 tap's positive check): by the region asked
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
            if node in (reward_layer.LAYER_TITLE, reward_layer.LAYER_HINT, dig.HARVEST_ALL, dig.COUNTDOWN):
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
