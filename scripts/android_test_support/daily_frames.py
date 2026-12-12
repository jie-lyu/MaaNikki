"""The 每日灵感 frames composed from UID-free crops of the device frames (moved verbatim from test_android_daily.py):
``COMPOSE`` is source text (the framework check runs it again in a fresh interpreter); run here once for ``PAGES``."""
from __future__ import annotations



# Composing a 1280x720 frame from UID-free crops of the device frames, each put back where it was cut. Shared with the
# framework check below (run in a fresh interpreter), hence a source string.
COMPOSE = r'''
import cv2
import numpy as np

PLACES = {"daily_title.png": (0, 0), "daily_tabs_zhaoxi.jpg": (15, 100), "daily_tabs_xinghai.jpg": (15, 100),
          "daily_refresh.png": (1095, 45), "daily_circles_lit.png": (1162, 115),
          "daily_circles_claimed.png": (1162, 115), "daily_circles_locked.png": (1162, 115),
          "daily_left_zhaoxi.jpg": (15, 585), "daily_left_xinghai.jpg": (15, 585),
          "daily_right_zhaoxi_check.jpg": (700, 585), "daily_right_zhaoxi_go.jpg": (700, 585),
          "daily_right_xinghai.jpg": (700, 585), "calendar_title.png": (0, 0), "calendar_cards.jpg": (140, 340),
          "daily_layer_tabs_zhaoxi.jpg": (15, 100), "daily_layer_tabs_xinghai.jpg": (15, 100),
          "daily_layer_column_zhaoxi.jpg": (1160, 100), "daily_layer_column_xinghai.jpg": (1160, 100),
          "monthly_layer_tabs.jpg": (15, 100), "monthly_layer_column.jpg": (1160, 100),
          "reward_layer_title.png": (540, 140), "reward_layer_hint.png": (520, 620),
          "redeem_success_layer.jpg": (230, 140),
          "daily_xinghai_open_tabs.jpg": (15, 100), "daily_xinghai_open_left.jpg": (15, 585),
          "daily_xinghai_open_right.jpg": (700, 585), "daily_xinghai_open_circles.png": (1162, 115),
          "daily_column_zhaoxi_30.png": (1086, 100), "daily_column_xinghai_30.png": (1086, 100),
          "daily_column_xinghai_2nd.png": (1086, 100),
          "daily_circle0_claimed.png": (1173, 404), "daily_title_fading_30.png": (0, 0),
          "daily_column_zhaoxi_30_claimed_preview.png": (880, 340),
          "daily_column_xinghai_claimed_preview.png": (880, 340),
          "daily_column_zhaoxi_200_label_a.png": (1040, 100), "daily_column_zhaoxi_200_label_b.png": (1040, 100)}
# The reward column is game 3.0's (device session 2: 朝夕心愿 at 100 with the 100 circle lit and the score pointer
# beside it, 星海拾光 at 0 with no pointer; the band x < 1181, y 285-340 blacked out of the crops); the tabs and the
# description panel are 2.11 crops, which read the same as on the 3.0 frames. "zhaoxi claimed" puts device run 2's
# claimed 100 circle (the 2.11 look, which 3.0 showed the same in device session 3c) into the 3.0 column with the
# pointer beside it (3.0 has not shown that: 每日灵感 reopened after a claim). "zhaoxi claimed preview" is session 3c's
# real 3.0 column after the claim and the layer (x 880-1280, y 340-560 of the after-capture): the claimed 100 circle
# with its reward preview open over the score's digits and pointer. "xinghai 500" is device session 7's 星海拾光 column
# (2026-12-05, the same place and blacked-out band): every circle claimed, 「500」 beside the 500 circle with 星海拾光's
# own pointer (a white and lavender four-point sparkle, not 朝夕心愿's gold star; daily_score_pointer_xinghai.png).
# "xinghai claimed preview" is the whole-preset client run's failure record (2026-12-06 19:04, x 880-1280, y 340-500 of
# the JPEG, below its masked band): 星海拾光's claimed 100 circle with a two-tile reward preview open over the pointer,
# 14 px higher than session 3c's three-tile one. "zhaoxi lit 200 a/b" are the two stop frames of risk 398 (2026-12-10
# 05:03:35 and 05:04:38, x 1040-1240, y 100-480, the same band blacked out): 朝夕心愿 at 200 with the 100 and 200
# circles lit and the 200 wish bottle's 「★200」 drifted beside the score, the OCR reading 「2200」 and 「20200」 there.
PAGES = {
    # session 2 (100 lit), device run 1 (the 立即前往 wish selected), the claimed circle (composed), 星海拾光 at 0
    "zhaoxi lit": ("daily_tabs_zhaoxi.jpg", "daily_column_zhaoxi_30.png", "daily_left_zhaoxi.jpg",
                   "daily_right_zhaoxi_check.jpg"),
    "zhaoxi lit go": ("daily_tabs_zhaoxi.jpg", "daily_column_zhaoxi_30.png", "daily_left_zhaoxi.jpg",
                      "daily_right_zhaoxi_go.jpg"),
    "zhaoxi lit 200 a": ("daily_tabs_zhaoxi.jpg", "daily_column_zhaoxi_200_label_a.png", "daily_left_zhaoxi.jpg",
                         "daily_right_zhaoxi_check.jpg"),
    "zhaoxi lit 200 b": ("daily_tabs_zhaoxi.jpg", "daily_column_zhaoxi_200_label_b.png", "daily_left_zhaoxi.jpg",
                         "daily_right_zhaoxi_check.jpg"),
    "zhaoxi claimed": ("daily_tabs_zhaoxi.jpg", "daily_column_zhaoxi_30.png", "daily_circle0_claimed.png",
                       "daily_left_zhaoxi.jpg", "daily_right_zhaoxi_go.jpg"),
    "zhaoxi claimed preview": ("daily_tabs_zhaoxi.jpg", "daily_column_zhaoxi_30.png",
                               "daily_column_zhaoxi_30_claimed_preview.png", "daily_left_zhaoxi.jpg",
                               "daily_right_zhaoxi_go.jpg"),
    "xinghai": ("daily_tabs_xinghai.jpg", "daily_column_xinghai_30.png", "daily_left_xinghai.jpg",
                "daily_right_xinghai.jpg"),
    "xinghai 500": ("daily_tabs_xinghai.jpg", "daily_column_xinghai_2nd.png", "daily_left_xinghai.jpg",
                    "daily_right_xinghai.jpg"),
    "xinghai claimed preview": ("daily_tabs_xinghai.jpg", "daily_column_xinghai_30.png",
                                "daily_column_xinghai_claimed_preview.png", "daily_left_xinghai.jpg",
                                "daily_right_xinghai.jpg"),
    # Codex p7-fit review round 1, finding 1: 朝夕心愿's tab and panel over 星海拾光's 500 column (a switch half drawn):
    # 星海拾光's pointer in the column: no score and no view for 朝夕心愿 (classify: "mixed")
    "zhaoxi over xinghai 500": ("daily_tabs_zhaoxi.jpg", "daily_column_xinghai_2nd.png", "daily_left_zhaoxi.jpg",
                                "daily_right_zhaoxi_go.jpg"),
    # 朝夕心愿 at 0 (composed: 朝夕心愿's tabs and panel, 星海拾光's 3.0 column at 0, no pointer): nothing reached
    "zhaoxi none": ("daily_tabs_zhaoxi.jpg", "daily_column_xinghai_30.png", "daily_left_zhaoxi.jpg",
                    "daily_right_zhaoxi_go.jpg"),
    # the 朝夕心愿 tab over 星海拾光's content (a tab switch half done): no view
    "mixed": ("daily_tabs_zhaoxi.jpg", "daily_column_xinghai_30.png", "daily_left_xinghai.jpg",
              "daily_right_xinghai.jpg"),
}


def logger(rt):
    """``rt.log`` as AndroidRuntime.log takes it: the detail lines (daily.claim's claim reads, plan risk 703) kept apart
    in ``rt.details``, the shown lines in ``rt.logs`` as before."""
    rt.details = []
    return lambda text, *, detail=False, ui_text=None, live=False: (rt.details if detail else rt.logs).append(text)


def compose(fixtures, names, background=(60, 40, 45)):
    frame = np.zeros((720, 1280, 3), np.uint8)
    frame[:] = background
    for name in names:
        image = cv2.imread(str(fixtures / name))
        x, y = PLACES[name]
        frame[y:y + image.shape[0], x:x + image.shape[1]] = image
    return frame


def page(fixtures, name):
    return compose(fixtures, ("daily_title.png", "daily_refresh.png", *PAGES[name]))


# The 「恭喜获得」 layer. No layer over 每日灵感 was saved on the device: daily_layer_* are the device frames of
# 朝夕心愿 (device run 2, after the claim) and 星海拾光 put under the blur and dim fitted on 奇迹之旅 device run 1
# (daily.UNDER_CELLS); monthly_layer_* are crops of that run's real layer frame over 奇迹之旅, and
# redeem_success_layer.jpg the real layer after a redeemed code (redeem device run 2): layers over other pages.
LAYERS = {"zhaoxi": ("daily_layer_tabs_zhaoxi.jpg", "daily_layer_column_zhaoxi.jpg"),
          "xinghai": ("daily_layer_tabs_xinghai.jpg", "daily_layer_column_xinghai.jpg"),
          "monthly": ("monthly_layer_tabs.jpg", "monthly_layer_column.jpg")}


def xinghai_open(fixtures):
    # d-xinghai-open-0.png (2.11 survey): 星海拾光 settled, its score under the circles read 「0.」 (a sparkle beside the
    # 0); 3.0 reads no score there (no pointer: 0).
    return compose(fixtures, ("daily_title.png", "daily_refresh.png", "daily_xinghai_open_tabs.jpg",
                              "daily_xinghai_open_left.jpg", "daily_xinghai_open_right.jpg",
                              "daily_xinghai_open_circles.png"))


def layer(fixtures, name):
    if name == "redeem":
        return compose(fixtures, ("redeem_success_layer.jpg",), background=(40, 35, 45))
    return compose(fixtures, (*LAYERS[name], "reward_layer_title.png", "reward_layer_hint.png"), background=(30, 28, 36))
'''


exec(COMPOSE)
