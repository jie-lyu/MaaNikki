"""The big map's geometry (WorldMap and its construction): python/python.exe -B scripts/test_android_map_geometry.py.
No device, no frames: synthetic images only."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from android import teleport  # noqa: E402


class ConstructionTests(unittest.TestCase):
    def test_a_world_map_without_resource_or_image_fails_at_once(self):
        # The resource directory is passed in (the module that measures does not look it up): neither given is a
        # programming error, raised before anything reads a map list.
        with patch("navigation.models.maps") as maps:
            with self.assertRaises(TypeError):
                teleport.WorldMap()
            with self.assertRaises(TypeError):
                teleport.WorldMap("starsea")
        maps.assert_not_called()

    def test_an_image_needs_no_resource(self):
        image = np.zeros((4, 6), np.uint8)
        image[1, 2] = 9
        world = teleport.WorldMap(image=image)
        self.assertEqual(world.image.tolist(), image.tolist())

    def test_the_flow_builds_its_world_map_from_the_install_resources_on_first_use(self):
        built = []
        with patch("android.teleport.WorldMap", side_effect=lambda *a, **k: built.append((a, k)) or "world"):
            flow = teleport.Teleport(None)
            self.assertEqual(built, [])  # nothing loaded before the map is first used
            self.assertEqual(flow.world, "world")
            self.assertEqual(flow.world, "world")
        self.assertEqual(built, [((), {"resource": teleport._resource()})])


if __name__ == "__main__":
    unittest.main()
