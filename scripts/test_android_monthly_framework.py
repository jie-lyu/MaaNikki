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
from android_test_support.monthly_framework import GROUPS, run  # noqa: E402
from android_test_support.test_files import test_methods  # noqa: E402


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
        names = [name[len("test_group_"):] for module in (sys.modules[__name__],)
                 for case in vars(module).values() if isinstance(case, type) and issubclass(case, unittest.TestCase)
                 for name in vars(case) if name.startswith("test_group_")]
        # The second file's, read from its source (a test file does not import another).
        names += [name[len("test_group_"):]
                  for name in test_methods(ROOT / "scripts/test_android_monthly_framework_2.py", "test_group_")]
        self.assertEqual(sorted(names), sorted(GROUPS))
        listed = [frame for frames in GROUPS.values() for frame in frames]
        self.assertEqual(len(listed), len(set(listed)))


if __name__ == "__main__":
    unittest.main()
