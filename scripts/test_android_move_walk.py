"""Android movement backend (android.move) offline: the walk loop on the scripted world: start, steps, screens, deadlines, stops, results, the misread and text-recapture rules, the new-screen rule, jump mode, carried lag, prompt walks, silent passes.
python/python.exe -B scripts/test_android_move_walk.py.

Runs on any OS: no emulator, adb or controller. The walk loop runs against a scripted world (the character, the
camera yaw, what each captured frame shows) on a fake clock; the minimap reader runs on small crops of real device
frames (scripts/fixtures/android/move_minimap_*.jpg, cut from .build/android/phase-e-measure m2-goto2 and m2-fb10,
positions as the device session logged them); the narration band runs through the real MaaFramework nodes on frames
composed from device crops. scripts/android/move_frames.py repeats the frame checks on the full saved frames
(local only: .build/ is not in the repository).

Split by test class from test_android_move.py (refactor lead 121); the HUD rows, OCR stand-ins, tracker frames and
setUpModule the movement test files share are in android_test_support/move_hud.py.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))  # android_test_support (the embedded Python has no script dir)
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

from android import move  # noqa: E402
from android.minimap import Fix  # noqa: E402
from android.move import Goal  # noqa: E402
from android_test_support.walk import PROMPT_EXTENT, Clock, FakeReader, World, walker  # noqa: E402 (the simulator)
from android_test_support.move_hud import (  # noqa: E402,F401  (setUpModule: the module fixture)
    setUpModule, HUD_TEXT, Ocr, Row, TRACKER, hud_with)


class GeometryTests(unittest.TestCase):
    def test_world_bearing_convention(self):
        self.assertEqual([round(move.bearing(*d)) for d in ((0, -1), (1, 0), (0, 1), (-1, 0))], [0, 90, 180, 270])

    def test_screen_angle_from_world_bearing_and_camera_yaw(self):
        cases = [  # (bearing, camera yaw) -> screen angle (0 right, 90 down)
            ((0, 0), 270),      # walk where the camera looks: stick up
            ((90, 90), 270),
            ((90, 0), 0),       # 90 deg right of the camera: stick right
            ((327.4, 147.4), 90),  # straight back: stick down
            ((57.4, 147.4), 180),  # 90 deg left of the camera: stick left
            ((235.4, 69.7), 75.7),  # m2-goto2 step 1 on the device; it moved along ~238 deg
            ((233.4, 69.7), 73.7),  # m2-goto1
        ]
        for (world, yaw), expected in cases:
            self.assertAlmostEqual(move.screen_angle(world, yaw), expected, places=6, msg=(world, yaw))

    def test_duration_is_clamped_and_follows_the_measured_model(self):
        self.assertEqual(move.step_seconds(0), move.MIN_STEP_S)
        self.assertEqual(move.step_seconds(0.3), move.MIN_STEP_S)  # 0.3 + 0.05 is under the minimum
        self.assertAlmostEqual(move.step_seconds(4.34), 1.0, places=2)  # m2-fb10: 1.0 s covered 4.2-4.8 u
        self.assertEqual(move.step_seconds(6.2), 1.3)
        self.assertEqual(move.step_seconds(7.44), 1.3)  # beyond one step's reach: the longest step
        self.assertEqual(move.step_seconds(100), move.MAX_STEP_S)
        self.assertEqual(move.MAX_STEP_S, 1.3)
        self.assertAlmostEqual(move.REACH_U, 6.2)
        self.assertAlmostEqual(move.REACH_U, move.expected_distance(move.MAX_STEP_S))
        self.assertAlmostEqual(move.expected_distance(1.5), 7.44)
        self.assertAlmostEqual(move.expected_distance(0.5), 1.24)  # m2: 0.5 s covered ~0.7-2.0 u
        self.assertEqual(move.expected_distance(0.2), 0.0)


class StartTests(unittest.TestCase):
    def test_no_hint_refuses_before_any_capture_or_input(self):
        walk, io = walker(World((0, 0)))
        result = walk.walk([Goal(5, 0)], None, 60)
        self.assertEqual(result.outcome, "refused")
        self.assertIn("提示", result.message)
        self.assertEqual((io.observed, io.steps, io.saved), (0, [], []))

    def test_a_weak_hinted_match_refuses_with_the_frame_saved(self):
        world = World((0, 0))
        reader = FakeReader(world, bad={1: Fix(0, 0, 0.41, 30.0, 1.0, False)})
        walk, io = walker(world, reader=reader)
        result = walk.walk([Goal(5, 0)], (0.5, 0.5), 60)
        self.assertEqual(result.outcome, "refused")
        self.assertEqual(io.steps, [])
        self.assertEqual([frame.number for _stage, _reason, frame in io.saved], [1])
        self.assertIn("画面已保存", result.message)
        self.assertEqual(reader.calls[0][1], (0.5, 0.5))  # matched around the hint, never unhinted

    def test_a_fix_far_from_the_hint_refuses(self):
        world = World((0, 0))
        reader = FakeReader(world, bad={1: Fix(60, 0, 0.8, 30.0, 1.0, True)})
        walk, io = walker(world, reader=reader)
        self.assertEqual(walk.walk([Goal(5, 0)], (0, 0), 60).outcome, "refused")
        self.assertEqual(io.steps, [])

    def test_no_minimap_at_the_pivot_refuses(self):
        world = World((0, 0))
        walk, io = walker(world)
        original = io.observe

        def observe():
            obs = original()
            obs.frame.present = False
            return obs
        io.observe = observe
        result = walk.walk([Goal(5, 0)], (0, 0), 60)
        self.assertEqual(result.outcome, "refused")
        self.assertIn("小地图", result.message)
        self.assertEqual(io.steps, [])

    def test_a_bell_point_is_refused_up_front_unless_enabled(self):
        walk, io = walker(World((0, 0)))
        result = walk.walk([Goal(3, 0), Goal(6, 0, action="bell")], (0, 0), 60)
        self.assertEqual((result.outcome, io.observed, io.steps), ("refused", 0, []))


class WalkTests(unittest.TestCase):
    def test_already_there_arrives_without_input(self):
        walk, io = walker(World((10, 10)))
        result = walk.walk([Goal(10.5, 10.4)], (10, 10), 60)
        self.assertEqual(result.outcome, "arrived")
        self.assertEqual(io.steps, [])

    def test_walks_to_a_point_with_full_deflection_steps_and_arrives_on_a_settled_frame(self):
        world = World((100, 100), yaw=30.0, lag=0.3)
        walk, io = walker(world)
        result = walk.walk([Goal(100, 94)], (100.5, 100), 60)  # 6 u straight up the map
        self.assertTrue(result.ok, result.message)
        first = io.steps[0]
        self.assertAlmostEqual(first["angle"], move.screen_angle(0, 30.0))  # 240: up-left of the stick
        self.assertAlmostEqual(first["seconds"], move.step_seconds(6))
        self.assertLessEqual(math.dist(world.position, (100, 94)), move.ARRIVAL_U)
        # Arrival was judged on a frame captured at least SETTLE_S after the last lift (a settle wait happened).
        self.assertTrue(any(after == len(io.steps) and seconds > 0 for after, seconds in io.pauses))
        self.assertTrue(all(step["seconds"] <= move.MAX_STEP_S for step in io.steps))
        self.assertTrue(all(step["frame"].kind == "hud" for step in io.steps))

    def test_the_longest_hold_leaves_a_dispatch_margin_under_the_gesture_cap(self):
        """On the device a 1500 ms hold (= the cap) overran; 1385 and 1126 ms were confirmed. Every planned hold, and
        the deadline-based not_after, keep HOLD_MARGIN_S for the lift's dispatch latency; the bell too."""
        from android import gesture
        self.assertEqual(gesture.GESTURE_MAX_S, 1.5)  # the cap itself is unchanged
        self.assertGreaterEqual(move.HOLD_MARGIN_S, 0.2)
        self.assertLessEqual(move.MAX_STEP_S + move.HOLD_MARGIN_S, gesture.GESTURE_MAX_S + 1e-9)
        self.assertLess(move.MAX_STEP_S, 1.385 + 1e-9)  # no longer than the longest hold confirmed on the device
        self.assertEqual(move.LIFT_MARGIN_S, move.HOLD_MARGIN_S)
        self.assertLessEqual(move.RuntimeIo.BELL_S + move.HOLD_MARGIN_S, gesture.BELL_PRESS_MAX_S)
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world)
        self.assertTrue(walk.walk([Goal(0, -40)], (0, 0), 120).ok)
        self.assertEqual(max(step["seconds"] for step in io.steps), move.MAX_STEP_S)

    def test_a_bell_press_without_the_dispatch_margin_is_refused(self):
        walk, io = walker(World((0, 0), yaw=90.0), allow_bell=True)
        io.BELL_S = 4.4  # under the bell's 4.5 s cap, but not by HOLD_MARGIN_S
        result = walk.walk([Goal(0.5, 0, 1.2, action="bell")], (0, 0), 30)
        self.assertEqual(result.outcome, "refused", result.message)
        self.assertEqual(io.not_afters, [])

    def test_far_steps_do_not_wait_for_the_minimap_to_settle(self):
        world = World((0, 0), yaw=200.0, lag=0.3)
        walk, io = walker(world)
        result = walk.walk([Goal(0, -30)], (0, 0), 120)
        self.assertTrue(result.ok, result.message)
        far = [index for index, step in enumerate(io.steps) if math.dist(step["frame"].position, (0, -30))
               - move.LAG_U > move.REACH_U]
        self.assertGreaterEqual(len(far), 2)
        self.assertFalse([after for after, _seconds in io.pauses if after in far and after > 0 and after - 1 in far])
        self.assertEqual({io.steps[i]["seconds"] for i in far}, {move.MAX_STEP_S})

    def test_steps_are_replanned_with_the_camera_yaw_of_each_frame(self):
        world = World((0, 0), yaw=10.0)
        walk, io = walker(world)
        original = io.step

        def step(frame, angle, seconds, jump_at, **kw):
            ok = original(frame, angle, seconds, jump_at, **kw)
            world.yaw = (world.yaw + 40) % 360  # the camera swings while strafing (m2-rl10b)
            return ok
        io.step = step
        result = walk.walk([Goal(20, 0)], (0, 0), 120)
        self.assertTrue(result.ok, result.message)
        for number, item in enumerate(io.steps):
            yaw = (10.0 + 40 * number) % 360
            x, y = item["frame"].position
            self.assertAlmostEqual(item["angle"], move.screen_angle(move.bearing(20 - x, 0 - y), yaw), places=6)

    def test_three_steps_without_displacement_stop_as_blocked_with_the_frame_saved(self):
        world = World((0, 0), blocked=True)
        walk, io = walker(world)
        result = walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertEqual(result.outcome, "blocked")
        self.assertEqual(len(io.steps), move.STALL_STEPS)
        self.assertEqual(len(io.saved), 1)
        self.assertIs(io.saved[0][2], io.frames[-1])
        self.assertIn("画面已保存", result.message)

    def test_timeout_stops_with_the_frame_saved(self):
        world = World((0, 0), gain=0.3)  # slow, but moving: not blocked
        walk, io = walker(world)
        result = walk.walk([Goal(0, -200)], (0, 0), 5)
        self.assertEqual(result.outcome, "timeout")
        self.assertEqual(len(io.saved), 1)

    def test_route_points_are_passed_and_the_last_is_reached(self):
        world = World((0, 0), yaw=90.0)
        walk, io = walker(world)
        goals = [Goal(5, 0, 1.25), Goal(10, 0, 1.25), Goal(15, 0, 1.25), Goal(15, -5, 1.25)]
        result = walk.walk(goals, (0, 0), 120)
        self.assertTrue(result.ok, result.message)
        self.assertLessEqual(math.dist(world.position, (15, -5)), 1.25)
        passed = [text for detail, text in io.logs if detail and text.startswith("passed point")]
        self.assertEqual(passed, ["passed point 0", "passed point 1", "passed point 2"])

    def test_a_wait_point_pauses_without_input(self):
        world = World((0, 0), yaw=90.0)
        walk, io = walker(world)
        result = walk.walk([Goal(3, 0, 1.6, action="wait", params={"seconds": 0.9}), Goal(8, 0)], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertIn(0.9, [seconds for _after, seconds in io.pauses])

    def test_the_bell_is_pressed_once_on_a_settled_hud_frame_when_enabled(self):
        world = World((0, 0), yaw=90.0, lag=0.3)
        walk, io = walker(world, allow_bell=True)
        result = walk.walk([Goal(4, 0, 1.2, action="bell")], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(io.bells), 1)
        self.assertEqual(io.bells[0].kind, "hud")

    def test_leaving_the_leash_stops(self):
        world = World((0, 0), yaw=0.0, gain=3.0)  # overshoots wildly
        walk, io = walker(world, leash=(0, 0, 8))
        result = walk.walk([Goal(0, -7)], (0, 0), 60)
        # the overshoot is implausible for the step, so untrusted: after the route's final step that ends the walk as
        # the end not confirmed (move.END_UNCONFIRMED); no further step either way
        self.assertIn(result.outcome, ("leash", "lost", move.END_UNCONFIRMED))
        self.assertEqual(len(io.steps), 1)


class ScreenTests(unittest.TestCase):
    def test_another_screen_after_a_step_stops_with_that_frame_saved_and_nothing_tapped(self):
        world = World((0, 0))
        walk, io = walker(world, kinds=["hud", ("other", "另一个页面")])
        result = walk.walk([Goal(0, -20)], (0, 0), 60)
        self.assertEqual(result.outcome, "screen")
        self.assertEqual(len(io.steps), 1)
        self.assertEqual(io.saved[0][2].number, 2)
        self.assertIn("另一个页面", result.message)
        self.assertNotIn("bell", [k for k, _r in io.records])

    def test_an_unrecognised_frame_ends_the_walk_at_once_with_that_frame_saved(self):
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world, kinds=["hud", ("other", "认不出的画面"), "hud"])
        result = walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertEqual(result.outcome, "screen")
        self.assertEqual(len(io.steps), 1)
        self.assertEqual(io.observed, 2)  # no grace: the HUD coming back is never looked at
        self.assertEqual(io.saved[0][2].number, 2)

    def test_one_blank_capture_is_tried_again(self):
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world, kinds=["hud", "blank", "hud"])
        result = walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(io.saved, [])

    def test_two_blank_captures_in_a_row_stop_with_the_frame_saved(self):
        world = World((0, 0))
        walk, io = walker(world, kinds=["hud", "blank", "blank", "hud"])
        result = walk.walk([Goal(0, -20)], (0, 0), 60)
        self.assertEqual(result.outcome, "screen")
        self.assertEqual(len(io.steps), 1)
        self.assertEqual(io.saved[0][2].number, 3)

    def test_narration_that_does_not_go_stops(self):
        world = World((0, 0))
        walk, io = walker(world, kinds=["hud"] + ["narration"] * 100)
        result = walk.walk([Goal(0, -20)], (0, 0), 120)
        self.assertEqual(result.outcome, "screen")
        self.assertEqual(len(io.steps), 1)
        self.assertEqual(len(io.saved), 1)


class DeadlineTests(unittest.TestCase):
    def test_arrival_after_the_deadline_is_a_timeout(self):
        world = World((0, 0), yaw=0.0, lag=0.3)
        walk, io = walker(world)
        result = walk.walk([Goal(0, -6)], (0, 0), 1.5)  # the step plus its settle end past 1.5 s
        self.assertEqual(result.outcome, "timeout")
        self.assertEqual(len(io.saved), 1)
        self.assertIs(io.saved[0][2], io.frames[-1])

    def test_no_bell_press_after_the_deadline(self):
        world = World((0, 0), yaw=90.0)
        walk, io = walker(world, allow_bell=True)
        result = walk.walk([Goal(0.5, 0, 1.2, action="bell")], (0, 0), 0.2)  # arrived, but the time is up
        self.assertEqual(result.outcome, "timeout")
        self.assertEqual(io.bells, [])

    def test_a_final_wait_point_is_judged_again_on_its_fresh_fix(self):
        world = World((0, 0), yaw=90.0)
        walk, io = walker(world)
        original = io.pause

        def pause(seconds):  # something nudges the character during the wait
            if seconds == 0.9:
                world.position = (world.position[0] + 2.5, world.position[1])
            return original(seconds)
        io.pause = pause
        result = walk.walk([Goal(4, 0, 1.6, action="wait", params={"seconds": 0.9})], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertLessEqual(math.dist(world.position, (4, 0)), 1.6)
        self.assertEqual([seconds for _after, seconds in io.pauses].count(0.9), 1)  # the wait is not repeated


class StopTests(unittest.TestCase):
    def test_a_gesture_that_returns_false_ends_the_walk_with_nothing_further(self):
        world = World((0, 0))
        walk, io = walker(world, step_results=[True, False])
        result = walk.walk([Goal(0, -40)], (0, 0), 120)
        self.assertEqual(result.outcome, "stopped")
        self.assertEqual(len(io.steps), 2)
        self.assertEqual(io.observed, 2)  # no capture after the stopped gesture either
        self.assertEqual((io.saved, io.bells), ([], []))

    def test_a_run_stopped_after_a_step_sends_nothing_further(self):
        world = World((0, 0))
        walk, io = walker(world)
        io.stop_after_steps = 2
        result = walk.walk([Goal(0, -40)], (0, 0), 120)
        self.assertEqual(result.outcome, "stopped")
        self.assertEqual(len(io.steps), 2)
        self.assertEqual(io.saved, [])

    def test_a_bad_fix_gets_one_wider_retry_then_continues(self):
        world = World((0, 0), yaw=0.0)
        reader = FakeReader(world, bad={2: Fix(40, 40, 0.8, 0.0, 1.0, True)})  # an implausible jump
        walk, io = walker(world, reader=reader)
        result = walk.walk([Goal(0, -12)], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        searches = [radius for number, _hint, radius in reader.calls if number in (2, 3)]
        self.assertEqual(searches, [move.TRACK_SEARCH, move.WIDE_SEARCH])

    def test_two_bad_fixes_in_a_row_stop_as_lost(self):
        world = World((0, 0), yaw=0.0)
        weak = Fix(0, 0, 0.3, 0.0, 1.0, False)
        reader = FakeReader(world, bad={2: weak, 3: weak})
        walk, io = walker(world, reader=reader)
        result = walk.walk([Goal(0, -12)], (0, 0), 60)
        self.assertEqual(result.outcome, "lost")
        self.assertEqual(len(io.steps), 1)
        self.assertEqual(io.saved[0][2].number, 3)

    def test_an_untrusted_fix_after_the_final_step_ends_the_walk_unconfirmed(self):
        # the orchestrator 12-10 08:4x: after the step to the last point whose plan reached it, an untrusted fix is
        # the end point not confirmed, no further step (12-10 08:23, route 2's point 49)
        world = World((0, 0), yaw=0.0)
        weak = Fix(0, 0, 0.3, 0.0, 1.0, False)
        reader = FakeReader(world, bad={2: weak, 3: weak})
        walk, io = walker(world, reader=reader)
        result = walk.walk([Goal(0, -5)], (0, 0), 60)
        self.assertEqual(result.outcome, move.END_UNCONFIRMED)
        self.assertFalse(result.ok)
        self.assertEqual(result.transient, "")  # nothing to resume
        self.assertEqual(len(io.steps), 1)
        self.assertEqual((io.saved[0][0], io.saved[0][2].number), (f"android_move_{move.END_UNCONFIRMED}", 3))
        self.assertIn("终点位置未确认", result.message)

    def test_an_untrusted_fix_anywhere_before_the_final_step_stays_lost(self):
        weak = Fix(0, 0, 0.3, 0.0, 1.0, False)
        for goals in ([Goal(0, -5), Goal(0, -10)],  # the step's point is not the last
                      [Goal(0, -12)]):  # the step to the last point whose plan does not reach it (6.2 of 12 u)
            with self.subTest(goals=goals):
                world = World((0, 0), yaw=0.0)
                walk, io = walker(world, reader=FakeReader(world, bad={2: weak, 3: weak}))
                result = walk.walk(goals, (0, 0), 60)
                self.assertEqual(result.outcome, "lost")
                self.assertEqual(len(io.steps), 1)

    def test_an_unreadable_camera_yaw_twice_stops(self):
        world = World((0, 0))
        walk, io = walker(world, reader=FakeReader(world, heading_missing={1, 2}))
        result = walk.walk([Goal(0, -12)], (0, 0), 60)
        self.assertEqual(result.outcome, "lost")
        self.assertEqual(io.steps, [])


class ResultTests(unittest.TestCase):
    def test_a_stop_seen_right_before_arrival_reports_no_arrival(self):
        world = World((0, 0), yaw=0.0, lag=0.3)
        walk, io = walker(world)
        io.stop_after_observations = 3  # the settled frame that would report arrival
        result = walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertEqual(result.outcome, "stopped")
        self.assertFalse(result.ok)

    def test_a_successful_walk_reports_its_steps(self):
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world)
        result = walk.walk([Goal(0, -20)], (0, 0), 60)
        self.assertTrue(result.ok)
        self.assertEqual((result.attempted, result.confirmed), (len(io.steps), len(io.steps)))
        self.assertGreaterEqual(result.attempted, 3)
        written = [record for kind, record in io.records if kind == "step"]
        self.assertEqual(len(written), result.attempted)
        self.assertTrue(all(record["frame"].startswith("frame-") for record in result.steps))

    def test_a_step_that_returns_false_counts_as_attempted_not_confirmed(self):
        world = World((0, 0))
        walk, io = walker(world, step_results=[True, False])
        result = walk.walk([Goal(0, -40)], (0, 0), 120)
        self.assertEqual((result.outcome, result.attempted, result.confirmed), ("stopped", 2, 1))

    def test_a_decision_that_aged_out_is_captured_again_and_replanned(self):
        world = World((0, 0), yaw=0.0)
        clock = Clock()
        walk, io = walker(world, clock=clock, reader=FakeReader(world, slow={1}, clock=clock))
        result = walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(io.steps[0]["frame"].number, 2)  # frame 1 aged out: not sent on it

    def test_decisions_that_keep_aging_out_stop(self):
        world = World((0, 0))
        clock = Clock()
        walk, io = walker(world, clock=clock, reader=FakeReader(world, slow=set(range(1, 10)), clock=clock))
        result = walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertEqual(result.outcome, "screen")
        self.assertEqual(io.steps, [])
        # risk 546: the stop carries the fix read on its last decision frame (logged with the saved frame)
        self.assertEqual(result.transient, "stale")
        self.assertIsInstance(result.decided_fix, Fix)
        self.assertEqual(result.decided_fix, walk.pos.fixed[1])
        self.assertIs(walk.pos.fixed[0], io.saved[-1][2])
        self.assertEqual(io.details[-1]["decided_fix"], result.decided_fix.log())

    def test_a_stale_stop_without_its_frames_own_fix_carries_none(self):
        # risk 546: the remembered reading belongs to another frame: no decision fix for the resume
        world = World((0, 0))
        walk, io = walker(world)
        frame, fix = object(), Fix(0, 0, 0.9, 0.0, 1.0, True)
        walk.pos.fixed = (frame, fix)
        obs = move.Observation(object(), "hud", 0.0, "")
        with self.assertRaises(move.Halt) as caught:
            walk._stale(move.STALE_DECISIONS - 1, 1.0, obs)
        self.assertEqual(caught.exception.result.transient, "stale")
        self.assertIsNone(caught.exception.result.decided_fix)
        obs = move.Observation(frame, "hud", 0.0, "")
        with self.assertRaises(move.Halt) as caught:
            walk._stale(move.STALE_DECISIONS - 1, 1.0, obs)
        self.assertIs(caught.exception.result.decided_fix, fix)
        walk._flight = {"index": 1}  # a stale stop during a flight is a landing stop: no decision fix
        with self.assertRaises(move.Halt) as caught:
            walk._stale(move.STALE_DECISIONS - 1, 1.0, obs)
        self.assertEqual(caught.exception.result.transient, "landing")
        self.assertIsNone(caught.exception.result.decided_fix)

    def test_a_settled_fix_that_jumps_past_the_lag_is_a_bad_fix_not_arrival(self):
        world = World((0, 0), yaw=0.0)
        # step 1 (7.44 u) is read right; the settle recheck jumps 4.96 u further, twice: lost, never arrived
        jump = Fix(0, -12.4, 0.78, 0.0, 1.0, True)
        reader = FakeReader(world, bad={3: jump, 4: jump})
        walk, io = walker(world, reader=reader)
        result = walk.walk([Goal(0, -13, 1.0)], (0, 0), 60)
        self.assertEqual(result.outcome, "lost")
        self.assertEqual(len(io.steps), 1)

    def test_coordinates_outside_the_map_are_refused_before_anything(self):
        world = World((10, 10))
        for hint, goal in (((-5, 10), (10, 5)), ((10, 10), (10, 50000))):
            with self.subTest(hint=hint, goal=goal):
                walk, io = walker(world, reader=FakeReader(world, bounds=(1000, 1000)))
                result = walk.walk([Goal(*goal)], hint, 60)
                self.assertEqual((result.outcome, io.observed, io.steps), ("refused", 0, []))
                self.assertIn("地图之外", result.message)

    def test_a_first_fix_outside_the_routes_start_radius_sends_nothing(self):
        world = World((0, 0))
        walk, io = walker(world)
        result = walk.walk([Goal(10, 0), Goal(20, 0)], (0, 0), 60, start_radius=9)
        self.assertEqual(result.outcome, "refused")
        self.assertEqual(io.steps, [])
        self.assertEqual(len(io.saved), 1)
        walk, io = walker(World((0, 0), yaw=90.0))
        self.assertTrue(walk.walk([Goal(8, 0), Goal(12, 0)], (0, 0), 60, start_radius=9).ok)

    def test_walk_route_passes_the_start_radius(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        route = SimpleNamespace(map_id="starsea", points=(SimpleNamespace(x=1, y=2, radius=1.2, jump=False,
                                                                          action="", params={}),),
                                timeout=900.0, start_radius=9.0)
        with patch("android.minimap.MinimapReader"), patch.object(move.Walker, "walk") as walk:
            move.walk_route(object(), route, (1, 2))
        self.assertEqual(walk.call_args.kwargs["start_radius"], 9.0)


HUD_BLOCKS = (("hearts", 520.0, 720.0, 679.0, False), ("labels", 638.0, 676.0, 73.0, False),
              ("uid", 0.0, 90.0, 709.0, False))


PING = ("uid", 141.0, 168.0, 709.0, True)  # 46ms where c01--100-b read it


class MisreadRuleTests(unittest.TestCase):
    """A frame whose only failure is a permanent-HUD block's string (same blocks as the first frame): saved, one
    recapture with nothing sent, and the walk goes on only if that frame passes fully."""

    def walker(self, kinds, blocks=lambda n: HUD_BLOCKS):
        walk, io = walker(World((0, 0), yaw=0.0), kinds=kinds)
        io.blocks = blocks
        original = io.observe

        def observe():
            obs = original()
            obs.blocks = io.blocks(obs.frame.number)
            return obs
        io.observe = observe
        return walk, io

    def test_classify_marks_only_in_place_misreads_and_still_counts_covered_labels(self):
        misread_row = (("奇迹之旅活动人厅奇想日历无限之心", [761, 62, 284, 22]),)
        rows = [row for row in HUD_TEXT if row[0] != "奇迹之旅活动大厅奇想日历无限之心"] + list(misread_row)
        self.assertEqual(hud_with(*rows)[0], "misread")
        self.assertEqual(hud_with(*HUD_TEXT, ("23Gms", [80, 700, 40, 18]))[0], "misread")
        self.assertEqual(hud_with(*rows, ("查看", [794, 329, 55, 31]))[0], "other")  # plus text elsewhere: other


class TextRecaptureTests(unittest.TestCase):
    """Orchestrator 12-06 19:4x: a deciding frame whose only reasons to stop are of the text class (text beyond the
    HUD, the tracker reading as changed, the name-only evidence gone, a new HUD block, a misread) is never decided on:
    one re-capture, the whole verdict again; a second text-class stop stops with both frames saved. Structural reasons
    stop at once."""
    OUTSIDE = ("other", "大世界以外的文字（可能是提示、横幅、任务或交互按钮）", (("点高", [740, 150, 30, 16]),))

    def steps_records(self, io):
        return [record for kind, record in io.records if kind == "step"]

    def test_one_tracker_flicker_is_captured_again(self):
        walk, io = walker(World((0, 0), yaw=0.0))
        io.regions = lambda n: TRACKER if n != 2 else ("登上鸣鸣列车", "任务开始")
        self.assertTrue(walk.walk([Goal(0, -12)], (0, 0), 60).ok)
        self.assertIn(["tracker"], [record["recaptures"] for record in self.steps_records(io)])

    def test_a_structural_reason_stops_at_once(self):
        for kind in (("other", "画面上有弹窗"), ("other", move.GLYPH_REASON)):
            with self.subTest(kind=kind):
                walk, io = walker(World((0, 0), yaw=0.0), kinds=["hud", kind, "hud"])
                result = walk.walk([Goal(0, -20)], (0, 0), 60)
                self.assertEqual((result.outcome, io.observed), ("screen", 2))
                self.assertEqual([s[0] for s in io.saved], ["android_move_screen"])
        walk2, io2 = walker(World((0, 0), yaw=0.0), kinds=["hud", "hud"])
        io2.regions = lambda n: TRACKER
        self.assertTrue(walk2.walk([Goal(0, -12)], (0, 0), 60).ok)

    def test_classify_marks_the_text_class_and_its_rows_never_the_uid_corner(self):
        from android.actions import Screen

        def verdict(*rows):
            return move.classify_text(Screen("hud", {"duck": [30, 18, 54, 54]}),
                                 lambda node, override=None: Ocr([Row(*row) for row in rows]))
        v = verdict(*HUD_TEXT, ("点高", [740, 150, 30, 16]))
        self.assertEqual((v.kind, v.text), ("other", (("点高", [740, 150, 30, 16]),)))
        v = verdict(*HUD_TEXT, ("▼", [740, 560, 16, 16]))  # a tap marker: structural
        self.assertEqual(v.kind, "other")
        self.assertIsNone(v.text)
        self.assertEqual(verdict(*HUD_TEXT).text, None)  # a clean HUD: not of the class
        self.assertEqual(move.shown_rows((("123456789", [10, 700, 90, 18]), ("点高", [740, 150, 30, 16]))),
                         (("点高", [740, 150, 30, 16]),))


class NewScreenRuleWalkTests(unittest.TestCase):
    """The 2026-12-07 rule in the walker (the maintainer: "采用"): a transition (the HUD not fully exposed) is waited
    through up to HUD_WAIT_S from its first frame in a row, never decided on; the old rule's verdict goes into every
    step record; a bell press needs the bell itself exposed."""
    HIDDEN = (move.TRANSITION, move.HUD_HIDDEN + "（jump）")

    def test_a_short_transition_is_waited_through_without_input(self):
        walk, io = walker(World((0, 0), yaw=0.0), kinds=["hud", self.HIDDEN, self.HIDDEN, "hud"])
        result = walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        hidden = [frame.number for frame in io.frames if frame.kind == move.TRANSITION]
        self.assertTrue(hidden)
        self.assertFalse(any(step["frame"].number in hidden for step in io.steps))

    def test_a_transition_at_the_start_waits_then_refuses(self):
        walk, io = walker(World((0, 0), yaw=0.0), kinds=[self.HIDDEN] * 40)
        result = walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertEqual((result.outcome, io.steps), ("refused", []))
        self.assertIn("界面没有完整露出", result.message)

    def test_a_long_transition_after_a_step_stops(self):
        walk, io = walker(World((0, 0), yaw=0.0), kinds=["hud", "hud"] + [self.HIDDEN] * 40)
        result = walk.walk([Goal(0, -30)], (0, 0), 60)
        self.assertEqual(result.outcome, "screen")
        self.assertTrue(result.message.startswith(move.HUD_WAIT_STOP), result.message)
        self.assertEqual(len(io.steps), 2)  # decided on the two exposed frames only
        waited = io.clock() - io.started[io.frames[2].number]
        self.assertGreaterEqual(waited, move.HUD_WAIT_S)

    def test_a_run_without_a_glyph_reference_reads_three_frames_first(self):
        from types import SimpleNamespace
        walk, io = walker(World((0, 0), yaw=0.0))
        io.rt = SimpleNamespace(log=lambda *a, **k: None)  # no reference yet; the fake frames have no pixels
        result = walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertEqual((result.outcome, io.steps, io.observed), ("refused", [], move.START_FRAMES))
        self.assertTrue(result.message.startswith(move.START_NOT_EXACT))

    def test_every_step_record_carries_the_old_rule(self):
        walk, io = walker(World((0, 0), yaw=0.0))
        original = io.observe

        def observe():
            obs = original()
            obs.shadow = {"kind": "narration", "reason": "", "accept": False}
            obs.world = (("暖暖", [609, 506, 59, 31]),)
            return obs
        io.observe = observe
        self.assertTrue(walk.walk([Goal(0, -6)], (0, 0), 60).ok)
        records = [record for kind, record in io.records if kind == "step"]
        self.assertTrue(records)
        self.assertTrue(all(record["old"]["kind"] == "narration" and record["world"] for record in records))

    def test_a_bell_press_needs_the_bell_exposed(self):
        for hidden, pressed in (((), True), (("bell",), False)):
            walk, io = walker(World((0, 0), yaw=90.0), allow_bell=True)
            original = io.observe

            def observe(original=original, hidden=hidden):
                obs = original()
                obs.frame.hidden = hidden
                return obs
            io.observe = observe
            result = walk.walk([Goal(0.5, 0, 1.2, action="bell")], (0, 0), 30)
            with self.subTest(hidden=hidden):
                self.assertEqual(bool(io.bells), pressed, result.message)
                if not pressed:
                    self.assertIn("铃铛按钮没有完整露出", result.message)


class JumpModeTests(unittest.TestCase):
    """upstream's jump_mode (3.0 jump cushions): the phone hops once; a walk that would glide is refused."""

    def test_route_goals_keep_the_jump_mode_and_route_3_glides_at_its_jumps(self):
        from navigation.models import load_route
        route = load_route(ROOT / "resource", "xinghai_crystal_3")
        goals = move.route_goals(route)
        self.assertEqual([g.jump_mode for g in goals if g.jump], ["float"] * 5)
        self.assertEqual({g.jump_mode for g in goals if not g.jump}, {""})
        self.assertIn((1444.2, 1079.2, 0.85), [(g.x, g.y, g.radius) for g in goals])  # upstream ed0bb0b2

    def test_a_float_point_refuses_before_any_input_when_jumps_are_on(self):
        for allow_jump, outcome in ((True, "refused"), (False, None)):
            walk, io = walker(World((0, 0), yaw=0.0), allow_jump=allow_jump)
            result = walk.walk([Goal(0, -3, jump=True, jump_mode="float"), Goal(0, -6)], (0, 0), 60)
            with self.subTest(allow_jump=allow_jump):
                if outcome:
                    self.assertEqual((result.outcome, io.steps, io.observed), (outcome, [], 0))
                else:
                    self.assertTrue(result.ok)
                    self.assertTrue(all(step["jump_at"] is None for step in io.steps))
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True)
        self.assertTrue(walk.walk([Goal(0, -3, jump=True, jump_mode="single"), Goal(0, -6)], (0, 0), 60).ok)
        self.assertEqual(io.steps[0]["jump_at"], move.JUMP_AT_S)  # the single hop goes out (round 1, finding 8)


class CarriedLagTests(unittest.TestCase):
    """Risk 500 (device 12-10 00:02, route 2 steps 0-1): a step's origin fix taken on an unsettled minimap may hide part
    of that step; the next step's plausibility bound carries it (MATCH_SPREAD_U)."""

    def two_steps(self, first, settled_first, extra_after_second=0.0):
        """Step 0 moves ``first`` x the model; its fix lags (half its travel) unless ``settled_first``; step 1 moves
        1.24 x the model plus ``extra_after_second`` u along x; later steps plain."""
        world = World((0, 0), yaw=90.0)
        walk, io = walker(world)
        original = io.step

        def step(frame, angle, seconds, jump_at, **kw):
            n = len(io.steps)
            world.gain = first if n == 0 else (1.24 if n == 1 else 1.0)
            world.lag = 0.5 if n == 0 and not settled_first else 0.0
            if n == 0 and settled_first:
                io.delay_next = move.SETTLE_S
            ok = original(frame, angle, seconds, jump_at, **kw)
            if n == 1 and extra_after_second:
                x, y = world.position
                world.position = (x + extra_after_second, y)
            return ok
        io.step = step
        return walk.walk([Goal(7.0, 0, 1.25), Goal(7.0, 20)], (0, 0), 60), io

    def test_the_lagging_fix_then_the_jump_of_12_10_is_believed(self):
        result, io = self.two_steps(1.24, settled_first=False)
        self.assertTrue(result.ok, result.message)
        moved = [r["moved"] for kind, r in io.records if kind == "moved"]
        self.assertLess(moved[0], 4.5)  # step 0 showed about half of its 7.7 u
        self.assertGreater(moved[1], move.plausible_distance(io.steps[1]["seconds"]))  # over the old bound

    def test_a_settled_short_step_carries_nothing(self):
        # step 0 settles at 2.5 u (blocked part of the way): its fix is final; a 5 u jump on top of step 1 stays a
        # misfix
        result, io = self.two_steps(0.4, settled_first=True, extra_after_second=5.0)
        self.assertEqual(result.outcome, "lost", result.message)

    def test_the_bound_with_and_without_a_carry(self):
        walk, _io = walker(World((0, 0)))
        walk.pos.position = (0.0, 0.0)
        fix = SimpleFix(8.0, 0.0)
        self.assertFalse(walk.pos.plausible(fix, (0.0, 0.0), 0.805, None))
        self.assertFalse(walk.pos.plausible(fix, (0.0, 0.0), 0.805, None, None, 2.0))  # under PLAUSIBLE_SLACK_U: no change
        self.assertTrue(walk.pos.plausible(fix, (0.0, 0.0), 0.805, None, None, 4.28))


class SimpleFix:
    def __init__(self, x, y, reliable=True):
        self.x, self.y, self.reliable = x, y, reliable


class PromptWalkTests(unittest.TestCase):
    """The walk on "hud_prompt" frames: starts and goes on, logs the class per step, sends nothing near a prompt."""

    def test_a_prompt_neither_stops_the_walk_nor_is_tapped_and_each_step_logs_it(self):
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world, kinds=["hud_prompt", "hud_prompt", "hud", "hud_prompt"])
        result = walk.walk([Goal(0, -12)], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        steps = [record for kind, record in io.records if kind == "step"]
        self.assertEqual(steps[0]["screen"], "hud_prompt")
        self.assertEqual(steps[0]["prompts"], [list(PROMPT_EXTENT)])
        self.assertTrue(all("screen" in record for record in steps))
        self.assertEqual(io.saved, [])
        self.assertEqual(io.bells, [])
        self.assertTrue(any("hud_prompt" in text for detail, text in io.logs if detail))

    def test_a_prompt_next_to_a_control_the_step_uses_stops_with_the_frame_saved(self):
        for name, extent, goal, options in (
                ("over the jump button, the step jumps", (900, 500, 1010, 560), Goal(0, -5, jump=True),
                 {"allow_jump": True}),
                ("on the joystick ring (a transition: never decided on)", (250, 540, 300, 600), Goal(0, -12), {})):
            with self.subTest(name):
                walk, io = walker(World((0, 0), yaw=0.0), kinds=["hud_prompt"], **options)
                io.prompts = lambda n, extent=extent: (extent,)
                result = walk.walk([goal], (0, 0), 60)
                if "joystick" in name:
                    self.assertEqual((result.outcome, io.steps), ("refused", []))
                    continue
                self.assertEqual((result.outcome, io.steps), ("screen", []))
                self.assertEqual(io.saved[0][2].number, 1)
                self.assertIn("按键", result.message)

    def test_a_prompt_over_the_jump_button_while_the_step_does_not_jump_moves(self):
        walk, io = walker(World((0, 0), yaw=0.0), kinds=["hud_prompt"])
        io.prompts = lambda n: ((900, 500, 1010, 560),)
        result = walk.walk([Goal(0, -5)], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(all(step["jump_at"] is None for step in io.steps))


class SilentPassTests(unittest.TestCase):
    """Risk 545: a pass that read none of the label row (PASS_SILENT) is read again on fresh captures, nothing sent;
    only PASS_SILENT_READS silent passes in a row stop (12-10 18:25, route 3 after its last step)."""
    SILENT = ("other", move.PASS_SILENT)

    def run_walk(self, kinds, goals=((0, -10),)):
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world, kinds=kinds)
        result = walk.walk([Goal(*g) for g in goals], (0, 0), 120)
        return result, io, walk

    def silent_frames(self, io):
        return [n for n, kind in io.kinds_seen.items() if kind == "other"]

    def test_two_silent_passes_mid_walk_are_read_again_and_the_walk_goes_on(self):
        result, io, walk = self.run_walk(["hud", self.SILENT, self.SILENT])
        self.assertTrue(result.ok, result.message)
        silent = self.silent_frames(io)
        self.assertEqual(silent, [2, 3])
        self.assertFalse(any(step["frame"].number in silent for step in io.steps))  # nothing decided on them
        self.assertEqual([stage for stage, _r, _f in io.saved if stage == "android_move_silent"], ["android_move_silent"] * 2)
        self.assertEqual([seconds for _n, seconds in io.pauses].count(move.PASS_REREAD_S), 2)
        self.assertEqual(walk.silent_passes, [{"step": 1, "reads": 2, "resolved": True}])
        steps = [record for kind, record in io.records if kind == "step"]
        self.assertEqual(steps[1]["recaptures"], ["silent", "silent"])  # the step after them says so
        self.assertEqual(steps[0]["recaptures"], [])

    def test_three_silent_passes_in_a_row_stop_as_before(self):
        result, io, walk = self.run_walk(["hud", self.SILENT, self.SILENT, self.SILENT])
        self.assertEqual(result.outcome, "screen")
        self.assertIn(move.PASS_SILENT, result.message)
        self.assertEqual(len(io.steps), 1)  # only the first frame's step
        self.assertEqual(walk.silent_passes, [{"step": 1, "reads": 3, "resolved": False}])
        self.assertEqual(io.details[-1].get("silent"), 3)  # the stop's own save names the row

    def test_another_frame_ends_the_row_a_blank_does_not(self):
        transition = (move.TRANSITION, move.HUD_ROW_UNREAD)
        result, io, walk = self.run_walk(["hud", self.SILENT, self.SILENT, transition, self.SILENT, self.SILENT])
        self.assertTrue(result.ok, result.message)
        self.assertEqual([entry["reads"] for entry in walk.silent_passes], [2, 2])
        result, io, walk = self.run_walk(["hud", self.SILENT, "blank", self.SILENT, self.SILENT])
        self.assertEqual(result.outcome, "screen")
        self.assertIn(move.PASS_SILENT, result.message)

    def test_the_start_reads_a_silent_pass_again(self):
        result, io, walk = self.run_walk([self.SILENT, self.SILENT])
        self.assertTrue(result.ok, result.message)
        self.assertNotIn(1, [step["frame"].number for step in io.steps])
        self.assertNotIn(2, [step["frame"].number for step in io.steps])
        result, io, walk = self.run_walk([self.SILENT] * 3)
        self.assertEqual((result.outcome, io.steps), ("refused", []))

    def test_the_rule_itself_is_unchanged(self):
        self.assertEqual((move.PASS_LABELS, move.PASS_SILENT_READS, move.PASS_REREAD_S), (1, 3, 0.8))


if __name__ == "__main__":
    unittest.main()
