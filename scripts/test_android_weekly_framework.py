"""Android weekly free gifts on the real framework, frame groups 1-2: python scripts/test_android_weekly_framework.py

The real nodes and OCR, both layers loaded, on frames composed from UID-free crops of the saved 商城 frames (in a
fresh interpreter, as in test_android_monthly_framework.py). The frames run in groups, one child per group (GROUPS;
groups 3-4 and game 3.0's check are in test_android_weekly_framework_2.py), so that no child comes near the per-test
limit and no file near the per-file limit on a slow CI runner (scripts/android/ci_suites.py). The checks are the ones
the single child had.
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

from android import shop  # noqa: E402
from android_test_support.weekly_framework import CARDS, GROUPS, TABS, check_every_frame, run  # noqa: E402
from android_test_support.test_files import test_methods  # noqa: E402


@unittest.skipUnless((ROOT / "maafw").exists(), "needs the MaaFramework runtime in ./maafw")
class FrameworkTests(unittest.TestCase):
    """Groups 1-2: the gift cards, the unselected tab, run 1's stop frame and a row of cards."""

    def test_group_cards(self):
        got = run(self, "cards")
        if got is None:
            return
        outcome, state = got
        check_every_frame(self, outcome, state)
        row = outcome["hongji row"]
        self.assertTrue({"8060", "免费", "￥396¥298"} <= set(row["prices"]) or {"8060", "免费", "¥396¥298"}
                        <= set(row["prices"]), row["prices"])
        self.assertTrue(any("¥" in text or "￥" in text for text in row["forbidden"]), row["forbidden"])
        self.assertIsNotNone(row["beside_paid_band"])
        self.assertEqual(outcome["list end"]["swipe"][0], [1060, 640])

    def test_group_tab_and_stroke(self):
        got = run(self, "tab_and_stroke")
        if got is None:
            return
        outcome, state = got
        check_every_frame(self, outcome, state)
        # Run 1 stopped here: the only empty background is above the 颂愿感悟之礼 header (x ~500-1180, y ~80-355).
        begin, end, _refused = outcome["run 1 stop"]["swipe"]
        self.assertTrue(500 <= begin[0] <= 1180 and 310 <= begin[1] <= 360, begin)
        self.assertGreaterEqual(end[1], shop.LIST_TOP)
        self.assertIn("¥", "".join(outcome["run 1 stop"]["forbidden"]) + "".join(outcome["run 1 stop"]["prices"]))
        # Below the row of cards (y 180-430): both ends on the empty part, so a shorter stroke.
        begin, end, refused = outcome["card row"]["swipe"]
        self.assertEqual(refused, [None, None])
        self.assertGreaterEqual(end[1], 430 + shop.BLANK_HALF)
        self.assertLess(begin[1] - end[1], shop.SWIPE_DISTANCE)


class GroupTests(unittest.TestCase):
    """Without the framework: every group has its test, in one of the two files, and only one."""

    def test_every_group_runs_once(self):
        names = [name[len("test_group_"):] for module in (sys.modules[__name__],)
                 for case in vars(module).values() if isinstance(case, type) and issubclass(case, unittest.TestCase)
                 for name in vars(case) if name.startswith("test_group_")]
        # The second file's, read from its source (a test file does not import another).
        names += [name[len("test_group_"):]
                  for name in test_methods(ROOT / "scripts/test_android_weekly_framework_2.py", "test_group_")]
        self.assertEqual(sorted(names), sorted(GROUPS))
        listed = [frame for frames in GROUPS.values() for frame in frames]
        self.assertEqual(len(listed), len(set(listed)))
        self.assertEqual(set(listed), set(CARDS))
        self.assertEqual(set(listed), set(TABS))


if __name__ == "__main__":
    unittest.main()
