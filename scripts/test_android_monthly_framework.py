"""Android 奇迹之旅奖励 on the real framework, frame groups 1-2: python scripts/test_android_monthly_framework.py

The real nodes and OCR, both layers loaded, on frames composed from UID-free crops of the saved 奇迹之旅 frames (in a
fresh interpreter, as in test_android_actions.py). The frames run in groups, one child per group (GROUPS; groups 3-4
are in test_android_monthly_framework_2.py), so that no child comes near the per-test limit and no file near the
per-file limit on a slow CI runner (scripts/android/ci_suites.py). The checks are the ones the single child had.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))  # Windows CI's maa package has no bin of its own
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "scripts" / "android"))

from android import monthly  # noqa: E402
import framework_state  # noqa: E402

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
from android import actions, monthly, pages, touch_point

fixtures = repo / "scripts/fixtures/android"
crop = lambda name: cv2.imread(str(fixtures / name))
# UID-free crops of device frames, put back where they were (1280x720).
title, subtabs, rows = crop("monthly_title.png"), crop("monthly_task_subtabs.png"), crop("monthly_treasure_rows.png")
tabs = {"task": crop("monthly_tabs_task.png"), "treasure": crop("monthly_tabs_treasure.png")}
bottom = {"gold": crop("monthly_bottom_task.png"), "none": crop("monthly_bottom_treasure.png"),
          "gold 3.0": crop("monthly_bottom_task_30.png")}  # game 3.0 (session 2): 「查看悠远颂歌」 at the bottom right
layer_title, layer_hint = crop("reward_layer_title.png"), crop("reward_layer_hint.png")  # 「恭喜获得」, device run 1
templates = repo / "resource_android/image/android"
under_title = cv2.imread(str(templates / "monthly_layer_title.png"))    # the page blurred under the layer, run 1
under_header = cv2.imread(str(templates / "monthly_layer_header.png"))  # its header text, session 3b (3.0)
settings = crop("page_title.png")                                       # back arrow and 设置 title
strip = crop("hud_top_strip_30.png")  # the HUD: the top 95 rows of a game 3.0 frame (duck, shortcut icons, labels)
# The same HUD on 2026-12-05 (device session 7): the 奇迹之旅 icon in its other look (the lower middle of the icon
# differs; it scores 0.83 on the first template), matched by hud_icon_monthly_2nd.png.
strip_2nd = crop("hud_top_strip_2nd.png")
paid = bottom["gold"][17:59, 338:540]                                    # 「解锁悠远颂歌」 off the 奇迹之旅 page
frames = {}
for name, tab, button in (("task claimable", "task", "gold"), ("treasure nothing", "treasure", "none"),
                          ("task button gone", "task", "none"), ("treasure with gold", "treasure", "gold"),
                          ("dimmed task", "task", "gold"), ("reward layer", "treasure", "gold"),
                          ("task claimable 3.0", "task", "gold 3.0")):
    frame = np.full((720, 1280, 3), 90, np.uint8)
    marks = [(title, 0, 0), (tabs[tab], 0, 120), (bottom[button], 640, 615)]
    marks.append((subtabs, 170, 195) if tab == "task" else (rows, 160, 290))
    for image, x, y in marks:
        frame[y:y + image.shape[0], x:x + image.shape[1]] = image
    if name in ("dimmed task", "reward layer"):
        frame = (frame * 0.45).astype(np.uint8)
    if name == "reward layer":  # the layer over the page, where run 1 saw it
        frame[140:220, 540:740], frame[620:680, 520:760] = layer_title, layer_hint
        frame[10:70, 20:220], frame[78:116, 315:423] = under_title, under_header
    frames[name] = frame
# Review round 1: the layer's texts over the dimmed 设置 page (with and without the header text) must be refused.
for name, header in (("layer over settings", False), ("layer over settings with header", True)):
    frame = np.full((720, 1280, 3), 90, np.uint8)
    frame[10:10 + settings.shape[0], 0:settings.shape[1]] = settings
    frame = (frame * 0.45).astype(np.uint8)
    frame[140:220, 540:740], frame[620:680, 520:760] = layer_title, layer_hint
    if header:
        frame[78:116, 315:423] = under_header
    frames[name] = frame
# Review round 2: the HUD, and the HUD with the paid-pass label over the 奇迹之旅 shortcut icon (its label visible).
# Review round 3: the 共鸣 glyphs (x 713-742 in the label row) moved 23 px right, their visible edge then 37 px from
# the 奇迹之旅 target: OCR merges them into the next label and the word cannot be read on its own.
row = strip[50:95, 600:1280]
moved = strip.copy()
moved[50:95, 708:731], moved[50:95, 731:768] = row[:, 80:103], row[:, 108:145]
for name, over, top in (("hud", False, strip), ("hud with paid label over the shortcut", True, strip),
                        ("hud with 共鸣 moved right", False, moved), ("hud 2nd", False, strip_2nd),
                        ("hud 2nd with paid label over the shortcut", True, strip_2nd)):
    frame = np.full((720, 1280, 3), 90, np.uint8)
    frame[0:95, 0:1280] = top
    if over:
        frame[10:52, 707:909] = paid
    frames[name] = frame
current, results = {}, {}

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-monthly-test"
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
        if screen.kind == "hud":
            # Where each tap would land (the shortcut found by its label) and the forbidden-word guard there, and
            # whether the tap is planned at all (plan_tap: the control must also be exposed, plan risk 158).
            plans = {"menu": screen.targets["duck"]}
            for name in ("monthly", "shop"):
                found = actions.locate_shortcut(recognize, actions.HUD_SHORTCUTS[name])
                plans[name] = found and found[0]
            exposed = {}
            for name in plans:
                try:
                    exposed[name] = actions.plan_tap(name, screen, recognize).target
                except actions.ScreenUnrecognised:
                    exposed[name] = "refused"
            results[current["name"]] = {"kind": "hud", "plans": plans, "exposed": exposed, "refused": {
                name: pages.forbidden_word_near(recognize, target) for name, target in plans.items() if target}}
            return CustomAction.RunResult(success=True)
        out = {"kind": screen.kind, "title": screen.title, "layer": monthly.is_reward_layer(screen, recognize),
               "dismiss_refused": pages._forbidden_near(recognize, [*monthly.DISMISS_POINT, 1, 1])}
        hint = recognize(monthly.LAYER_HINT)
        out["hint"] = list(hint.box) if actions._hit(hint) else None
        if screen.kind == "page":
            view = monthly.read_view(image, recognize)
            out["view"] = view and [view.tab, view.button]
            targets = {name: recognize(node) for name, node in
                       (("task_tab", monthly.TAB_NODES["task"]), ("treasure_tab", monthly.TAB_NODES["treasure"]),
                        ("claim", monthly.CLAIM_ALL))}
            out["taps"] = {name: touch_point(list(r.box)) for name, r in targets.items() if actions._hit(r)}
            out["refused"] = {name: pages._forbidden_near(recognize, list(r.box))
                              for name, r in targets.items() if actions._hit(r)}
            forbidden = recognize(pages.FORBIDDEN)
            out["forbidden"] = [r.text for r in (forbidden.filtered_results or [])] if actions._hit(forbidden) else []
            # A point just left of 解锁悠远颂歌 (its box starts at x 985) must be refused.
            out["beside_unlock"] = pages._forbidden_near(recognize, [950, 645, 20, 20])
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
    "page": ["task claimable", "treasure nothing", "task button gone", "treasure with gold", "dimmed task",
             "reward layer", "task claimable 3.0", "layer over settings", "layer over settings with header"],
    "hud": ["hud", "hud 2nd"],
    "hud_covered": ["hud with paid label over the shortcut", "hud 2nd with paid label over the shortcut"],
    "hud_moved": ["hud with 共鸣 moved right"],
}


def run(test, group):
    return framework_state.run_group(test, ROOT, FRAMEWORK_CHECK, GROUPS, group)


@unittest.skipUnless((ROOT / "maafw").exists(), "needs the MaaFramework runtime in ./maafw")
class FrameworkTests(unittest.TestCase):
    """Groups 1-2: the 奇迹之旅 page and its reward layer; the HUD in both looks of the 奇迹之旅 icon."""

    def test_group_page(self):
        got = run(self, "page")
        if got is None:
            return
        outcome, state = got
        self.assertEqual({name: value.get("view") for name, value in outcome.items()},
                         {"task claimable": ["task", "enabled"], "treasure nothing": ["treasure", "none"],
                          "task button gone": ["task", "none"], "treasure with gold": ["treasure", "enabled"],
                          "dimmed task": None, "reward layer": None, "layer over settings": None,
                          "layer over settings with header": None, "task claimable 3.0": ["task", "enabled"]},
                         state)
        self.assertEqual({name: value["layer"] for name, value in outcome.items()},
                         {name: name == "reward layer" for name in outcome})
        self.assertEqual({value["dismiss_refused"] for value in outcome.values()}, {None})
        x, y = monthly.DISMISS_POINT
        hx, hy, hw, hh = outcome["reward layer"]["hint"]
        self.assertGreaterEqual(max(hx - x, x - (hx + hw), hy - y, y - (hy + hh)), 40)  # not on the hint
        cx, cy = outcome["task claimable"]["taps"]["claim"]
        self.assertGreaterEqual(abs(cx - x), 150)  # far from 一键领取 underneath
        self.assertEqual(outcome["dimmed task"]["kind"], "unknown")  # the dim layer hides the page itself
        claimable = outcome["task claimable"]
        self.assertEqual((claimable["kind"], claimable["title"]), ("page", "奇迹之旅"))
        for name, (x, y) in {"claim": (788, 654), "task_tab": (67, 330), "treasure_tab": (68, 212)}.items():
            tap = claimable["taps"][name]
            self.assertLessEqual(max(abs(tap[0] - x), abs(tap[1] - y)), 6, (name, tap))
        self.assertEqual(claimable["refused"], {"claim": None, "task_tab": None, "treasure_tab": None})
        self.assertIn("解锁悠远颂歌", claimable["forbidden"])
        self.assertEqual(claimable["beside_unlock"], "解锁悠远颂歌")
        self.assertNotIn("claim", outcome["treasure nothing"]["taps"])
        # Game 3.0 (session 2): the paid pass's button reads 「查看悠远颂歌」; the guard still sees it, not the claim.
        claimable = outcome["task claimable 3.0"]
        self.assertIn("查看悠远颂歌", claimable["forbidden"])
        self.assertEqual(claimable["beside_unlock"], "查看悠远颂歌")
        self.assertEqual(claimable["refused"], {"claim": None, "task_tab": None, "treasure_tab": None})
        tap = claimable["taps"]["claim"]
        self.assertLessEqual(max(abs(tap[0] - 788), abs(tap[1] - 654)), 6, tap)

    def test_group_hud(self):
        got = run(self, "hud")
        if got is None:
            return
        outcome, state = got
        self.assertEqual(set(outcome), {"hud", "hud 2nd"})  # the frames checked here, no other
        hud, hud_2nd = outcome["hud"], outcome["hud 2nd"]
        self.assertEqual(hud["refused"], {"menu": None, "monthly": None, "shop": None}, state)  # 共鸣 not in the way
        # Every control exposed: planned on its verified artwork (the tap region's centre in the icon above the
        # label found; the duck's below its eyes).
        self.assertEqual(hud["exposed"]["menu"], [70, 58])
        for name in ("monthly", "shop"):
            point, found = hud["exposed"][name], hud["plans"][name]
            self.assertLessEqual(abs(point[0] - found[0]), 25, name)
            self.assertTrue(12 <= point[1] < found[1], name)
        # 2026-12-05: the 奇迹之旅 icon's other look is exposed at the same point.
        self.assertEqual(hud_2nd["refused"], {"menu": None, "monthly": None, "shop": None}, state)
        self.assertEqual(hud_2nd["exposed"]["monthly"], hud["exposed"]["monthly"], state)
        self.assertNotEqual(hud_2nd["exposed"]["shop"], "refused", state)


class GroupTests(unittest.TestCase):
    """Without the framework: every group has its test, in one of the two files, and only one."""

    def test_every_group_runs_once(self):
        import test_android_monthly_framework_2 as second
        names = [name[len("test_group_"):] for module in (sys.modules[__name__], second)
                 for case in vars(module).values() if isinstance(case, type) and issubclass(case, unittest.TestCase)
                 for name in vars(case) if name.startswith("test_group_")]
        self.assertEqual(sorted(names), sorted(GROUPS))
        listed = [frame for frames in GROUPS.values() for frame in frames]
        self.assertEqual(len(listed), len(set(listed)))


if __name__ == "__main__":
    unittest.main()
