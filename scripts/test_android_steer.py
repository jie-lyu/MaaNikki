"""Closed-loop steering (agent/android/steer.py, speed track, lead 81) without a device:
python/python.exe -B scripts/test_android_steer.py.

A simulated character (a point mass with a speed lag, a camera that turns toward the travel on sideways pushes, noise
on the fix and the yaw) on a simulated clock (every io call costs its measured time; nothing reads the real clock, so
a coarse Windows clock changes nothing). The loop reaches the target, corrects a start 90 and 180 degrees off (the
latter through the centre, never an instant reversal), keeps the line while the camera turns; every kept check lifts
when it fails (one test each: the fetch, the frame age, the HUD landmark, the text pass, the focus, the fix trusted,
a fix jump, the yaw missing, a move failed or overran, a stop, the time bound, blocked, not converging, passed) and
runs at its rate. The product modules never import the module. Prints ASCII only.
"""
from __future__ import annotations

import ast
import math
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

from android import steer  # noqa: E402
from android_test_support.mutation import Mutation, load  # noqa: E402
from android_test_support.steer_sim import CENTRE, Fix, Sim  # noqa: E402

RING = 73


def push(sim, target, *, radius=1.0, off=0.0, tracked=False, **params):
    """One push from where ``sim`` stands; ``tracked``: every tick read through a TrackedPosition anchored there (the
    walker's begin told first, as Walker._not_after does; android.steer_tracked), else today's FixJudge."""
    start = (sim.x, sim.y)
    world = steer.bearing(target[0] - sim.x, target[1] - sim.y)
    angle = steer.screen_angle(world + off, sim.yaw)
    if not tracked:
        return steer.steer_push(sim, start, target, radius, angle, steer.Params(**params))
    from android.steer_tracked import judge_for
    from android.walk_position import RUN, TrackedPosition
    position = TrackedPosition()
    position.anchor(start, sim.t)
    position.begin(sim.now, steer.PUSH_MAX_S, (RUN, angle, None))
    sim.position = position
    return steer.steer_push(sim, start, target, radius, angle, steer.Params(**params), judge=judge_for(position))


class Impl:
    """The implementation a test class's pushes read their ticks through (risk 1004: the kept checks run on both)."""
    TRACKED = False

    def push(self, sim, target, **kw):
        return push(sim, target, tracked=self.TRACKED, **kw)


def max_xtrack(out):
    return max([t.get("xtrack", 0.0) for t in out.ticks] or [0.0])


class Reaching(Impl, unittest.TestCase):
    def test_straight_leg_arrives_on_the_line(self):
        sim = Sim(yaw=0.0, pos_noise=0.05, yaw_noise=1.5)
        out = self.push(sim, (0.0, -8.0))
        self.assertEqual(out.reason, "arrived")
        self.assertLess(math.hypot(sim.x, sim.y + 8.0), 1.0 + steer.RUNON_U + 0.3)
        self.assertLess(max_xtrack(out), 0.4)
        self.assertTrue(out.clean)

    def test_sideways_leg_with_a_turning_camera_keeps_the_line(self):
        steered = Sim(yaw=0.0, pos_noise=0.05, yaw_noise=1.5, cam_rate=40.0)
        out = self.push(steered, (9.0, 0.0))
        self.assertEqual(out.reason, "arrived")
        self.assertLess(max_xtrack(out), 0.6)
        # the same push held blind (no correction: an infinite dead band) drifts off the line
        blind = Sim(yaw=0.0, cam_rate=40.0)
        out2 = self.push(blind, (9.0, 0.0), dead_band_deg=1000.0, turn_lift_deg=2000.0)
        self.assertGreater(max(max_xtrack(out2), abs(blind.y)), 1.0)

    def test_start_90_off_corrects_by_turning(self):
        sim = Sim(yaw=0.0, pos_noise=0.05, yaw_noise=1.5)
        out = self.push(sim, (0.0, -8.0), off=90.0)
        self.assertEqual(out.reason, "arrived")
        self.assertIn("turn", [t.get("act") for t in out.ticks])
        self.assertNotIn("recentre", [t.get("act") for t in out.ticks])

    def test_start_180_off_lifts_and_never_comes_back_toward_the_centre(self):  # risk 810
        sim = Sim(yaw=0.0, pos_noise=0.05, yaw_noise=1.5)
        out = self.push(sim, (0.0, -8.0), off=180.0)
        self.assertEqual(out.reason, "reversal")
        radii = [math.hypot(p[0] - CENTRE[0], p[1] - CENTRE[1]) for _, p in sim.moves]
        opened = next(i for i, r in enumerate(radii) if r >= RING - 2)
        self.assertEqual(radii[:opened + 1], sorted(radii[:opened + 1]))  # the opening ramp only goes out
        self.assertTrue(all(r >= RING - 2 for r in radii[opened:]))  # then the ring or beyond, nothing nearer

    def test_rates_of_the_kept_checks(self):
        sim = Sim(yaw=0.0)
        out = self.push(sim, (0.0, -60.0), max_s=4.0)
        self.assertEqual(out.reason, "time")
        span = sim.calls["grab"][-1] - sim.calls["grab"][0]
        self.assertGreaterEqual(len(sim.calls["focus"]), int(span / 0.35))  # about every 0.25 s + a tick
        self.assertGreaterEqual(len(sim.calls["text"]), 3)
        self.assertLessEqual(len(sim.calls["text"]), 5)
        # the text pass's own cost is the frame age's: never a move decided on a frame older than the bound
        self.assertTrue(all(t.get("age_ms", 0) <= 250 for t in out.ticks))
        self.assertGreater(len(sim.calls["grab"]) / 4.0, 8.0)  # ticks per second with these costs

    def test_time_bound(self):
        sim = Sim()
        out = self.push(sim, (0.0, -60.0))
        self.assertEqual(out.reason, "time")
        self.assertLess(sim.t - 100.0, steer.PUSH_MAX_S + 0.3)


class KeptChecks(Impl, unittest.TestCase):
    """Each kept check, failing once mid-push, ends the push with its own reason (removing the check fails it)."""

    def run_failing(self, name, index=5, target=(0.0, -20.0), **kw):
        sim = Sim(**kw)
        sim.fail[name] = {index}
        return self.push(sim, target), sim

    def test_fetch(self):
        self.assertEqual(self.run_failing("grab")[0].reason, "fetch")

    def test_hud(self):
        self.assertEqual(self.run_failing("hud")[0].reason, "hud")

    def test_text(self):
        self.assertEqual(self.run_failing("text", index=1)[0].reason, "screen")

    def test_focus(self):
        self.assertEqual(self.run_failing("focus", index=2)[0].reason, "focus")

    def test_fix_trusted(self):
        self.assertEqual(self.run_failing("fix")[0].reason, "lost")

    def test_fix_jump(self):
        out, _ = self.run_failing("jump")
        self.assertEqual(out.reason, "jump")

    def test_yaw_missing_lifts_after_the_misses(self):
        sim = Sim()
        sim.fail["heading"] = {5, 6, 7}
        self.assertEqual(self.push(sim, (0.0, -20.0)).reason, "heading")
        sim = Sim()
        sim.fail["heading"] = {5, 6}  # two misses: the knob is kept, the push goes on
        self.assertEqual(self.push(sim, (0.0, -10.0)).reason, "arrived")

    def test_move_failed_and_overrun_are_unclean(self):
        out, _ = self.run_failing("move_failed", index=2)
        self.assertEqual((out.reason, out.clean), ("move_failed", False))
        out, _ = self.run_failing("move_overrun", index=2)
        self.assertEqual((out.reason, out.clean), ("move_overrun", False))

    def test_stop(self):
        self.assertEqual(self.run_failing("abort")[0].reason, "aborted")

    def test_stale_frame(self):
        sim = Sim()
        sim.extra["fix"] = 0.3  # a fix this slow makes every frame older than its bound before the move
        self.assertEqual(self.push(sim, (0.0, -20.0)).reason, "stale")

    def test_blocked_by_a_wall(self):
        sim = Sim(wall_x=1.0)
        out = self.push(sim, (8.0, 0.0))
        self.assertEqual(out.reason, "blocked")

    def test_not_converging(self):
        # the camera spins fast: the character circles and never comes nearer
        sim = Sim(cam_rate=0.0)
        out = self.push(sim, (0.0, -20.0), dead_band_deg=1000.0, turn_lift_deg=2000.0, off=90.0)
        self.assertIn(out.reason, ("not_converging",))

    def test_passed(self):
        sim = Sim()
        out = self.push(sim, (0.0, -6.0), runon_u=0.0, radius=0.3, dead_band_deg=1000.0, turn_lift_deg=2000.0,
                   off=8.0)
        self.assertEqual(out.reason, "passed")


class ReachingTracked(Reaching):
    """Reaching with every tick read through a TrackedPosition (risk 1004)."""
    TRACKED = True


class KeptChecksTracked(KeptChecks):
    """Every kept check lifts at once with a TrackedPosition too (risk 1004), but a position reading does not: an
    untrusted reading is a candidate and a far one is rejected; neither ends the push."""
    TRACKED = True

    def test_fix_trusted(self):
        out, _ = self.run_failing("fix")
        self.assertEqual(out.reason, "arrived")
        self.assertEqual(out.ticks[5]["verdict"], "candidate")  # refines the estimate, never acted on alone

    def test_fix_jump(self):
        out, _ = self.run_failing("jump")
        self.assertEqual(out.reason, "arrived")
        self.assertEqual(out.ticks[5]["verdict"], "rejected")


class Entry(unittest.TestCase):
    def test_run_refuses_bad_parameters_before_anything(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        logs = []
        rt = SimpleNamespace(log=logs.append, capture=Mock(), look_frame=Mock(), stopped=False, controller=None)
        base = {"target": [1.0, 2.0], "hint": [1.0, 2.0]}
        for extra in ({"steer": "tap"}, {"steer": "noise", "count": 0}, {"steer": "noise", "count": 999},
                      {"steer": "leg", "legs": 99}, {"steer": "leg", "radius": 9}, {"steer": "leg", "runon": -1},
                      {"steer": "leg", "start_off": 270}, {"steer": "leg", "count": "x"}):
            self.assertFalse(steer.run(rt, {**base, **extra}))
        rt.capture.assert_not_called()
        rt.look_frame.assert_not_called()
        self.assertEqual(len(logs), 8)

    def test_without_fast_frames_nothing_runs(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        logs = []
        rt = SimpleNamespace(log=logs.append, capture=Mock(), look_frame=Mock(), stopped=False,
                             controller=SimpleNamespace(info={"type": "win32"}))
        self.assertFalse(steer.run(rt, {"steer": "noise", "target": [1.0, 2.0]}))
        rt.look_frame.assert_not_called()

    def test_runner_accepts_the_steer_options(self):
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import runner
        self.assertEqual(runner.WALK_OPTIONS["steer"], ("noise", "leg"))
        for name in ("count", "start_off", "runon"):
            self.assertIn(name, runner.WALK_OPTIONS)


# Each kept check removed from the source (old -> new, exactly once) must make its tests fail.
P = "steer_push"  # where the kept checks live; each mutation is structural (android_test_support.mutation)
JUMP = "step > self.params.jump_speed_u_s * max(0.0, now - self.prev_t) + self.params.jump_slack_u"
HYPOT = "math.hypot(here[0] - back[1][0], here[1] - back[1][1])"
MUTATIONS = {
    "focus period": (Mutation(P, "now - last_focus >= p.focus_every_s", "False"),
                     [("Reaching", "test_rates_of_the_kept_checks"), ("KeptChecks", "test_focus")]),
    "HUD landmark": (Mutation(P, "not io.hud(frame)", "not (io.hud(frame) or True)"), [("KeptChecks", "test_hud")]),
    "fix trusted": (Mutation("FixJudge.judge", "not fix.reliable", "False"), [("KeptChecks", "test_fix_trusted")]),
    "fix jump": (Mutation("FixJudge.judge", JUMP, "False and " + JUMP), [("KeptChecks", "test_fix_jump")]),
    "text pass": (Mutation(P, "not ok", "False"), [("KeptChecks", "test_text")]),
    "frame age": (Mutation(P, "age > p.frame_max_age_s", "False"), [("KeptChecks", "test_stale_frame")]),
    "fetch failure": (Mutation(P, "frame is None", "False"), [("KeptChecks", "test_fetch")]),
    "4.0 s bound": (Mutation(P, "now - t0 >= p.max_s", "False"), [("Reaching", "test_time_bound")]),
    "stall": (Mutation(P, f"{HYPOT} < p.stall_min_u", f"{HYPOT} < -1.0"), [("KeptChecks", "test_blocked_by_a_wall")]),
    "ridge resolved": (Mutation("FixJudge.judge", "fix, why = _ridge_resolved(fix, self.prev, self.prev_t, requested, "
                                                  "self.t0, self.target)",
                                "why = None"),
                       [("RidgeTicks", "test_a_ridge_reading_by_the_prediction_is_taken")]),
    "ridge gate": (Mutation("_ridge_resolved", "ridge_gate(ahead)", "ridge_gate(ahead) + 50.0"),
                   [("RidgeTicks", "test_a_ridge_reading_off_the_prediction_lifts")]),
    "torn frame": (Mutation("DeviceIo.grab", "game_frame_or_none(self.source.grab())", "self.source.grab()"),
                   [("TornFrame", "test_the_push_never_sees_a_torn_or_wrong_sized_frame")]),
}


class RidgeTicks(unittest.TestCase):  # risk 808: a ridge reading resolved as the walker resolves it
    def test_a_ridge_reading_by_the_prediction_is_taken(self):
        sim = Sim(pos_noise=0.05)
        sim.fail["ridge"] = set(range(3, 40))
        out = push(sim, (0.0, -14.0))
        self.assertEqual(out.reason, "arrived")
        ridge = [t for t in out.ticks if t.get("ridge")]
        self.assertGreater(len(ridge), 5)
        self.assertTrue(all(t["ridge_ok"] and t["ok"] for t in ridge))
        self.assertLess(math.hypot(sim.x, sim.y + 14.0), 1.0 + steer.RUNON_U + 0.6)

    def test_a_ridge_reading_off_the_prediction_lifts(self):
        sim = Sim(pos_noise=0.05)
        sim.fail["ridge"] = {5}
        sim.extra["ridge_off"] = 4.0
        out = push(sim, (0.0, -14.0))
        self.assertEqual(out.reason, "lost")
        self.assertFalse(out.ticks[-1]["ridge_ok"])
        self.assertIn("gate", out.ticks[-1]["ridge_why"])

    def test_the_walker_and_the_tick_share_one_rule(self):
        import inspect
        from android import move, walk_position
        self.assertIn("resolve_ridge(fix, prediction)", inspect.getsource(move.Walker._on_ridge))
        self.assertIn("modelled_end(origin, seconds, world, reach, carry)",
                      inspect.getsource(walk_position.LookPosition.expect))
        self.assertIn("ridge_gate(ahead, carry)", inspect.getsource(walk_position.modelled_end))


class TornFrame(unittest.TestCase):  # risk 809: a fast frame black from row 708 down (and its right edge) raised through the hold
    def frames(self):
        import numpy as np
        good = np.full((720, 1280, 3), 90, dtype=np.uint8)
        torn = good.copy()
        torn[708:, :] = 0
        torn[:, 1276:] = 0  # game_view.is_clipped_game_frame: black right and bottom edges
        small = np.full((360, 640, 3), 90, dtype=np.uint8)
        return good, torn, small

    def test_the_push_never_sees_a_torn_or_wrong_sized_frame(self):
        good, torn, small = self.frames()
        io = object.__new__(steer.DeviceIo)
        for given, expected in ((good, good), (torn, None), (small, None), (None, None)):
            io.source = type("Source", (), {"grab": staticmethod(lambda given=given: given)})()
            self.assertIs(io.grab(), expected)

    def test_a_torn_frame_lifts_as_a_failed_fetch(self):
        sim = Sim()
        sim.fail["grab"] = {4}  # what grab() returns for a torn frame
        out = push(sim, (0.0, -20.0))
        self.assertEqual(out.reason, "fetch")


class TextShape(unittest.TestCase):
    def test_a_refusal_logs_shapes_never_digits(self):  # risk 550: the next occurrence shows its reading's shape
        self.assertEqual(steer.text_shape("UID:123456789"), "aaa:999999999")
        self.assertEqual(steer.text_shape("46ms·"), "99aa?")
        self.assertEqual(steer.text_shape("确认"), "CC")
        self.assertEqual(steer.text_shape(""), "")
        self.assertFalse(any(ch.isdigit() and ch != "9" for ch in steer.text_shape("0123456789０")))


class Mutations(unittest.TestCase):
    def test_each_kept_check_is_needed(self):
        global steer
        original = steer
        try:
            for name, (mutation, tests) in MUTATIONS.items():
                steer = load("steer", "steer_mutant", mutation)
                for case, method in tests:
                    result = unittest.TestResult()
                    globals()[case](method).run(result)
                    self.assertFalse(result.wasSuccessful(), f"{name}: {case}.{method} passed without the check")
        finally:
            steer = original
            sys.modules.pop("steer_mutant", None)


class Isolation(unittest.TestCase):
    def test_product_modules_never_import_steer(self):
        for path in (ROOT / "agent" / "android").glob("*.py"):
            if path.name in ("steer.py", "walk_probe.py", "steer_tracked.py"):  # the dev doors (steer_tracked: risk 1004)
                continue
            tree = ast.parse(path.read_bytes().decode("utf-8"))
            for node in ast.walk(tree):
                names = [a.name for a in node.names] if isinstance(node, (ast.Import, ast.ImportFrom)) else []
                module = getattr(node, "module", None) or ""
                self.assertFalse(module == "android.steer" or "android.steer" in names
                                 or (module == "android" and "steer" in names), path.name)

    def test_geometry(self):
        self.assertAlmostEqual(steer.screen_angle(0.0, 0.0), 270.0)
        self.assertAlmostEqual(steer.signed_diff(10.0, 350.0), 20.0)
        self.assertAlmostEqual(steer.cross_track((0, 0), (0, -10), (1.0, -5.0)), 1.0)
        self.assertEqual(steer.stick_point(270.0), (212, 499))


if __name__ == "__main__":
    unittest.main()
