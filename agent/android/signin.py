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

from android import actions, dig, pages, realm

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
    if dig.layer_evidence(recognize):
        return None, None, "a reward layer is read on the frame (or its check could not run)"
    forbidden = recognize(pages.FORBIDDEN)
    if forbidden is None or getattr(forbidden, "hit", False):
        return None, None, "a forbidden word is read on the frame (or its check could not run)"
    rows = realm.frame_rows(recognize)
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
