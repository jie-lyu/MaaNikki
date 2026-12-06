"""The game's daily sign-in screen: what the first entry of a game day shows before the open world (orchestrator
2026-12-07 05:0x: a free claim the game itself offers; the tasks' way back to the open world may take it).

Seen on the phone once (game 3.0, 2026-12-07 05:00:05, one frame): read_screen finds nothing (no HUD, no page title,
no back arrow, no close mark, no duck), and the whole-frame text holds only the prompt 「点击领取今日奖励」 at
[568,571,142,23] and the large graphic's glyphs (read as 「NNN」 at [730,158,100,131], no CJK). The screen identifies
itself by that alone: the prompt read exactly once, at its place, every other row free of CJK, and none of the stop
screens, dialogs, layers, close marks or forbidden words on the frame. Anything else is no sign-in screen."""
from __future__ import annotations

import re

from android import actions, dig, pages, realm

ROW = "点击领取今日奖励"
ROW_PLACE = (568, 571, 142, 23)
PLACE_TOLERANCE = 24  # every box edge within this of its place (dig.CHOICE_PLACE_TOLERANCE)
CJK = re.compile(r"[一-鿿]")
# Recognised on an unknown frame, each refuses: the quit dialog (title or its 取消), a popup's close mark, the HUD duck,
# a back arrow, the 兑换奖励 modal's title.
ABSENT = (actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE, actions.HUD_DUCK, actions.BACK_ARROW,
          actions.REDEEM_TITLE)


def _at(box, place) -> bool:
    return all(abs(int(a) - int(b)) <= PLACE_TOLERANCE for a, b in zip(box, place))


def target(screen, recognize):
    """``(box, None)`` with the prompt's box when this frame is the daily sign-in screen, else ``(None, refusal)``
    (English, for diagnostics; never an OCR'd text). A check that could not run refuses."""
    if screen is None or screen.kind != "unknown":
        return None, f"the frame is recognised as {getattr(screen, 'kind', None)}"
    seen = actions.duplicate_login(recognize)
    if seen is not False:
        return None, "the duplicate-login stop screen is read (or its check could not run)"
    for node in ABSENT:
        result = recognize(node)
        if result is None or actions._hit(result):
            return None, f"{node} is read on the frame (or its check could not run)"
    if dig.layer_evidence(recognize):
        return None, "a reward layer is read on the frame (or its check could not run)"
    forbidden = recognize(pages.FORBIDDEN)
    if forbidden is None or getattr(forbidden, "hit", False):
        return None, "a forbidden word is read on the frame (or its check could not run)"
    rows = realm.frame_rows(recognize)
    if not rows:
        return None, "the whole-frame text check could not run or read nothing"
    own = [row for row in rows if row[0] == ROW]
    if len(own) != 1 or not all(_at(box, ROW_PLACE) for box in own[0][2]):
        return None, "the sign-in prompt is not read exactly once at its place"
    if any(row is not own[0] and CJK.search(row[0]) for row in rows):
        return None, "other text is read on the frame"
    return list(own[0][1]), None
