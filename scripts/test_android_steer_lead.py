"""The yaw a tracked steered push sets its stick from (agent/android/steer_lead.py through steer_tracked.TrackedJudge):
led by the camera's own turn (risk 1025) and a misread heading not steered on (risk 1017). The lead on synthetic
readings; the step filter on run 20261214-115352's push 3 (its recorded yaw readings as literal data: a luma frame
read 51.2 between 154.4 and 158.8, two misses after it; the stick turned 42 deg on it), a real jump confirmed one tick
late, three rejected in a row ending the push; FixJudge's chain unchanged. Fake time only.
python/python.exe -B scripts/test_android_steer_lead.py. No device, no frames."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android import steer, steer_lead as sl, steer_tracked  # noqa: E402
from android.walk_position import RUN, TrackedPosition  # noqa: E402
from android_test_support.mutation import Mutation, load  # noqa: E402
from android_test_support.steer_sim import Fix, Sim  # noqa: E402

DB = steer.DEAD_BAND_DEG
# 20261214-115352 push 3: each tick's yaw reading (None: no heading), from the push's start; the 13th is the misread
DEVICE_YAWS = (150.0,) * 10 + (154.4, 154.4, 51.2, None, None, 158.8, 160.6, 160.6, 161.5, 162.4)
BAD = DEVICE_YAWS.index(51.2)


def steady(lead, rate, start=10.0, n=8, dt=0.077):
    """Readings every ``dt`` turning at ``rate`` deg/s; returns the last time."""
    for i in range(n):
        lead.read(i * dt, (start + rate * i * dt) % 360.0)
    return (n - 1) * dt


class Lead(unittest.TestCase):
    def test_no_lead_before_enough_readings(self):
        lead = sl.YawLead(DB)
        lead.read(0.0, 10.0)
        lead.read(0.1, 11.3)
        self.assertEqual(lead.lead(0.1), 0.0)
        self.assertAlmostEqual(lead.steer_yaw(0.1), 11.3)

    def test_a_steady_turn_is_led_by_response_and_half_the_turn_interval(self):
        lead = sl.YawLead(DB)
        t = steady(lead, 13.0)
        self.assertAlmostEqual(lead.rate(t), 13.0, places=6)
        self.assertAlmostEqual(lead.lead(t), 13.0 * (sl.RESPONSE_S + DB / 26.0), places=6)  # 6.9 deg
        tick = {}
        self.assertAlmostEqual(lead.steer_yaw(t, tick), (10.0 + 13.0 * t + 13.0 * (0.3 + DB / 26.0)) % 360, places=6)
        self.assertEqual(tick["lead"], round(13.0 * (sl.RESPONSE_S + DB / 26.0), 1))

    def test_the_other_direction_leads_the_other_way(self):
        lead = sl.YawLead(DB)
        t = steady(lead, -13.0)
        self.assertAlmostEqual(lead.lead(t), -13.0 * (sl.RESPONSE_S + DB / 26.0), places=6)

    def test_across_north_the_rate_is_the_turn_not_the_wrap(self):
        lead = sl.YawLead(DB)
        t = steady(lead, 13.0, start=356.0)  # 356 -> 3 deg
        self.assertAlmostEqual(lead.rate(t) or 0.0, 13.0, places=6)
        self.assertLess(lead.steer_yaw(t), 20.0)

    def test_the_rate_is_capped_and_the_lead_with_it(self):
        lead = sl.YawLead(DB)
        t = steady(lead, 60.0)
        self.assertAlmostEqual(lead.lead(t), sl.RATE_MAX_DEG_S * (sl.RESPONSE_S + DB / (2 * sl.RATE_MAX_DEG_S)))
        with patch.object(sl, "RATE_MAX_DEG_S", 100.0):
            self.assertEqual(lead.lead(t), sl.LEAD_MAX_DEG)

    def test_readings_older_than_the_window_give_no_rate(self):
        lead = sl.YawLead(DB)
        steady(lead, 13.0)
        self.assertIsNone(lead.rate(0.539 + sl.RATE_WINDOW_S + 0.2))
        self.assertEqual(lead.lead(0.539 + sl.RATE_WINDOW_S + 0.2), 0.0)


class StepFilter(unittest.TestCase):
    def test_a_misread_is_not_used_and_the_knob_keeps_the_last_good_yaw(self):
        lead = sl.YawLead(DB)
        t = steady(lead, 13.0)
        before = lead.rate(t)
        self.assertEqual(lead.read(t + 0.08, 270.0), "rejected")
        self.assertAlmostEqual(lead.rate(t + 0.08), before)
        self.assertAlmostEqual(lead.steer_yaw(t + 0.08), (lead.history[-1][1] + lead.lead(t + 0.08)) % 360)
        self.assertEqual(lead.read(t + 0.16, 10.0 + 13.0 * (t + 0.16)), "used")  # the camera where it was going
        self.assertEqual(lead.rejected, 0)

    def test_a_real_jump_is_followed_from_the_reading_that_confirms_it(self):
        lead = sl.YawLead(DB)
        lead.read(0.0, 10.0)
        lead.read(0.08, 10.5)
        self.assertEqual(lead.read(0.16, 100.0), "rejected")
        self.assertEqual(lead.steer_yaw(0.16), 10.5)
        self.assertEqual(lead.read(0.24, 101.0), "jump")
        self.assertEqual(lead.steer_yaw(0.24), 101.0)
        self.assertEqual(lead.history, [(0.16, 100.0), (0.24, 101.0)])

    def test_a_reading_agreeing_with_the_rejected_one_is_a_jump_first(self):  # review round 1: 0, 0, 0, 15, 15
        lead = sl.YawLead(DB)
        for i in range(3):
            lead.read(0.1 * i, 0.0)
        self.assertEqual(lead.read(0.3, 15.0), "rejected")
        self.assertEqual(lead.read(0.4, 15.0), "jump")  # the last used one's 0.2 s allowance (24 deg) would take it
        lead.read(0.5, 15.0)
        lead.read(0.6, 15.0)
        self.assertEqual(lead.rate(0.6), 0.0)  # a camera standing at 15, no lead from the step
        self.assertEqual(lead.lead(0.6), 0.0)

    def test_unrelated_misreads_count_up(self):
        lead = sl.YawLead(DB)
        lead.read(0.0, 10.0)
        for i, yaw in enumerate((100.0, 200.0, 300.0)):
            self.assertEqual(lead.read(0.08 * (i + 1), yaw), "rejected")
        self.assertEqual(lead.rejected, 3)

    def test_the_bound_separates_the_device_steps(self):  # genuine max 76 deg/s, the misread 905 deg/s
        lead = sl.YawLead(DB)
        lead.read(0.0, 150.0)
        self.assertEqual(lead.read(0.058, 154.4), "used")  # 76 deg/s
        self.assertEqual(lead.read(0.172, 51.2), "rejected")


class Readings(Sim):
    """steer_sim.Sim whose ``n``-th fix reads ``yaws[n]`` (None: no heading; past the end the last one)."""

    def __init__(self, yaws, **kw):
        super().__init__(**kw)
        self.yaws = yaws

    def fix(self, frame, hint):
        n = len(self.calls["fix"])
        self._call("fix")
        _, t, x, y, _ = frame
        return Fix(x, y, self.yaws(t) if callable(self.yaws) else self.yaws[min(n, len(self.yaws) - 1)])


def push(yaws, tracked=True, target=(-12.0, -3.0)):
    """One steered push from (0, 0) toward ``target`` (world bearing ~256 deg) with the readings ``yaws``."""
    sim = Readings(yaws, yaw=150.0, start=(0.0, 0.0), cam_rate=0.0)
    angle = steer.screen_angle(steer.bearing(*target), yaws(sim.t) if callable(yaws) else yaws[0])
    if not tracked:
        return steer.steer_push(sim, (0.0, 0.0), target, 1.0, angle, steer.Params(max_s=2.0))
    position = TrackedPosition(())
    position.anchor((0.0, 0.0), sim.t)
    bound = position.hold_for((0.0, 0.0), SimpleNamespace(x=target[0], y=target[1]), steer.PUSH_MAX_S)
    position.begin(sim.now, bound, (RUN, angle, None))
    return steer.steer_push(sim, (0.0, 0.0), target, 1.0, angle, steer.Params(max_s=min(bound, 2.0)),
                            judge=steer_tracked.judge_for(position))


class Device(unittest.TestCase):
    def test_the_recorded_misread_no_longer_turns_the_stick(self):
        out = push(DEVICE_YAWS)
        bad = out.ticks[BAD]
        self.assertEqual((bad["yaw"], bad["yaw_step"]), (51.2, 1))
        self.assertNotEqual(bad.get("act"), "turn")
        self.assertLess(abs(steer.signed_diff(bad["stick"], out.ticks[BAD - 1]["stick"])), 1e-9)
        self.assertLess(max(abs(steer.signed_diff(t["stick"], out.ticks[0]["stick"])) for t in out.ticks
                            if "stick" in t), 15.0)  # never toward the misread (it asked ~100 deg)

    def test_fixjudges_chain_still_turns_on_it(self):  # the test means it; the switch-off path unchanged
        out = push(DEVICE_YAWS, tracked=False)
        bad = out.ticks[BAD]
        self.assertEqual(bad.get("act"), "turn")
        self.assertGreater(abs(steer.signed_diff(bad["stick"], out.ticks[BAD - 1]["stick"])), 20.0)
        self.assertNotIn("yaw_step", bad)
        self.assertFalse(any("lead" in t for t in out.ticks))

    def test_a_turning_camera_is_led_in_the_push(self):  # review round 1: the lead reaches the knob
        target = (-12.0, -3.0)
        turning = lambda t: (150.0 + 13.0 * (t - 100.0)) % 360  # noqa: E731 (13 deg/s, the stretch's)
        out = push(turning, target=target)
        led = [t for t in out.ticks if t.get("lead") and t.get("track") == "trusted" and "remaining" in t]
        self.assertGreater(len(led), 3)
        self.assertGreater(max(t["lead"] for t in led), 5.0)
        for t in led:
            aim = steer.bearing(target[0] - t["estimate"][0], target[1] - t["estimate"][1])
            self.assertLess(abs(steer.signed_diff(t["want"], steer.screen_angle(aim, t["yaw"] + t["lead"]))), 0.3)
        self.assertFalse(any("lead" in t for t in push(turning, tracked=False, target=target).ticks))

    def test_a_real_jump_is_steered_on_one_tick_late(self):
        out = push((150.0,) * 10 + (210.0,) * 20)
        first, second = out.ticks[10], out.ticks[11]
        self.assertEqual(first["yaw_step"], 1)
        self.assertNotEqual(first.get("act"), "turn")
        self.assertEqual(second["yaw_step"], "jump")
        self.assertEqual(second.get("act"), "turn")
        self.assertLess(abs(steer.signed_diff(second["want"], first["want"] - 60.0)), 1.0)

    def test_three_unrelated_misreads_in_a_row_end_the_push(self):
        out = push((150.0,) * 10 + (40.0, 280.0, 20.0) + (150.0,) * 20)
        self.assertEqual(out.reason, "yaw")
        self.assertEqual([t.get("yaw_step") for t in out.ticks[10:]], [1, 2, 3])  # the third ends it
        self.assertEqual(out.ticks[11]["stick"], out.ticks[9]["stick"])

    def test_two_then_a_good_one_steer_on(self):
        out = push((150.0,) * 10 + (40.0, 280.0) + (150.0,) * 20)
        self.assertNotEqual(out.reason, "yaw")
        self.assertNotIn("yaw_step", out.ticks[12])


MUTATIONS = {  # (module, mutation, tests that must fail an assertion)
    "the misread steered on": ("steer_tracked", Mutation("TrackedJudge.heading", "self.yaws.steer_yaw(t, tick)", "yaw"), [
        ("Device", "test_the_recorded_misread_no_longer_turns_the_stick")]),
    "no end after the third": ("steer_tracked", Mutation(
        "TrackedJudge.judge", "self.yaws.rejected > YAW_REJECTED_MAX", "False"), [
        ("Device", "test_three_unrelated_misreads_in_a_row_end_the_push")]),
    "steer_push ignores the judge's yaw": ("steer", Mutation(
        "steer_push", "judge.heading(requested, fix.heading, tick)", "fix.heading"), [
        ("Device", "test_the_recorded_misread_no_longer_turns_the_stick"),
        ("Device", "test_a_turning_camera_is_led_in_the_push")]),
    "no step filter": ("steer_lead", Mutation(
        "YawLead.read", "abs(unwrapped - last) <= STEP_MAX_DEG_S * max(t - last_t, 0.0)", "True"), [
        ("StepFilter", "test_a_misread_is_not_used_and_the_knob_keeps_the_last_good_yaw"),
        ("StepFilter", "test_the_bound_separates_the_device_steps")]),
    "a jump never confirmed": ("steer_lead", Mutation("YawLead.read", "self.held is not None", "False"), [
        ("StepFilter", "test_a_real_jump_is_followed_from_the_reading_that_confirms_it"),
        ("StepFilter", "test_a_reading_agreeing_with_the_rejected_one_is_a_jump_first")]),
    "the lead's sign lost": ("steer_lead", Mutation("YawLead.lead", "rate * ahead", "abs(rate) * ahead"), [
        ("Lead", "test_the_other_direction_leads_the_other_way")]),
    "the rate not capped": ("steer_lead", Mutation(
        "YawLead.lead", "max(-RATE_MAX_DEG_S, min(RATE_MAX_DEG_S, rate))", "rate"), [
        ("Lead", "test_the_rate_is_capped_and_the_lead_with_it")]),
    "unwrapped by the raw reading": ("steer_lead", Mutation("YawLead.read", "last + _diff(yaw, last)", "yaw"), [
        ("Lead", "test_across_north_the_rate_is_the_turn_not_the_wrap")]),
    "the lead not applied": ("steer_lead", Mutation(
        "YawLead.steer_yaw", "self.history[-1][1] + lead", "self.history[-1][1]"), [
        ("Lead", "test_a_steady_turn_is_led_by_response_and_half_the_turn_interval")]),
}


class Mutations(unittest.TestCase):
    def test_each_planted_fault_is_caught(self):
        global steer, sl, steer_tracked
        original = steer, sl, steer_tracked
        try:
            for name, (module, mutation, tests) in MUTATIONS.items():
                mutant = load(module, module + "_mutant", mutation)
                steer = mutant if module == "steer" else original[0]
                sl = mutant if module == "steer_lead" else original[1]
                steer_tracked = mutant if module == "steer_tracked" else original[2]
                for case, method in tests:
                    result = unittest.TestResult()
                    globals()[case](method).run(result)
                    self.assertTrue(result.failures, f"{name}: {case}.{method} did not fail an assertion "
                                                     f"({len(result.errors)} errors)")
        finally:
            steer, sl, steer_tracked = original
            for module in ("steer", "steer_lead", "steer_tracked"):
                sys.modules.pop(module + "_mutant", None)


if __name__ == "__main__":
    unittest.main()
