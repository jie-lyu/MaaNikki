"""Android 朝夕心愿 / 星海拾光 on the real framework, frame groups 3-4: python scripts/test_android_daily_framework_2.py

The child script, its frame groups and the page checks are in android_test_support/daily_framework.py; groups 1-2 run
in test_android_daily_framework.py; the groups are split over two files so that neither file comes near the per-file limit on a slow CI runner.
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

from android import daily  # noqa: E402
from android_test_support.daily_framework import run  # noqa: E402


@unittest.skipUnless((ROOT / "maafw").exists(), "needs the MaaFramework runtime in ./maafw")
class FrameworkTests(unittest.TestCase):
    """Groups 3-4: 星海拾光's pages, then the calendar, the reward layers and the page fading in."""

    def test_group_xinghai(self):
        got = run(self, "xinghai")
        if got is None:
            return
        out, _state = got
        self.assertEqual(out["xinghai"]["words"], ["星光小铺", "立即前往"])
        self.assertEqual(out["xinghai"]["beside_go"], "立即前往")
        self.assertIsNone(out["xinghai claimed preview"]["pointer"])  # under 星海拾光's preview (19:04)
        self.assertIsNone(out["xinghai"]["pointer"])
        px, py, pw, ph = out["xinghai 500"]["pointer"]  # 星海拾光's own pointer beside the 500 circle (y 149)
        self.assertLessEqual(max(abs(px - 1136), abs(py + ph / 2 - 151)), 3)

    def test_group_other_screens(self):
        got = run(self, "other_screens")
        if got is None:
            return
        out, state = got
        calendar = out["calendar"]
        self.assertEqual((calendar["kind"], calendar["title"]), ("page", daily.CALENDAR), state)
        for mode, (x, y) in {"zhaoxi": (223, 380), "xinghai": (223, 660)}.items():
            self.assertLessEqual(max(abs(calendar["cards"][mode][0] - x), abs(calendar["cards"][mode][1] - y)), 6)
        N = daily.LOCKED
        # d-xinghai-open-0 (2.11): its 「0.」 under the circles is not read any more; no pointer, so 0.
        opened = out["xinghai open"]
        self.assertEqual((opened["kind"], opened["title"], opened["view"], opened["shown"]),
                         ("page", daily.TITLE, ["xinghai", 0, [N] * 5, None], "xinghai"))
        # 每日灵感 fading in (3.0, session 2): not a page, and positively a page fading in.
        fading = out["fading"]
        self.assertEqual((fading["kind"], fading["fading"]), ("unknown", True))
        self.assertNotIn("view", fading)
        for name, over in (("zhaoxi", ["zhaoxi"]), ("xinghai", ["xinghai"]), ("monthly", []), ("redeem", [])):
            with self.subTest(layer=name):
                layer = out[f"layer {name}"]
                self.assertEqual((layer["kind"], layer["layer"], layer["over"]), ("unknown", True, over))
                self.assertNotIn("view", layer)
                if name in ("zhaoxi", "xinghai"):
                    self.assertEqual((layer["blank"], layer["dismiss_refused"]), (True, None))


if __name__ == "__main__":
    unittest.main()
