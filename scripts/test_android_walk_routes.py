"""Route policy (agent/android/walk_routes.py, refactor stage 2) and android.move's compatibility exports of it:
python/python.exe -B scripts/test_android_walk_routes.py. No device, no frames."""
from __future__ import annotations

import ast
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from android import move, walk_routes  # noqa: E402

NAMES = ("ARRIVAL_U", "EDGE_HOPS", "GROUND_FLOATS", "GROUND_SHORT_FROM_U", "HOP_LEADS", "SHORT_GROUND_MIN_U",
         "TAKEOFF_OVERRIDES", "WATER_FLOATS", "Goal", "float_jumps", "route_goals")


def route(*points):
    return SimpleNamespace(id="made_up_route", points=[
        SimpleNamespace(x=float(i), y=0.0, radius=1.0, jump=jump, action="", params={}, jump_mode=mode)
        for i, (jump, mode) in enumerate(points)])


class CompatibilityTests(unittest.TestCase):
    def test_move_exports_the_same_objects(self):
        # The tests patch the tables through move (patch.dict(move.GROUND_FLOATS, ...)): one dict, not a copy.
        for name in NAMES:
            with self.subTest(name=name):
                self.assertIs(getattr(move, name), getattr(walk_routes, name))

    def test_a_table_patched_through_move_reaches_route_goals(self):
        plain = route((False, ""), (True, "single"))
        self.assertEqual([goal.hop_lead for goal in walk_routes.route_goals(plain)], [0.0, 0.0])
        with patch.dict(move.HOP_LEADS, {("made_up_route", 1): 1.6}):
            self.assertEqual([goal.hop_lead for goal in walk_routes.route_goals(plain)], [0.0, 1.6])
        with patch.dict(move.HOP_LEADS, {("made_up_route", 0): 1.6}), \
                self.assertRaisesRegex(ValueError, "HOP_LEADS names point 0, not a single-hop point"):
            walk_routes.route_goals(plain)

    def test_a_float_point_in_both_water_and_ground_is_refused(self):
        # No test covered this refusal before stage 2 (found by disabling it: test_android_move still passed).
        floats = route((False, ""), (True, "float"))
        with patch.dict(move.WATER_FLOATS, {"made_up_route": (1,)}):
            self.assertEqual([goal.water for goal in walk_routes.route_goals(floats)], [False, True])
            with patch.dict(move.GROUND_FLOATS, {"made_up_route": (1,)}), \
                    patch.dict(move.GROUND_SHORT_FROM_U, {"made_up_route": {1: 3.0}}), \
                    self.assertRaisesRegex(ValueError, "listed in both WATER_FLOATS and GROUND_FLOATS"):
                walk_routes.route_goals(floats)

    def test_route_policy_imports_nothing_of_the_agent(self):
        # Data and validation only: no input, no frames, no clock.
        tree = ast.parse((ROOT / "agent" / "android" / "walk_routes.py").read_text(encoding="utf-8"))
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(imported, {"__future__", "dataclasses"})


if __name__ == "__main__":
    unittest.main()
