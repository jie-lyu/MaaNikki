"""Android 朝夕心愿 / 星海拾光 on the real framework, frame groups 1-2: python scripts/test_android_daily_framework.py

The real nodes and OCR, both layers loaded, on frames composed from UID-free crops of the device frames (in a fresh
interpreter, as in test_android_monthly_framework.py). The frames run in groups, one child per group (GROUPS; groups
3-4 are in test_android_daily_framework_2.py), so that no child comes near the per-test limit and no file near the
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

from android import daily  # noqa: E402
import framework_state  # noqa: E402
from test_android_daily import COMPOSE, PAGES  # noqa: E402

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
from android import actions, daily, pages, touch_point
fixtures = repo / "scripts/fixtures/android"
exec(sys.argv[2])
frames = {name: page(fixtures, name) for name in PAGES}
frames["calendar"] = compose(fixtures, ("calendar_title.png", "calendar_cards.jpg"))
for name in (*LAYERS, "redeem"):
    frames[f"layer {name}"] = layer(fixtures, name)
frames["xinghai open"] = xinghai_open(fixtures)
frames["fading"] = compose(fixtures, ("daily_title_fading_30.png", *PAGES["zhaoxi lit"]))
current, results = {}, {}

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-daily-test"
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
        out = {"kind": screen.kind, "title": screen.title, "layer": daily.is_reward_layer(screen, recognize),
               "blank": daily.blank_at_dismiss(recognize),
               "dismiss_refused": pages._forbidden_near(recognize, [*daily.DISMISS_POINT, 1, 1]),
               "over": [mode for mode in daily.MODES if daily.layer_over_tab(image, mode)],
               "fading": pages.fading(screen, recognize)}
        if screen.kind == "page" and screen.title == daily.TITLE:
            view = daily.read_view(image, recognize)
            out["view"] = view and [view.tab, view.score, list(view.circles), view.preview]
            back = recognize(actions.BACK_ARROW)
            out["back_refused"] = (pages._forbidden_near(recognize, list(back.box)) or daily.daily_word_near(
                recognize, list(back.box))) if actions._hit(back) else "no back arrow"
            out["shown"] = daily.shown_tab(image, recognize)
            out["score"] = daily.read_score(recognize, out["shown"] or daily.ZHAOXI)  # mixed: no tab shown
            found = {mode: recognize(node) for mode, node in daily.POINTERS.items()}
            out["pointer"] = next((list(r.box) for r in found.values() if actions._hit(r)), None)
            out["pointers"] = sorted(mode for mode, r in found.items() if actions._hit(r))
            targets = {mode: recognize(node) for mode, node in daily.TAB_NODES.items()}
            targets.update({f"circle {i}": recognize(daily.CIRCLE_LIT, {"roi": daily.circle_roi(i)}) for i in range(5)})
            out["taps"] = {k: touch_point(list(r.box)) for k, r in targets.items() if actions._hit(r)}
            out["refused"] = {k: pages._forbidden_near(recognize, list(r.box)) or daily.daily_word_near(
                recognize, list(r.box)) for k, r in targets.items() if actions._hit(r)}
            words = recognize(daily.DAILY_WORDS)
            out["words"] = [r.text for r in (words.filtered_results or [])] if actions._hit(words) else []
            out["beside_go"] = daily.daily_word_near(recognize, [1100, 650, 20, 20])
        if screen.kind == "page" and screen.title == daily.CALENDAR:
            out["cards"] = {mode: touch_point(list(recognize(node).box)) for mode, node in daily.CARD_NODES.items()
                            if actions._hit(recognize(node))}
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
    "zhaoxi": ["zhaoxi lit", "zhaoxi lit go", "zhaoxi claimed", "zhaoxi lit 200 a", "zhaoxi lit 200 b"],
    "zhaoxi_other": ["zhaoxi claimed preview", "zhaoxi none", "zhaoxi over xinghai 500", "mixed"],
    "xinghai": ["xinghai", "xinghai 500", "xinghai claimed preview"],
    "other_screens": ["calendar", "layer zhaoxi", "layer xinghai", "layer monthly", "layer redeem", "xinghai open",
                      "fading"],
}
L, C, N = daily.LIT, daily.CLAIMED, daily.LOCKED
VIEWS = {"zhaoxi lit": ["zhaoxi", 100, [L, N, N, N, N], None],
         "zhaoxi lit go": ["zhaoxi", 100, [L, N, N, N, N], None],
         "zhaoxi claimed": ["zhaoxi", 100, [C, N, N, N, N], None],
         # risk 398: the bottle's label run into the score's digits, the last three read
         "zhaoxi lit 200 a": ["zhaoxi", 200, [L, L, N, N, N], None],
         "zhaoxi lit 200 b": ["zhaoxi", 200, [L, L, N, N, N], None],
         # session 3c: the preview over the pointer, the score covered
         "zhaoxi claimed preview": ["zhaoxi", None, [C, N, N, N, N], 0],
         "xinghai": ["xinghai", 0, [N] * 5, None], "zhaoxi none": ["zhaoxi", 0, [N] * 5, None],
         "xinghai 500": ["xinghai", 500, [C] * 5, None],
         # the client run of 2026-12-06 19:04: 星海拾光's two-tile preview over the pointer
         "xinghai claimed preview": ["xinghai", None, [C, N, N, N, N], 0],
         "zhaoxi over xinghai 500": None,
         "mixed": None}
# Game 3.0's score: beside the 100 circle on 朝夕心愿 (not the wish bottle's 「100」 beside the 200 circle), none on
# 星海拾光 at 0.
SCORES = {"zhaoxi lit": 100, "zhaoxi lit go": 100, "zhaoxi claimed": 100, "xinghai": 0,
          "zhaoxi lit 200 a": 200, "zhaoxi lit 200 b": 200,
          "zhaoxi none": 0, "mixed": 0, "zhaoxi claimed preview": 0, "xinghai 500": 500,
          "zhaoxi over xinghai 500": None, "xinghai claimed preview": 0}
# Each tab's pointer is found only on its own column: the gold star on 朝夕心愿's, the sparkle on 星海拾光's.
POINTERS = {name: ["zhaoxi"] if name.startswith("zhaoxi lit") or name == "zhaoxi claimed" else
            ["xinghai"] if name.endswith("xinghai 500") else [] for name in PAGES}
SHOWN = {"zhaoxi lit": "zhaoxi", "zhaoxi lit go": "zhaoxi", "zhaoxi claimed": "zhaoxi",
         "zhaoxi lit 200 a": "zhaoxi", "zhaoxi lit 200 b": "zhaoxi",
         "zhaoxi none": "zhaoxi", "zhaoxi claimed preview": "zhaoxi",
         "xinghai": "xinghai", "xinghai 500": "xinghai", "mixed": None,
         "zhaoxi over xinghai 500": "zhaoxi", "xinghai claimed preview": "xinghai"}

# The circles CIRCLE_LIT finds lit (tap targets), by page; none elsewhere.
LIT_CIRCLES = {"zhaoxi lit": (0,), "zhaoxi lit go": (0,), "zhaoxi lit 200 a": (0, 1), "zhaoxi lit 200 b": (0, 1)}


def run(test, group):
    """The group's results, after the checks every 每日灵感 page had on the pages among them (in whichever group)."""
    got = framework_state.run_group(test, ROOT, FRAMEWORK_CHECK, GROUPS, group, COMPOSE)
    if got is not None:
        check_pages(test, *got, got[0])
    return got


def check_pages(test, out, state, names):
    """The checks every 每日灵感 page had, on the pages among `names` (each page is in exactly one group)."""
    names = [name for name in PAGES if name in names]
    test.assertEqual({name: out[name].get("view") for name in names}, {name: VIEWS[name] for name in names}, state)
    for name in names:
        with test.subTest(name=name):
            value = out[name]
            test.assertEqual((value["kind"], value["title"], value["layer"]), ("page", daily.TITLE, False))
            test.assertTrue(value["blank"])
            test.assertIsNone(value["dismiss_refused"])
            test.assertIsNone(value["back_refused"])  # the back arrow found, nothing dangerous beside it
            taps = value["taps"]
            for mode, (x, y) in {"zhaoxi": (88, 196), "xinghai": (89, 331)}.items():
                test.assertLessEqual(max(abs(taps[mode][0] - x), abs(taps[mode][1] - y)), 6, (mode, taps[mode]))
            test.assertEqual(set(value["refused"].values()), {None})
            lit = LIT_CIRCLES.get(name, ())
            test.assertEqual({k for k in taps if k.startswith("circle")}, {f"circle {i}" for i in lit})
            for i in lit:
                x, y = taps[f"circle {i}"]
                test.assertLessEqual(max(abs(x - 1196), abs(y - daily.CIRCLE_YS[i])), 4, (i, x, y))
    test.assertEqual({name: out[name]["score"] for name in names}, {name: SCORES[name] for name in names})
    test.assertEqual({name: out[name]["pointers"] for name in names}, {name: POINTERS[name] for name in names})
    # No page is a page fading in.
    test.assertEqual({out[name]["fading"] for name in names}, {False} if names else set())
    test.assertEqual({name: out[name]["shown"] for name in names}, {name: SHOWN[name] for name in names})


@unittest.skipUnless((ROOT / "maafw").exists(), "needs the MaaFramework runtime in ./maafw")
class FrameworkTests(unittest.TestCase):
    """Groups 1-2: 朝夕心愿's pages."""

    def test_group_zhaoxi(self):
        got = run(self, "zhaoxi")
        if got is None:
            return
        out, _state = got
        self.assertEqual(out["zhaoxi lit go"]["words"], ["立即前往"])
        self.assertEqual(out["zhaoxi lit"]["words"], [])
        px, py, pw, ph = out["zhaoxi lit"]["pointer"]
        self.assertLessEqual(max(abs(px - 1138), abs(py + ph / 2 - 430)), 3)

    def test_group_zhaoxi_other(self):
        got = run(self, "zhaoxi_other")
        if got is None:
            return
        out, _state = got
        self.assertIsNone(out["zhaoxi claimed preview"]["pointer"])  # under the preview


class GroupTests(unittest.TestCase):
    """Without the framework: every group has its test, in one of the two files, and only one."""

    def test_every_group_runs_once(self):
        import test_android_daily_framework_2 as second
        names = [name[len("test_group_"):] for module in (sys.modules[__name__], second)
                 for case in vars(module).values() if isinstance(case, type) and issubclass(case, unittest.TestCase)
                 for name in vars(case) if name.startswith("test_group_")]
        self.assertEqual(sorted(names), sorted(GROUPS))
        listed = [frame for frames in GROUPS.values() for frame in frames]
        self.assertEqual(len(listed), len(set(listed)))
        self.assertTrue(set(PAGES) <= set(listed))
        # run() checks the pages among any group's results; a page group with no page would check nothing new.
        self.assertTrue(all(set(GROUPS[group]) & set(PAGES) for group in ("zhaoxi", "zhaoxi_other", "xinghai")))


if __name__ == "__main__":
    unittest.main()
