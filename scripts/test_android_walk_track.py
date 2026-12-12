"""The position tracker (agent/android/walk_track.py, risk 1000): gating, the lost rules, the corridor, candidates,
the heading from motion, purity. Synthetic tracks on fake time only.
python/python.exe -B scripts/test_android_walk_track.py. No device, no frames."""
from __future__ import annotations

import ast
import copy
import math
from pathlib import Path
import random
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
        self.assertEqual(tracker.observe(Observation(t + 0.1, far, True, 0.9, None)), "repeated")
        self.assertEqual(tracker.observe(Observation(t + 0.2, (far[0] + 0.3, far[1]), True, 0.9, None)), "accepted")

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

    def test_a_stall_under_a_held_push_repeats_and_is_reported_frozen(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, 0.0)
        t = 0.0
        while t + TICK_S < wt.FROZEN_S:
            t += TICK_S
            self.assertEqual(tracker.observe(Observation(t, (100.0, 100.0), True, 0.9, None)), "repeated")
        self.assertEqual(tracker.estimate(t).state, wt.COASTING)  # no new information: the age grows
        tracker.observe(Observation(wt.FROZEN_S, (100.0, 100.0), True, 0.9, None))
        est = tracker.estimate(wt.FROZEN_S)
        self.assertEqual((est.state, est.why), (wt.LOST, "frozen"))

    def test_a_float_is_bounded_by_the_float_speed_and_its_landing_window(self):
        """A 1.0 s hold: the float's bound with its landing gives 0.1 + 5.5 + 16.5 + 1.2 = 23.3 u at 4.0 s; the run
        speed would give 32.3 u, no landing window 7.8 u (review round 1: the old test passed either way)."""
        tracker = self.anchored()
        tracker.push(0.0, wt.FLOAT, None)
        tracker.lift(1.0)
        self.assertEqual(tracker.observe(Observation(4.0, (115.0, 100.0), True, 0.9, None)), "accepted")
        tracker = self.anchored()
        tracker.push(0.0, wt.FLOAT, None)
        tracker.lift(1.0)
        self.assertEqual(tracker.observe(Observation(4.0, (128.0, 100.0), True, 0.9, None)), "rejected")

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
            self.assertEqual(tracker.observe(Observation(i * TICK_S, (100.0, 100.0), True, 0.9, None)), "repeated")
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
        tracker.push(0.0, wt.RUN, None)
        self.assertEqual(tracker.observe(Observation(0.1, (101.0, 100.0), False, 0.4, None)), "candidate")
        self.assertEqual(tracker.observe(Observation(0.2, (104.0, 100.0), False, 0.4, None)), "refused")
        self.assertEqual((tracker.counts["candidates"], tracker.counts["candidates_refused"]), (1, 1))

    def test_a_candidate_near_a_coasting_prediction_is_refused(self):
        """Review round 1: the old test's candidate failed by distance anyway. Here the candidate lies 0.5 u from
        the prediction and inside the reach; only the estimate's COASTING state refuses it."""
        tracker = Tracker()
        tracker.observe(Observation(0.0, (100.0, 100.0), True, 0.9, None))
        tracker.push(0.3, wt.RUN, None)
        est = tracker.estimate(1.0)
        self.assertEqual(est.state, wt.COASTING)
        self.assertLess(math.dist(est.position, (100.5, 100.0)), wt.CANDIDATE_GATE_U)
        self.assertEqual(tracker.observe(Observation(1.0, (100.5, 100.0), False, 0.4, None)), "refused")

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

    def test_no_motion_heading_after_an_angle_change(self):
        tracker = Tracker()
        tracker.observe(Observation(0.0, (100.0, 100.0), True, 0.9, None))
        _, _, t = run(tracker, (100.0, 100.0), 90.0, 1.2, angle=320.0, lift=False)
        tracker.push(t, wt.RUN, 10.0)
        self.assertIsNone(tracker.heading(t).motion)

    def test_no_motion_heading_on_a_curve(self):
        """One held angle, an arc (the camera turning): the chord is long enough but its middle lies ~1.6 u off
        it, so no bearing; the same fixes on a straight line give one (review round 1: no curve was tested)."""
        for curve, expect_none in ((True, True), (False, False)):
            tracker = Tracker()
            tracker.observe(Observation(0.0, (100.0, 100.0), True, 0.9, None))
            tracker.push(0.0, wt.RUN, 320.0)
            t = 0.0
            for i in range(1, 15):
                t = i * TICK_S
                a = math.radians(i * 6.0) if curve else 0.0
                along = RUN_U_S * t
                tracker.observe(Observation(t, (100.0 + along * math.cos(a), 100.0 + along * math.sin(a)), True))
            self.assertIs(tracker.heading(t).motion is None, expect_none, curve)


class ReviewRound1Tests(unittest.TestCase):
    """The first review's counter-examples (12-12, on 914c0d45), each as it was given; coordinates (x, 0)."""

    def anchored(self, t=0.0):
        tracker = Tracker()
        tracker.anchor(t, (0.0, 0.0))
        return tracker

    def test_1_candidates_standing_cannot_walk_away(self):
        tracker = self.anchored()
        for i in range(1, 101):
            tracker.observe(Observation(0.1 * i, (1.4 * i, 0.0), False, 0.4, None))
        est = tracker.estimate(10.0)
        self.assertLessEqual(tracker.counts["candidates"], wt.CANDIDATE_RUN)
        self.assertLessEqual(math.dist(est.position, (0.0, 0.0)), tracker.reach(-wt.FIX_LAG_S, 10.0) + wt.FIX_NOISE_U)

    def test_1c_a_candidate_must_pass_the_motion_bound_too(self):
        tracker = self.anchored()  # standing: 0.1 s allows 0.135 u + the pair allowance 1.2 u; the gate is 1.5 u
        self.assertEqual(tracker.observe(Observation(0.1, (1.4, 0.0), False, 0.4, None)), "refused")
        self.assertEqual(tracker.observe(Observation(0.2, (1.0, 0.0), False, 0.4, None)), "candidate")

    def test_1d_at_most_candidate_run_in_a_row_then_a_new_trusted_fix_resets_it(self):
        tracker = self.anchored()  # standing: the estimate stays TRUSTED (small reach) for seconds
        verdicts = [tracker.observe(Observation(TICK_S * i, (0.2 * (-1) ** i, 0.0), False, 0.4, None))
                    for i in range(1, 27)]
        self.assertEqual(verdicts.count("candidate"), wt.CANDIDATE_RUN)
        self.assertEqual(tracker.estimate(26 * TICK_S).state, wt.TRUSTED)
        self.assertEqual(tracker.observe(Observation(2.1, (0.3, 0.1), True, 0.9, None)), "accepted")
        self.assertEqual(tracker.observe(Observation(2.2, (0.4, 0.1), False, 0.4, None)), "candidate")

    def test_1e_a_candidate_beyond_the_gate_is_refused_though_the_motion_allows_it(self):
        tracker = self.anchored()
        _, here, t = run(tracker, (0.0, 0.0), 90.0, 0.6, lift=False)
        side = (here[0] + RUN_U_S * TICK_S, here[1] + 2.5)  # 2.5 u off the prediction, well inside the reach
        self.assertEqual(tracker.observe(Observation(t + TICK_S, side, False, 0.4, None)), "refused")
        self.assertEqual(tracker.observe(Observation(t + 2 * TICK_S, (side[0] + 0.5, here[1]), False, 0.4, None)),
                         "candidate")

    def test_1b_candidates_alone_do_not_keep_the_estimate_trusted(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None)
        verdicts = [tracker.observe(Observation(TICK_S * i, (RUN_U_S * TICK_S * i, 0.0), False, 0.4, None))
                    for i in range(1, 40)]
        self.assertLessEqual(verdicts.count("candidate"), wt.CANDIDATE_RUN)
        self.assertEqual(tracker.estimate(39 * TICK_S).state, wt.COASTING)

    def test_2_the_prediction_s_velocity_is_bounded(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None)
        self.assertEqual(tracker.observe(Observation(0.01, (1.0, 0.0), True, 0.9, None)), "accepted")
        est = tracker.estimate(0.5)
        self.assertLessEqual(math.hypot(*est.velocity), wt.MAX_SPEED_U_S + 1e-9)
        self.assertLessEqual(math.dist(est.position, (1.0, 0.0)), tracker.reach(0.01, 0.5) + 1e-9)
        self.assertEqual(tracker.observe(Observation(0.5, (50.0, 0.0), False, 0.4, None)), "refused")

    def test_3_the_model_s_end_point_is_bounded_by_the_hold(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None, 90.0, 40.0)
        tracker.lift(0.1)
        est = tracker.estimate(0.1)
        self.assertLessEqual(math.dist(est.position, (0.0, 0.0)), tracker.reach(0.0, 0.1) + 1e-9)
        self.assertEqual(tracker.observe(Observation(0.1, (40.0, 0.0), False, 0.4, None)), "refused")
        self.assertLess(tracker.estimate(5.0).position[0], 4.0)  # the run-on ends: 0.8 + 2.6 u

    def test_4_lag_and_noise_are_not_re_granted_along_a_chain(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None)
        verdicts = [tracker.observe(Observation(t, (x, 0.0), True, 0.9, None))
                    for t, x in ((0.4, 0.0), (0.5, 4.0), (0.6, 8.0), (0.7, 12.0))]
        self.assertEqual(verdicts[2:], ["rejected", "rejected"])  # 0.7 s of running is 5.6 u (+ lag + noise)

    def test_4b_standing_noise_does_not_creep(self):
        """20 s standing; each try 1.1 u past the last believed reading (inside the pair allowance), a consistent
        reading after every refusal (so the run never ends lost): the anchor's bound holds the whole time (review
        round 2: the old version went lost at 0.4 s and never exercised the drift)."""
        tracker = self.anchored()
        x, t, top = 0.0, 0.0, 0.0
        while t < 20.0:
            t += 0.25
            if tracker.observe(Observation(t, (x + 1.1, 0.0), True, 0.9, None)) == "accepted":
                x += 1.1
            else:
                t += 0.25
                x -= 0.01
                self.assertEqual(tracker.observe(Observation(t, (x, 0.0), True, 0.9, None)), "accepted")
            top = max(top, x)
            self.assertNotEqual(tracker.estimate(t).state, wt.LOST)
        self.assertLessEqual(top, wt.STAND_U_S * (t + wt.FIX_LAG_S) + wt.FIX_NOISE_U + 1e-9)

    def test_4c_the_anchor_bounds_what_the_kept_pairs_cannot(self):
        """Readings at 30 Hz: every 66 readings (2.2 s, more than the HISTORY kept) one step of 1.1 u, inside the
        pair allowance of every kept fix; 0.5 u/s of creep against the stand's 0.3 u/s. Only the anchor's bound,
        granted once, stops it."""
        tracker = self.anchored()
        a, t, top, refused = 0.0, 0.0, 0.0, 0
        for _ in range(9):
            for j in range(66):
                t += 1 / 30
                tracker.observe(Observation(t, (a + 0.01 * (j % 2), 0.0), True, 0.9, None))
            t += 1 / 30
            if tracker.observe(Observation(t, (a + 1.1, 0.0), True, 0.9, None)) == "accepted":
                a += 1.1
                top = max(top, a)
            else:
                refused += 1
        self.assertGreater(refused, 0)
        self.assertLessEqual(top, wt.STAND_U_S * (t + wt.FIX_LAG_S) + wt.FIX_NOISE_U + 1e-9)

    def test_5_a_right_fix_between_repeats_of_the_old_one_ends_lost(self):
        tracker = self.anchored()
        t = 0.0
        for k in range(1, 41):
            t = float(k)
            tracker.observe(Observation(t, (30.0, 0.0) if k % 2 else (0.0, 0.0), True, 0.9, None))
            if tracker.estimate(t).state == wt.LOST:
                break
        self.assertEqual(tracker.estimate(t).why, "elsewhere")
        self.assertLessEqual(t, 2 * wt.ELSEWHERE_FIXES)

    def test_5c_a_repeat_still_constrains_the_next_fix_at_its_own_time(self):
        """The minimap showed the start until 1.0 s (the character was there at some time in [0.65, 1.0]): 6 u at
        1.05 s is 3.2 u + the allowance beyond that; against the start's own time it would fit (8.5 u + 1.2)."""
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None)
        for i in range(1, 11):
            self.assertEqual(tracker.observe(Observation(0.1 * i, (0.0, 0.0), True, 0.9, None)), "repeated")
        self.assertEqual(tracker.observe(Observation(1.05, (6.0, 0.0), True, 0.9, None)), "rejected")
        self.assertEqual(tracker.observe(Observation(1.1, (3.0, 0.0), True, 0.9, None)), "accepted")

    def test_5d_repeats_under_a_push_stop_the_prediction(self):
        """A run, then the same reading for 0.6 s under the held push (a stall, or the minimap's slow refresh): the
        velocity is taken up to the reading as last seen, so the prediction stays at the stall (12-11 replay: a
        steered stop at point 33 was predicted 2.8 u past the stop before this)."""
        tracker = self.anchored()
        _, here, t = run(tracker, (0.0, 0.0), 90.0, 1.0, lift=False)
        stall = tracker._fixes[-1][1:]
        for i in range(1, 9):
            self.assertEqual(tracker.observe(Observation(t + i * TICK_S, stall, True, 0.9, None)), "repeated")
        est = tracker.estimate(t + 8 * TICK_S)
        self.assertLess(math.hypot(*est.velocity), 0.5)
        self.assertLess(math.dist(est.position, stall), 0.5)

    def test_5b_a_frozen_locator_while_standing_is_reported(self):
        tracker = self.anchored()
        for k in range(1, 40):
            tracker.observe(Observation(0.5 * k, (0.0, 0.0), True, 0.9, None))
        est = tracker.estimate(19.5)
        self.assertEqual((est.state, est.why), (wt.LOST, "frozen"))

    def test_6_a_fix_at_exactly_the_stale_age_is_not_taken(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None)
        self.assertEqual(tracker.estimate(wt.STALE_S).state, wt.LOST)
        self.assertEqual(tracker.observe(Observation(wt.STALE_S, (100.0, 0.0), True, 0.9, None)), "lost")

    def test_7_non_finite_input_changes_nothing(self):
        tracker = self.anchored()
        before = snapshot(tracker)
        for bad in (lambda: tracker.observe(Observation(math.nan, (123456.0, 0.0), True, 0.9, None)),
                    lambda: tracker.anchor(1.0, (math.nan, 0.0)), lambda: tracker.push(math.inf, wt.RUN),
                    lambda: tracker.push(1.0, wt.RUN, None, 90.0, math.nan), lambda: tracker.lift(math.nan)):
            with self.assertRaises(ValueError):
                bad()
        self.assertEqual(snapshot(tracker), before)
        self.assertEqual(tracker.observe(Observation(1.0, (math.nan, 0.0), True, 0.9, None)), "invalid")
        self.assertEqual(tracker.observe(Observation(1.0, (1.0, 0.0), True, 0.9, math.inf)), "invalid")
        self.assertEqual(snapshot(tracker), before)
        fresh = Tracker()
        with self.assertRaises(ValueError):
            fresh.anchor(0.0, (math.nan, 0.0))
        self.assertEqual(fresh.estimate(0.0).state, wt.NONE)

    def test_record_estimate_does_not_advance_the_clock(self):
        tracker = self.anchored()
        tracker.estimate(10.0)
        self.assertEqual(tracker.observe(Observation(5.0, (0.5, 0.0), True, 0.9, None)), "accepted")

    def test_record_a_lift_without_a_push_keeps_the_landing_window(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.FLOAT, None)
        tracker.lift(2.0)
        before = tracker.reach(0.0, 5.0)
        tracker.lift(2.01)
        self.assertEqual(tracker.reach(0.0, 5.0), before)

    def test_record_segments_stay_bounded_without_fixes(self):
        tracker = self.anchored()
        for i in range(2000):  # 20 s of class changes without a fix: lost at 15 s, then only the last lag is kept
            tracker.push(0.01 * i, (wt.RUN, wt.WALK)[i % 2], float(i % 360))
        self.assertEqual(tracker.estimate(20.0).state, wt.LOST)
        self.assertLess(len(tracker._segments), 40)

    def test_round2_many_class_changes_keep_the_reach_exact(self):
        """Review round 2: merging old segments at the larger bound invented reach (2.8 u became 10.5 u)."""
        tracker = self.anchored()
        for i in range(64):
            tracker.push(1 + i / 128, (wt.RUN, wt.WALK)[i % 2])
        self.assertAlmostEqual(tracker.reach(1.0, 1.5), 32 * (wt.RUN_MAX_U_S + wt.WALK_MAX_U_S) / 128, places=9)
        self.assertEqual(tracker.observe(Observation(1.5, (6.0, 0.0), True, 0.9, None)), "rejected")

    def test_round2_a_model_s_end_point_counts_only_the_push(self):
        tracker = self.anchored()
        tracker.push(1.0, wt.RUN, None, 90.0, 40.0)
        tracker.lift(1.1)
        self.assertLessEqual(math.dist(tracker.estimate(1.1).position, (0.0, 0.0)), 0.8 + 1e-9)

    def test_round2_frozen_counts_the_held_push_only_and_any_trust(self):
        tracker = self.anchored()
        tracker.push(4.0, wt.RUN)
        self.assertEqual(tracker.observe(Observation(4.01, (0.0, 0.0), True, 0.9, None)), "repeated")
        self.assertNotEqual(tracker.estimate(4.01).state, wt.LOST)
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN)
        for k in range(1, 16):  # untrusted identical readings are repeats too
            self.assertEqual(tracker.observe(Observation(0.2 * k, (0.0, 0.0), False, 0.4, None)), "repeated")
        self.assertEqual(tracker.estimate(3.0).why, "frozen")

    def test_round2_readers_refuse_non_finite_times(self):
        tracker = self.anchored()
        for bad in (lambda: tracker.reach(0.0, math.nan), lambda: tracker.heading(math.nan),
                    lambda: tracker.motion_bearing(math.nan), lambda: tracker.estimate(math.inf)):
            with self.assertRaises(ValueError):
                bad()

    def test_round2_the_stale_deadline_in_floating_point_and_a_tiny_interval(self):
        tracker = Tracker()
        tracker.anchor(1.4, (0.0, 0.0))
        self.assertEqual(tracker.observe(Observation(16.4, (1.0, 0.0), True, 0.9, None)), "lost")
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN)
        tracker.observe(Observation(1e-310, (1.0, 0.0), True, 0.9, None))
        self.assertTrue(all(math.isfinite(v) for v in tracker.estimate(0.1).position))

    def test_round2_walk_speed_bounds_a_walk(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.WALK)  # 1.0 s of walking: 0.105 + 2.0 + 1.2 = 3.3 u; a run would allow 9.3 u
        self.assertEqual(tracker.observe(Observation(1.0, (5.0, 0.0), True, 0.9, None)), "rejected")
        self.assertEqual(tracker.observe(Observation(1.1, (3.0, 0.0), True, 0.9, None)), "accepted")

    def test_round2_repeats_between_rejections_do_not_reset_the_run(self):
        tracker = self.anchored()
        t = 0.0
        for k in range(wt.LOST_REJECTIONS):
            t += 0.1
            tracker.observe(Observation(t, (20.0 + 5.0 * k, 0.0), True, 0.9, None))  # scattered: not "elsewhere"
            t += 0.1
            tracker.observe(Observation(t, (0.0, 0.0), True, 0.9, None))  # a repeat of the anchor
        self.assertEqual(tracker.estimate(t).why, "rejections")

    def test_round2_a_candidate_outside_the_corridor_is_refused(self):
        tracker = self.anchored()
        tracker.push(0.0, wt.RUN, None, 90.0, 5.0)  # modelled east; a candidate behind the start
        self.assertEqual(tracker.observe(Observation(0.1, (-1.3, 0.0), False, 0.4, None)), "refused")
        self.assertEqual(tracker.observe(Observation(0.2, (0.6, 0.0), False, 0.4, None)), "candidate")

    def test_record_a_second_fix_at_the_same_time_is_not_taken(self):
        tracker = self.anchored()
        self.assertEqual(tracker.observe(Observation(0.5, (0.5, 0.0), True, 0.9, None)), "accepted")
        self.assertEqual(tracker.observe(Observation(0.5, (0.9, 0.0), True, 0.9, None)), "duplicate")


def snapshot(tracker):
    state = {k: v for k, v in vars(tracker).items() if k != "counts"}
    return copy.deepcopy(state)


class Oracle:
    """The reach from the inputs alone, written apart from the tracker: the speed bound at s is the held push's
    class; after a lift that ended a push, that class's bound for its run-on (a float: its landing), then standing."""

    def __init__(self):
        self.events = []  # (t, kind or None for a lift)

    def speed_at(self, s):
        held, lifted = None, None
        for t, kind in self.events:
            if t > s:
                break
            if kind is not None:
                held, lifted = kind, None
            elif held is not None:
                held, lifted = None, (t, held)
        if held is not None:
            return wt._SPEED[held]
        if lifted is not None:
            runon = {wt.RUN: wt.RUNON_RUN_U / wt.RUN_MAX_U_S, wt.WALK: wt.RUNON_WALK_U / wt.WALK_MAX_U_S,
                     wt.FLOAT: wt.FLOAT_LANDING_S}[lifted[1]]
            if s < lifted[0] + runon:
                return wt._SPEED[lifted[1]]
        return wt.STAND_U_S

    def reach(self, t0, t1):
        cuts = {t0, t1}
        for i, (t, kind) in enumerate(self.events):
            cuts.add(t)
            for runon in (wt.RUNON_RUN_U / wt.RUN_MAX_U_S, wt.RUNON_WALK_U / wt.WALK_MAX_U_S, wt.FLOAT_LANDING_S):
                cuts.add(t + runon)
        cuts = sorted(c for c in cuts if t0 <= c <= t1)
        return sum(self.speed_at((a + b) / 2) * (b - a) for a, b in zip(cuts, cuts[1:]))


class PropertyTests(unittest.TestCase):
    """I1-I5 over seeded generated sequences on fake time: a character moving within the bounds, readings near it,
    far off, untrusted, repeated, missing or non-finite, pushes of every class (some modelled) and lifts."""
    SEEDS = range(60)

    def drive(self, seed, check):
        rng = random.Random(seed)
        tracker, oracle = Tracker(), Oracle()
        t, pos, held, last_fed = 0.0, (0.0, 0.0), None, None
        tracker.anchor(0.0, pos)
        for _ in range(rng.randrange(80, 260)):
            t += rng.choice((TICK_S, TICK_S, 0.02, 0.3, 1.0, 4.0))
            if held is not None:
                speed = wt._SPEED[held] * rng.uniform(0.0, 0.95) * min(1.0, t)
                ang = rng.uniform(0, 2 * math.pi)
                pos = (pos[0] + speed * TICK_S * math.cos(ang), pos[1] + speed * TICK_S * math.sin(ang))
            r = rng.random()
            if r < 0.08:
                held = rng.choice((wt.RUN, wt.WALK, wt.FLOAT))
                model = rng.random() < 0.3
                event = ("push", t, held, rng.uniform(0, 360), rng.uniform(0, 360) if model else None,
                         rng.uniform(0, 30) if model else None)
                oracle.events.append((t, held))
            elif r < 0.14:
                event = ("lift", t)
                if held is not None:
                    oracle.events.append((t, None))
                held = None
            else:
                kind = rng.random()
                if kind < 0.5:
                    fix = (pos[0] + rng.uniform(-0.4, 0.4), pos[1] + rng.uniform(-0.4, 0.4))
                elif kind < 0.65:
                    fix = (pos[0] + rng.uniform(-40, 40), pos[1] + rng.uniform(-40, 40))
                elif kind < 0.75:
                    fix = last_fed
                elif kind < 0.82:
                    fix = None
                else:
                    fix = (pos[0] + rng.uniform(-3, 3), pos[1] + rng.uniform(-3, 3))
                trusted = rng.random() < 0.75
                last_fed = fix if fix is not None else last_fed
                event = ("observe", Observation(t, fix, trusted, 0.5, rng.choice((None, rng.uniform(0, 360)))))
            check(tracker, oracle, event, rng)

    @staticmethod
    def apply(tracker, event):
        if event[0] == "push":
            return tracker.push(*event[1:])
        if event[0] == "lift":
            return tracker.lift(event[1])
        return tracker.observe(event[1])

    def test_i1_i2_bounded_by_the_motion_and_only_new_trusted_fixes_anchor(self):
        def check(tracker, oracle, event, rng):
            before_anchor = tracker.anchor_fix
            verdict = self.apply(tracker, event)
            t = event[1].t if event[0] == "observe" else event[1]
            anchor = tracker.anchor_fix
            self.assertEqual(anchor, before_anchor)  # I2: only anchor() moves it (none here after the start)
            if verdict in ("accepted", "candidate"):
                bound = oracle.reach(anchor[0] - wt.FIX_LAG_S, t) + wt.FIX_NOISE_U
                self.assertLessEqual(math.dist(event[1].fix, anchor[1:]), bound + 1e-9)
                for g in self.kept[-wt.HISTORY:]:  # every kept pair (the short-term bound)
                    bound = oracle.reach(g[0] - wt.FIX_LAG_S, t) + wt.FIX_NOISE_U
                    self.assertLessEqual(math.dist(event[1].fix, g[1:]), bound + 1e-9)
            if verdict == "accepted":
                self.kept.append((t, *event[1].fix))
            est = tracker.estimate(t)
            if est.state in (wt.TRUSTED, wt.COASTING):
                bound = oracle.reach(anchor[0] - wt.FIX_LAG_S, t) + wt.FIX_NOISE_U
                self.assertLessEqual(math.dist(est.position, anchor[1:]), bound + 1e-9)
        for seed in self.SEEDS:
            with self.subTest(seed=seed):
                self.kept = [(0.0, 0.0, 0.0)]
                self.drive(seed, check)

    def test_i2_i3_i4_freshness_candidates_and_loss(self):
        def check(tracker, oracle, event, rng):
            verdict = self.apply(tracker, event)
            t = event[1].t if event[0] == "observe" else event[1]
            run = self.runs
            if verdict == "accepted":
                run.update(last_new=t, candidates=0, rejected=0)
            run["candidates"] += verdict == "candidate"
            run["rejected"] += verdict == "rejected"
            self.assertLessEqual(run["candidates"], wt.CANDIDATE_RUN)
            est = tracker.estimate(t)
            if est.state != wt.LOST:
                self.assertAlmostEqual(est.age_s, t - run["last_new"], places=9)  # only new trusted fixes renew
                self.assertLess(t - run["last_new"], wt.STALE_S)  # I4
                self.assertLess(run["rejected"], wt.LOST_REJECTIONS)  # repeats/candidates never reset the run
        for seed in self.SEEDS:
            with self.subTest(seed=seed):
                self.runs = {"last_new": 0.0, "candidates": 0, "rejected": 0}
                self.drive(seed, check)

    def test_i4_lost_in_bounded_time_whatever_arrives_without_a_new_consistent_fix(self):
        for seed in self.SEEDS:
            rng = random.Random(1000 + seed)
            tracker = Tracker()
            tracker.anchor(0.0, (0.0, 0.0))
            run(tracker, (0.0, 0.0), rng.uniform(0, 360), rng.uniform(0.2, 2.0), lift=rng.random() < 0.5)
            last = tracker._fixes[-1]
            t, end = last[0], last[0] + wt.STALE_S
            while t < end:
                t = min(end, t + rng.choice((TICK_S, 0.5, 2.0)))
                choice = rng.random()
                fix = (last[1:] if choice < 0.4 else (last[1] + 200 + rng.uniform(0, 50), last[2])
                       if choice < 0.7 else (last[1] + rng.uniform(-1, 1), last[2]) if choice < 0.9 else None)
                tracker.observe(Observation(t, fix, choice < 0.7))  # repeats and far ones trusted
                if rng.random() < 0.1:
                    tracker.push(t, rng.choice((wt.RUN, wt.WALK, wt.FLOAT)), 0.0)
            with self.subTest(seed=seed):
                self.assertEqual(tracker.estimate(end).state, wt.LOST)

    def test_i5_non_finite_input_never_changes_state(self):
        def check(tracker, oracle, event, rng):
            before = snapshot(tracker)
            bad = rng.choice((math.nan, math.inf, -math.inf))
            t = event[1].t if event[0] == "observe" else event[1]
            for attempt in (lambda: tracker.observe(Observation(t, (bad, 0.0), True, 0.5, None)),
                            lambda: tracker.observe(Observation(t, (0.0, 0.0), True, bad, None)),
                            lambda: tracker.observe(Observation(t, (0.0, 0.0), True, 0.5, bad)),
                            lambda: tracker.observe(Observation(bad, (0.0, 0.0))), lambda: tracker.lift(bad),
                            lambda: tracker.push(t, wt.RUN, bad), lambda: tracker.anchor(t, (0.0, bad))):
                try:
                    self.assertEqual(attempt(), "invalid")
                except ValueError:
                    pass
                self.assertEqual(snapshot(tracker), before)
            self.apply(tracker, event)
        for seed in range(0, 60, 6):
            with self.subTest(seed=seed):
                self.drive(seed, check)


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
