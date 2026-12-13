"""The big map's geometry (agent/android/map_geometry.py, refactor stage 5: Pose, WorldMap, the match thresholds,
plan_drag; since lead 123 the pillar geometry and the reading half of Teleport.located / view_of) and its re-exports
through android.teleport: python/python.exe -B scripts/test_android_map_geometry.py.
No device, no frames: synthetic images only. The measuring itself is tested in test_android_teleport_map."""
from __future__ import annotations

import ast
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from android import map_geometry, teleport  # noqa: E402

SOURCE = ROOT / "agent" / "android" / "map_geometry.py"


def defined_names() -> set:
    names = set()
    for node in ast.parse(SOURCE.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names |= {n.id for target in node.targets for n in ast.walk(target) if isinstance(n, ast.Name)}
    return names


class LayoutTests(unittest.TestCase):
    def test_teleport_exports_every_name_as_the_same_object(self):
        # The flow, crystal_markers / crystal_scan / crystal_tree (function-level imports from android.teleport),
        # scripts/android/teleport_frames.py and the tests read these through teleport: one definition, not a copy.
        names = defined_names()
        self.assertEqual(len(names), 40)
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIs(getattr(teleport, name), getattr(map_geometry, name))

    def test_the_geometry_imports_no_android_module(self):
        # Measuring and planning only: no input, no clock, no recognition node, no task, nothing of teleport or move;
        # the resource directory is passed in (android.paths is on the big import cycle).
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(imported, {"__future__", "dataclasses", "math", "cv2", "numpy", "navigation.models"})

    def test_the_flow_keeps_the_send_and_the_drag(self):
        # Every decision to send stays in teleport: the two-frame send, the drag's deciding closure (Teleport.center),
        # the pillar tap's (Teleport.select, its PILLAR_TOLERANCE), the flow's drag constants and the Stop of an
        # unlocated frame (Teleport.located; view_of keeps its per-frame cache).
        for name in ("send", "center", "select", "located", "view_of", "world"):
            self.assertIn(name, vars(teleport.Teleport))
        for name in ("TARGET_ZONE", "DRAG_MS", "DRAG_HOLD_MS", "DRAG_GAIN", "DRAG_SETTLE_S", "MAX_DRAGS",
                     "PILLAR_TOLERANCE", "_resource"):
            self.assertIn(name, vars(teleport))
            self.assertNotIn(name, vars(map_geometry))


class ConstructionTests(unittest.TestCase):
    def test_a_world_map_without_resource_or_image_fails_at_once(self):
        # The resource directory is passed in (the module that measures does not look it up): neither given is a
        # programming error, raised before anything reads a map list.
        with patch("navigation.models.maps") as maps:
            with self.assertRaises(TypeError):
                map_geometry.WorldMap()
            with self.assertRaises(TypeError):
                map_geometry.WorldMap("starsea")
        maps.assert_not_called()

    def test_an_image_needs_no_resource(self):
        image = np.zeros((4, 6), np.uint8)
        image[1, 2] = 9
        world = map_geometry.WorldMap(image=image)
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
