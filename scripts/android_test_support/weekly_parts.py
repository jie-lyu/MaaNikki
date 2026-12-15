"""The shop cases and helpers several weekly test files (scripts/test_android_weekly_*.py) share: moved verbatim
from test_android_weekly.py (refactor lead 124); the scripted shop itself is in weekly.py."""
from __future__ import annotations

import numpy as np
from android import shop
from android.actions import Screen
from android_test_support.weekly import MISS, gift


QUIT = (Screen("quit_dialog", {"cancel": [494, 480, 20, 20]}), np.full((720, 1280, 3), 7, np.uint8),
        lambda node, override=None: MISS)


# All three gifts wholly in the list at once: no list swipe needed.
ALL_VISIBLE = {"虹迹赠礼": gift(450, 608), "芳馨赠礼": gift(281, 839), "星实置业之礼": gift(598, 377)}


def stop_diagnostics(rt):
    return [c for c in rt.diagnostic.call_args_list if c.args[0].startswith("android_weekly_stop_")]


def column_swipes(game):
    return [t for t in game.touches if isinstance(t, tuple) and t[1][0] < shop.LIST[0]]


def on_card(target, title):
    """A tap target (a point's box) inside the card titled at ``title``: upstream's card click box, from 55 px above
    the title through it (daily/shop.py card_click_box)."""
    if title is None or target is None or len(target) != 4 or target[2:] != [1, 1]:
        return False
    x, y, w, h = title
    return x <= target[0] < x + w and y - 55 <= target[1] < y + h
