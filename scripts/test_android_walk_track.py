"""The position tracker (agent/android/walk_track.py, risk 1000): gating, the lost rules, the corridor, candidates,
the heading from motion, purity. Synthetic tracks on fake time only.
python/python.exe -B scripts/test_android_walk_track.py. No device, no frames."""
from __future__ import annotations

import ast
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from android import walk_track as wt  # noqa: E402
from android.walk_track import Observation, Tracker  # noqa: E402

TICK_S = 1 / 13  # the steered push's fast-frame rate
RUN_U_S = 6.5  # inside the measured 6.5-7.2 u/s on the full ring


def noise(i: int) -> tuple:
    """Deterministic fix noise within +-0.3 u (no random module)."""
    return (0.3 * math.sin(i * 1.7), 0.3 * math.cos(i * 2.3))


def bearing_step(bearing: float, distance: float) -> tuple:
    b = math.radians(bearing)
    return (distance * math.sin(b), -distance * math.cos(b))


def run(tracker, start, bearing, seconds, t0=0.0, speed=RUN_U_S, kind=wt.RUN, angle=None, lift=True, first_i=0):
    """Push at t0, a fix every tick along ``bearing``; returns (verdicts, end position, end time)."""
    tracker.push(t0, kind, angle)
    verdicts, x, y, t, i = [], start[0], start[1], t0, first_i
    while t + TICK_S <= t0 + seconds + 1e-9:
        t += TICK_S
        dx, dy = bearing_step(bearing, speed * TICK_S)
        x, y, i = x + dx, y + dy, i + 1
        nx, ny = noise(i)
        verdicts.append(tracker.observe(Observation(t, (x + nx, y + ny), True, 0.9, None)))
    if lift:
        tracker.lift(t)
    return verdicts, (x, y), t


class GatingTests(unittest.TestCase):
    def anchored(self, at=(100.0, 100.0), t=0.0):
        tracker = Tracker()
        self.assertEqual(tracker.observe(Observation(t, at, True, 0.9, 90.0)), "accepted")
        return tracker

    def test_a_steady_run_is_believed_and_trusted_throughout(self):
        tracker = self.anchored()
        verdicts, end, t = run(tracker, (100.0, 100.0), 90.0, 2.0, lift=False)
        self.assertEqual(set(verdicts), {"accepted"})
        est = tracker.estimate(t)
        self.assertEqual(est.state, wt.TRUSTED)
        self.assertLess(math.dist(est.position, end), 1.0)
        self.assertAlmostEqual(math.hypot(*est.velocity), RUN_U_S, delta=1.0)

    def test_a_turn_is_followed(self):
        tracker = self.anchored()
        v1, mid, t = run(tracker, (100.0, 100.0), 90.0, 1.0, lift=False)
        v2, end, t = run(tracker, mid, 180.0, 1.0, t0=t, lift=False, first_i=20)
        self.assertEqual(set(v1 + v2), {"accepted"})
        self.assertLess(math.dist(tracker.estimate(t).position, end), 1.0)

    def test_a_single_outlier_is_rejected_counted_and_the_track_goes_on(self):
        tracker = self.anchored()
        _, here, t = run(tracker, (100.0, 100.0), 90.0, 1.0, lift=False)
        t += TICK_S
        jump = (here[0] - 6.9, here[1])  # the ridge's 6.9 u jump (risk 552), one tick after a trusted fix
        self.assertEqual(tracker.observe(Observation(t, jump, True, 0.9, None)), "rejected")
        self.assertEqual(tracker.counts["rejected"], 1)
        self.assertEqual(tracker.estimate(t).state, wt.TRUSTED)
        verdicts, end, t = run(tracker, here, 90.0, 0.5, t0=t, lift=False, first_i=40)
        self.assertEqual(set(verdicts), {"accepted"})
        self.assertGreater(math.dist(tracker.estimate(t).position, jump), 5.0)

    def test_a_burst_of_scattered_outliers_is_lost_by_rejections(self):
        tracker = self.anchored()
        _, here, t = run(tracker, (100.0, 100.0), 90.0, 1.0, lift=False)
        for k in range(wt.LOST_REJECTIONS):
            t += TICK_S
            far = (here[0] + 12.0 * math.cos(k * 2.0), here[1] + 12.0 * math.sin(k * 2.0))  # spread > 1.5 u
            tracker.observe(Observation(t, far, True, 0.9, None))
        est = tracker.estimate(t)
        self.assertEqual((est.state, est.why), (wt.LOST, "rejections"))

    def test_a_respawn_like_jump_is_lost_elsewhere_and_never_re_anchored_silently(self):
        tracker = self.anchored()
        _, here, t = run(tracker, (100.0, 100.0), 90.0, 1.0)
        far = (here[0] + 40.0, here[1] - 25.0)
        for k in range(wt.ELSEWHERE_FIXES):
            t += 0.5
            tracker.observe(Observation(t, (far[0] + 0.1 * k, far[1]), True, 0.9, None))
        est = tracker.estimate(t)
        self.assertEqual((est.state, est.why), (wt.LOST, "elsewhere"))
        self.assertGreater(math.dist(est.position, far), 30.0)  # the estimate did not follow
        for k in range(5):  # sticky: even fixes back near the old estimate are not taken
            t += 0.5
            self.assertEqual(tracker.observe(Observation(t, here, True, 0.9, None)), "lost")
        tracker.anchor(t, far)  # the walker's decision
        self.assertEqual(tracker.estimate(t).state, wt.TRUSTED)
        self.assertEqual(tracker.observe(Observation(t + 0.1, far, True, 0.9, None)), "accepted")

    def test_one_rejection_between_believed_fixes_resets_the_run(self):
        tracker = self.anchored()
        _, here, t = run(tracker, (100.0, 100.0), 90.0, 1.0, lift=False)
        for k in range(3 * wt.LOST_REJECTIONS):
            t += TICK_S
            if k % 2:
                here = (here[0] + RUN_U_S * TICK_S, here[1])
                self.assertEqual(tracker.observe(Observation(t, here, True, 0.9, None)), "accepted")
            else:
                tracker.observe(Observation(t, (here[0], here[1] + 9.0 + k), True, 0.9, None))
        self.assertEqual(tracker.estimate(t).state, wt.TRUSTED)

    def test_a_stall_under_a_held_push_is_believed(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, 0.0)
        for i in range(1, 20):
            self.assertEqual(tracker.observe(Observation(i * TICK_S, (100.0, 100.0), True, 0.9, None)), "accepted")
        self.assertEqual(tracker.estimate(19 * TICK_S).state, wt.TRUSTED)

    def test_a_float_is_bounded_by_the_float_speed(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.FLOAT, None)
        tracker.lift(2.0)
        landing = (100.0 + 4.41 * 2.0 + 0.37, 100.0)  # the walker's model for a 2.0 s hold
        self.assertEqual(tracker.observe(Observation(3.5, landing, True, 0.9, None)), "accepted")
        too_far = (landing[0] + 30.0, landing[1])
        self.assertEqual(tracker.observe(Observation(3.6, too_far, True, 0.9, None)), "rejected")

    def test_standing_the_reach_grows_slowly_after_the_run_on(self):
        tracker = self.anchored()
        _, here, t = run(tracker, (100.0, 100.0), 90.0, 1.0)
        t += 3.0  # long after the run-on
        self.assertEqual(tracker.observe(Observation(t, (here[0] + 1.5, here[1]), True, 0.9, None)), "accepted")
        self.assertEqual(tracker.observe(Observation(t + 0.1, (here[0] + 7.0, here[1]), True, 0.9, None)),
                         "rejected")

    def test_the_run_on_after_a_lift_is_believed(self):
        tracker = self.anchored()
        _, here, t = run(tracker, (100.0, 100.0), 90.0, 1.0)
        # beyond the lag's allowance alone (FIX_LAG_S at the run's bound + the noise: 4.0 u): the run-on's 2.6 u
        self.assertEqual(tracker.observe(Observation(t + 0.6, (here[0] + 5.0, here[1]), True, 0.9, None)),
                         "accepted")

    def test_a_lagging_minimap_that_catches_up_is_believed(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None)
        for i in range(1, 4):  # the first ticks repeat the start (12-11: 3-4 ticks)
            self.assertEqual(tracker.observe(Observation(i * TICK_S, (100.0, 100.0), True, 0.9, None)), "accepted")
        caught = (100.0 + RUN_U_S * 4 * TICK_S, 100.0)
        self.assertEqual(tracker.observe(Observation(4 * TICK_S, caught, True, 0.9, None)), "accepted")

    def test_no_fix_for_stale_s_is_lost(self):
        tracker = self.anchored()
        self.assertEqual(tracker.observe(Observation(wt.STALE_S - 0.1, None)), "unread")
        self.assertNotEqual(tracker.estimate(wt.STALE_S - 0.1).state, wt.LOST)
        est = tracker.estimate(wt.STALE_S + 0.1)
        self.assertEqual((est.state, est.why), (wt.LOST, "stale"))

    def test_coasting_without_fixes_while_running(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None)
        self.assertEqual(tracker.estimate(0.2).state, wt.TRUSTED)
        self.assertEqual(tracker.estimate(1.0).state, wt.COASTING)


class CorridorAndCandidateTests(unittest.TestCase):
    def stepped(self, bearing=90.0, expected=5.0):
        tracker = Tracker()
        tracker.observe(Observation(0.0, (100.0, 100.0), True, 0.9, None))
        tracker.push(0.5, wt.RUN, None, bearing, expected)
        tracker.lift(1.6)
        return tracker

    def test_the_model_s_end_point_is_the_estimate_until_a_fix(self):
        est = self.stepped().estimate(2.0)
        self.assertLess(math.dist(est.position, (105.0, 100.0)), 1e-6)

    def test_a_fix_on_the_line_short_blocked_or_a_little_over_is_believed(self):
        for x in (100.0, 102.0, 105.0, 108.4):
            self.assertEqual(self.stepped().observe(Observation(2.2, (x, 100.5), True, 0.9, None)), "accepted", x)

    def test_a_fix_behind_or_beside_the_line_is_rejected(self):
        for here in ((97.0, 100.0), (103.0, 95.5), (103.0, 104.5), (109.5, 100.0)):
            self.assertEqual(self.stepped().observe(Observation(2.2, here, True, 0.9, None)), "rejected", here)

    def test_a_candidate_is_taken_only_near_a_trusted_prediction(self):
        tracker = Tracker()
        tracker.observe(Observation(0.0, (100.0, 100.0), True, 0.9, None))
        self.assertEqual(tracker.observe(Observation(0.1, (101.0, 100.0), False, 0.4, None)), "candidate")
        self.assertEqual(tracker.observe(Observation(0.2, (104.0, 100.0), False, 0.4, None)), "refused")
        self.assertEqual((tracker.counts["candidates"], tracker.counts["candidates_refused"]), (1, 1))
        tracker.push(0.3, wt.RUN, None)
        self.assertEqual(tracker.estimate(2.0).state, wt.COASTING)
        self.assertEqual(tracker.observe(Observation(2.0, (101.0, 100.0), False, 0.4, None)), "refused")

    def test_an_untrusted_first_reading_does_not_anchor(self):
        tracker = Tracker()
        self.assertEqual(tracker.observe(Observation(0.0, (1.0, 2.0), False, 0.4, None)), "refused")
        self.assertEqual(tracker.estimate(0.0).state, wt.NONE)


class HeadingTests(unittest.TestCase):
    def test_the_motion_gives_the_yaw_when_the_minimap_has_none(self):
        yaw = 40.0
        angle = (90.0 - yaw + 270.0) % 360.0  # move.screen_angle for a world bearing of 90 at this yaw
        tracker = Tracker()
        tracker.observe(Observation(0.0, (100.0, 100.0), True, 0.9, None))
        _, _, t = run(tracker, (100.0, 100.0), 90.0, 1.2, angle=angle, lift=False)
        heading = tracker.heading(t)
        self.assertIsNone(heading.minimap)
        self.assertEqual(heading.source, "motion")
        self.assertLess(wt._turn(heading.yaw, yaw), 8.0)  # +-0.3 u noise on a ~5 u chord

    def test_a_fresh_minimap_yaw_is_preferred_and_compared(self):
        tracker = Tracker()
        tracker.observe(Observation(0.0, (100.0, 100.0), True, 0.9, None))
        _, _, t = run(tracker, (100.0, 100.0), 90.0, 1.2, angle=320.0, lift=False)
        tracker.observe(Observation(t + 0.01, None, True, None, 41.0))
        heading = tracker.heading(t + 0.01)
        self.assertEqual((heading.source, heading.yaw, heading.agree), ("minimap", 41.0, True))

    def test_no_motion_heading_on_a_curve_or_after_an_angle_change(self):
        tracker = Tracker()
        tracker.observe(Observation(0.0, (100.0, 100.0), True, 0.9, None))
        _, _, t = run(tracker, (100.0, 100.0), 90.0, 1.2, angle=320.0, lift=False)
        tracker.push(t, wt.RUN, 10.0)
        self.assertIsNone(tracker.heading(t).motion)


class ContractTests(unittest.TestCase):
    def test_time_never_goes_back_and_kinds_are_checked(self):
        tracker = Tracker()
        tracker.observe(Observation(1.0, (0.0, 0.0)))
        with self.assertRaises(ValueError):
            tracker.observe(Observation(0.5, (0.0, 0.0)))
        with self.assertRaises(ValueError):
            tracker.push(2.0, "swim")

    def test_the_same_inputs_give_the_same_outputs(self):
        def once():
            tracker = Tracker()
            tracker.observe(Observation(0.0, (100.0, 100.0), True, 0.9, None))
            out = run(tracker, (100.0, 100.0), 135.0, 1.5)[0]
            tracker.observe(Observation(2.0, (140.0, 100.0), True, 0.9, None))
            return out, tracker.estimate(2.5), dict(tracker.counts)
        self.assertEqual(once(), once())

    def test_the_module_is_pure(self):
        """No android import, no clock, no randomness, no I/O: only the standard library's math, dataclasses,
        collections and __future__."""
        tree = ast.parse((ROOT / "agent" / "android" / "walk_track.py").read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.assertNotIn(node.func.id, {"open", "print", "input", "exec", "eval", "__import__"})
        self.assertEqual(imported, {"__future__", "collections", "dataclasses", "math"})


if __name__ == "__main__":
    unittest.main()
