"""The shared test fixtures themselves (scripts/android_test_support/): python -B scripts/test_android_test_support.py
"""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))  # android_test_support (the embedded Python has no script dir)

import numpy as np  # noqa: E402

from android import walk_hud  # noqa: E402
from android_test_support import hud  # noqa: E402
from android_test_support.overlay import overlay_task  # noqa: E402
from android_test_support.walk import Clock, World, walker  # noqa: E402


class HudTests(unittest.TestCase):
    def test_pixel_free_frames_patches_until_the_module_cleanup(self):
        real = walk_hud.missing
        try:
            hud.pixel_free_frames()
            self.assertIsNot(walk_hud.missing, real)
            frame = type("Frame", (), {"hidden": ["jump"]})()
            self.assertEqual(walk_hud.missing(frame), ("jump",))
            self.assertEqual(walk_hud.missing(object()), ())
        finally:
            unittest.case.doModuleCleanups()
        self.assertIs(walk_hud.missing, real)

    def test_a_real_image_goes_through_the_real_check(self):
        seen = []
        missing = hud.pixel_free(lambda frame, **options: seen.append(options) or ("bell",))
        self.assertEqual(missing(np.zeros((2, 2, 3), np.uint8), strict=True), ("bell",))
        self.assertEqual(seen, [{"strict": True}])


class WalkTests(unittest.TestCase):
    def test_the_fake_clock_moves_only_with_the_simulated_work(self):
        walk, io = walker(World((0, 0)))
        self.assertEqual(io.clock(), 100.0)
        io.observe()
        self.assertAlmostEqual(io.clock(), 100.0 + io.CAPTURE_S)
        self.assertIsInstance(walk.clock, Clock)


class OverlayTests(unittest.TestCase):
    def test_overlay_task_reads_the_overlay(self):
        self.assertEqual(overlay_task("MaaNikki_Android_Mailbox")["entry"], "MaaNikki_Android_Mailbox")


if __name__ == "__main__":
    unittest.main()
