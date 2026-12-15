"""The weekly framework check's child script, frame groups and per-group checks (moved verbatim from
test_android_weekly_framework.py; its groups run there and in test_android_weekly_framework_2.py)."""
from __future__ import annotations

from pathlib import Path

from android import shop
import framework_state  # scripts/android/, on the importing test's sys.path

ROOT = Path(__file__).resolve().parents[2]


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
from android import actions, pages, shop, touch_point

fixtures = repo / "scripts/fixtures/android"
crop = lambda name: cv2.imread(str(fixtures / name))
# UID-free crops of the survey frames (c3-shop-*), put back where they were on a flat list background.
title, selected, unselected, tabs = (crop(n) for n in ("shop_title.png", "shop_tab_selected.png",
                                                       "shop_tab_unselected.png", "shop_tabs_forbidden.png"))
stop_list = crop("shop_run1_stop_list.jpg")  # device run 1's stop frame, x 250-1240, y 60-420 (no UID)
fangxin, xingshi, hongji, currency, paid = (crop(f"shop_card_{n}.png") for n in
                                            ("fangxin", "xingshi", "hongji", "currency", "paid"))
# An unseen claimable card, made up: 虹迹赠礼 without its 已售罄 pill and with a counter of 「本周限购10/10」.
claimable = hongji.copy()
claimable[0:34, 70:212] = currency[0:34, 70:212]
claimable[100:142, 55:160] = currency[100:142, 55:160]

def compose(tab, cards):
    frame = np.full((720, 1280, 3), (193, 226, 238), np.uint8)
    frame[0:60, :] = (120, 170, 200)
    # The 2.11 tab crop shifted left by 74 px: its label (x 82-177 in the crop) in the 3.0 rail, x 8-103.
    for image, x, y in [(title, 0, 0), (tab[:, 74:], 0, 315), (tabs, 60, 465), *cards]:
        frame[y:y + image.shape[0], x:x + image.shape[1]] = image
    return frame

frames = {
    "list end": compose(selected, [(fangxin, 733, 118), (xingshi, 270, 430)]),
    "hongji row": compose(selected, [(hongji, 733, 285), (currency, 270, 285), (paid, 962, 180)]),
    "claimable": compose(selected, [(claimable, 733, 285), (currency, 270, 285)]),
    "tab unselected": compose(unselected, []),
    "run 1 stop": compose(selected, [(stop_list, 250, 60)]),
    # A full row of cards above empty list (as c3-shop-gifts-00/-02, where a 250 px stroke from the empty part
    # ended inside a paid card): the stroke must end on the empty part too.
    "card row": compose(selected, [(currency, x, 180) for x in (270, 500, 733, 962)]),
    # Device run 2's stop (839474c8): two full rows of cards, a third row with one card, empty background only at
    # x ~500-1230 below y ~575. No stroke with both ends blank fits; the lift falls back to a card.
    "two full rows": compose(selected, [(currency, x, y) for x in (270, 500, 733, 962) for y in (65, 320)]
                             + [(currency[:145], 270, 575)]),
    # The client run's stop (4a4be7cc): the same layout ~40 px lower; empty background only below y ~615.
    "two full rows lower": compose(selected, [(currency, x, y) for x in (270, 500, 733, 962) for y in (105, 365)]
                                   + [(currency[:95], 270, 625)]),
}
frames["run 1 stop"][420:720, 250:1240] = 250  # below the crop: white card panels, not background
current, results = {}, {}

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-weekly-test"
    def screencap(self): return current["frame"]
    def refuse(self, *args): return False
    start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = refuse
    click_key = input_text = key_down = key_up = refuse

class Judge(CustomAction):
    def run(self, context, argv):
        image = context.tasker.controller.post_screencap().wait().get()
        def recognize(node, override=None):
            return context.run_recognition(node, image, {node: override} if override else None)
        screen = actions.read_screen(recognize)
        out = {"kind": screen.kind, "title": screen.title, "tab": shop.tab_state(image, recognize)}
        box = shop.gifts_tab(recognize)
        out["tab_tap"] = touch_point(box) if box else None
        out["tab_refused"] = pages._forbidden_near(recognize, box) if box else None
        if screen.kind == "page":
            out["back_refused"] = pages._forbidden_near(recognize, screen.targets["back"])
            zones = shop.price_zones(recognize)
            out["back_in_price_zone"] = any(shop._overlaps(screen.targets["back"], z) for z in zones)
        out["cards"] = {n: [c.state, c.band, c.sold_out_pill, list(c.limit) if c.limit else None]
                        for n, c in shop.read_gifts(recognize).items()}
        choice = shop.choose_swipe(image, recognize)
        out["swipe"] = choice and [list(choice[0]), list(choice[1]),
                                   [pages._forbidden_near(recognize, [*p, 1, 1]) for p in choice]]
        out["prices"] = [t for t, _b in shop._rows(recognize(shop.PRICE_GUARD))]
        out["forbidden"] = [t for t, _b in shop._rows(recognize(pages.FORBIDDEN))]
        # Right beside the ¥ band of the paid card (text at x 1009-1132, y 236-260): refused by the guard.
        out["beside_paid_band"] = pages._forbidden_near(recognize, [1070, 290, 1, 1])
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


# Each group is one child; together they name every frame of the script exactly once (the child checks that).
GROUPS = {
    "cards": ["list end", "hongji row", "claimable"],
    "tab_and_stroke": ["tab unselected", "run 1 stop", "card row"],
    "two_rows": ["two full rows"],
    "two_rows_lower": ["two full rows lower"],
}


CARDS = {"list end": {"芳馨赠礼": ["sold_out", "免费", True, [0, 1]],
                      "星实置业之礼": ["sold_out", "免费", True, [0, 1]]},
         "hongji row": {"虹迹赠礼": ["sold_out", "免费", True, [0, 1]]},
         "claimable": {"虹迹赠礼": ["claimable", "免费", False, [10, 10]]},
         "tab unselected": {}, "run 1 stop": {}, "card row": {}, "two full rows": {},
         "two full rows lower": {}}


TABS = {"list end": "selected", "hongji row": "selected", "claimable": "selected",
        "tab unselected": "unselected", "run 1 stop": "selected", "card row": "selected",
        "two full rows": "selected", "two full rows lower": "selected"}


def run(test, group):
    return framework_state.run_group(test, ROOT, FRAMEWORK_CHECK, GROUPS, group)


def check_every_frame(test, outcome, state):
    """The checks every frame had, on the frames of one group (each frame is in exactly one group)."""
    test.assertEqual({name: (value["kind"], value["title"]) for name, value in outcome.items()},
                     {name: ("page", "商城") for name in outcome}, state)
    test.assertEqual({name: value["cards"] for name, value in outcome.items()},
                     {name: CARDS[name] for name in outcome})
    test.assertEqual({name: value["tab"] for name, value in outcome.items()}, {name: TABS[name] for name in outcome})
    for value in outcome.values():
        x, y = value["tab_tap"]
        test.assertLessEqual(max(abs(x - 55), abs(y - 348)), 6)  # 2.11's (129,348), shifted into the rail
        test.assertIsNone(value["tab_refused"])
        test.assertIsNone(value["back_refused"])
        test.assertFalse(value["back_in_price_zone"])
        test.assertIn("星石获取", value["forbidden"])
        test.assertIn("共鸣商店", value["forbidden"])
    for name in ("list end", "hongji row", "claimable", "run 1 stop"):
        if name in outcome:
            begin, end, refused = outcome[name]["swipe"]
            test.assertEqual(refused, [None, None])
            test.assertEqual(begin[1] - end[1], shop.SWIPE_DISTANCE)
