"""Per-walk limits (agent/android/walk_limits.py, refactor stage 7): the dev float_cap reaches the route check and
every walker of that walk (resumed ones too) as a WalkLimits, never through move.FLOAT_MAX_HOLD_S, so a second walk
in the same process flies with the product bound; a patch on move.FLOAT_MAX_HOLD_S still reaches a walk given no
limits. python/python.exe -B scripts/test_android_walk_limits.py. The walk simulator only; no device, no input."""
from __future__ import annotations

import dataclasses
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "agent"))

from android import crystal_walk as cw, move, route_resume  # noqa: E402
from android.walk_limits import WalkLimits  # noqa: E402
from android_test_support import hud  # noqa: E402
from android_test_support import walk as sim  # noqa: E402

UNCAPPED_HOLD = 2.932  # route 3's 32 -> 33 (13.30 u) under the product's 3.0 s
CAPPED_HOLD = 2.792  # the same float under float_cap 2.85: steps along its line first (advance), then this hold


def setUpModule():
    hud.pixel_free_frames()


def dev_walk(value="3:31-33", float_cap=None, *, walker=None, boom=False):
    """android.crystal_walk.run with the real move.Walker (or ``walker``) on the simulator, the camera on the float's
    bearing; returns (ok or the exception, the FakeIo, move.FLOAT_MAX_HOLD_S as each float gesture saw it)."""
    from navigation.models import load_route
    from android.paths import RESOURCE_ROOT
    goals = move.route_goals(load_route(RESOURCE_ROOT / "resource", "xinghai_crystal_3"))
    world, clock = sim.World((goals[31].x, goals[31].y), yaw=171.4), sim.Clock()
    io, seen = sim.FakeIo(world, clock), []
    real_float, real_walk = io.float_step, route_resume.walk

    def float_step(*args, **kwargs):
        seen.append(move.FLOAT_MAX_HOLD_S)
        if boom:
            raise RuntimeError("simulated failure mid-walk")
        return real_float(*args, **kwargs)
    io.float_step = float_step
    rt = SimpleNamespace(stopped=False, log=lambda *a, **k: None)
    with tempfile.TemporaryDirectory() as folder, \
            patch("android.paths.android_output_dir", lambda *parts: Path(folder)), \
            patch("android.minimap.MinimapReader", lambda m: sim.FakeReader(world)), \
            patch("android.walk_diagnostics.DiagnosticIo", lambda rt, f: io), \
            patch.object(route_resume, "walk", lambda *a, **k: real_walk(*a, clock=clock, **k)), \
            patch.object(cw, "capture_after", lambda rt, io: 0), patch.object(cw, "announce", lambda rt, t: None), \
            patch.object(cw, "say", lambda rt, t: None), patch("android.device.android_user_stop", lambda: False), \
            patch("android.teleport_look.identify_account", lambda rt: True), \
            patch.object(move, "Walker", walker or move.Walker):
        try:
            ok = cw.run(rt, value, float_cap=float_cap)
        except RuntimeError as error:
            if not boom:
                raise
            ok = error
    return ok, io, seen


class LimitTests(unittest.TestCase):
    def test_limits_are_immutable_and_never_above_the_product_bound(self):
        self.assertEqual(WalkLimits().float_cap(3.0), 3.0)
        self.assertEqual(WalkLimits(2.5).float_cap(3.0), 2.5)
        self.assertEqual(WalkLimits(3.5).float_cap(3.0), 3.0)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            WalkLimits(2.5).float_max_hold_s = 3.5
        for bad in (float("nan"), float("inf"), 0, -1.0, "2.5", True):  # GPT round 1: NaN would defeat every bound
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                WalkLimits(bad)

    def test_the_longest_hold_takes_the_walk_s_limits_and_a_patched_default(self):
        ground = move.Goal(0, -16, 1.25, jump=True, jump_mode="float", ground=True)
        plain = dataclasses.replace(ground, ground=False)
        self.assertEqual((move.longest_hold(ground), move.longest_hold(ground, WalkLimits())), (3.9, 3.9))
        self.assertEqual((move.longest_hold(ground, WalkLimits(2.5)), move.longest_hold(plain, WalkLimits(2.5))),
                         (2.5, 2.5))
        with patch.object(move, "FLOAT_MAX_HOLD_S", 2.85):  # tests and tools patch the default: it still reaches
            self.assertEqual((move.longest_hold(plain), move.longest_hold(plain, WalkLimits())), (2.85, 2.85))
            self.assertEqual(move.longest_hold(plain, WalkLimits(2.5)), 2.5)
            self.assertEqual(move.longest_hold(plain, WalkLimits(2.95)), 2.85)  # never above the patched bound

    def test_two_walks_planned_side_by_side_keep_their_own_bounds(self):
        goals = [move.Goal(0, 0, 0.95), move.Goal(0, -13.3, 1.25, jump=True, jump_mode="float")]
        self.assertIsNotNone(move.float_plan(goals, WalkLimits(2.0)))
        self.assertIsNone(move.float_plan(goals))
        self.assertIsNotNone(move.float_plan(goals, WalkLimits(2.0)))

    def test_every_float_decision_of_a_walker_reads_its_limits(self):
        import inspect
        limits, seen, real = WalkLimits(2.85), [], move.longest_hold

        def spy(goal, *args, **kwargs):
            given = args[0] if args else kwargs.get("limits")
            seen.append((inspect.stack()[1].function, given))
            return real(goal, *args, **kwargs)
        world = sim.World((0, 0), yaw=150.0)  # the float's bearing 0 is off screen-up: the camera turns first
        walk, io = sim.walker(world, allow_jump=True, allow_float=True, limits=limits)
        with patch.object(move, "longest_hold", spy):
            result = walk.walk([move.Goal(0, 0, 0.95), move.Goal(0, -13.3, 1.25, jump=True, jump_mode="float")],
                               (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertEqual([entry["seconds"] for entry in io.floats], [2.791])  # from (0, 0): one step along, then this hold
        self.assertEqual({name for name, _given in seen}, {"float_plan", "_camera_align", "_float_aim", "_float"})
        self.assertTrue(all(given is limits for _name, given in seen), seen)


class DevWalkTests(unittest.TestCase):
    def test_a_capped_walk_flies_under_its_cap_and_the_next_walk_under_the_product_bound(self):
        product = move.FLOAT_MAX_HOLD_S
        ok, io, seen = dev_walk()
        self.assertIs(ok, True)
        self.assertEqual([entry["seconds"] for entry in io.floats], [UNCAPPED_HOLD])
        ok, io, seen = dev_walk(float_cap="2.85")
        self.assertIs(ok, True)
        self.assertEqual([entry["seconds"] for entry in io.floats], [CAPPED_HOLD])
        self.assertEqual(seen, [product])  # the global is never lowered, not even during the capped walk
        ok, io, seen = dev_walk()
        self.assertEqual((ok is True, [entry["seconds"] for entry in io.floats]), (True, [UNCAPPED_HOLD]))

    def test_the_route_check_refuses_under_the_cap_before_anything_is_recorded_or_sent(self):
        ok, io, seen = dev_walk(float_cap="2.0")  # 32 -> 33 is more than the steps along can make up under 2.0 s
        self.assertEqual((ok, io.records, io.steps, io.floats, seen), (False, [], [], [], []))

    def test_a_failure_in_a_capped_walk_leaves_nothing_behind(self):
        ok, _io, seen = dev_walk(float_cap="2.85", boom=True)
        self.assertIsInstance(ok, RuntimeError)
        self.assertEqual((seen, move.FLOAT_MAX_HOLD_S), ([3.0], 3.0))
        ok, io, _seen = dev_walk()
        self.assertEqual((ok is True, [entry["seconds"] for entry in io.floats]), (True, [UNCAPPED_HOLD]))

    def test_every_resumed_walker_gets_the_walk_s_limits(self):
        made = []

        class FirstTransient(move.Walker):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                made.append(self.limits)

            def walk(self, goals, hint, timeout, *, start_radius=None):
                if len(made) == 1:  # a transient stop before any input: route_resume makes a second walker
                    return move.WalkResult("lost", "transient", position=tuple(hint), transient="text", goal=1)
                return super().walk(goals, hint, timeout, start_radius=start_radius)
        ok, io, _seen = dev_walk(float_cap="2.85", walker=FirstTransient)
        self.assertIs(ok, True)
        self.assertEqual(len(made), 2)
        self.assertIs(made[0], made[1])
        self.assertEqual(made[0], WalkLimits(2.85))
        self.assertEqual([entry["seconds"] for entry in io.floats], [CAPPED_HOLD])
        made.clear()
        ok, io, _seen = dev_walk(walker=FirstTransient)
        self.assertEqual((made, [entry["seconds"] for entry in io.floats]), ([None, None], [UNCAPPED_HOLD]))


if __name__ == "__main__":
    unittest.main()
