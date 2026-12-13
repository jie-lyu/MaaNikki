"""Android movement backend (android.move) offline: the float's plan: half pushes, the camera before a float, no turn on a float, ground and water floats, short ground landings.
python/python.exe -B scripts/test_android_move_float_plan.py.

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
from unittest.mock import patch
from dataclasses import replace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))  # android_test_support (the embedded Python has no script dir)
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

from android import move  # noqa: E402
from android.minimap import Fix  # noqa: E402
from android.move import Goal, Observation  # noqa: E402
from android_test_support.walk import Clock, FakeReader, Frame, World, walker  # noqa: E402 (the simulator)
from android_test_support.move_hud import (  # noqa: E402,F401  (setUpModule: the module fixture)
    setUpModule)


class HalfPushTests(unittest.TestCase):
    """A segment too short for the shortest full float, inside HALF_PUSH_RANGE, is a half push (provisional rule,
    12-07 23:1x): hold 2.0 s, the magnitude interpolated between the measured points, at the ring; else refused."""

    def test_the_interpolation(self):
        self.assertEqual(move.half_push_magnitude(2.96), 0.37)  # below the lowest point: its magnitude
        self.assertEqual(move.half_push_magnitude(3.28), 0.37)
        self.assertEqual(move.half_push_magnitude(4.85), 0.52)
        self.assertAlmostEqual(move.half_push_magnitude(3.34), 0.376, places=3)  # route 2's short segment
        self.assertAlmostEqual(move.half_push_magnitude(4.62), 0.498, places=3)  # route 3's
        self.assertIsNone(move.half_push_magnitude(2.95))
        self.assertIsNone(move.half_push_magnitude(6.31))
        for magnitude in (0.37, 0.4, 0.45, 0.5, 0.6):
            self.assertAlmostEqual(move.half_push_magnitude(move.half_push_distance(magnitude)), magnitude, places=3)

    def test_float_push_picks_full_half_or_refuses(self):
        self.assertEqual(move.float_push(8.0, 1.2)[:2], (move.float_hold(8.0, 1.2)[0], 1.0))
        hold, magnitude, predicted, why = move.float_push(3.34, 1.15)  # route 2's point 31
        self.assertEqual((hold, why), (2.0, None))
        self.assertAlmostEqual(predicted, 3.34, delta=0.01)
        self.assertAlmostEqual(magnitude, 0.376, places=3)
        hold, magnitude, predicted, why = move.float_push(2.5, 1.15)
        self.assertIsNone(hold)
        self.assertIn("推一半的漂浮只用在 2.96–6.3 单位", why)
        hold, _m, _p, why = move.float_push(9.5, 1.25)  # route 2's point 12: inside the 3.0 s screen-up bound
        self.assertEqual((hold, why), (2.07, None))
        hold, _m, _p, why = move.float_push(14.5, 1.25)  # too long stays refused
        self.assertIsNone(hold)
        self.assertNotIn("推一半", why)

    def test_routes_2_and_3_plan_with_3_s_and_the_half_push(self):
        from unittest.mock import patch
        from android import crystal_markers as cm
        routes = dict(cm.load_routes(ROOT / "resource"))
        self.assertEqual(move.FLOAT_MAX_HOLD_S, 3.0)  # the orchestrator's decision 1 (12-08)
        planned = {n for n, r in routes.items() if move.float_plan(move.route_goals(r)) is None}
        # 5 and 6 with the steps along first (advance_fits, 12-10); 1 with its ground float 36 -> 37 (GROUND_FLOATS)
        self.assertEqual(planned, {1, 2, 3, 5, 6})
        with patch.object(move, "FLOAT_MAX_HOLD_S", 2.0):
            # 2.0 s: only route 2, whose 11 -> 12 (9.50 u) is 0.31 u over 2.0 s's 9.19 (advance_fits)
            self.assertEqual({n for n, r in routes.items() if move.float_plan(move.route_goals(r)) is None}, {2})

    def test_a_short_float_is_flown_as_a_half_push_and_landed(self):
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world, allow_jump=True, allow_float=True)
        result = walk.walk([Goal(0, -1), Goal(0, -5.0, 1.15, jump=True, jump_mode="float")], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(io.floats), 1)
        self.assertEqual(io.floats[0]["seconds"], 2.0)
        self.assertLess(io.floats[0]["magnitude"], 1.0)
        record = next(r for k, r in io.records if k == "step" and r.get("float"))
        self.assertEqual((record["magnitude"], record["reach"]), (io.floats[0]["magnitude"], 1.0))


class FloatCameraTests(unittest.TestCase):
    """A float goes screen-up (decision 1, 2026-12-07 22:4x): a float more than FLOAT_CONE_DEG from straight up gets a
    camera drag first (its path on the row clear of text, the prompt column and the HUD's text), the yaw confirmed on
    a fresh frame CAMERA_SETTLE_S after the lift, at most CAMERA_ATTEMPTS drags, else a stop before the float."""

    ROUTE = [Goal(0, -1), Goal(0, -8, 1.25, jump=True, jump_mode="float")]  # the float goes north (~7 u, 2.0 s cap)

    def walk(self, yaw, goals=None, timeout=60, **world_options):
        world = World((0, 0), yaw=yaw)
        for name, value in world_options.items():
            setattr(world, name, value)
        walk, io = walker(world, allow_jump=True, allow_float=True)
        result = walk.walk(goals or self.ROUTE, (0, 0), timeout)
        return result, io, world, [r for kind, r in io.records if kind == "step"]

    def test_the_helpers(self):
        self.assertEqual((move.signed_turn(350, 10), move.signed_turn(10, 350), move.signed_turn(0, 180)), (20, -20, 180))
        self.assertAlmostEqual(move.camera_off(0, 0), 0)
        self.assertAlmostEqual(move.camera_off(90, 0), 90)
        begin, end, px = move.camera_plan(30)
        self.assertEqual((px, begin[1], end[1]), (round(30 * move.CAMERA_PX_PER_DEG * move.CAMERA_DRAG_SIGN), 230, 230))
        self.assertEqual(abs(move.camera_plan(170)[2]), move.CAMERA_DRAG_MAX_PX)  # capped: the second drag finishes
        self.assertIsNone(move.camera_plan(1))
        self.assertAlmostEqual(move.camera_ratio(-160, 0, 40), -4.0)
        self.assertIsNone(move.camera_ratio(-160, 0, 3))  # too small a turn to tell
        self.assertIsNone(move.camera_ratio(-160, 0, 170))  # under CAMERA_RATIO_RANGE

    def test_a_hold_over_two_seconds_only_screen_up(self):
        # the orchestrator 12-08 19:1x (lead 42): the 3.0 s bound holds for screen-up floats only; with the alignment
        # skipped, a 12 u float (2.64 s) decided 60 deg off up is refused before anything is sent, a 7 u one (1.5 s) flies
        from unittest.mock import patch
        far = [Goal(0, -1), Goal(0, -13, 1.25, jump=True, jump_mode="float")]
        with patch.object(move, "FLOAT_MAX_HOLD_S", 3.0), patch.object(move.Walker, "_camera_align", lambda *a: None):
            result, io, world, records = self.walk(60.0, goals=far)
            self.assertFalse(result.ok)
            self.assertIn("只朝屏幕正上方", result.message)
            self.assertEqual(io.floats, [])
            result, io, world, records = self.walk(60.0)
            self.assertTrue(result.ok, result.message)
            self.assertEqual(len(io.floats), 1)
            result, io, world, records = self.walk(20.0, goals=far)
            self.assertTrue(result.ok, result.message)
            self.assertGreater(io.floats[0]["seconds"], move.FLOAT_ANY_DIRECTION_HOLD_S)

    def test_a_float_already_up_sends_no_camera_drag(self):
        result, io, world, records = self.walk(20.0)  # the float 20 deg from up: inside the cone
        self.assertTrue(result.ok, result.message)
        self.assertEqual(getattr(io, "cameras", []), [])
        self.assertEqual(len(io.floats), 1)

    def test_a_sideways_float_turns_the_camera_first_and_floats_up(self):
        for yaw in (90.0, 270.0, 150.0):
            with self.subTest(yaw=yaw):
                result, io, world, records = self.walk(yaw)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(len(io.cameras), 1)
                camera = next(r for r in records if r.get("camera"))
                self.assertEqual((camera["attempt"], camera["confirmed"], camera["hold"]), (1, True, move.CAMERA_HOLD_S))
                self.assertLess(camera["step"], next(r for r in records if r.get("float"))["step"])
                self.assertLessEqual(move.turn_angle(io.floats[0]["angle"], 270), move.FLOAT_CONE_DEG)
                self.assertEqual(len(io.floats), 1)
                after = io.floats[0]["frame"]
                self.assertGreater(after.number, io.cameras[0]["frame"].number)
                # the first frame after the drag is captured CAMERA_SETTLE_S after its lift
                self.assertGreaterEqual(io.started[io.cameras[0]["frame"].number + 1] - io.cameras[0]["lift"],
                                        move.CAMERA_SETTLE_S - 1e-9)

    def test_a_drag_short_of_its_turn_takes_a_second_from_the_turn_it_showed(self):
        result, io, world, records = self.walk(90.0, camera_ratio=5.0)  # 3.2 px/deg assumed, 5 true: 58 of 90 deg
        self.assertTrue(result.ok, result.message)
        cameras = [r for r in records if r.get("camera")]
        self.assertEqual([r["attempt"] for r in cameras], [1, 2])
        self.assertAlmostEqual(abs(cameras[1]["ratio"]), 5.0, places=1)
        self.assertLessEqual(move.turn_angle(io.floats[0]["angle"], 270), move.FLOAT_CONE_DEG)

    def test_a_drag_that_turns_the_other_way_is_corrected_by_the_second(self):
        result, io, world, records = self.walk(300.0, camera_sign=-move.CAMERA_DRAG_SIGN)  # 60 deg needed
        self.assertTrue(result.ok, result.message)
        cameras = [r for r in records if r.get("camera")]
        self.assertEqual(len(cameras), 2)
        self.assertLess(cameras[0]["px"] * cameras[1]["px"], 0)  # the second the other way
        self.assertEqual(len(io.floats), 1)

    def test_a_camera_that_does_not_turn_stops_before_any_float(self):
        result, io, world, records = self.walk(90.0, camera_ratio=0)
        self.assertEqual(result.outcome, "refused")
        self.assertIn("转了 2 次镜头", result.message)
        self.assertEqual(len(io.cameras), move.CAMERA_ATTEMPTS)
        self.assertEqual(io.floats, [])
        # a reading from before a drag never pairs with one after it (CAMERA_STEADY_DEG): two after each drag
        self.assertGreaterEqual(io.cameras[1]["frame"].number - io.cameras[0]["frame"].number, 2)

    def drifting(self, yaw, turning, after_drag=0, step=20.0):
        """A sideways float whose camera keeps turning by itself (``step`` deg per reading) on the first ``turning``
        minimap readings after the alignment step, and on ``after_drag`` readings after the first drag."""
        world = World((0, 0), yaw=yaw)
        reader = FakeReader(world)
        walk, io = walker(world, reader=reader, allow_jump=True, allow_float=True)
        fix, left = reader.fix, {"before": turning, "after": after_drag}

        def turning_fix(frame, hint, radius):
            phase = "after" if getattr(io, "cameras", None) else "before" if io.steps else None
            if phase and left[phase] > 0:
                left[phase] -= 1
                world.yaw = (world.yaw + step) % 360
            return fix(frame, hint, radius)
        reader.fix = turning_fix
        result = walk.walk(self.ROUTE, (0, 0), 60)
        return result, io, [r for kind, r in io.records if kind == "step"], \
            [text for detail, text in io.logs if detail and "no drag before it holds" in text]

    def test_no_drag_while_the_yaw_turns_by_itself(self):
        # 12-10 07:05 (route 2 before the float at point 20): the yaw turned by itself after a sideways step; the
        # first drag, planned from a turning yaw, showed twice its turn and the float stopped 56 deg off
        result, io, records, waits = self.drifting(90.0, turning=3)
        self.assertTrue(result.ok, result.message)
        cameras = [r for r in records if r.get("camera")]
        self.assertEqual(len(cameras), 1)
        self.assertEqual(cameras[0]["heading"], 150.0)  # planned once the yaw held (90 + 3 x 20)
        self.assertGreaterEqual(len(waits), 1)
        self.assertLessEqual(move.turn_angle(io.floats[0]["angle"], 270), move.FLOAT_CONE_DEG)

    def test_a_yaw_that_never_holds_stops_before_any_drag(self):
        result, io, records, waits = self.drifting(90.0, turning=100)
        self.assertEqual((result.outcome, result.message.startswith(move.CAMERA_TURNING_STOP)), ("refused", True))
        self.assertEqual((getattr(io, "cameras", []), io.floats), ([], []))
        self.assertEqual(len(waits), move.CAMERA_STEADY_FRAMES)  # then the stop on the next

    def test_a_small_wobble_is_steady(self):
        result, io, records, waits = self.drifting(90.0, turning=100, step=move.CAMERA_STEADY_DEG - 0.5)
        self.assertTrue(result.ok, result.message)
        self.assertLessEqual(len(waits), 1)  # at most the first reading since the gesture

    def test_the_drag_is_confirmed_on_a_yaw_that_holds(self):
        result, io, records, waits = self.drifting(90.0, turning=0, after_drag=2, step=10.0)  # ends inside the cone
        self.assertTrue(result.ok, result.message)
        cameras = [r for r in records if r.get("camera")]
        self.assertEqual(len(cameras), 1)
        self.assertGreaterEqual(len(waits), 2)  # the yaw read twice the same after the drag before the float
        self.assertGreater(io.floats[0]["frame"].number, io.cameras[0]["frame"].number + 2)
        self.assertLessEqual(move.turn_angle(io.floats[0]["angle"], 270), move.FLOAT_CONE_DEG)

    def weak_cone(self, yaw, weak, wrong=0.0):
        """A float route whose first ``weak`` minimap readings after the alignment step come from the cone finder's
        fallback (strength ~1e11), their yaw ``wrong`` degrees off the true one (12-10 07:05 and 07:30: ~59)."""
        from dataclasses import replace as _replace
        world = World((0, 0), yaw=yaw)
        reader = FakeReader(world)
        walk, io = walker(world, reader=reader, allow_jump=True, allow_float=True)
        fix, left = reader.fix, [weak]

        def weak_fix(frame, hint, radius):
            reading = fix(frame, hint, radius)
            if io.steps and left[0] > 0:
                left[0] -= 1
                return _replace(reading, heading=(reading.heading - wrong) % 360, heading_strength=5.0e11)
            return reading
        reader.fix = weak_fix
        result = walk.walk(self.ROUTE, (0, 0), 60)
        return result, io, [r for kind, r in io.records if kind == "step"], \
            [text for detail, text in io.logs if detail and "(weak cone reading)" in text]

    def test_a_weak_cone_reading_is_never_dragged_or_floated_on(self):
        # 12-10 07:30 (route 2, point 20): the yaw read 23.8 from the fallback where it was ~82; the drag planned on
        # it turned the camera 55 deg the wrong way
        for yaw in (90.0, 0.0):  # a drag needed / the float already screen-up
            with self.subTest(yaw=yaw):
                result, io, records, weak = self.weak_cone(yaw, 2, wrong=59.0)
                self.assertTrue(result.ok, result.message)
                self.assertGreaterEqual(len(weak), 1)  # (a settle frame may take one)
                self.assertLessEqual(move.turn_angle(io.floats[0]["angle"], 270), move.FLOAT_CONE_DEG)
                self.assertEqual(len([r for r in records if r.get("camera")]), 1 if yaw else 0)
        result, io, records, weak = self.weak_cone(0.0, 100)
        self.assertEqual((result.outcome, result.message.startswith(move.CAMERA_TURNING_STOP)), ("refused", True))
        self.assertEqual((getattr(io, "cameras", []), io.floats), ([], []))
        self.assertEqual(move.HEADING_WEAK_STRENGTH, 1e7)  # between 1e4 (3498 readings on 12-10) and 1e11 (8)

    def weak_spot(self, yaw, wrong=59.0, size=0.3, goals=None, after=None):
        """Readings weak (strength ~5e11, ``wrong`` deg off) within ``size`` u of where the first weak one was read
        after the first step, strong elsewhere (risk 526: route 2's point 20 on 12-10 read weak at one stand only)."""
        from dataclasses import replace as _replace
        world = World((0, 0), yaw=yaw)
        reader = FakeReader(world)
        walk, io = walker(world, reader=reader, allow_jump=True, allow_float=True)
        fix, spot = reader.fix, []

        def weak_fix(frame, hint, radius):
            reading = fix(frame, hint, radius)
            if not io.steps or io.floats or (after is not None and not after(io)):
                return reading
            if not spot:
                spot.append((reading.x, reading.y))
            if math.hypot(reading.x - spot[0][0], reading.y - spot[0][1]) < size:
                return _replace(reading, heading=(reading.heading - wrong) % 360, heading_strength=5.0e11)
            return reading
        reader.fix = weak_fix
        result = walk.walk(goals or self.ROUTE, (0, 0), 60)
        return result, io, [r for kind, r in io.records if kind == "step"]

    def test_a_weak_spot_is_left_by_a_short_step_steered_by_the_last_yaw(self):
        # risk 526: the weak reading belongs to the spot; one short step along the float line, steered by the yaw the
        # screen-up step before it was decided on, then two steady strong readings, then the float
        result, io, records = self.weak_spot(0.0)
        self.assertTrue(result.ok, result.message)
        nudges = [r for r in records if r.get("aim") == "weak"]
        self.assertEqual(len(nudges), 1)
        before = records[records.index(nudges[0]) - 1]
        self.assertEqual(nudges[0]["heading"], before["heading"])  # the carried yaw, not the weak reading
        self.assertAlmostEqual(nudges[0]["read"], (before["heading"] - 59.0) % 360, delta=1.0)
        self.assertAlmostEqual(nudges[0]["seconds"], move.align_seconds())
        self.assertLessEqual(move.turn_angle(nudges[0]["bearing"], 0.0), 5.0)  # along the float line (north)
        self.assertEqual(len(io.floats), 1)
        self.assertEqual(getattr(io, "cameras", []), [])
        self.assertLessEqual(move.turn_angle(io.floats[0]["angle"], 270), move.FLOAT_CONE_DEG)

    def test_no_short_step_after_a_sideways_push_or_a_weak_step(self):
        # the step before pushed 90 deg off screen-up (the camera may have turned by itself): nothing carried
        result, io, records = self.weak_spot(90.0, size=50.0)
        self.assertEqual((result.outcome, result.message.startswith(move.CAMERA_TURNING_STOP)), ("refused", True))
        self.assertEqual([r for r in records if r.get("aim") == "weak"], [])
        self.assertEqual((getattr(io, "cameras", []), io.floats), ([], []))

    def test_no_short_step_after_a_camera_drag_or_a_step_decided_weak(self):
        # a step north onto the take-off point, then a float 45 deg off: the drag goes out on strong readings and the
        # spot reads weak after it: the yaw the step was decided on no longer stands for the camera
        goals = [Goal(0, -3, 0.5), Goal(4, -7, 1.25, jump=True, jump_mode="float")]
        result, io, records = self.weak_spot(0.0, goals=goals, size=50.0, after=lambda io: getattr(io, "cameras", []))
        self.assertEqual(len(io.cameras), 1)
        self.assertEqual((result.outcome, result.message.startswith(move.CAMERA_TURNING_STOP)), ("refused", True))
        self.assertEqual([r for r in records if r.get("aim") == "weak"], [])
        # the step onto the take-off point itself decided on a weak reading: nothing to carry either
        goals = [Goal(0, -2, 0.3), Goal(0, -4, 0.5), Goal(0, -11, 1.25, jump=True, jump_mode="float")]
        result, io, records = self.weak_spot(0.0, wrong=0.0, goals=goals, size=50.0)
        self.assertGreaterEqual(len([r for r in records if not r.get("camera")]), 2)
        self.assertEqual((result.outcome, result.message.startswith(move.CAMERA_TURNING_STOP)), ("refused", True))
        self.assertEqual([r for r in records if r.get("aim") == "weak"], [])

    def test_no_short_step_while_a_strong_yaw_turns(self):
        # only the weak reading moves the walker off the spot: a strong yaw still turning waits (and stops) as before
        result, io, records, waits = self.drifting(0.0, turning=100, step=40.0)
        self.assertEqual((result.outcome, result.message.startswith(move.CAMERA_TURNING_STOP)), ("refused", True))
        self.assertEqual([r for r in records if r.get("aim") == "weak"], [])
        self.assertGreater(len(waits), move.WEAK_NUDGE_AFTER)

    def test_at_most_two_short_steps_then_the_stop(self):
        result, io, records = self.weak_spot(0.0, size=50.0)
        self.assertEqual((result.outcome, result.message.startswith(move.CAMERA_TURNING_STOP)), ("refused", True))
        self.assertEqual(len([r for r in records if r.get("aim") == "weak"]), move.WEAK_NUDGES)
        self.assertEqual((getattr(io, "cameras", []), io.floats), ([], []))
        self.assertEqual((move.WEAK_NUDGE_AFTER, move.WEAK_NUDGES, move.WEAK_PUSH_DEG), (2, 2, 30.0))

    def test_the_short_step_goes_back_when_forward_would_leave_the_radius(self):
        goals = [Goal(0, -1, 0.7), Goal(0, -8, 1.25, jump=True, jump_mode="float")]
        result, io, records = self.weak_spot(0.0, goals=goals, size=50.0)
        nudges = [r for r in records if r.get("aim") == "weak"]
        self.assertGreaterEqual(len(nudges), 1)
        for nudge in nudges:  # each one predicted to end inside the take-off radius
            x, y = nudge["fix"]["x"], nudge["fix"]["y"]
            reach = nudge["expected"]
            end = (x + reach * math.sin(math.radians(nudge["bearing"])), y - reach * math.cos(math.radians(nudge["bearing"])))
            self.assertLessEqual(math.hypot(end[0], end[1] + 1), 0.7 + 0.05)

    def test_text_on_the_path_stops_without_the_drag(self):
        world = World((0, 0), yaw=90.0)
        walk, io = walker(world, allow_jump=True, allow_float=True)
        io.fragments = lambda number: (((640, 220, 680, 240), "x"),)  # a dropped fragment on the row
        result = walk.walk(self.ROUTE, (0, 0), 60)
        self.assertEqual(result.outcome, "screen")
        self.assertIn("没有转镜头", result.message)
        self.assertEqual((getattr(io, "cameras", []), io.floats), ([], []))

    def test_the_path_rule(self):
        from types import SimpleNamespace
        obs = SimpleNamespace(prompts=(), world_labels=(), fragments=(), raw=())
        begin, end, _px = move.camera_plan(90)
        self.assertIsNone(move.camera_path_clear(obs, begin, end))
        for field, value in (("prompts", ((500, 250, 560, 280),)), ("world_labels", ((700, 180, 760, 205),)),
                             ("raw", (("点亮", [600, 245, 30, 16]),))):
            with self.subTest(field=field):
                self.assertIn("文字", move.camera_path_clear(SimpleNamespace(**{**vars(obs), field: value}), begin, end))
        self.assertIn("带子", move.camera_path_clear(obs, (640, 300), (900, 300)))  # November's row: the prompt column
        self.assertIn("带子", move.camera_path_clear(obs, (300, 230), (700, 230)))
        far = SimpleNamespace(**{**vars(obs), "raw": (("暖暖", [600, 300, 40, 20]),)})  # 70 px below the row
        self.assertIsNone(move.camera_path_clear(far, begin, end))

    def test_an_aged_decision_sends_no_drag_and_decides_again(self):
        world = World((0, 0), yaw=90.0)
        walk, io = walker(world, allow_jump=True, allow_float=True)
        from android.gesture import DecisionExpired
        io.camera_results = [DecisionExpired("late")]
        result = walk.walk(self.ROUTE, (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(io.cameras), 1)  # the expired one never went out
        self.assertEqual(len([r for k, r in io.records if k == "step" and r.get("camera")]), 1)

    def test_a_decision_too_old_sends_no_drag_from_that_frame(self):
        result, io, world, records = self.walk(90.0)
        aged = io.cameras[0]["frame"].number
        world = World((0, 0), yaw=90.0)
        clock = Clock()
        walk, io = walker(world, clock=clock, reader=FakeReader(world, slow={aged}, clock=clock), allow_jump=True,
                          allow_float=True)
        result = walk.walk(self.ROUTE, (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(io.cameras), 1)
        self.assertNotEqual(io.cameras[0]["frame"].number, aged)

    def test_the_fixed_text_regions_hold_even_on_a_wider_band(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        obs = SimpleNamespace(prompts=(), world_labels=(), fragments=(), raw=())
        with patch.object(move, "CAMERA_BAND", (400, 150, 920, 320)):
            self.assertIn("交互提示", move.camera_path_clear(obs, (640, 300), (900, 300)))  # the prompt column
            self.assertIn("交互提示", move.camera_path_clear(obs, (500, 170), (800, 170)))  # the top notice row
            self.assertIsNone(move.camera_path_clear(obs, (500, 230), (800, 230)))

    def test_a_float_that_would_be_refused_gets_no_drag(self):
        result, io, world, records = self.walk(90.0, goals=[Goal(0, -1), Goal(0, -16, 1.0, jump=True, jump_mode="float")])
        self.assertEqual(result.outcome, "refused")
        self.assertEqual((getattr(io, "cameras", []), io.floats), ([], []))

    def test_an_unconfirmed_drag_stops(self):
        world = World((0, 0), yaw=90.0)
        walk, io = walker(world, allow_jump=True, allow_float=True)
        io.camera_results = [False]
        result = walk.walk(self.ROUTE, (0, 0), 60)
        self.assertEqual(result.outcome, "stopped")
        self.assertEqual(io.floats, [])

    def test_no_time_for_the_drag_stops_before_it(self):
        from unittest.mock import patch
        with patch.object(move, "CAMERA_SETTLE_S", 58.0):  # the drag and its settle no longer fit the 60 s walk
            result, io, world, records = self.walk(90.0, timeout=60)
        self.assertEqual(result.outcome, "timeout")
        self.assertFalse(result.ok)
        self.assertEqual((getattr(io, "cameras", []), io.floats), ([], []))


class FloatNoTurnTests(unittest.TestCase):
    """A float never turns (the orchestrator's decision of 2026-12-07 18:4x, walking lead 38's device cells): it is
    decided only after a step within FLOAT_TURN_MAX_DEG of its bearing that went FLOAT_LEAD_FRACTION of its expected
    displacement; otherwise one short alignment step first, inside the take-off point's radius; never a float from
    outside that radius. Every step logs its turn against the last gesture."""

    def setUp(self):
        from unittest.mock import patch  # 12 u floats: the mechanics under the earlier 3.2 s bound (see FloatStepTests)
        bound = patch.object(move, "FLOAT_MAX_HOLD_S", 3.2)
        bound.start()
        self.addCleanup(bound.stop)

    def walk(self, goals, start=(0, 0), first_gain=None, first_blocked=False, first_shift=0.0):
        world = World(start, yaw=0.0)
        walk, io = walker(world, allow_jump=True, allow_float=True)
        sent = io.step

        def step(*args, **kwargs):  # the walk's first joystick step with its own gain or blocked, the rest plain
            first = not io.steps
            if first:
                world.gain = first_gain if first_gain is not None else 1.0
                world.blocked = first_blocked
            try:
                return sent(*args, **kwargs)
            finally:
                world.gain, world.blocked = 1.0, False
                if first and first_shift:  # pushed sideways (east) as well
                    world.position = (world.position[0] + first_shift, world.position[1])
        io.step = step
        result = walk.walk(goals, start, 60)
        records = [r for kind, r in io.records if kind == "step"]
        return result, io, records

    def aims(self, records):
        return [("float" if r.get("float") else r.get("aim", "")) for r in records]

    def test_the_helpers(self):
        self.assertEqual((move.turn_angle(350, 10), move.turn_angle(0, 180), move.turn_angle(90, 270),
                          move.turn_angle(30, 30)), (20, 180, 180, 0))
        self.assertEqual((move.FLOAT_TURN_MAX_DEG, move.FLOAT_LEAD_FRACTION, move.ALIGN_STEP_S), (60.0, 0.8, (0.4, 0.5)))
        self.assertTrue(move.ALIGN_STEP_S[0] <= move.align_seconds() <= move.ALIGN_STEP_S[1])
        self.assertLess(abs(move.expected_distance(move.align_seconds()) - move.ALIGN_U), 0.35)

    def test_a_step_leading_in_within_60_degrees_floats_at_once_and_a_wider_turn_aligns_first(self):
        float_point = Goal(0, -12, 1.25, jump=True, jump_mode="float")
        for angle, aims in ((0.0, ["", "float"]), (59.5, ["", "float"]), (60.5, ["", "align", "float"]),
                            (120.0, ["", "align", "float"])):
            b = math.radians(angle)
            start = (-4 * math.sin(b), -4 + 4 * math.cos(b))  # 4 u from the take-off point (0, -4) along ``angle``
            with self.subTest(angle=angle):
                result, io, records = self.walk([Goal(0, -4), float_point], start)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(self.aims(records), aims)
                self.assertIsNone(records[0]["turn"])
                self.assertAlmostEqual(records[1]["turn"], angle, places=1)  # against the step before
                self.assertEqual(records[-1]["turn"], 0.0 if len(aims) > 2 else round(angle, 1))

    def test_a_segment_a_little_over_the_longest_float_steps_along_its_line_first(self):
        # orchestrator 12-10, decision 3 (route 3, 05:43: 13.72 u from where the character stood against 13.60, the
        # route's own segment fitting): steps along the float line inside the take-off radius, at most
        # FLOAT_ADVANCE_STEPS, only up to FLOAT_ADVANCE_MAX_U over
        far = move.float_distance(move.FLOAT_MAX_HOLD_S)
        self.assertEqual((move.FLOAT_ADVANCE_MAX_U, move.FLOAT_ADVANCE_STEPS), (1.0, 2))

        def route(behind, radius=1.5):  # the character ``behind`` u short of the take-off point; the segment fits
            return [Goal(0, -behind, radius), Goal(0, -(behind + far - 0.05), 1.25, jump=True, jump_mode="float")]
        for behind, aims in ((0.35, ["advance", "float"]), (0.95, ["advance", "advance", "float"])):
            with self.subTest(behind=behind):
                result, io, records = self.walk(route(behind))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(self.aims(records), aims)
        # 2.15 u over inside a wide take-off radius: one alignment step (0.62 u), still 1.53 over: refused, no float
        result, io, records = self.walk(route(2.2, radius=2.5))
        self.assertEqual((result.outcome, io.floats, self.aims(records)), ("refused", [], ["align"]), result.message)
        # the step's predicted end outside the take-off radius: no advance
        walk, _io = walker(World((0, 0), yaw=0.0), allow_jump=True, allow_float=True)
        takeoff, point = Goal(0, -0.1, 0.4), Goal(0, -(0.1 + far + 0.0), 1.25, jump=True, jump_mode="float")
        self.assertNotEqual((walk._float_aim(takeoff, point, (0, 0), 1) or ("",))[0], "advance")
        self.assertEqual(walk._float_aim(replace(takeoff, radius=1.5), point, (0, 0), 1)[0], "advance")

    def test_a_step_short_of_80_percent_aligns_first(self):
        float_point = Goal(0, -12, 1.25, jump=True, jump_mode="float")
        for gain, aims in ((0.81, ["", "float"]), (0.79, ["", "align", "float"])):
            with self.subTest(gain=gain):
                result, io, records = self.walk([Goal(0, -4), float_point], first_gain=gain)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(self.aims(records), aims)

    def test_the_80_percent_count_along_the_steps_own_bearing(self):
        # 2.8 u up and 2 u sideways: 3.44 u from its origin, but only 2.8 of 4 along its bearing
        float_point = Goal(0, -12, 1.25, jump=True, jump_mode="float")
        result, io, records = self.walk([Goal(0, -4, 2.5), float_point], first_gain=0.7, first_shift=2.0)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.aims(records), ["", "align", "float"])

    def test_from_standstill_an_alignment_step_first_along_the_float(self):
        result, io, records = self.walk([Goal(0, -1), Goal(0, -10, 1.25, jump=True, jump_mode="float")])
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.aims(records), ["align", "float"])
        self.assertEqual(io.steps[0]["seconds"], move.align_seconds())
        self.assertEqual(records[0]["expected"], round(move.expected_distance(move.align_seconds()), 2))
        self.assertAlmostEqual(io.steps[0]["angle"], io.floats[0]["angle"], places=6)
        # decided on the next settled frame
        lift = io.captured[io.steps[0]["frame"].number] + io.steps[0]["seconds"] + io.OVERHEAD_S
        self.assertGreaterEqual(io.started[io.floats[0]["frame"].number] - lift, move.SETTLE_S - 1e-9)

    def test_a_failed_alignment_step_is_followed_by_another(self):
        result, io, records = self.walk([Goal(0, -1), Goal(0, -10, 1.25, jump=True, jump_mode="float")],
                                        first_blocked=True)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.aims(records), ["align", "align", "float"])

    def test_never_a_float_from_outside_the_take_off_radius(self):
        # the step to the take-off point overshoots it by 1 u (radius 0.85): passed, but a step back first
        takeoff, float_point = Goal(0, -4, 0.85), Goal(0, -12, 1.25, jump=True, jump_mode="float")
        result, io, records = self.walk([takeoff, float_point], first_gain=1.25)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.aims(records), ["", "takeoff", "align", "float"])
        self.assertAlmostEqual(records[1]["bearing"], 180.0, places=1)
        origin = io.floats[0]["position"]
        self.assertLessEqual(math.hypot(origin[0] - takeoff.x, origin[1] - takeoff.y), takeoff.radius)
        # behind the take-off point by half an alignment step: the alignment from there ends inside the radius
        reach = move.expected_distance(move.align_seconds())
        self.assertAlmostEqual(io.steps[2]["position"][1], -4 + 0.5 * reach, places=6)

    def test_an_alignment_that_would_leave_the_radius_steps_back_first(self):
        takeoff, float_point = Goal(0, -4, 0.85), Goal(0, -12, 1.25, jump=True, jump_mode="float")
        result, io, records = self.walk([takeoff, float_point], start=(0, -4.5))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.aims(records), ["takeoff", "align", "float"])
        origin = io.floats[0]["position"]
        self.assertLessEqual(math.hypot(origin[0] - takeoff.x, origin[1] - takeoff.y), takeoff.radius)

    def test_every_step_logs_its_turn(self):
        result, io, records = self.walk([Goal(0, -4), Goal(4, -4), Goal(4, -6)])
        self.assertTrue(result.ok, result.message)
        self.assertEqual([r["turn"] for r in records], [None, 90.0, 90.0])
        written = [r for kind, r in io.records if kind == "step"]
        self.assertTrue(all("turn" in r for r in written))


class GroundFloatTests(unittest.TestCase):
    """A float whose miss is ground (GROUND_FLOATS, the orchestrator 12-10 13:3x after walking lead 62's 25 flights)
    may be planned with a hold up to FLOAT_GROUND_HOLD_S; every other float keeps FLOAT_MAX_HOLD_S."""

    def test_the_marks_come_from_the_hand_list(self):
        from navigation.models import load_route
        from android.paths import RESOURCE_ROOT
        self.assertEqual((move.GROUND_FLOATS, move.FLOAT_GROUND_HOLD_S), ({"xinghai_crystal_1": (37,)}, 3.9))
        for number, marked in ((1, {37}), (2, set()), (3, set()), (5, set()), (6, set()), (7, set()), (8, set())):
            goals = move.route_goals(load_route(RESOURCE_ROOT / "resource", f"xinghai_crystal_{number}"))
            with self.subTest(route=number):
                self.assertEqual({i for i, g in enumerate(goals) if g.ground}, marked)
                self.assertTrue(all(goals[i].jump_mode == "float" and not goals[i].water for i in marked))

    def test_a_point_in_both_lists_refuses_the_route(self):
        from unittest.mock import patch
        from navigation.models import load_route
        from android.paths import RESOURCE_ROOT
        route = load_route(RESOURCE_ROOT / "resource", "xinghai_crystal_5")
        with patch.dict(move.GROUND_FLOATS, {"xinghai_crystal_5": (18,)}):
            with self.assertRaises(ValueError):
                move.route_goals(route)
        with patch.dict(move.GROUND_FLOATS, {"xinghai_crystal_5": (19,)}), \
                patch.dict(move.GROUND_SHORT_FROM_U, {"xinghai_crystal_5": {19: 1.0}}):
            self.assertEqual(len(move.route_goals(route)), len(route.points))

    def test_the_longest_hold_is_3_9_s_for_ground_floats_only(self):
        from unittest.mock import patch
        ground = Goal(0, -16, 1.25, jump=True, jump_mode="float", ground=True)
        self.assertEqual(move.longest_hold(ground), 3.9)
        self.assertEqual(move.longest_hold(replace(ground, ground=False)), 3.0)
        with patch.object(move, "FLOAT_MAX_HOLD_S", 2.5):  # crystal_walk's float_cap lowers every float
            self.assertEqual(move.longest_hold(ground), 2.5)
        hold, _m, _p, why = move.float_push(15.58, 1.25, move.longest_hold(ground))  # route 1's 36 -> 37
        self.assertIsNone(why)
        self.assertEqual(hold, round((15.58 - 0.37) / 4.41, 3))
        self.assertIsNotNone(move.float_push(15.58, 1.25)[3])  # the default stays 3.0 s
        hold, _m, _p, why = move.float_push(move.float_distance(3.9) + 0.05, 1.25, 3.9)
        self.assertIsNone(hold)
        self.assertIn("3.9 秒", why)

    def test_plans_and_steps_along_use_the_point_s_longest_hold(self):
        far = move.float_distance(3.9)
        goals = [Goal(0, 0, 0.95), Goal(0, -16, 1.25, jump=True, jump_mode="float", ground=True)]
        self.assertIsNone(move.float_plan(goals))
        self.assertIn("漂浮点", move.float_plan([goals[0], replace(goals[1], ground=False)]))
        self.assertTrue(move.advance_fits(far + 0.6, 0.95, 3.9))
        self.assertIsNone(move.float_plan([goals[0], replace(goals[1], y=-(far + 0.6))]))
        self.assertIn("漂浮点", move.float_plan([goals[0], replace(goals[1], y=-(far + 1.2))]))

    def test_a_ground_float_of_16_u_is_flown_screen_up_with_its_hold(self):
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world, allow_jump=True, allow_float=True)
        point = Goal(0, -16.0, 1.25, jump=True, jump_mode="float", ground=True)
        result = walk.walk([Goal(0, 0, 0.95), point], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(io.floats), 1)
        self.assertGreater(io.floats[0]["seconds"], 3.0)
        self.assertLessEqual(io.floats[0]["seconds"], 3.9)
        # sideways: the camera is turned first (its drag is decided with the point's longest hold), then floated up
        world = World((0, 0), yaw=90.0)
        walk, io = walker(world, allow_jump=True, allow_float=True)
        result = walk.walk([Goal(0, 0, 0.95), point], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((len(io.cameras), len(io.floats)), (1, 1))
        # a little over 3.9 s's distance: steps along its line first (advance), then the float
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world, allow_jump=True, allow_float=True)
        far = replace(point, y=-(move.float_distance(3.9) + 0.6))
        result = walk.walk([Goal(0, 0, 1.5), far], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(io.floats), 1)
        self.assertIn("advance", [r.get("aim") for kind, r in io.records if kind == "step"])
        # without the mark the same walk is refused before anything is sent
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True, allow_float=True)
        result = walk.walk([Goal(0, 0, 0.95), replace(point, ground=False)], (0, 0), 60)
        self.assertFalse(result.ok)
        self.assertEqual((io.floats, io.steps), ([], []))


class ShortGroundLandingTests(unittest.TestCase):
    """A ground float that lands short of the model's band (risk 533, the orchestrator 12-10 13:5x/14:2x): walked on
    to its point by normal steps when every condition holds; every other short landing stays the old stop."""

    POINT = Goal(0, -16.0, 1.25, jump=True, jump_mode="float", ground=True, short_from=3.05)

    def fly(self, gain=0.6, side=0.0, point=None, landing=None, blocked_after=False):
        world = World((0, 0), yaw=0.0)
        world.float_gain, world.float_side = gain, side
        walk, io = walker(world, allow_jump=True, allow_float=True)
        if landing is not None or blocked_after:  # the first fix after the float: changed by ``landing(obs, fix)``
            original, done = walk._track, []

            def track(obs, *args, **kwargs):
                obs, fix = original(obs, *args, **kwargs)
                if io.floats and not done:
                    done.append(True)
                    if blocked_after:
                        world.blocked = True
                    if landing is not None:
                        obs, fix = landing(obs, fix)
                return obs, fix
            walk._track = track
        result = walk.walk([Goal(0, 0, 0.95), point or self.POINT], (0, 0), 90)
        return result, io

    def short_records(self, io):
        return [r for kind, r in io.records if kind == "short_landing"]

    def assert_old_stop(self, result, io):
        self.assertEqual(result.outcome, "blocked", result.message)
        self.assertIn("只飞了", result.message)
        self.assertEqual((len(io.floats), self.short_records(io)), (1, []))

    def test_a_short_landing_on_ground_is_logged_and_walked_on(self):
        result, io = self.fly()
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(io.floats), 1)  # once per point: never a second float
        (record,) = self.short_records(io)
        self.assertLess(record["along"], record["predicted"] - max(2.0, 0.2 * record["predicted"]))
        self.assertTrue(any(move.SHORT_GROUND_TEXT in text for detail, text in io.logs if not detail))
        floats = [r for kind, r in io.records if kind == "step" and r.get("float")]
        self.assertTrue(floats[0]["short_ground"])
        self.assertGreater(len(io.steps), 0)  # the remainder as normal steps

    def test_a_flight_on_the_model_is_not_a_short_landing(self):
        result, io = self.fly(gain=1.0)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.short_records(io), [])

    def test_a_float_that_is_not_a_ground_float_stops(self):
        self.assert_old_stop(*self.fly(point=replace(self.POINT, y=-12.0, ground=False, short_from=0.0)))

    def test_a_water_float_is_never_walked_on(self):
        # a water float stops before its flight here (its small steps' bound): the rule itself is asked directly
        world = World((0, -10.0), yaw=0.0)
        walk, io = walker(world, allow_jump=True, allow_float=True)
        obs = Observation(Frame(1, (0, -10.0)), "hud", 0.0)
        fix = Fix(0, -10.0, 0.75, 0.0, 1.0, True, "luma")
        self.assertTrue(walk._short_on_ground(37, self.POINT, obs, fix, 10.0, 0.0))
        self.assertFalse(walk._short_on_ground(37, replace(self.POINT, water=True), obs, fix, 10.0, 0.0))

    def test_below_the_point_s_bound_stops(self):
        self.assert_old_stop(*self.fly(point=replace(self.POINT, short_from=10.0)))  # along ~9.6

    def test_the_respawn_at_the_take_off_stops(self):
        self.assert_old_stop(*self.fly(gain=0.0, point=replace(self.POINT, short_from=0.0)))  # the 1.0 u floor

    def test_a_respawn_read_off_by_the_jitter_stops(self):
        # a fall puts the character back at the take-off point; one pixel in both axes reads ~1 u (MINIMAP_JITTER_U)
        predicted = move.float_distance(round((16.0 - 0.37) / 4.41, 3))
        self.assert_old_stop(*self.fly(gain=1.5 / predicted, point=replace(self.POINT, short_from=0.0)))

    def test_off_the_line_sideways_stops(self):
        self.assert_old_stop(*self.fly(side=3.5))

    def test_an_unreliable_fix_stops(self):
        self.assert_old_stop(*self.fly(landing=lambda obs, fix: (obs, replace(fix, reliable=False))))

    def test_a_weak_yaw_stops(self):
        self.assert_old_stop(*self.fly(landing=lambda obs, fix: (obs, replace(fix, heading_strength=5.0e11))))

    def test_a_landing_frame_that_is_not_the_standard_hud_stops(self):
        self.assert_old_stop(*self.fly(landing=lambda obs, fix: (replace(obs, kind="hud_prompt"), fix)))

    def test_a_flight_too_far_stays_a_stop(self):
        result, io = self.fly(gain=1.4)
        self.assertEqual(result.outcome, "lost", result.message)
        self.assertEqual(self.short_records(io), [])

    def test_the_stall_stop_holds_after_a_short_landing(self):
        result, io = self.fly(blocked_after=True)
        self.assertEqual(result.outcome, "blocked", result.message)
        self.assertNotIn("只飞了", result.message)
        self.assertEqual((len(io.floats), len(self.short_records(io))), (1, 1))

    def test_the_bound_is_marked_per_ground_float(self):
        from navigation.models import load_route
        from android.paths import RESOURCE_ROOT
        route = load_route(RESOURCE_ROOT / "resource", "xinghai_crystal_1")
        goals = move.route_goals(route)
        self.assertEqual(goals[37].short_from, 4.05)
        self.assertEqual({i for i, g in enumerate(goals) if g.short_from}, {37})
        with patch.dict(move.GROUND_SHORT_FROM_U, {"xinghai_crystal_1": {}}):
            with self.assertRaises(ValueError):
                move.route_goals(route)
        with patch.dict(move.GROUND_SHORT_FROM_U, {"xinghai_crystal_1": {37: 0.2}}):
            self.assertEqual(move.route_goals(route)[37].short_from, 2.0)  # never under SHORT_GROUND_MIN_U


class WaterFloatTests(unittest.TestCase):
    """Before a float whose miss is water (risk 531): every small step counts at WATER_STEP_HI_U, the upper spread of
    a short step; one that would leave the take-off radius is not taken and the walk stops."""

    def walk(self, takeoff, point, start=(0, 0)):
        world = World(start, yaw=0.0)
        walk, io = walker(world, allow_jump=True, allow_float=True)
        result = walk.walk([takeoff, point], start, 60)
        aims = [("float" if r.get("float") else r.get("aim", "")) for kind, r in io.records if kind == "step"]
        return result, io, aims

    def test_the_marks_come_from_the_hand_list(self):
        from navigation.models import load_route
        from android.paths import RESOURCE_ROOT
        self.assertEqual((move.WATER_FLOATS, move.WATER_STEP_HI_U),
                         ({"xinghai_crystal_1": (35,), "xinghai_crystal_5": (15, 18), "xinghai_crystal_6": (14, 17)},
                          1.4))
        for number, marked in ((1, {35}), (5, {15, 18}), (6, {14, 17}), (3, set()), (2, set())):
            goals = move.route_goals(load_route(RESOURCE_ROOT / "resource", f"xinghai_crystal_{number}"))
            with self.subTest(route=number):
                self.assertEqual({i for i, g in enumerate(goals) if g.water}, marked)
                self.assertTrue(all(goals[i].jump_mode == "float" for i in marked))

    def test_route_1_entry_changes_nothing_else(self):
        # risk 548 (12-10 22:0x): route 1's 35 is marked by its route key alone; every other route's goals and float
        # plans are the same with and without it, and route 1 differs only in goal 35's water flag
        from navigation.models import load_route
        from android.paths import RESOURCE_ROOT
        without = {k: v for k, v in move.WATER_FLOATS.items() if k != "xinghai_crystal_1"}
        for number in range(1, 9):
            route = load_route(RESOURCE_ROOT / "resource", f"xinghai_crystal_{number}")
            now = move.route_goals(route)
            with patch.dict(move.WATER_FLOATS, without, clear=True):
                before = move.route_goals(route)
            plans = [[move.float_push(math.dist((a.x, a.y), (g.x, g.y)), g.radius, move.longest_hold(g))
                      for a, g in zip(goals, goals[1:]) if g.jump and g.jump_mode == "float"] for goals in (now, before)]
            with self.subTest(route=number):
                self.assertEqual(plans[0], plans[1])
                if number == 1:
                    self.assertEqual([i for i, (a, b) in enumerate(zip(now, before)) if a != b], [35])
                    self.assertEqual(replace(now[35], water=False), before[35])
                    self.assertTrue(now[35].water and not now[35].ground and now[37].ground and not now[37].water)
                    self.assertIsNone(move.float_plan(now))
                else:
                    self.assertEqual(now, before)

    def test_an_alignment_that_could_leave_a_small_radius_is_not_taken(self):
        point = Goal(0, -10, 1.25, jump=True, jump_mode="float", water=True)
        result, io, aims = self.walk(Goal(0, 0, 0.95), point)
        self.assertEqual((result.outcome, aims, io.steps, io.floats), ("blocked", [], [], []), result.message)
        self.assertTrue(result.message.startswith(move.WATER_STEP_STOP), result.message)
        # the same float over ground: the model's 0.62 u fits, aligned and flown
        result, io, aims = self.walk(Goal(0, 0, 0.95), replace(point, water=False))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(aims, ["align", "float"])

    def test_a_radius_that_holds_the_upper_spread_aligns_and_floats(self):
        point = Goal(0, -10, 1.25, jump=True, jump_mode="float", water=True)
        result, io, aims = self.walk(Goal(0, 0, 1.5), point)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(aims, ["align", "float"])

    def test_outside_the_take_off_radius_no_step_back(self):
        point = Goal(0, -10, 1.25, jump=True, jump_mode="float", water=True)
        walk, _io = walker(World((0, 0), yaw=0.0), allow_jump=True, allow_float=True)
        self.assertEqual(walk._float_aim(Goal(0, 0, 0.95), point, (0, 1.2), 1), ("stop", move.WATER_STEP_STOP))
        self.assertEqual(walk._float_aim(Goal(0, 0, 0.95), replace(point, water=False), (0, 1.2), 1)[0], "takeoff")

    def test_a_weak_yaw_nudge_that_could_leave_the_radius_is_not_taken(self):
        from types import SimpleNamespace
        point = Goal(0, -10, 1.25, jump=True, jump_mode="float", water=True)
        fix = SimpleNamespace(x=0.0, y=0.0, heading=10.0)
        for water, expected in ((True, None), (False, "weak")):
            walk, _io = walker(World((0, 0), yaw=0.0), allow_jump=True, allow_float=True)
            walk.pos.lift_at, walk.pos.push_yaw = 5.0, (5.0, 10.0, True)
            nudge = walk._weak_nudge(1, Goal(0, 0, 0.95), replace(point, water=water), fix)
            with self.subTest(water=water):
                self.assertEqual(nudge if nudge is None else nudge[0], expected)


if __name__ == "__main__":
    unittest.main()
