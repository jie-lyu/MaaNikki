"""Android 奇迹之旅奖励 on the real framework, frame groups 3-4: python scripts/test_android_monthly_framework_2.py

The child script and its frame groups are in android_test_support/monthly_framework.py; groups 1-2 run in
test_android_monthly_framework.py; the groups are split over two files so that neither file comes near the per-file limit on a slow CI runner.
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
sys.path.insert(0, str(ROOT / "scripts" / "android"))  # framework_state (as the first file)

from android_test_support.monthly_framework import run  # noqa: E402


@unittest.skipUnless((ROOT / "maafw").exists(), "needs the MaaFramework runtime in ./maafw")
class FrameworkTests(unittest.TestCase):
    """Groups 3-4: the HUD with the paid-pass label over the 奇迹之旅 shortcut, and with 共鸣 moved right."""

    def test_group_hud_covered(self):
        got = run(self, "hud_covered")
        if got is None:
            return
        outcome, state = got
        self.assertEqual(set(outcome), {"hud with paid label over the shortcut", "hud 2nd with paid label over the shortcut"})  # the frames checked here, no other
        covered = outcome["hud with paid label over the shortcut"]
        covered_2nd = outcome["hud 2nd with paid label over the shortcut"]
        self.assertEqual(covered["refused"]["monthly"], "解锁悠远颂歌", state)
        self.assertEqual(covered["exposed"]["monthly"], "refused")  # the label over its icon: not exposed either
        self.assertIsNone(covered["refused"]["menu"])
        # The 奇迹之旅 icon's other look (2026-12-05), covered, still refuses.
        self.assertEqual(covered_2nd["exposed"]["monthly"], "refused")
        self.assertEqual(covered_2nd["refused"]["monthly"], "解锁悠远颂歌")

    def test_group_hud_moved(self):
        got = run(self, "hud_moved")
        if got is None:
            return
        outcome, state = got
        self.assertEqual(set(outcome), {"hud with 共鸣 moved right"})  # the frames checked here, no other
        shifted = outcome["hud with 共鸣 moved right"]
        self.assertLessEqual(abs(shifted["plans"]["monthly"][0] - 800), 6, state)  # the entry is still found ...
        self.assertEqual(shifted["refused"]["monthly"], "共鸣")              # ... and refused


if __name__ == "__main__":
    unittest.main()
