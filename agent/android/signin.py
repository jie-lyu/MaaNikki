"""The game's daily sign-in screen: what the first entry of a game day shows before the open world (orchestrator
2026-12-07 05:0x: a free claim the game itself offers; the tasks' way back to the open world may take it).

Seen on the phone once (game 3.0, 2026-12-07 05:00:05, one frame): read_screen finds nothing (no HUD, no page title,
no back arrow, no close mark, no duck), and the whole-frame text holds only the prompt 「点击领取今日奖励」 at
[568,571,142,23] and the large graphic's glyphs (read as 「NNN」 at [730,158,100,131], no CJK). The screen identifies
itself by that alone: the prompt read exactly once, at its place, every other row free of CJK, and none of the stop
screens, dialogs, layers, close marks or forbidden words on the frame ("closed").

One guarded tap on the prompt (probe layertap --signin, 05:05:34) opened the second state, seen on four frames: the
same prompt at its place, 「闪闪宝藏罐已开启」 at [462,166,484,74], 「满月回馈剩余58天」 at [620,414,178,26] (the
monthly subscription's daily return, days left) and the returned amount 「90」 at [714,345,20,11] ("opened"): both
texts read exactly once at their places, nothing else in CJK. Anything else is no sign-in screen."""
from __future__ import annotations

import re

from android import actions, pages, reward_layer, screen_rows

ROW = "点击领取今日奖励"
ROW_PLACE = (568, 571, 142, 23)
JAR = "闪闪宝藏罐已开启"
JAR_PLACE = (462, 166, 484, 74)
DAYS = re.compile(r"满月回馈剩余\d{1,3}天")
DAYS_PLACE = (620, 414, 178, 26)
NUMBER = re.compile(r"\d{1,6}")  # the returned amount, digits only
NUMBER_PLACE = (714, 345, 20, 11)
# On any row of either state, whatever else the frame reads: a renewal or purchase offer, a top-up, a price
# (orchestrator 2026-12-07 05:1x). Besides the shared forbidden words read on the whole frame (pages.FORBIDDEN).
DANGER = re.compile(r"续费|续订|购买|开通|充值|订阅|[¥￥$]|元")
STATES = ("closed", "opened")
PLACE_TOLERANCE = 24  # every box edge within this of its place (dig.CHOICE_PLACE_TOLERANCE)
CJK = re.compile(r"[一-鿿]")
# Recognised on an unknown frame, each refuses: the quit dialog (title or its 取消), a popup's close mark, the HUD duck,
# a back arrow, the 兑换奖励 modal's title.
ABSENT = (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE, actions.HUD_DUCK, actions.BACK_ARROW,
          actions.REDEEM_TITLE)


def _at(box, place) -> bool:
    return all(abs(int(a) - int(b)) <= PLACE_TOLERANCE for a, b in zip(box, place))


def danger_seen(recognize) -> bool:
    """A purchase, renewal or price wording (DANGER) or a shared forbidden word anywhere on the frame (a check that
    could not run counts): after a tap such a frame stops at once, never waited through as a transition (Codex
    p8-unit7-r1, finding 6)."""
    forbidden = recognize(pages.FORBIDDEN)
    if forbidden is None or getattr(forbidden, "hit", False):
        return True
    rows = screen_rows.frame_rows(recognize)
    return rows is None or any(DANGER.search(row[0]) for row in rows)


def target(screen, recognize):
    """``(box, None)`` with the prompt's box when this frame is the daily sign-in screen in either state, else
    ``(None, refusal)``."""
    _state, box, refusal = read(screen, recognize)
    return box, refusal


def read(screen, recognize):
    """``(state, box, None)`` with the state (STATES) and the prompt's box when this frame is the daily sign-in screen,
    else ``(None, None, refusal)`` (English, for diagnostics; never an OCR'd text). A check that could not run
    refuses."""
    if screen is None or screen.kind != "unknown":
        return None, None, f"the frame is recognised as {getattr(screen, 'kind', None)}"
    seen = actions.duplicate_login(recognize)
    if seen is not False:
        return None, None, "the duplicate-login stop screen is read (or its check could not run)"
    for node in ABSENT:
        result = recognize(node)
        if result is None or actions._hit(result):
            return None, None, f"{node} is read on the frame (or its check could not run)"
    if reward_layer.layer_evidence(recognize):
        return None, None, "a reward layer is read on the frame (or its check could not run)"
    forbidden = recognize(pages.FORBIDDEN)
    if forbidden is None or getattr(forbidden, "hit", False):
        return None, None, "a forbidden word is read on the frame (or its check could not run)"
    rows = screen_rows.frame_rows(recognize)
    if not rows:
        return None, None, "the whole-frame text check could not run or read nothing"
    if any(DANGER.search(row[0]) for row in rows):
        return None, None, "a purchase, renewal or price wording is read on the frame"
    own = [row for row in rows if row[0] == ROW]
    if len(own) != 1 or not all(_at(box, ROW_PLACE) for box in own[0][2]):
        return None, None, "the sign-in prompt is not read exactly once at its place"
    jars = [row for row in rows if row[0] == JAR]
    days = [row for row in rows if DAYS.fullmatch(row[0])]
    numbers = [row for row in rows if NUMBER.fullmatch(row[0])]
    if jars or days:
        if len(jars) != 1 or len(days) != 1 or len(numbers) != 1:
            return None, None, "the opened jar's texts are not read once each"
        if any(not all(_at(box, place) for box in row[2])
               for row, place in ((jars[0], JAR_PLACE), (days[0], DAYS_PLACE), (numbers[0], NUMBER_PLACE))):
            return None, None, "the opened jar's texts are not at their places"
    known = [own[0], *jars, *days]
    if any(not any(row is seen for seen in known) and CJK.search(row[0]) for row in rows):
        return None, None, "other text is read on the frame"
    return ("opened" if jars else "closed"), list(own[0][1]), None


# ---------------------------------------------------------------- the claim, before every Android task
#
# The first fresh frame of a task is looked at once: anything but this screen sends nothing and the task starts as
# before (its own start then judges the frame). On this screen (orchestrator 2026-12-07 05:1x): one tap on the prompt
# per state (closed, then opened), each through pages.tap_on_layer on two fresh frames that both read the screen in
# that state with the prompt within tolerance (locate) and no forbidden word near the prompt's box; after each tap
# the next state, the reward layer (closed as the mail closes it: mailbox.is_claim_layer, blank and plain at
# redeem.DISMISS_POINT, no input strip) or the open world must be recognised within AFTER_TAP_WAIT, frames still in
# the state just tapped and frames with nothing recognised being waited through; the open world ends it. Anything
# else stops the task with that frame saved, nothing more sent. On the device (05:05-05:09) the closed state's tap
# opened the jar and the opened state's tap went straight to the open world (no reward layer).
AFTER_TAP_WAIT = 8.0
AFTER_LAYER_WAIT = 6.0
STOP_PREFIX = "每日签到（满月回馈）画面"
VOID = "签到途中焦点变过（可能换了游戏会话），没有再点"


class SigninStop(Exception):
    def __init__(self, reason, frame=None):
        super().__init__(reason)
        self.frame = frame


def take(rt) -> bool:
    """Before a task: the daily sign-in screen taken when the first fresh frame shows it. True when the task may start
    (the frame was no sign-in screen, or the open world was reached after taking it); False when the run stopped or
    the claim stopped (its reason logged, its frame saved)."""
    from android import account, actions, pages
    try:
        screen, frame, recognize = pages.screen_now(rt)
    except pages.DuplicateLogin as error:  # a stop screen: the task stops on it, with that frame (Codex p8-unit7-r1, 2)
        rt.diagnostic("android_start_duplicate_login", actions.DUPLICATE_LOGIN_STOP, image=error.frame)
        if not rt.stopped:
            rt.log(f"{actions.DUPLICATE_LOGIN_STOP}，本项未完成。")
        return False
    except pages.PageMismatch:  # another refusal on the first look: the task's own start judges and reports it
        return True
    if frame is None:
        return False
    if not rt._frame_still_valid(frame):
        return True
    state, _box, _refusal = read(screen, recognize)
    if state is None:
        return True
    try:
        # One focus and device epoch from this look through the last tap: a pause, a resume or a lost device voids it
        # (account.Binding.valid, as the mail's claim checks its account), and the claim stops (Codex p8-unit7-r1, 4).
        return claim(rt, state, account.Binding("daily_signin", frame))
    except pages.DuplicateLogin as error:
        return _stopped(rt, str(error), error.frame)
    except SigninStop as error:
        return _stopped(rt, str(error), error.frame)
    except pages.GuardRefusal as error:
        return _stopped(rt, str(error), error.frame, detail=pages.diagnostic_reason(error))
    except pages.FrameMismatch as error:  # a tap frame that was not the screen in that state: nothing sent
        return _stopped(rt, str(error), error.frame)
    except pages.PageMismatch as error:  # no stable tap frames within the attempts: nothing sent
        return _stopped(rt, str(error), getattr(error, "frame", None) or _fresh_frame(rt))


def _fresh_frame(rt):
    """A fresh frame for the saved scene (None when none can be taken)."""
    if rt.stopped:
        return None
    try:
        return rt._fresh_device_frame()
    except Exception:  # noqa: BLE001 - a scene without its frame is still saved
        return None


def _stopped(rt, reason, frame, detail=None) -> bool:
    from android.device import android_user_stop
    if frame is not None:
        rt.diagnostic("android_signin_stop_0", detail or reason, image=frame)
    if not rt.stopped and not android_user_stop():
        rt.log(f"{STOP_PREFIX}：{reason}，本项未完成。")
    return False


def claim(rt, state, held) -> bool:
    """The taps from ``state`` (the state read on the first look) to the open world, while ``held`` (the first look's
    focus and epoch) is still valid; True on the open world, False when the run stopped; SigninStop (with its frame)
    on anything else."""
    from android import mailbox, pages, redeem
    from android import touch_point
    order = list(STATES)
    for _tap in range(len(STATES)):
        def accept(screen, recognize, state=state):
            return read(screen, recognize)[0] == state and held.valid(rt)

        def locate(screen, recognize, state=state):
            now, box, _refusal = read(screen, recognize)
            return touch_point(box) if now == state else None

        def guard(screen, recognize):
            _now, box, _refusal = read(screen, recognize)
            return pages._forbidden_near(recognize, box) if box is not None else "检查不了要点的地方附近有没有危险按钮"
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return False
        now, box, _refusal = read(screen, recognize)
        if now != state:
            raise SigninStop("签到画面在点之前变了，没有点", frame)
        if not held.valid(rt):
            raise SigninStop(VOID, frame)
        if not pages.tap_on_layer(rt, "每日签到画面", accept, touch_point(box), locate=locate, guard=guard):
            return False
        rt.log(f"每日签到：点了一次「{ROW}」（{'打开' if state == 'closed' else '领取'}）。")
        later = order[order.index(state) + 1:]
        outcome, frame, recognize, screen = _after_tap(rt, state, later, held)
        if outcome is None:
            return False
        if outcome == "hud":
            rt.log("每日签到：已回到大世界。")
            return True
        if outcome == "layer":
            def layer(screen, recognize):
                return (mailbox.is_claim_layer(screen, recognize) and mailbox.blank_at_point(recognize)
                        and not danger_seen(recognize) and held.valid(rt))  # Codex p8-unit7-r2, finding 6
            if not pages.tap_on_layer(rt, "签到后的「恭喜获得」奖励层", layer, redeem.DISMISS_POINT,
                                      verify=lambda frame: not redeem.strip_open(frame) and mailbox.point_plain(frame)):
                return False
            return _wait_hud(rt)
        state = outcome  # the next state, tapped in the next round
    raise SigninStop("点了两次之后签到画面还在", frame)


def _after_tap(rt, state, later, held):
    """After a tap in ``state``: ``(outcome, frame, recognize, screen)`` with outcome "hud", "layer" or one of the
    ``later`` states, or ``(None, ...)`` when the run stopped; SigninStop with the frame on anything else or when
    nothing of that shows within AFTER_TAP_WAIT."""
    import time
    from android import mailbox, pages
    deadline = time.monotonic() + AFTER_TAP_WAIT
    while not rt.stopped:
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return None, None, None, None
        # Checked after the capture and before any outcome is taken: a capture may wait long for the foreground.
        if time.monotonic() >= deadline:  # also when every frame was voided by a focus change
            raise SigninStop(f"点了签到之后 {AFTER_TAP_WAIT:g} 秒画面没有变", frame)
        if not held.valid(rt):
            raise SigninStop(VOID, frame)
        if rt._frame_still_valid(frame):
            if screen.kind != "hud" and danger_seen(recognize):
                raise SigninStop("点了签到之后出现了购买、续费或价格的字样，没有再点", frame)
            if screen.kind == "hud":
                return "hud", frame, recognize, screen
            if mailbox.is_claim_layer(screen, recognize):
                return "layer", frame, recognize, screen
            now = read(screen, recognize)[0]
            if now in later:
                return now, frame, recognize, screen
            if now is not None and now != state:  # an earlier state again: not how the screen moves on
                raise SigninStop("点了签到之后画面退回了上一步，没有再点", frame)
            if not (now == state or pages.nothing_recognised(screen, recognize)):
                raise SigninStop("点了签到之后出现了没见过的画面，没有再点", frame)
        rt.pause(.3)
    return None, None, None, None


def _wait_hud(rt) -> bool:
    """After the reward layer's close: the open world within AFTER_LAYER_WAIT (the layer leaving and frames with
    nothing recognised waited through); SigninStop with the frame otherwise."""
    import time
    from android import mailbox, pages
    deadline = time.monotonic() + AFTER_LAYER_WAIT
    while not rt.stopped:
        screen, frame, recognize = pages.screen_now(rt)
        if frame is None:
            return False
        if rt._frame_still_valid(frame):
            if screen.kind == "hud":
                rt.log("每日签到：关掉奖励层，已回到大世界。")
                return True
            if danger_seen(recognize):
                raise SigninStop("关掉签到奖励层之后出现了购买、续费或价格的字样", frame)
            if not (mailbox.is_claim_layer(screen, recognize) or pages.nothing_recognised(screen, recognize)):
                raise SigninStop("关掉签到奖励层之后出现了没见过的画面", frame)
        if time.monotonic() >= deadline:  # also when every frame was voided by a focus change
            raise SigninStop(f"关掉签到奖励层之后 {AFTER_LAYER_WAIT:g} 秒没有回到大世界", frame)
        rt.pause(.3)
    return False
