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

from android_test_support.daily_frames import PAGES  # noqa: E402
from android_test_support.daily_framework import GROUPS, run  # noqa: E402
from android_test_support.test_files import test_methods  # noqa: E402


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
        names = [name[len("test_group_"):] for module in (sys.modules[__name__],)
                 for case in vars(module).values() if isinstance(case, type) and issubclass(case, unittest.TestCase)
                 for name in vars(case) if name.startswith("test_group_")]
        # The second file's, read from its source (a test file does not import another).
        names += [name[len("test_group_"):]
                  for name in test_methods(ROOT / "scripts/test_android_daily_framework_2.py", "test_group_")]
        self.assertEqual(sorted(names), sorted(GROUPS))
        listed = [frame for frames in GROUPS.values() for frame in frames]
        self.assertEqual(len(listed), len(set(listed)))
        self.assertTrue(set(PAGES) <= set(listed))
        # run() checks the pages among any group's results; a page group with no page would check nothing new.
        self.assertTrue(all(set(GROUPS[group]) & set(PAGES) for group in ("zhaoxi", "zhaoxi_other", "xinghai")))


if __name__ == "__main__":
    unittest.main()
