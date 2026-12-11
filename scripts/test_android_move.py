"""Android movement backend (android.move, android.minimap) offline:
python/python.exe -B scripts/test_android_move.py.

Runs on any OS: no emulator, adb or controller. The walk loop runs against a scripted world (the character, the
camera yaw, what each captured frame shows) on a fake clock; the minimap reader runs on small crops of real device
frames (scripts/fixtures/android/move_minimap_*.jpg, cut from .build/android/phase-e-measure m2-goto2 and m2-fb10,
positions as the device session logged them); the narration band runs through the real MaaFramework nodes on frames
composed from device crops. scripts/android/move_frames.py repeats the frame checks on the full saved frames
(local only: .build/ is not in the repository).
"""
from __future__ import annotations

import json
import math
import re
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from unittest.mock import patch
from dataclasses import replace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

from android import move  # noqa: E402
from android.minimap import Fix  # noqa: E402
from android.move import Goal, Observation, Walker  # noqa: E402
from android import walk_hud  # noqa: E402

_missing = walk_hud.missing


def _fake_missing(frame, **options):
    """The fake walks' frames (Frame objects, no pixels) carry the HUD's pixel check as an attribute (exposed by
    default); real images go through walk_hud.missing."""
    if hasattr(frame, "shape"):
        return _missing(frame, **options)
    return tuple(getattr(frame, "hidden", ()))


walk_hud.missing = _fake_missing
NO_PIXELS = object()  # a glyph reference stand-in for walks over the fake frames (bar_glyph needs real pixels)

FIXTURES = ROOT / "scripts/fixtures/android"
PROMPT_EXTENT = (747, 324, 1021, 360)  # prompt_verdict's extent on m2-rl10 t00-b-hud
PROMPT_CROP = (740, 310, 1040, 380)  # where each move_prompt_column.jpg crop was cut from its 1280x720 frame


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class Frame:
    """What one capture showed: the minimap position (lagging right after a lift when the world says so)."""

    def __init__(self, number, position, kind="hud", present=True, reason=""):
        self.number, self.position, self.kind, self.present, self.reason = number, position, kind, present, reason

    def __repr__(self):
        return f"Frame({self.number}, {self.position}, {self.kind})"


class World:
    """The character (map units), the camera yaw, and how a step moves it: full deflection covers
    move.expected_distance(seconds) * ``gain`` along yaw + angle - 270 (unless ``blocked``)."""

    def __init__(self, start, yaw=30.0, gain=1.0, blocked=False, lag=0.0):
        self.position, self.yaw, self.gain, self.blocked, self.lag = tuple(start), yaw, gain, blocked, lag
        self.before = self.position  # where the minimap still was when the last step began


class FakeIo:
    CAPTURE_S = 0.3  # reading + capture + classification
    OVERHEAD_S = 0.1  # lift confirmation after the gesture's own duration

    def __init__(self, world, clock, kinds=None, step_results=None):
        self.world, self.clock = world, clock
        self.kinds = list(kinds or [])  # kinds of the next observations (then "hud")
        self.step_results = list(step_results or [])
        self.steps, self.pauses, self.saved, self.logs, self.records, self.bells = [], [], [], [], [], []
        self.observed, self.frames = 0, []
        self.lift_at = None
        self.stop_after_steps = None
        self.stop_after_observations = None
        self.bell_raises = None
        self.captured, self.started, self.not_afters = {}, {}, []
        self.present = True  # the minimap chevron on the next frames
        self.regions = lambda number: ("登上鸣鸣列车", move.TRACKER_DISTANCE)  # the tracker's rows on frame ``number``
        self.name_only = lambda number: False  # Verdict.name_only on frame ``number``
        self.prompts = lambda number: (PROMPT_EXTENT,) if self.kinds_seen.get(number) == "hud_prompt" else ()
        self.fragments = lambda number: ()  # Verdict.fragments: text the noise filters dropped
        self.quest_distance = lambda number: None  # Verdict.quest_distance: the quest bar's metres on frame ``number``
        self.kinds_seen = {}
        self.floats, self.float_results, self.air_until = [], [], None  # the float step (lead 36)

    def stopped(self):
        return (self.stop_after_steps is not None and len(self.steps) >= self.stop_after_steps) or (
            self.stop_after_observations is not None and self.observed >= self.stop_after_observations)

    def observe(self):
        self.clock.t += getattr(self, "delay_next", 0.0)
        self.delay_next = 0.0
        at = self.clock()
        self.clock.t += self.CAPTURE_S
        kind = self.kinds.pop(0) if self.kinds else "hud"
        reason, text = "", None
        if isinstance(kind, tuple):
            kind, reason, *more = kind
            text = more[0] if more else None  # Verdict.text: an "other" of the text class
        x, y = self.world.position
        if self.world.lag and self.lift_at is not None and at - self.lift_at < move.SETTLE_S:
            bx, by = self.world.before
            x, y = bx + (x - bx) * (1 - self.world.lag), by + (y - by) * (1 - self.world.lag)
        self.observed += 1
        frame = Frame(self.observed, (x, y), kind, reason=reason, present=self.present)
        if self.air_until is not None and at < self.air_until:
            frame.hidden = ("jump",)  # in the air after a float: the jump key's icon is not its template
        self.frames.append(frame)
        self.captured[frame.number] = self.clock()
        self.started[frame.number] = at
        self.kinds_seen[frame.number] = kind
        return Observation(frame, kind, at, reason, self.clock(), self.regions(self.observed),
                           name_only=self.name_only(self.observed), prompts=self.prompts(self.observed),
                           fragments=self.fragments(self.observed), quest_distance=self.quest_distance(self.observed),
                           text=text)

    BELL_S = 4.0

    def step(self, frame, angle, seconds, jump_at, *, not_after=None, magnitude=1.0):
        assert frame is self.frames[-1], "a step must be decided on the frame just captured"
        assert not_after is not None and not_after <= self.started[frame.number] + move.MAX_DECISION_AGE_S + 1e-9
        self.not_afters.append(not_after)
        assert not any(kind == "step" and record["step"] == len(self.steps) + len(self.floats)
                       for kind, record in self.records), \
            "a step's record is written only after its lift"
        ok = self.step_results.pop(0) if self.step_results else True
        if isinstance(ok, BaseException):
            raise ok  # raised before contact-down: nothing sent
        self.steps.append({"frame": frame, "angle": angle, "seconds": seconds, "jump_at": jump_at,
                           "position": self.world.position, "magnitude": magnitude})
        self.world.before = self.world.position
        if ok and not self.world.blocked:
            heading = math.radians((self.world.yaw + angle - 270) % 360)
            distance = move.expected_distance(seconds) * self.world.gain * magnitude
            x, y = self.world.position
            self.world.position = (x + distance * math.sin(heading), y - distance * math.cos(heading))
        self.clock.t += seconds + self.OVERHEAD_S
        self.lift_at = self.clock()
        return ok

    def bell(self, frame, *, not_after=None):
        assert frame is self.frames[-1]
        assert not_after is not None and not_after <= self.started[frame.number] + move.MAX_DECISION_AGE_S + 1e-9
        self.not_afters.append(not_after)
        if self.bell_raises is not None:
            error, self.bell_raises = self.bell_raises, None
            raise error
        self.bells.append(frame)
        self.clock.t += 4.1
        self.lift_at = self.clock()
        return True

    FLOAT_AIR_S = 1.5  # after the lift, until the jump key's template is back
    FLOAT_AFTER_S = 1.0

    def float_step(self, frame, angle, seconds, *, not_after=None, magnitude=1.0):
        """One float gesture: the character moves the model's distance (a half push: HALF_PUSH_POINTS) x
        world.float_gain along the push, plus world.float_side sideways (to the right of it)."""
        assert frame is self.frames[-1], "a float must be decided on the frame just captured"
        assert not_after is not None and not_after <= self.started[frame.number] + move.MAX_DECISION_AGE_S + 1e-9
        self.not_afters.append(not_after)
        ok = self.float_results.pop(0) if self.float_results else True
        if isinstance(ok, BaseException):
            raise ok
        self.floats.append({"frame": frame, "angle": angle, "seconds": seconds, "position": self.world.position,
                            "magnitude": magnitude})
        self.world.before = self.world.position
        if ok:
            heading = math.radians((self.world.yaw + angle - 270) % 360)
            distance = (move.float_distance(seconds) if magnitude == 1.0 else move.half_push_distance(magnitude)) \
                * getattr(self.world, "float_gain", 1.0)
            side = getattr(self.world, "float_side", 0.0)
            x, y = self.world.position
            self.world.position = (x + distance * math.sin(heading) + side * math.cos(heading),
                                   y - distance * math.cos(heading) + side * math.sin(heading))
        self.clock.t += seconds + self.OVERHEAD_S
        self.lift_at = self.clock()
        self.air_until = self.clock() + self.FLOAT_AIR_S
        self.delay_next = self.FLOAT_AFTER_S  # the walker's own work after the lift, before its next capture
        return ok

    def camera_drag(self, frame, begin, end, seconds, *, end_hold_s, not_after=None):
        """A camera drag: the yaw turns by px x world.camera_sign / world.camera_ratio (default: as move assumes)."""
        assert frame is self.frames[-1], "a camera drag must be decided on the frame just captured"
        assert not_after is not None and not_after <= self.started[frame.number] + move.MAX_DECISION_AGE_S + 1e-9
        results = getattr(self, "camera_results", [])
        ok = results.pop(0) if results else True
        if isinstance(ok, BaseException):
            raise ok
        self.cameras = getattr(self, "cameras", []) + [{"frame": frame, "begin": begin, "end": end,
                                                         "seconds": seconds, "hold": end_hold_s}]
        camera = self.cameras[-1]
        px = end[0] - begin[0]
        if ok:
            ratio = getattr(self.world, "camera_ratio", move.CAMERA_PX_PER_DEG)
            sign = getattr(self.world, "camera_sign", move.CAMERA_DRAG_SIGN)
            self.world.yaw = (self.world.yaw + px * sign / ratio) % 360 if ratio else self.world.yaw
        self.clock.t += seconds + end_hold_s + self.OVERHEAD_S
        self.lift_at = camera["lift"] = self.clock()
        return ok

    def pause(self, seconds):
        self.pauses.append((len(self.steps), round(seconds, 3)))
        self.clock.t += seconds
        return not self.stopped()

    def save(self, stage, reason, frame, details=None):
        self.saved.append((stage, reason, frame))
        self.details = getattr(self, "details", []) + [details or {}]
        return True

    def log(self, text, *, detail=False):
        self.logs.append((detail, text))

    def record(self, kind, record, frame):
        self.records.append((kind, record))
        return None if frame is None else f"frame-{getattr(frame, 'number', 'real')}"


def frame_captured(io, frame):
    return io.captured.get(getattr(frame, "number", None), None)


class FakeReader:
    """Reads the frame's minimap position exactly, the world's yaw as the camera heading; ``bad`` frames (by
    number) read as a weak or misplaced match."""

    def __init__(self, world, *, score=0.75, bad=None, heading_missing=(), slow=(), clock=None, bounds=None):
        self.world, self.score, self.bad, self.heading_missing = world, score, dict(bad or {}), set(heading_missing)
        self.slow, self.clock, self.bounds = set(slow), clock, bounds  # slow: decision takes MAX_DECISION_AGE_S
        self.calls = []

    def present(self, frame):
        return frame.present

    def within(self, x, y):
        return self.bounds is None or (0 <= x < self.bounds[0] and 0 <= y < self.bounds[1])

    def fix(self, frame, hint, search_radius):
        self.calls.append((frame.number, hint, search_radius))
        if frame.number in self.slow and self.clock is not None:
            self.clock.t += move.MAX_DECISION_AGE_S  # with the capture (0.3 s): older than the limit
        x, y = frame.position
        heading = None if frame.number in self.heading_missing else self.world.yaw
        if frame.number in self.bad:
            return self.bad[frame.number]
        return Fix(x, y, self.score, heading, 1.0 if heading is not None else 0.0, self.score >= 0.55, "luma")


def walker(world, *, kinds=None, step_results=None, reader=None, clock=None, **options):
    clock = clock or Clock()
    io = FakeIo(world, clock, kinds, step_results)
    return Walker(io, reader or FakeReader(world), clock=clock, **options), io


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


class Row:
    def __init__(self, text, box, score=0.99):
        self.text, self.box, self.score = text, box, score


class Ocr:
    def __init__(self, rows):
        self.hit, self.box = bool(rows), (rows[0].box if rows else None)
        self.filtered_results, self.best_result = rows, (rows[0] if rows else None)


def hud_with(*rows, ocr_fails=False):
    """classify() on a positively recognised HUD whose full-frame OCR reads ``rows`` [(text, [x, y, w, h])]."""
    from android.actions import Screen

    def recognize(node, override=None):
        assert node == move.SCREEN_TEXT
        return None if ocr_fails else Ocr([Row(*row) for row in rows])
    verdict = move.classify_text(Screen("hud", {"duck": [30, 18, 54, 54]}), recognize)
    return verdict.kind, verdict.reason


WIND = (("暖暖", [609, 506, 59, 31]), ("起风了——大喵小心，别被吹跑啦。", [446, 557, 374, 30]))  # m2-goto1, as read
BELL = (("暖暖，", [401, 561, 73, 22]), ("星之铃似乎在闪烁呢！摇动它试试吧", [466, 555, 390, 31]),
        ("大喵", [608, 502, 61, 38]))  # phase0/hud-1280x720.png, as read
LABEL_ROW = (("商城", [638, 62, 38, 22]), ("共鸣", [708, 62, 38, 22]),
             ("奇迹之旅活动大厅奇想日历无限之心", [761, 62, 284, 22]), ("任务", [1059, 62, 38, 22]),
             ("设计图", [1125, 62, 54, 22]), ("换装", [1203, 62, 38, 22]))  # where the saved frames read them
HUD_TEXT = (*LABEL_ROW, ("登上鸣鸣列车", [110, 235, 120, 25]), ("1049米", [120, 262, 60, 20]),
            ("心誓5×1", [520, 668, 200, 22]), ("UID 123456789", [0, 700, 90, 18]))
HUD_WITHOUT_UID = HUD_TEXT[:-1]  # (a UID form judged alone: one UID-shaped block per frame, account review round 2)


NO_MOVE = ("other", "misread")  # verdicts on which no step is ever decided


class ClassifyTests(unittest.TestCase):
    """What may move: the HUD and nothing else; narration only as one ambient line (rows as OCR read them)."""

    def test_the_hud_alone_and_its_own_text_move(self):
        self.assertEqual(hud_with()[0], "other")  # no positive full-frame evidence: no step
        self.assertEqual(hud_with(*HUD_TEXT), ("hud", ""))
        self.assertEqual(hud_with(*HUD_TEXT, ("口", [640, 610, 20, 20]), ("一飞", [240, 500, 800, 95], 0.52)),
                         ("hud", ""))

    def test_the_two_saved_ambient_remarks_are_narration(self):
        self.assertEqual(hud_with(*WIND, *HUD_TEXT), ("narration", ""))
        self.assertEqual(hud_with(*BELL, *HUD_TEXT), ("narration", ""))

    def test_prompts_dialogue_banners_and_buttons_are_no_narration(self):
        cases = {
            "tap to continue": (("点击继续", [560, 560, 160, 28]),),
            "quest start": (("任务开始", [560, 560, 160, 28]),),
            "remark with a tap prompt": (*WIND, ("点击屏幕继续", [520, 640, 240, 24])),
            "top banner": (("获得新的服装", [500, 140, 280, 40]),),
            "banner over the label row": (("活动开启：星海拾光", [700, 50, 300, 40]),),
            "prompt over the 心誓 bar": (("点击屏幕继续", [520, 660, 240, 24]),),
            "centre banner": (("星海·星梦群屿", [520, 300, 240, 40]),),
            "interaction prompt": (("查看", [794, 329, 55, 31]),),
            "pick-up prompt": (("拾取", [793, 328, 57, 32]),),
            "dialogue choice": (("我知道了", [900, 420, 160, 30]),),
            "two lines": (("暖暖，你看那边", [480, 556, 300, 28]), ("好像有什么东西", [480, 578, 300, 28])),
            "two labels": (("暖暖", [609, 506, 59, 31]), ("大喵", [560, 506, 59, 31]),
                           ("起风了", [560, 557, 120, 30])),
            "label only": (("暖暖", [609, 506, 59, 31]),),
            "line too high": (("起风了", [560, 505, 120, 30]),),
        }
        for name, rows in cases.items():
            with self.subTest(name):
                kind, reason = hud_with(*rows, *HUD_TEXT)
                self.assertIn(kind, NO_MOVE)
                self.assertTrue(reason)
                self.assertFalse(any(text in reason for text, _box in rows))  # no OCR text for the user

    def test_a_place_name_banner_is_waited_through_like_a_remark(self):
        # 12-06 18:09: walking into 无界枢纽's area showed 3.0's place-name banner (as on arriving by 传送); the walk
        # stopped on it as text outside the HUD. Exactly a checkpoint's name, in the arrival banner's zone, centred.
        hub = ("无界枢纽", [592, 143, 96, 26])
        self.assertEqual(hud_with(hub, *HUD_TEXT), ("narration", ""))
        self.assertEqual(hud_with(("星梦群屿·主岛", [556, 141, 168, 28]), *BELL, *HUD_TEXT), ("narration", ""))
        cases = {
            "not a place name": (("获得新的服装", [500, 140, 280, 40]),),
            "a place name with more": (("前往无界枢纽", [570, 143, 140, 26]),),
            "off centre": (("无界枢纽", [450, 143, 96, 26]),),
            "out of the zone": (("无界枢纽", [592, 300, 96, 26]),),
            "two banners": (hub, ("晶簇之谷", [592, 170, 96, 26])),
            "a banner and a tap prompt": (hub, ("点击屏幕继续", [520, 640, 240, 24])),
            "a banner and a misread HUD label": (hub, *[r if r[0] != "任务" else ("任努", r[1]) for r in LABEL_ROW]),
        }
        for name, rows in cases.items():
            with self.subTest(name):
                self.assertIn(hud_with(*rows, *HUD_TEXT)[0], NO_MOVE)

    def test_the_tree_notice_at_the_top_is_waited_through(self):
        # orchestrator 12-06 18:4x (B): 12-06 18:36, landing at 无界枢纽 (with the place banner and the bell remark)
        notice = ("星忆晶树暂无可凝结的星光结晶", [444, 111, 356, 30])
        self.assertEqual(hud_with(notice, *HUD_TEXT), ("narration", ""))
        self.assertEqual(hud_with(("星忆晶树暂无可凝结的星光结晶……", [444, 111, 380, 30]), *HUD_TEXT)[0], "narration")
        self.assertEqual(hud_with(notice, ("无界枢纽", [592, 145, 96, 24]), *BELL, *HUD_TEXT), ("narration", ""))
        cases = {
            "another notice there": (("星忆晶树可收获星光结晶", [444, 111, 356, 30]),),
            "the notice elsewhere": (("星忆晶树暂无可凝结的星光结晶", [444, 300, 356, 30]),),
            "off centre": (("星忆晶树暂无可凝结的星光结晶", [420, 111, 300, 30]),),
            "two notices": (notice, ("星忆晶树暂无可凝结的星光结晶", [444, 125, 356, 28])),
            "the notice and a tap prompt": (notice, ("点击屏幕继续", [520, 640, 240, 24])),
        }
        for name, rows in cases.items():
            with self.subTest(name):
                self.assertIn(hud_with(*rows, *HUD_TEXT)[0], NO_MOVE)

    def test_the_bell_reminder_fading_without_its_speaker_is_narration(self):
        # orchestrator 12-06 18:4x (C): 12-06 18:37 by 无界枢纽, 「大喵」 not read while the line faded
        self.assertEqual(hud_with(("暖暖，星之铃似乎在闪烁呢！摇动它试试", [401, 559, 432, 27]), *HUD_TEXT),
                         ("narration", ""))
        self.assertEqual(hud_with(("暖暖，星之铃似乎在闪烁呢！摇动它试试吧？", [398, 558, 466, 27]), *HUD_TEXT)[0],
                         "narration")
        cases = {
            "too short a start": (("暖暖，星之铃", [401, 559, 120, 27]),),
            "another line": (("暖暖，星之铃已经响过了", [401, 559, 300, 27]),),
            "not the start": (("星之铃似乎在闪烁呢！摇动它试试", [430, 559, 400, 27]),),
            "out of place": (("暖暖，星之铃似乎在闪烁呢！摇动它试试", [401, 300, 432, 27]),),
            "with a tap prompt": (("暖暖，星之铃似乎在闪烁呢！摇动它试试", [401, 559, 432, 27]),
                                  ("点击屏幕继续", [520, 640, 240, 24])),
            "an unknown speaker": (("莉莉", [608, 504, 61, 36]), ("暖暖，星之铃似乎在闪烁呢！摇动它试试", [401, 559, 432, 27])),
        }
        for name, rows in cases.items():
            with self.subTest(name):
                self.assertIn(hud_with(*rows, *HUD_TEXT)[0], NO_MOVE)

    def test_an_ocr_that_could_not_run_or_another_screen_stops(self):
        from android.actions import Screen
        self.assertEqual(hud_with(ocr_fails=True)[0], "other")
        self.assertEqual(move.classify_text(Screen("page", {}, title="设置"), lambda *a: None).kind, "other")
        self.assertEqual(move.classify_text(Screen("unknown", reason="认不出"), lambda *a: None).kind, "other")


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
        self.assertEqual(result.decided_fix, walk._fixed[1])
        self.assertIs(walk._fixed[0], io.saved[-1][2])
        self.assertEqual(io.details[-1]["decided_fix"], result.decided_fix.log())

    def test_a_stale_stop_without_its_frames_own_fix_carries_none(self):
        # risk 546: the remembered reading belongs to another frame: no decision fix for the resume
        world = World((0, 0))
        walk, io = walker(world)
        frame, fix = object(), Fix(0, 0, 0.9, 0.0, 1.0, True)
        walk._fixed = (frame, fix)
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


TRACKER = ("登上鸣鸣列车", move.TRACKER_DISTANCE)


class ReviewRound2Tests(unittest.TestCase):
    """Movement review round 2: each finding's scenario, replayed (rows as OCR would read them)."""

    # 1: the HUD's text regions must keep their own content
    def test_1_prompts_in_the_hud_regions_or_below_the_floor_stop(self):
        cases = {
            "点击继续 in the UID corner": (("点击继续", [20, 690, 120, 24]),),
            "新任务 in the label row": (("新任务", [1000, 60, 80, 24]),),
            "a standalone tap marker": (("▼", [900, 600, 20, 20]),),
            "a combat label": (("Lv. 40", [600, 200, 80, 24], 0.95),),
            "查看 read at 0.79": (("查看", [794, 329, 55, 31], 0.79),),
            "a prompt in the 心誓 bar": (("心誓5 点击领取", [520, 668, 240, 22]),),
        }
        for name, rows in cases.items():
            with self.subTest(name):
                self.assertIn(hud_with(*rows, *HUD_TEXT)[0], NO_MOVE)

    def test_1_only_the_observed_forms_of_the_huds_own_text_move(self):
        observed = (("LID123456789", [0, 700, 90, 18]), ("D123456789", [0, 700, 90, 18]), ("46m", [140, 702, 26, 12]),
                    ("45mm", [137, 704, 31, 9]), ("心誓5や♡", [520, 668, 120, 22]), ("33333×1", [600, 668, 80, 22]),
                    ("2A1", [966, 535, 30, 20], 0.79), ("ittit", [1017, 95, 30, 14], 0.69))
        for row in observed:
            with self.subTest(row[0]):  # a UID form in the UID's place of the HUD text
                base = HUD_WITHOUT_UID if move.UID_FORM.fullmatch(row[0]) else HUD_TEXT
                self.assertEqual(hud_with(*base, row), ("hud", ""))
        unobserved = (("活动人厅", [833, 62, 72, 22]), ("共吗", [708, 62, 38, 22]), ("23Gms", [80, 700, 40, 18]),
                      ("UID1234567A9", [0, 700, 90, 18]),
                      ("46ms", [0, 700, 30, 18]),  # a ping off its place (account review round 1, finding 7)
                      ("商城", [900, 62, 38, 22]),  # 商城 out of its place
                      ("126", [320, 40, 30, 16]), ("1234", [600, 668, 60, 22]))
        for row in unobserved:
            with self.subTest(row[0]):
                self.assertIn(hud_with(*HUD_TEXT, row)[0], NO_MOVE)

    def test_1_the_first_frame_must_be_a_clean_hud(self):
        for name, kinds, regions in (("quest start in the tracker", ["hud"], lambda n: ("任务开始",)),
                                     ("two rows in the tracker", ["hud"], lambda n: ("登上鸣鸣列车", "新的委托")),
                                     ):
            with self.subTest(name):
                walk, io = walker(World((0, 0)), kinds=kinds)
                io.regions = regions
                result = walk.walk([Goal(0, -6)], (0, 0), 60)
                self.assertEqual((result.outcome, io.steps), ("refused", []))
                self.assertEqual(io.saved[0][2].number, 1)

    def test_1_a_tracker_change_stops_but_its_distance_may_go_unread(self):
        walk, io = walker(World((0, 0), yaw=0.0))
        io.regions = lambda n: TRACKER if n != 2 else ("登上鸣鸣列车",)
        self.assertTrue(walk.walk([Goal(0, -12)], (0, 0), 60).ok)
        for changed in (("登上鸣鸣列车", "任务开始"), ("离开鸣鸣列车", move.TRACKER_DISTANCE),
                        ("登上鸣鸣列车", move.TRACKER_DISTANCE, move.TRACKER_DISTANCE)):
            with self.subTest(changed=changed):
                walk, io = walker(World((0, 0)))
                io.regions = lambda n, changed=changed: TRACKER if n == 1 else changed
                result = walk.walk([Goal(0, -20)], (0, 0), 60)
                self.assertEqual((result.outcome, len(io.steps), io.observed), ("screen", 1, 4))  # two text-class re-captures (TEXT_RECAPTURES)
                self.assertEqual([(s[0], s[2].number) for s in io.saved], [("android_move_text_recapture", 2), ("android_move_text_recapture", 3), ("android_move_screen", 4)])
        walk, io = walker(World((0, 0)))
        io.regions = lambda n: TRACKER if n == 1 else ("登上鸣鸣列车", "任务开始")
        result = walk.walk([Goal(0, -20)], (0, 0), 60)
        self.assertEqual((result.outcome, len(io.steps), io.observed), ("screen", 1, 4))  # two text-class re-captures (TEXT_RECAPTURES)
        self.assertEqual([(s[0], s[2].number) for s in io.saved], [("android_move_text_recapture", 2), ("android_move_text_recapture", 3), ("android_move_screen", 4)])

    # 2: narration only from a known ambient speaker, one plain line
    def test_2_codexs_dialogue_and_instruction_cases_stop(self):
        cases = {
            "villager, line and continue marker": (("村民", [609, 506, 59, 31]), ("你也来了吗", [560, 557, 160, 30]),
                                                    ("▼", [740, 560, 20, 20])),
            "villager and a line": (("村民", [609, 506, 59, 31]), ("你也来了吗", [560, 557, 160, 30])),
            "an instruction without a label": (("去找大喵", [580, 557, 120, 30]),),
            "an instruction from a known speaker": (("大喵", [608, 502, 61, 38]), ("暖暖，去找大喵吧", [520, 557, 240, 30])),
            "two choices on one line": (("暖暖", [609, 506, 59, 31]), ("好的", [420, 560, 60, 28]),
                                        ("再想想", [760, 560, 90, 28])),
            "a long line": (("暖暖", [609, 506, 59, 31]),
                            ("这是一句非常非常长的话，长到不像一句随口说的环境旁白了吧呢", [300, 557, 700, 30])),
        }
        for name, rows in cases.items():
            with self.subTest(name):
                self.assertEqual(hud_with(*rows, *HUD_TEXT)[0], "other")
        self.assertEqual(hud_with(*WIND, *HUD_TEXT)[0], "narration")  # the saved remarks still pass
        self.assertEqual(hud_with(*BELL, *HUD_TEXT)[0], "narration")

    # 3: a captured frame missing a required HUD element stops; only a capture with no image is retried
    def test_3_a_frame_without_the_minimap_chevron_stops_on_that_frame(self):
        walk, io = walker(World((0, 0)))
        original = io.observe

        def observe():
            io.present = io.observed < 1  # frame 2 on: the chevron is covered
            return original()
        io.observe = observe
        result = walk.walk([Goal(0, -20)], (0, 0), 60)
        self.assertEqual((result.outcome, len(io.steps), io.observed), ("screen", 1, 2))
        self.assertEqual(io.saved[0][2].number, 2)

    def test_3_and_13_runtime_io_judges_every_returned_image(self):
        import numpy as np
        from types import SimpleNamespace
        from unittest.mock import patch
        from android.actions import Screen
        from android.target import TouchSnapshot
        dark = np.full((720, 1280, 3), 3, np.uint8)
        dark[300:320, 600:700] = 9  # a loading screen with a faint label (std ~1.3)
        cases = {"no image": (None, True, TouchSnapshot("none", 1, 1), "blank"),
                 "dark loading screen": (dark, True, TouchSnapshot("none", 1, 1), "other"),
                 "focus changed since": (dark, False, TouchSnapshot("none", 1, 1), "other"),
                 "contact held": (dark, True, TouchSnapshot("injected", 1, None), "other"),
                 "touch unreadable": (dark, True, None, "other")}
        for name, (frame, valid, touch, kind) in cases.items():
            with self.subTest(name):
                rt = SimpleNamespace(stopped=False, _fresh_device_frame=lambda: frame,
                                     _frame_still_valid=lambda f: valid, _recognizer_on=lambda f: (lambda *a: None))
                state = SimpleNamespace(touch_of=lambda f: touch, clock_of=lambda f: None)
                with patch("android.device.device_input", return_value=state), patch("android.device.android_user_stop",
                                                                           return_value=False), \
                        patch("android.actions.read_screen", return_value=Screen("unknown", reason="认不出")):
                    obs = move.RuntimeIo(rt).observe()
                self.assertEqual(obs.kind, kind)
        hud_rows = Ocr([Row(*row) for row in HUD_TEXT])
        with patch("android.device.device_input", return_value=SimpleNamespace(touch_of=lambda f: TouchSnapshot("none", 1, 1),
                                                                                clock_of=lambda f: None)), \
                patch("android.actions.read_screen", return_value=Screen("hud", {"duck": [30, 18, 54, 54]})), \
                patch("android.walk_hud.missing", return_value=()), \
                patch("android.minimap.chevron_at_pivot", return_value=True):
            rt = SimpleNamespace(stopped=False, _fresh_device_frame=lambda: dark, _frame_still_valid=lambda f: True,
                                 _recognizer_on=lambda f: (lambda node, override=None: hud_rows))
            obs = move.RuntimeIo(rt).observe()
            self.assertEqual((obs.kind, obs.regions), ("hud", TRACKER))
            rt._recognizer_on = lambda f: (lambda node, override=None: Ocr([]))  # a full-frame OCR miss
            self.assertEqual(move.RuntimeIo(rt).observe().kind, "other")

    def test_13_a_held_contact_frame_never_declares_arrival(self):
        walk, io = walker(World((5, 5)), kinds=[("other", "画面（截图时设备上有按住的触点，或读不出触摸状态）")])
        result = walk.walk([Goal(5, 5)], (5, 5), 60)  # already there
        self.assertEqual(result.outcome, "refused")
        self.assertFalse(result.ok)

    # 4: the frame's expiry travels to contact-down; the bell takes the same rule
    def test_4_an_expired_dispatch_is_decided_again_on_a_new_frame(self):
        from android.gesture import DecisionExpired
        walk, io = walker(World((0, 0), yaw=0.0), step_results=[DecisionExpired("late"), True])
        result = walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(io.steps[0]["frame"].number, 2)  # the first call (frame 1) raised before anything was sent
        self.assertEqual(result.attempted, 1)

    def test_4_dispatches_that_keep_expiring_stop(self):
        from android.gesture import DecisionExpired
        walk, io = walker(World((0, 0)), step_results=[DecisionExpired("late")] * 5)
        result = walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertEqual((result.outcome, result.attempted), ("screen", 0))

    def test_4_the_bell_follows_the_age_rule(self):
        from android.gesture import DecisionExpired
        world = World((0, 0), yaw=90.0)
        clock = Clock()
        walk, io = walker(world, allow_bell=True, clock=clock, reader=FakeReader(world, slow={1}, clock=clock))
        io.bell_raises = DecisionExpired("late")
        result = walk.walk([Goal(0.5, 0, 1.2, action="bell")], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(io.bells), 1)
        self.assertGreaterEqual(io.bells[0].number, 3)  # frame 1 aged out, frame 2's press expired

    # 5: the deadline bounds steps, waits, the bell and the report
    def test_5_a_step_is_cut_to_the_time_left_and_none_starts_without_enough(self):
        walk, io = walker(World((0, 0), yaw=0.0))
        result = walk.walk([Goal(0, -30)], (0, 0), 2.0)
        self.assertEqual(result.outcome, "timeout")
        self.assertEqual([round(step["seconds"], 2) for step in io.steps], [1.2])  # 2.0 - 0.3 capture - 0.5 margin
        self.assertLessEqual(io.clock.t - 100, 2.0 + FakeIo.CAPTURE_S + 1e-9)

    def test_5_a_long_wait_ends_at_the_deadline(self):
        walk, io = walker(World((0, 0), yaw=90.0))
        result = walk.walk([Goal(0.5, 0, 1.6, action="wait", params={"seconds": 10}), Goal(9, 0)], (0, 0), 3)
        self.assertEqual(result.outcome, "timeout")
        self.assertLessEqual(io.clock.t - 100, 3.0 + 1e-9)

    def test_5_the_bell_starts_only_when_its_whole_press_fits(self):
        walk, io = walker(World((0, 0), yaw=90.0), allow_bell=True)
        result = walk.walk([Goal(0.5, 0, 1.2, action="bell")], (0, 0), 4.0)  # 4.0 s press + margin > 3.7 s left
        self.assertEqual((result.outcome, io.bells), ("timeout", []))

    def test_5_a_slow_last_write_turns_arrival_into_a_timeout(self):
        walk, io = walker(World((0, 0)))
        original = io.record

        def record(kind, record, frame):
            io.clock.t += 5  # a slow diagnostic write
            return original(kind, record, frame)
        io.record = record
        result = walk.walk([Goal(0.3, 0)], (0, 0), 2)  # already there: only the first-fix record is written
        self.assertEqual(result.outcome, "timeout")

    # 8: one bound across the whole interval without input
    def test_8_chained_rechecks_cannot_add_up_past_the_lag(self):
        world = World((0, 0), yaw=0.0)
        reader = FakeReader(world, bad={3: Fix(0, -10.6, 0.78, None, 0.0, True), 4: Fix(0, -12.4, 0.78, 0.0, 1.0, True),
                                        5: Fix(0, -12.4, 0.78, 0.0, 1.0, True)})
        walk, io = walker(world, reader=reader)
        result = walk.walk([Goal(0, -13, 1.0)], (0, 0), 60)
        self.assertEqual((result.outcome, len(io.steps)), ("lost", 1))

    # 9: the start radius applies to the fix that authorises the first gesture
    def test_9_a_replacement_first_fix_outside_the_start_radius_sends_nothing(self):
        world = World((8.5, 0))
        clock = Clock()
        reader = FakeReader(world, slow={1}, clock=clock, bad={2: Fix(11, 0, 0.8, 0.0, 1.0, True)})
        walk, io = walker(world, clock=clock, reader=reader)
        result = walk.walk([Goal(0, 0), Goal(20, 0)], (8.5, 0), 60, start_radius=9)
        self.assertEqual((result.outcome, io.steps), ("refused", []))
        self.assertEqual(io.saved[0][2].number, 2)


class ReviewRound3Tests(unittest.TestCase):
    """Movement review round 3: each finding's scenario, replayed."""

    # 1: exact forms and places only; glyphs on the raw text; a positive full-frame pass
    def test_1_codexs_region_cases_stop(self):
        cases = {
            "换人 where 换装 is": (("换人", [1203, 62, 38, 22]),),
            "Lv. 40 in the UID corner": (("Lv. 40", [80, 700, 60, 18], 0.95),),
            "combat numbers on the 心誓 bar": (("1234", [600, 668, 60, 22]),),
            "combat numbers by the icon badges": (("999", [330, 40, 30, 16]),),
            "a marker after the quest name": (("登上鸣鸣列车▼", [110, 235, 140, 25]),),
        }
        for name, rows in cases.items():
            with self.subTest(name):
                rest = [row for row in HUD_TEXT if not (name.startswith("a marker") and row[0] == "登上鸣鸣列车")]
                self.assertIn(hud_with(*rows, *rest)[0], NO_MOVE)
        self.assertEqual(hud_with()[0], "other")  # a full-frame OCR miss authorises nothing
        self.assertEqual(hud_with(*HUD_TEXT[3:])[0], "other")  # only 3 of 9 labels read in place

    def test_1_a_first_frame_quest_without_its_distance_never_authorises_a_step(self):
        walk, io = walker(World((0, 0)))
        io.regions = lambda n: ("交谈",)
        result = walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertEqual((result.outcome, io.steps), ("refused", []))
        self.assertLessEqual(io.clock.t - 100, move.STARTUP_WAIT_S + 1.0)

    # 2: the line joined before the deny check
    def test_2_a_tap_prompt_split_across_boxes_stops(self):
        rows = (("暖暖", [609, 506, 59, 31]), ("现在点", [520, 557, 96, 30]), ("击屏幕", [614, 557, 96, 30]))
        self.assertEqual(hud_with(*rows, *HUD_TEXT)[0], "other")

    # 3: the chevron before the narration exception; a remark at the start is waited through
    def test_3_a_narration_frame_without_the_chevron_stops_on_that_frame(self):
        walk, io = walker(World((0, 0)), kinds=["hud", "narration", "hud"])
        original = io.observe

        def observe():
            io.present = io.observed != 1  # frame 2 (the narration frame) lacks the chevron
            return original()
        io.observe = observe
        result = walk.walk([Goal(0, -20)], (0, 0), 60)
        self.assertEqual((result.outcome, len(io.steps), io.observed), ("screen", 1, 2))
        self.assertEqual(io.saved[0][2].number, 2)

    def test_3_the_old_rules_narration_kind_at_the_start_is_refused(self):
        # since 2026-12-07 classify never gives "narration" (world text is logged and ignored; the old rule keeps the
        # kind in shadow): a frame of that kind is not a start (Codex p7-float-u4-r1, dead branches removed)
        walk, io = walker(World((0, 0), yaw=0.0), kinds=["narration", "narration", "hud"])
        result = walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertEqual((result.outcome, io.steps), ("refused", []))
        walk, io = walker(World((0, 0)), kinds=["narration"] * 50)
        result = walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertEqual((result.outcome, io.steps), ("refused", []))

    def test_3_a_startup_remark_without_the_chevron_refuses(self):
        walk, io = walker(World((0, 0)), kinds=["narration"])
        io.present = False
        result = walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertEqual((result.outcome, io.observed, io.steps), ("refused", 1, []))

    # 4: the expiry counts from before the pixels were requested
    def test_4_a_slow_query_after_the_capture_ages_the_frame_from_its_request(self):
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world)
        original = io.observe

        def observe():
            obs = original()
            if obs.frame.number == 1:
                io.clock.t += 2.0  # the post-capture focus query took 2 s: captured stamps late, at does not
                obs.captured = io.clock()
            return obs
        io.observe = observe
        result = walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(io.steps[0]["frame"].number, 2)
        self.assertTrue(all(n <= io.started[step["frame"].number] + move.MAX_DECISION_AGE_S + 1e-9
                            for n, step in zip(io.not_afters, io.steps)))

    # 5: a gesture that starts late cannot end past the deadline; waits are wall-clock bounded
    def test_5_not_after_leaves_room_for_the_hold_before_the_deadline(self):
        walk, io = walker(World((0, 0), yaw=0.0))
        walk.walk([Goal(0, -30)], (0, 0), 4.0)
        deadline = 100 + 4.0
        for not_after, step in zip(io.not_afters, io.steps):
            self.assertLessEqual(not_after + step["seconds"] + move.LIFT_MARGIN_S, deadline + 1e-9)

    def test_5_the_bell_cannot_end_past_the_deadline(self):
        walk, io = walker(World((0, 0), yaw=90.0), allow_bell=True)
        # 5 s budget: the frame's own expiry (capture request + MAX_DECISION_AGE_S) would let a 4 s press end past 105.0;
        # only the deadline cutoff (deadline - press - lift margin) keeps it inside: removing it fails this test
        walk.walk([Goal(0.5, 0, 1.2, action="bell")], (0, 0), 5.0)
        self.assertEqual(len(io.not_afters), 1)
        self.assertLess(io.not_afters[0], io.started[1] + move.MAX_DECISION_AGE_S)
        self.assertLessEqual(io.not_afters[0] + FakeIo.BELL_S + move.LIFT_MARGIN_S, 100 + 5.0 + 1e-9)

    def test_5_runtime_io_pause_is_bounded_wall_time_not_runtime_pause(self):
        import time as real_time
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        rt = SimpleNamespace(stopped=False, pause=Mock(side_effect=AssertionError("Runtime.pause may block")))
        with patch("android.device.android_user_stop", return_value=False):
            started = real_time.monotonic()
            self.assertTrue(move.RuntimeIo(rt).pause(0.1))
            self.assertLess(real_time.monotonic() - started, 0.5)
        rt.stopped = True
        with patch("android.device.android_user_stop", return_value=False):
            self.assertFalse(move.RuntimeIo(rt).pause(5))

    # 7: no-input rechecks bounded by the anchor and the preceding fix
    def test_7_false_peaks_either_side_of_the_anchor_cannot_add_up(self):
        world = World((0, 0), yaw=0.0)
        far = Fix(0, -10.84, 0.78, 0.0, 1.0, True)
        reader = FakeReader(world, bad={3: Fix(0, -4.04, 0.78, None, 0.0, True), 4: far, 5: far})
        walk, io = walker(world, reader=reader)
        result = walk.walk([Goal(0, -11.5, 1.0)], (0, 0), 60)
        self.assertEqual((result.outcome, len(io.steps)), ("lost", 1))

    # 8: a bell as the first gesture takes the start guard
    def test_8_a_first_bell_outside_the_start_radius_sends_nothing(self):
        world = World((8.5, 0))
        clock = Clock()
        reader = FakeReader(world, slow={1}, clock=clock, bad={2: Fix(11, 0, 0.8, 0.0, 1.0, True)})
        walk, io = walker(world, clock=clock, reader=reader, allow_bell=True)
        result = walk.walk([Goal(0, 0, 12, action="bell")], (8.5, 0), 60, start_radius=9)
        self.assertEqual((result.outcome, io.bells), ("refused", []))

    # 11: the jump is re-evaluated after the step is shortened
    def test_11_a_shortened_step_that_cannot_reach_drops_its_jump(self):
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True)
        walk.walk([Goal(0, -6, 1.0, jump=True)], (0, 0), 1.5)  # 1.5 - 0.3 capture - 0.5 margin = 0.7 s: ~2.5 u
        self.assertEqual([(round(step["seconds"], 2), step["jump_at"]) for step in io.steps], [(0.7, None)])
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True)
        walk.walk([Goal(0, -6, 1.0, jump=True)], (0, 0), 60)
        self.assertEqual(io.steps[0]["jump_at"], move.JUMP_AT_S)  # unshortened, it still jumps

    # 12: the probe's fix prints no OCR text
    def test_12_the_probe_fix_command_prints_no_ocr_text(self):
        import contextlib
        import io as text_io
        from types import SimpleNamespace
        from unittest.mock import patch
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import probe
        verdict = move.Verdict("hud", "", ("登上鸣鸣列车", move.TRACKER_DISTANCE), ())
        recognizer = SimpleNamespace(on_one_frame=lambda function: verdict, last_frame=object(), release=lambda: None)
        reader = SimpleNamespace(fix=lambda *a: Fix(1, 2, 0.8, 10.0, 1.0, True), present=lambda frame: True)
        out = text_io.StringIO()
        with patch.object(probe, "Recognizer", return_value=recognizer), \
                patch.object(probe, "frame_controller", return_value=SimpleNamespace(show=lambda image: None)), \
                patch.object(probe, "read_frame", return_value=object()), patch.object(probe, "destroy_native"), \
                patch("android.minimap.MinimapReader", return_value=reader), contextlib.redirect_stdout(out):
            self.assertEqual(probe.main(["fix", "--map", "miraland", "--hint", "1", "2", "--frame", "f.png"]), 0)
        printed = out.getvalue()
        self.assertIn('"tracker"', printed)
        self.assertFalse(any("一" <= ch <= "鿿" for ch in printed), printed)  # no OCR-derived text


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

class ReviewRound4Tests(unittest.TestCase):
    """Movement review round 4: each finding's scenario, replayed."""

    def test_the_hud_label_set_has_one_source(self):
        # The label row is account-specific: actions.HUD_LABEL_ROW is the one place it is kept and extended.
        from android import actions, pages
        self.assertIs(move.LABEL_CENTRES, actions.HUD_LABEL_ROW)
        self.assertEqual(actions.HUD_ROW_TEXT.split("|"), [label for label, _x in actions.HUD_LABEL_ROW])
        self.assertEqual(pages.HUD_LABELS, tuple(label for label, _x in actions.HUD_LABEL_ROW))

    def _blocks_walker(self, layout):
        walk, io = walker(World((0, 0), yaw=0.0))
        original = io.observe

        def observe():
            obs = original()
            obs.blocks = layout(obs.frame.number)
            return obs
        io.observe = observe
        return walk, io

    def test_5_a_misread_frame_that_cannot_be_saved_stops(self):
        walk, io = walker(World((0, 0)), kinds=["hud", ("misread", "读错"), "hud"])
        original = io.save
        io.save = lambda stage, reason, frame, details=None: (original(stage, reason, frame, details),
                                                              stage != "android_move_misread")[1]
        result = walk.walk([Goal(0, -20)], (0, 0), 60)
        self.assertEqual((result.outcome, len(io.steps), io.observed), ("screen", 1, 2))
        self.assertFalse(any("frame saved" in text for _detail, text in io.logs))

    def test_capture_age_counts_from_the_real_timestamp_source(self):
        import numpy as np
        from types import SimpleNamespace
        from unittest.mock import patch
        from android.actions import Screen
        from android.target import TouchSnapshot
        clock = Clock()
        frame = np.zeros((720, 1280, 3), np.uint8)

        def capture():  # the reading, the screencap and a slow post-capture focus query: 2 s inside the call
            clock.t += 2.0
            return frame
        rt = SimpleNamespace(stopped=False, _fresh_device_frame=capture, _frame_still_valid=lambda f: True,
                             _recognizer_on=lambda f: (lambda node, override=None: Ocr([Row(*r) for r in HUD_TEXT])))
        # The orchestrator 2026-12-08: the expiry base is the frame's screencap dispatch (its FrameClock), after the
        # pre-capture reads (0.5 s of them here), not the capture call's start nor its end.
        from android.device import FrameClock
        state = SimpleNamespace(touch_of=lambda f: TouchSnapshot("none", 1, 1),
                                clock_of=lambda f: FrameClock(100.0, 100.5) if f is frame else None)
        with patch("android.device.device_input", return_value=state), \
                patch("android.device.android_user_stop", return_value=False), \
                patch("android.actions.read_screen", return_value=Screen("hud", {"duck": [30, 18, 54, 54]})):
            obs = move.RuntimeIo(rt, clock=clock).observe()
        self.assertEqual((obs.at, obs.captured), (100.5, 102.0))
        walk = Walker(FakeIo(World((0, 0)), clock), FakeReader(World((0, 0))), clock=clock)
        walk.deadline = 1000
        self.assertEqual(walk._not_after(obs, 1.0), 100.5 + move.MAX_DECISION_AGE_S)  # 102.1: valid at 102.0
        self.assertLess(102.0, walk._not_after(obs, 1.0))
        self.assertLess(walk._not_after(obs, 1.0), 102.2)  # expired at 102.2 (a clock from the call: 101.6)
        # The one exception (risk 374): the minimap tap's light confirmation keeps its stopwatch from the capture call
        # (102.0 here, before the 2 s capture), not its frame's dispatch (100.5), until teleport.confirm_minimap reads
        # the quest bar's place for tap-prompt text on that frame.
        with patch("android.device.device_input", return_value=state):
            at, captured, seen, _valid, _clear = move.RuntimeIo(rt, clock=clock).confirm_capture()
        self.assertEqual((at, captured), (102.0, 104.0))



class AccountReviewRound2Tests(unittest.TestCase):
    """Account review round 2, finding 7: a UID-shaped block counts as the HUD's UID only in the left-anchored UID
    slot and only once; anything else UID-shaped in the corner is foreign text, refused on the first frame and on any
    later one."""

    FOREIGN = {
        "a D123 block right of the UID": (*HUD_TEXT, ("D123", [185, 702, 30, 14])),
        "a second UID-shaped block in the slot": (*HUD_TEXT, ("UID 1234", [0, 700, 50, 18])),
        "the UID shifted right": (*HUD_WITHOUT_UID, ("UID 123456789", [12, 700, 88, 18])),
        "the UID off its row": (*HUD_WITHOUT_UID, ("UID 123456789", [0, 682, 90, 18])),
    }

    def test_full_and_cut_short_uid_reads_sit_in_the_left_anchored_slot(self):
        for text, box in (("UID 123456789", [0, 700, 90, 18]), ("UID 1234", [0, 700, 40, 18]),
                          ("D123456789", [2, 702, 86, 14])):
            with self.subTest(text):
                self.assertEqual(hud_with(*HUD_WITHOUT_UID, (text, box)), ("hud", ""))

    def test_a_foreign_uid_shaped_block_refuses_the_frame(self):
        for name, rows in self.FOREIGN.items():
            with self.subTest(name):
                kind, reason = hud_with(*rows)
                self.assertEqual(kind, "other")
                self.assertIn("像 UID", reason)

    def test_the_first_frame_rule_stops_and_never_keeps_the_block_as_allowed(self):
        from types import SimpleNamespace
        from android.actions import Screen
        reader = SimpleNamespace(present=lambda frame: True)
        for name, rows in self.FOREIGN.items():
            with self.subTest(name):
                verdict = move.classify_text(Screen("hud", {"duck": [30, 18, 54, 54]}),
                                        lambda node, override=None: Ocr([Row(*row) for row in rows]))
                obs = Observation("f", verdict.kind, 0.0, verdict.reason, regions=TRACKER, blocks=verdict.blocks)
                verdict_, reason, shape = move.first_frame_rule(obs, reader, "miraland")
                self.assertEqual((verdict_, shape), ("stop", None))
                self.assertIn("像 UID", reason)

    def test_a_later_frame_with_a_foreign_uid_shaped_block_stops_before_a_step_on_it(self):
        _kind, reason = hud_with(*self.FOREIGN["a D123 block right of the UID"])
        walk, io = walker(World((0, 0)), kinds=["hud", ("other", reason)])
        result = walk.walk([Goal(0, -20)], (0, 0), 60)
        self.assertEqual((result.outcome, len(io.steps), io.observed), ("screen", 1, 2))
        self.assertEqual(io.saved[0][2].number, 2)


# ---- game 3.0 (account 2): rows as full-frame OCR read them on the saved 3.0.1 frames (12-01 and 12-05) ----
BAR_30 = (("·前往银岸沙滩了解大喵的神秘", [132, 228, 242, 26]), ("计划", [130, 251, 52, 25]),
          ("8940米", [129, 275, 81, 24]))  # 12-05, the quest bar wrapped onto two lines, its distance under them
BAR_30_B = (("前往银岸沙滩了解大喵的神秘", [141, 234, 232, 18]), ("计划", [142, 251, 40, 25]),
            ("8791米", [140, 276, 68, 24]))
BAR_NAME_30 = "前往银岸沙滩了解大喵的神秘计划"
HUD_30 = (*LABEL_ROW, ("2ND", [657, 47, 27, 13]), ("303/303", [625, 673, 47, 15]), ("UID 123456789", [0, 700, 90, 18]))


def verdict_with(*rows):
    from android.actions import Screen
    return move.classify_text(Screen("hud", {"duck": [30, 18, 54, 54]}), lambda node, override=None: Ocr(
        [Row(*row) for row in rows]))


def start_rule(verdict, map_id="miraland"):
    obs = Observation(Frame(1, (0, 0)), verdict.kind, 0.0, verdict.reason, regions=verdict.regions,
                      blocks=verdict.blocks, name_only=verdict.name_only, quest_distance=verdict.quest_distance)
    return move.first_frame_rule(obs, FakeReader(World((0, 0))), map_id)


class Game30HudTests(unittest.TestCase):
    """The 3.0 HUD's own text by place and shape: the 「2ND」 badge, the 心誓 bar's number, the wrapped quest bar."""

    def test_the_badge_and_the_hearts_number_at_their_places_are_the_hud(self):
        for badge in ("2ND", "ZND", "—2ND", "NTA"):
            for hearts in ("303/303", "300100", "30010", "3434303"):
                with self.subTest(badge=badge, hearts=hearts):
                    v = verdict_with(*LABEL_ROW, (badge, [645, 38, 43, 25]), (hearts, [629, 676, 40, 9]), *BAR_30)
                    self.assertEqual((v.kind, v.reason), ("hud", ""))
        for box in ([646, 39, 51, 23], [645, 39, 55, 23]):  # 12-05 16:25, after the first step (the scene changed)
            self.assertEqual(verdict_with(*LABEL_ROW, ("—2ND", box), *BAR_30).kind, "hud")
        at_edge = verdict_with(*LABEL_ROW, ("—2ND", [645, 39, 67, 23]), *BAR_30)  # right edge 712: inside
        self.assertEqual(at_edge.kind, "hud")
        self.assertIn(("labels", 645, 712, 50.5, True), at_edge.blocks)  # kept as a transient block, not dropped
        self.assertEqual(verdict_with(*LABEL_ROW, ("—2ND", [645, 39, 68, 23]), *BAR_30).kind, "misread")  # 713

    def test_the_same_shapes_elsewhere_or_other_shapes_there_are_misreads(self):
        cases = {
            "badge right of its place": ("2ND", [700, 47, 27, 13]),
            "badge reaching out of its place": ("2ND", [660, 47, 56, 13]),
            "CJK at the badge": ("限时", [657, 47, 27, 13]),
            "four letters at the badge": ("2NDX", [657, 47, 27, 13]),
            "hearts number left of its place": ("303/303", [560, 673, 47, 15]),
            "letters in the hearts number": ("30a/303", [625, 673, 47, 15]),
        }
        for name, row in cases.items():
            with self.subTest(name):
                self.assertEqual(verdict_with(*LABEL_ROW, ("UID 123456789", [0, 700, 90, 18]), row, *BAR_30).kind,
                                 "misread")
        self.assertEqual(verdict_with(*HUD_30, *BAR_30, ("2ND", [700, 140, 27, 13])).kind, "other")  # off the HUD

    def test_the_wrapped_quest_bar_is_one_name_with_its_distance(self):
        for bar, metres in ((BAR_30, 8940), (BAR_30_B, 8791)):
            v = verdict_with(*HUD_30, *bar)
            self.assertEqual((v.kind, v.regions, v.quest_distance), ("hud", (BAR_NAME_30, "#"), metres))
            verdict, reason, shape = start_rule(v)
            self.assertEqual((verdict, shape.name, shape.distance), ("ok", BAR_NAME_30, metres))
        # 2.11's one-line bar (name box ~[140,231,112,23], distance x 129-146, y 255-256): no danger word, so no
        # distance kept on the shape
        v = verdict_with(*LABEL_ROW, ("·登上鸣鸣列车", [140, 231, 112, 23]), ("1046米", [133, 255, 70, 22]))
        self.assertEqual((v.regions, v.quest_distance), (("登上鸣鸣列车", "#"), 1046))
        self.assertIsNone(start_rule(v)[2].distance)

    def test_a_bar_not_of_the_seen_structure_stops_as_before(self):
        name, wrap, distance = BAR_30
        cases = {
            "no distance line": (name, wrap),
            "distance without 米": (name, wrap, ("8940", [129, 275, 81, 24])),
            "distance a line too low": (name, wrap, ("8940米", [129, 284, 81, 14])),  # gap +8, still in the region
            "distance shifted right": (name, wrap, ("8940米", [160, 275, 81, 24])),
            "first line short of the wrap width": (("·前往银岸沙滩了解", [132, 228, 160, 26]), wrap, distance),
            "first line past the wrap width": (("·前往银岸沙滩了解大喵的神秘", [132, 228, 300, 26]), wrap, distance),
            "second line indented": (name, ("计划", [170, 251, 52, 25]), distance),
            "second line apart": (name, ("计划", [130, 262, 52, 14]), distance),  # wrap gap +8; distance gap -1
            "three name lines": (name, wrap, ("银岸", [130, 274, 52, 12]), ("8940米", [129, 286, 81, 12])),
            "second line too wide": (name, ("计划银岸沙滩了解大喵的神秘计划", [130, 251, 300, 25]), distance),
            "one line too wide": (("·前往银岸沙滩了解大喵的神秘", [132, 228, 300, 26]), ("8940米", [129, 254, 81, 24])),
            "bar out of its place": tuple((text, [x - 13, y, w, h]) for text, (x, y, w, h) in BAR_30),
            "distance line too wide": (name, wrap, ("8940米", [129, 275, 380, 24])),
            "a name line too low": ((name[0], [132, 228, 242, 13]), ("计划", [130, 237, 52, 25]),
                                    ("8940米", [129, 262, 81, 24])),
            "a name line too high": ((name[0], [132, 228, 242, 33]), ("计划", [130, 259, 52, 25]),
                                     ("8940米", [129, 284, 81, 24])),
            "the distance line too low": (name, wrap, ("8940米", [129, 275, 81, 13])),
            "the distance line too high": (name, wrap, ("8940米", [129, 275, 81, 33])),
        }
        for label, rows in cases.items():
            with self.subTest(label):
                v = verdict_with(*HUD_30, *rows)
                self.assertIsNone(v.quest_distance)
                self.assertEqual(start_rule(v)[0], "stop")

    def test_a_far_recognised_bars_name_is_quest_text_whatever_its_words(self):
        # the fourth form of the narrowing (orchestrator 2026-12-05 21:45): no word of a far bar's name is judged
        def bar(name, metres):
            return (name, [132, 228, 242, 26]), ("计划", [130, 251, 52, 25]), (f"{metres}米", [129, 275, 81, 24])
        for name in ("·前往银岸沙滩了解大喵的神秘", "·前往银岸沙滩找大喵了解神秘", "·与梅琳和爱斯黛拉对话的那个人呀",
                     "·点击前往银岸沙滩了解大喵神秘"):
            for metres in (200, 8940):
                with self.subTest(name=name, metres=metres):
                    verdict, _why, shape = start_rule(verdict_with(*HUD_30, *bar(name, metres)))
                    self.assertEqual((verdict, shape.distance), ("ok", metres))  # kept: read on every step
        # tonight's quest on one line (12-05 21:32, the page track's frames): 「找」 is on the list
        one = (("·寻找唱诗蓝龙", [140, 231, 112, 23]), ("1018米", [133, 255, 70, 22]))
        verdict, _why, shape = start_rule(verdict_with(*HUD_30, *one))
        self.assertEqual((verdict, shape.name, shape.distance), ("ok", "寻找唱诗蓝龙", 1018))
        self.assertFalse(move.tracker_name_denied("寻找唱诗蓝龙", 200))
        # the same names nearer than 200 m stop
        for name in ("·前往银岸沙滩了解大喵的神秘", "·前往银岸沙滩找大喵了解神秘"):
            for metres in (150, 199):
                with self.subTest(name=name, metres=metres):
                    self.assertEqual(start_rule(verdict_with(*HUD_30, *bar(name, metres)))[0], "stop")
        near = (one[0], ("150米", [133, 255, 70, 22]))
        self.assertEqual(start_rule(verdict_with(*HUD_30, *near))[0], "stop")
        self.assertTrue(move.tracker_name_denied("寻找唱诗蓝龙", 199))
        self.assertTrue(move.tracker_name_denied("寻找唱诗蓝龙", None))
        self.assertFalse(move.tracker_name_denied("登上鸣鸣列车", None))
        # the bar-shaped name without its distance line: judged by its words (another map; 星海 without a linkage)
        for map_id in ("miraland", "starsea"):
            with self.subTest(map_id=map_id):
                self.assertEqual(start_rule(verdict_with(*HUD_30, one[0]), map_id)[0], "stop")
        # the words anywhere else on the frame: not the HUD, also as a known companion's remark (round 1, finding 5)
        self.assertEqual(verdict_with(*HUD_30, *BAR_30, ("前往银岸沙滩", [520, 560, 200, 28])).kind, "other")
        self.assertEqual(verdict_with(*HUD_30, *one, ("寻找唱诗蓝龙", [520, 560, 200, 28])).kind, "other")
        self.assertEqual(verdict_with(*HUD_30, *BAR_30, *WIND).kind, "narration")  # the same remark without the word
        remark = (WIND[0], ("我们前往银岸沙滩吧", [446, 557, 374, 30]))
        self.assertEqual(verdict_with(*HUD_30, *BAR_30, *remark).kind, "other")
        # the 12-01 bar: 「与梅琳和爱斯黛拉对话」 alone (no distance) stays refused off 星海 and for its word on 星海
        v = verdict_with(*HUD_30, ("与梅琳和爱斯黛拉对话", [144, 232, 177, 19]))
        self.assertEqual((start_rule(v)[0], start_rule(v, "starsea")[0]), ("stop", "stop"))

    def test_any_other_text_over_the_far_bar_breaks_it_and_the_words_are_judged(self):
        one = (("·寻找唱诗蓝龙", [140, 231, 112, 23]), ("1018米", [133, 255, 70, 22]))
        self.assertEqual(verdict_with(*HUD_30, *one).quest_distance, 1018)
        cases = {
            "a second block on the name line": (one[0], ("继续", [262, 231, 40, 23]), one[1]),
            "a block between name and distance": (one[0], ("点击", [150, 248, 40, 12]), one[1]),
            "a low-score row over the name": (*one, Row("点击继续", [170, 235, 60, 18], 0.2)),
            "a low-score row over the distance": (*one, Row("跳过", [150, 258, 30, 16], 0.1)),
            "a glyph over the bar": (*one, Row("▶", [240, 236, 12, 12], 0.3)),
        }
        from android.actions import Screen
        for label, rows in cases.items():
            with self.subTest(label):
                ocr = [row if isinstance(row, Row) else Row(*row) for row in (*HUD_30, *rows)]
                v = move.classify_text(Screen("hud", {"duck": [30, 18, 54, 54]}), lambda node, override=None: Ocr(ocr))
                self.assertIsNone(v.quest_distance)
                self.assertEqual(start_rule(v)[0], "stop")
        # a low-score row beside the bar, not over its box, leaves it recognised
        ocr = [Row(*row) for row in (*HUD_30, *one)] + [Row("x", [300, 236, 10, 10], 0.1)]
        v = move.classify_text(Screen("hud", {"duck": [30, 18, 54, 54]}), lambda node, override=None: Ocr(ocr))
        self.assertEqual((v.quest_distance, start_rule(v)[0]), (1018, "ok"))


class WorldLabelTests(unittest.TestCase):
    """The world label 「点亮」 (orchestrator 2026-12-06 00:45, a deliberate exception fitted on that night's frames)."""
    HUB_LABEL = ("点亮", [585, 271, 31, 16])  # by 无界枢纽
    ISLAND_LABEL = ("点亮", [957, 209, 29, 17])  # by 星梦群屿·主岛
    REMARK = (("大喵", [608, 504, 61, 36]), ("暖暖，星之铃似乎在闪烁呢！摇动它试试吧？", [398, 555, 463, 31]))
    BAR = (("·寻找唱诗蓝龙", [140, 231, 112, 23]), ("1018米", [133, 255, 70, 22]))

    def test_one_label_alone_is_the_hud_and_kept_for_the_clearances(self):
        for label in (self.HUB_LABEL, self.ISLAND_LABEL):
            with self.subTest(label=label):
                v = verdict_with(*HUD_30, *self.BAR, label)
                self.assertEqual((v.kind, v.reason), ("hud", ""))
                x, y, w, h = label[1]
                self.assertEqual(v.world_labels, ((x, y, x + w, y + h),))
                self.assertEqual(start_rule(v)[0], "ok")

    def test_its_seen_misreading_is_the_label_too(self):
        # 12-06 18:33 by the 星忆晶树: 「直亮」 on one capture of three stopped the tree walk as text beyond the HUD
        v = verdict_with(*HUD_30, *self.BAR, ("直亮", [941, 135, 27, 14]))
        self.assertEqual((v.kind, v.world_labels), ("hud", ((941, 135, 968, 149),)))
        for rows in ((("直亮", [941, 135, 41, 14]),), (("真亮", [941, 135, 27, 14]),)):
            with self.subTest(rows=rows):
                self.assertEqual(verdict_with(*HUD_30, *self.BAR, *rows).kind, "other")

    def test_up_to_three_labels_each_kept_for_the_clearances(self):
        # orchestrator 12-06 18:4x (A): around the hub and the tree several crystal figures carry a label each
        labels = (self.HUB_LABEL, self.ISLAND_LABEL, ("直亮", [941, 135, 27, 14]))
        v = verdict_with(*HUD_30, *self.BAR, *labels)
        self.assertEqual(v.kind, "hud")
        self.assertEqual(len(v.world_labels), 3)
        self.assertEqual(verdict_with(*HUD_30, *self.BAR, *labels[:2]).kind, "hud")
        near = Observation(Frame(1, (0, 0)), "hud", 0.0,
                           world_labels=((957, 209, 986, 226), (585, 271, 616, 287), (250, 540, 280, 556)))
        self.assertFalse(move.contacts_clear(near))  # the third, by the joystick, keeps the step from going out

    def test_with_the_bell_remark_it_pauses_as_the_remark_alone_does(self):
        v = verdict_with(*HUD_30, *self.BAR, self.ISLAND_LABEL, *self.REMARK)
        self.assertEqual(v.kind, "narration")
        self.assertEqual(verdict_with(*HUD_30, *self.BAR, *self.REMARK).kind, "narration")

    def test_anything_else_with_it_or_another_shape_stops(self):
        cases = {
            "four labels": (self.HUB_LABEL, self.ISLAND_LABEL, ("点亮", [700, 200, 30, 16]), ("直亮", [800, 220, 27, 14])),
            "three labels, one too wide": (self.HUB_LABEL, self.ISLAND_LABEL, ("点亮", [700, 200, 41, 16])),
            "with other text": (self.ISLAND_LABEL, ("开始挑战", [500, 300, 100, 30])),
            "another word": (("点燃", [957, 209, 29, 17]),),
            "more than the word": (("点亮星灯", [957, 209, 40, 17]),),
            "too wide": (("点亮", [957, 209, 41, 17]),),
            "too tall": (("点亮", [957, 209, 29, 25]),),
        }
        for label, rows in cases.items():
            with self.subTest(label):
                self.assertEqual(verdict_with(*HUD_30, *self.BAR, *rows).kind, "other")

    def test_a_control_near_it_does_not_go_out(self):
        near_joystick = Observation(Frame(1, (0, 0)), "hud", 0.0, world_labels=((250, 540, 280, 556),))
        far = Observation(Frame(1, (0, 0)), "hud", 0.0, world_labels=((957, 209, 986, 226),))
        self.assertFalse(move.contacts_clear(near_joystick))
        self.assertTrue(move.contacts_clear(far))
        by_jump = Observation(Frame(1, (0, 0)), "hud", 0.0, world_labels=((960, 470, 990, 486),))
        self.assertTrue(move.contacts_clear(by_jump))
        self.assertFalse(move.contacts_clear(by_jump, jump=True))
        from android import teleport
        by_minimap = Observation(Frame(1, (0, 0)), "hud", 0.0, world_labels=((200, 120, 230, 136),))
        self.assertFalse(teleport.prompt_clear(by_minimap, *teleport.minimap_disc()))
        self.assertTrue(teleport.prompt_clear(far, *teleport.minimap_disc()))


class PickupStackRowTests(unittest.TestCase):
    """The count-change and the day's cap notices count as rows of the pickup stack only at a stack slot (lead 54)."""

    def test_the_count_change_row(self):
        for text, box, ok in (("283", (64, 506, 78, 23), True), ("26", (69, 509, 24, 17), True),
                              ("28→3", (64, 543, 80, 22), True), ("28►3", (66, 577, 80, 22), True),
                              ("28→", (64, 506, 60, 23), False), ("→", (64, 506, 14, 14), False),
                              ("28→3", (50, 506, 80, 22), False), ("28→3", (64, 520, 80, 22), False),
                              ("28→3", (64, 506, 120, 22), False), ("28→3", (64, 506, 80, 30), False),
                              ("星28→3", (64, 506, 80, 22), False), ("28→3", (300, 506, 80, 22), False)):
            with self.subTest(text=text, box=box):
                self.assertEqual(move.pickup_notice(text, box), ok)

    def test_the_cap_row(self):
        for text, box, ok in (("今日星光微尘已达上限：100", (69, 546, 208, 19), True),
                              ("今日星光结晶已达上限:30", (66, 508, 200, 20), True),
                              ("今日星光微尘已达上限：100", (69, 560, 208, 19), False),
                              ("今日星光微尘已达上限：100", (90, 546, 208, 19), False),
                              ("今日星光微尘已达上限：100", (69, 546, 230, 19), False),
                              ("今日星光微尘已达上限，点击领取", (69, 546, 208, 19), False)):
            with self.subTest(text=text, box=box):
                self.assertEqual(move.pickup_notice(text, box), ok)

    def test_a_stack_with_both_waits_as_pickups(self):
        rows = (((64, 506, 142, 529), "28→3"), ((65, 542, 165, 567), "星光微尘×1"), ((65, 581, 166, 603), "星光微尘×1"))
        obs = move.Observation(None, "hud", 0.0, fragments=rows)
        self.assertTrue(move.pickup_only(obs))
        self.assertEqual(move.joystick_wait(obs).reason, move.PICKUP_TEXT)
        stray = rows[:2] + (((64, 581, 78, 600), "→"),)  # a lone arrow in the stack: not a pickup row
        self.assertFalse(move.pickup_only(move.Observation(None, "hud", 0.0, fragments=stray)))

    def test_the_sprint_reading_is_an_icon(self):
        self.assertEqual(move.HUD_ICONS["sprint"], ((1020, 545, 1150, 665),))
        self.assertTrue(move.icon_reading((1045, 565, 1118, 643), "華"))
        self.assertTrue(move.icon_reading((1026, 550, 1137, 653), "茶"))
        self.assertFalse(move.icon_reading((1026, 550, 1137, 653), "冲刺键"))

    def test_a_float_a_little_over_the_longest_plans_when_the_steps_along_fit_the_takeoff_radius(self):
        # route 5's 17 -> 18 is 14.20 u (0.60 over 13.60), take-off radius 0.95 (walking lead 56, 12-10)
        longest = move.float_distance(move.FLOAT_MAX_HOLD_S)
        self.assertTrue(move.advance_fits(longest + 0.60, 0.95))
        self.assertTrue(move.advance_fits(longest + 1.0, 1.25))
        self.assertFalse(move.advance_fits(longest + 1.01, 1.25))  # FLOAT_ADVANCE_MAX_U
        self.assertFalse(move.advance_fits(longest + 0.60, 0.5))  # more than the take-off radius over
        self.assertFalse(move.advance_fits(longest, 1.25))  # not over: float_push decides
        goals = [Goal(0, 0, 0.95), Goal(0, -(longest + 0.60), 1.5, jump=True, jump_mode="float")]
        self.assertIsNone(move.float_plan(goals))
        goals[1] = Goal(0, -(longest + 1.2), 1.5, jump=True, jump_mode="float")
        self.assertIn("漂浮点", move.float_plan(goals))

    def test_the_day_night_widget_s_sun_is_an_icon(self):
        # 12-10 09:12 at the hub: the sun left of the minimap read 「O」 [50,157,69,178] (walking lead 56)
        self.assertTrue(move.icon_reading((50, 157, 69, 178), "O"))
        self.assertTrue(move.icon_reading((40, 150, 80, 188), "Q0"))
        for extent, text in (((50, 157, 69, 178), "交"), ((50, 157, 69, 178), "O!"), ((50, 157, 90, 178), "O"),
                             ((30, 157, 69, 178), "O"), ((50, 140, 69, 178), "O"), ((50, 157, 69, 196), "O")):
            with self.subTest(extent=extent, text=text):  # a CJK glyph, punctuation, or reaching out of the box
                self.assertFalse(move.icon_reading(extent, text))


class RiskUidLineTests(unittest.TestCase):
    """Risk 550 (12-11 19:12 and 19:13 at the hub, walking lead 81's steered legs): OCR dropped one group inside the
    UID line's box, [120,697,170,717], whose text the corner's Latin-only rule refused (not recorded: the logs keep
    extents only), and the next push was refused as text beside a key. A piece of a UID line wholly inside the box is
    the HUD's own (the orchestrator 12-11 21:0x); a CJK character, an empty reading, anything else, or a group only
    partly inside is judged as before."""

    RECORDED = (120, 697, 170, 717)  # both occurrences, the same extent
    PIECES = ("3456789", "D:123", "ID123456789", "UID：123456789", "UID 123", "123456789|", "UI.D123")
    REFUSED = ("", " ", "确认", "跳", "1234跳", "D1234ms", "12|3.4", "Hms!", "１２３")

    def obs(self, *fragments):
        return move.Observation(object(), "hud", 0.0, fragments=tuple(fragments))

    def test_the_recorded_group_with_a_uid_piece_is_the_huds_own(self):
        self.assertEqual(move.UID_LINE_BOX, (0, 678, 210, 720))  # [0,678,210,42]
        for text in self.PIECES:
            with self.subTest(text=text):
                self.assertTrue(move.uid_line_piece(self.RECORDED, text))
                self.assertTrue(move.contacts_clear(self.obs((self.RECORDED, text))))
                self.assertTrue(move.contacts_clear(self.obs((self.RECORDED, text)), jump=True))
        self.assertTrue(move.contacts_clear(self.obs(((0, 678, 210, 720), "UID:123456789"))))  # the box's edges
        self.assertFalse(move.icon_reading(self.RECORDED, "123456789|"))  # the corner's rule alone refused it

    def test_anything_else_in_the_line_still_stops(self):
        for text in self.REFUSED:
            with self.subTest(text=text):
                self.assertFalse(move.uid_line_piece(self.RECORDED, text))
                # judged as before: only the corner's Latin-only reading (D1234ms) passes there
                self.assertEqual(move.contacts_clear(self.obs((self.RECORDED, text))), text == "D1234ms")

    def test_two_strays_stop(self):
        self.assertTrue(move.uid_line_piece(self.RECORDED, "123|456"))
        self.assertFalse(move.uid_line_piece(self.RECORDED, "12|3.456"))
        self.assertFalse(move.contacts_clear(self.obs((self.RECORDED, "12|3.456"))))

    def test_a_group_only_partly_in_the_line_still_stops(self):
        for extent in ((120, 670, 170, 717),  # above the line's top
                       (180, 697, 215, 717),  # past its right edge, still in the corner's box
                       (150, 660, 230, 720)):  # both
            with self.subTest(extent=extent):
                self.assertFalse(move.uid_line_piece(extent, "123|456"))
                self.assertFalse(move.contacts_clear(self.obs((extent, "123|456"))))
        # the line's piece beside a foreign group by the joystick: the foreign one stops
        self.assertFalse(move.contacts_clear(self.obs((self.RECORDED, "123456789"), ((150, 560, 180, 590), "确"))))

    def test_prompts_in_the_line_still_stop(self):
        self.assertFalse(move.contacts_clear(move.Observation(object(), "hud", 0.0, prompts=(self.RECORDED,))))

    def test_mutations(self):
        import types
        source = (ROOT / "agent" / "android" / "move.py").read_bytes().decode("utf-8").replace("\r\n", "\n")
        mutations = {
            "the exemption removed": (" or uid_line_piece(extent, text):  # risk 550", ":",
                                      "test_the_recorded_group_with_a_uid_piece_is_the_huds_own"),
            "wholly inside -> any overlap": (
                "    if not _within(extent, UID_LINE_BOX):\n",
                "    if not (extent[0] < UID_LINE_BOX[2] and extent[1] < UID_LINE_BOX[3]):\n",
                "test_a_group_only_partly_in_the_line_still_stops"),
            "non-empty": ("    if not text:\n        return False\n", "", "test_anything_else_in_the_line_still_stops"),
            "ASCII only": ('    if not all("!" <= ch <= "~" or ch == "：" for ch in text):', "    if False:",
                           "test_anything_else_in_the_line_still_stops"),
            "the stray limit": ("return strays <= UID_LINE_STRAYS", "return strays <= UID_LINE_STRAYS + 1",
                                "test_two_strays_stop"),
            "the line's characters": ('UID_LINE_CHARS = "UID:："', 'UID_LINE_CHARS = "UID:：ms"',
                                      "test_anything_else_in_the_line_still_stops"),
        }
        global move
        original = move
        try:
            for name, (old, new, method) in mutations.items():
                self.assertEqual(source.count(old), 1, name)
                mutant = types.ModuleType("move_mutant_550")
                sys.modules["move_mutant_550"] = mutant  # dataclasses look their module up
                exec(compile(source.replace(old, new), "move_mutant_550.py", "exec"), mutant.__dict__)
                move = mutant
                result = unittest.TestResult()
                RiskUidLineTests(method).run(result)
                self.assertFalse(result.wasSuccessful(), f"{name}: {method} passed without the check")
        finally:
            move = original
            sys.modules.pop("move_mutant_550", None)


class PickupNoticeTests(unittest.TestCase):
    """A pickup notice pauses the walk (12-06 00:56: 「星光结晶×1」 by the joystick on the 星忆晶树 approach)."""
    BAR = (("·寻找唱诗蓝龙", [140, 231, 112, 23]),)
    NOTICE = ("星光结晶×1", [66, 508, 99, 22])

    def test_a_notice_pauses_with_or_without_a_label(self):
        self.assertEqual(verdict_with(*HUD_30, *self.BAR, self.NOTICE).kind, "narration")
        v = verdict_with(*HUD_30, *self.BAR, self.NOTICE, ("点亮", [353, 187, 25, 18]))  # the stop frame, as read
        self.assertEqual(v.kind, "narration")
        stacked = (self.NOTICE, ("星光微尘×3", [66, 480, 99, 22]), ("星之魄×1", [66, 452, 80, 22]))
        self.assertEqual(verdict_with(*HUD_30, *self.BAR, *stacked).kind, "narration")

    def test_anything_else_stops(self):
        cases = {
            "four notices": (self.NOTICE, ("星光微尘×3", [66, 480, 99, 22]), ("星之魄×1", [66, 452, 80, 22]),
                             ("星光结晶×2", [66, 424, 99, 22])),
            "out of its place": (("星光结晶×1", [600, 300, 99, 22]),),
            "not a name and count": (("点击领取×1", [66, 508, 99, 22]), ("任务完成", [500, 300, 100, 30])),
            "with other text": (self.NOTICE, ("开始挑战", [500, 300, 100, 30])),
            "no count": (("星光结晶", [66, 508, 80, 22]),),
        }
        for label, rows in cases.items():
            with self.subTest(label):
                self.assertEqual(verdict_with(*HUD_30, *self.BAR, *rows).kind, "other")


class Game30WalkTests(unittest.TestCase):
    """A walk whose quest bar passed by its distance: read on every step's frame, never near, never jumping."""

    def _walker(self, distances, kinds=None):
        walk, io = walker(World((0, 0), yaw=0.0), kinds=kinds)
        io.regions = lambda n: (BAR_NAME_30, move.TRACKER_DISTANCE)
        io.quest_distance = lambda n: distances[n - 1] if n - 1 < len(distances) else distances[-1]
        return walk, io

    def test_the_start_names_the_quest_and_each_step_reads_the_distance(self):
        walk, io = self._walker([8943, 8942, 8940, 8938, 8936])
        self.assertTrue(walk.walk([Goal(0, -12)], (0, 0), 60).ok)
        self.assertTrue(any(BAR_NAME_30 in text and "8943 米" in text for detail, text in io.logs if not detail))

    def test_a_frame_without_the_distance_is_captured_once_more_then_the_walk_stops(self):
        walk, io = self._walker([8943, None, 8942, 8941, 8940])
        self.assertTrue(walk.walk([Goal(0, -12)], (0, 0), 60).ok)
        self.assertNotIn(2, [step["frame"].number for step in io.steps])  # nothing decided on frame 2
        walk, io = self._walker([8943, None, None, 8940])
        result = walk.walk([Goal(0, -20)], (0, 0), 60)
        self.assertEqual((result.outcome, len(io.steps), io.observed), ("screen", 1, 3))

    def test_after_a_frame_without_the_distance_the_next_fix_must_hold(self):
        # the frame after the distance recapture must pass fully, its fix too (no wider retry), as after a misread;
        # kept apart from the misread flag since Codex p7-float-u3-r1 finding 2
        def run(distances, bad_at):
            world = World((0, 0), yaw=0.0)
            reader = FakeReader(world, bad={bad_at: Fix(0, -9.0, 0.3, None, 0.0, False)})
            walk, io = walker(world, reader=reader)
            io.regions = lambda n: (BAR_NAME_30, move.TRACKER_DISTANCE)
            io.quest_distance = lambda n: distances[n - 1] if n - 1 < len(distances) else distances[-1]
            return walk.walk([Goal(0, -12)], (0, 0), 60), io
        result, io = run([8943, None, 8942, 8941, 8940, 8939], 3)
        self.assertEqual((result.outcome, len(io.steps), io.observed), ("lost", 1, 3))
        result, io = run([8943, 8942, 8941, 8940, 8939, 8938], 2)  # the same bad fix without the recapture: retried
        self.assertTrue(result.ok)

    def test_a_near_or_jumping_distance_stops(self):
        for distances in ([8943, 199], [8943, 8900], [8943, 8990], [210, 205, 199]):
            with self.subTest(distances):
                walk, io = self._walker(distances)
                result = walk.walk([Goal(0, -30)], (0, 0), 60)
                self.assertEqual(result.outcome, "screen")
                self.assertEqual(len(io.steps), len(distances) - 1)
        # the change is measured from the last distance read, not the first: a slow drift goes on
        walk, io = self._walker([8943 - 10 * n for n in range(10)])
        self.assertTrue(walk.walk([Goal(0, -12)], (0, 0), 60).ok)

    def test_narration_and_misread_frames_keep_the_distance_for_the_checks(self):
        # Round 1, finding 1: a distance read on a narration or misread frame counts.
        v = verdict_with(*HUD_30, *BAR_30, *WIND)
        self.assertEqual((v.kind, v.quest_distance), ("narration", 8940))
        self.assertEqual(start_rule(v)[0], "stop")  # the old rule's kind: never a start since 2026-12-07
        v = verdict_with(*HUD_30, ("限时", [657, 47, 27, 13]), *BAR_30)
        self.assertEqual((v.kind, v.quest_distance), ("misread", 8940))
        walk, io = self._walker([8943, 199, 8943], kinds=["hud", "narration", "hud"])
        result = walk.walk([Goal(0, -30)], (0, 0), 60)
        self.assertEqual((result.outcome, len(io.steps), io.observed), ("screen", 1, 2))
        walk, io = self._walker([8943, 8900, 8943], kinds=["hud", "narration", "hud"])
        self.assertEqual(walk.walk([Goal(0, -30)], (0, 0), 60).outcome, "screen")

    def test_the_runs_ledger_sees_every_reading(self):
        # Walk review round 2, findings 1-2: one history per run (on the Runtime), whatever loop the frame is in.
        from types import SimpleNamespace

        def obs(metres, name=BAR_NAME_30, kind="hud"):
            return Observation(Frame(1, (0, 0)), kind, 0.0, regions=(name, "#"), quest_distance=metres)
        rt = SimpleNamespace()
        kinds = [move.bar_ledger(rt, obs(m, kind=k)).kind for m, k in
                 ((8791, "narration"), (8790, "hud"), (8940, "hud"), (8789, "misread"), (8778, "blank"))]
        self.assertEqual(kinds, ["narration", "hud", "other", "misread", "blank"])  # 8940 jumped; history kept 8790
        self.assertEqual(move.bar_ledger(rt, obs(8775, "前往别的地方看看吧")).kind, "other")  # another quest
        self.assertEqual(move.bar_ledger(rt, obs(8775)).kind, "hud")  # 3 m from the last good reading
        cap = SimpleNamespace()
        self.assertEqual([move.bar_ledger(cap, obs(m)).kind for m in (8900, 8913, 8899)], ["hud", "hud", "other"])
        self.assertEqual(move.bar_ledger(SimpleNamespace(), obs(8900)).kind, "hud")
        self.assertEqual([move.bar_ledger(cap2, obs(m)).kind for cap2 in (SimpleNamespace(),) for m in (8900, 8914)],
                         ["hud", "other"])  # 13 m passes, 14 m stops (the measured cap, risk 268)
        self.assertEqual(move.bar_ledger(rt, obs(8771, "登上鸣鸣列车")).kind, "other")  # also without a danger word
        name_only = Observation(Frame(1, (0, 0)), "hud", 0.0, regions=("登上鸣鸣列车",))
        self.assertEqual(move.bar_ledger(rt, name_only).kind, "other")  # with or without a distance (narrow review 2)
        near = SimpleNamespace()
        self.assertEqual([move.bar_ledger(near, obs(m)).kind for m in (200, 199)], ["hud", "other"])  # the floor
        self.assertEqual(move.bar_ledger(SimpleNamespace(), obs(150, "登上鸣鸣列车")).kind, "hud")  # no narrowing
        self.assertEqual(move.bar_ledger(rt, obs(None)).kind, "hud")  # no reading: the frame rules decide
        # a name with any danger word (tonight's 「寻找唱诗蓝龙」, 找) is kept like the 「前往」 one was
        blue = SimpleNamespace()
        self.assertEqual([move.bar_ledger(blue, obs(m, "寻找唱诗蓝龙")).kind for m in (1018, 1031, 1045, 199)],
                         ["hud", "hud", "other", "other"])  # 13 m passes, 14 m jumps, under 200 m stops
        self.assertEqual(blue.android_quest_bar, ("寻找唱诗蓝龙", 1031))
        self.assertEqual(move.bar_ledger(blue, obs(1030, "前往银岸沙滩")).kind, "other")  # another name

    def test_the_observe_path_applies_the_ledger(self):
        import numpy as np
        from types import SimpleNamespace
        from unittest.mock import patch
        from android.actions import Screen
        from android.target import TouchSnapshot
        frame = np.full((720, 1280, 3), 3, np.uint8)
        readings = iter([Ocr([Row(*row) for row in (*HUD_30, *WIND, *BAR_30)]),  # narration at 8940
                         Ocr([Row(*row) for row in (*HUD_30, *BAR_30_B)])])  # the HUD at 8791: a jump
        rt = SimpleNamespace(stopped=False, _fresh_device_frame=lambda: frame, _frame_still_valid=lambda f: True)
        rt._recognizer_on = lambda f: (lambda node, override=None, ocr=next(readings): ocr)
        with patch("android.device.device_input", return_value=SimpleNamespace(
                touch_of=lambda f: TouchSnapshot("none", 1, 1), clock_of=lambda f: None)), \
                patch("android.actions.read_screen", return_value=Screen("hud", {"duck": [30, 18, 54, 54]})), \
                patch("android.walk_hud.missing", return_value=()), \
                patch("android.minimap.chevron_at_pivot", return_value=True):
            first, second = move.RuntimeIo(rt).observe(), move.RuntimeIo(rt).observe()
        # since 2026-12-07 the remark is world text (logged, ignored); the distance jump still stops via the ledger
        self.assertEqual((first.kind, second.kind), ("hud", "other"))

    def test_a_touch_pair_on_the_open_world_stops_without_the_distance(self):
        shape = move.Shape(BAR_NAME_30, (), False, 8943)
        obs = Observation(Frame(2, (0, 0)), "hud", 0.0, regions=(BAR_NAME_30, "#"), quest_distance=None)
        reader = FakeReader(World((0, 0)))
        self.assertEqual(move.later_frame_rule(obs, reader, shape)[0], "stop")  # teleport.hud_pair: no recapture
        self.assertEqual(move.later_frame_rule(obs, reader, shape, distance_recapture=True)[0], "ok")
        obs.quest_distance = 8930
        self.assertEqual(move.later_frame_rule(obs, reader, shape)[0], "ok")
        plain = move.Shape("登上鸣鸣列车", (), False)
        obs = Observation(Frame(2, (0, 0)), "hud", 0.0, regions=("登上鸣鸣列车", "#"))
        self.assertEqual(move.later_frame_rule(obs, reader, plain)[0], "ok")  # unchanged without the narrowing


class Game30LinkTests(unittest.TestCase):
    """The same-run linkage (a second deliberate narrowing of move review round 1 item 1): a far 「前往」 bar kept on
    the starting map, the run's own teleport to another map confirmed by a fix, then a name-only bar of that name."""
    POINT = (1433.676, 997.388)  # 星梦群屿·主岛

    class Reader:
        map_id = "starsea"

        def __init__(self, fix):
            self.result = fix

        def present(self, frame):
            return True

        def fix(self, frame, hint, search):
            return self.result

    def linked_rt(self, start="心愿原野", bar=(BAR_NAME_30, 8944), fix=None, confirm=True):
        from types import SimpleNamespace
        rt = SimpleNamespace() if bar is None else SimpleNamespace(android_quest_bar=bar)
        rt.android_bar_glyph = NO_PIXELS  # the start burst's glyph reference: inert on the fake frames
        move.note_teleport(rt, "starsea", self.POINT, start, "星海")
        if confirm:
            good = Fix(self.POINT[0] + 2, self.POINT[1] - 1, 0.8, 30.0, 1.0, True)
            move.confirm_link(rt, "starsea", object(), self.Reader(fix or good))
        return rt

    def name_only(self, name=BAR_NAME_30, *, evidence=True, kind="hud"):
        return Observation(Frame(1, (0, 0)), kind, 0.0, regions=(name,), name_only=evidence)

    def test_the_linkage_needs_a_kept_far_bar_another_start_region_and_a_confirmed_arrival(self):
        self.assertEqual(move.linked_bar(self.linked_rt(), "starsea"), (BAR_NAME_30, 8944))
        self.assertIsNone(move.linked_bar(self.linked_rt(), "miraland"))  # only the map teleported to
        self.assertIsNone(move.linked_bar(self.linked_rt(bar=None), "starsea"))  # no far bar kept
        self.assertIsNone(move.linked_bar(self.linked_rt(start="星海"), "starsea"))  # started on that map
        self.assertIsNone(move.linked_bar(self.linked_rt(start=None), "starsea"))  # card not read
        self.assertIsNone(move.linked_bar(self.linked_rt(confirm=False), "starsea"))  # arrival not confirmed
        far = Fix(self.POINT[0] + 12, self.POINT[1], 0.8, 30.0, 1.0, True)
        weak = Fix(self.POINT[0], self.POINT[1], 0.3, 30.0, 1.0, False)
        for fix in (far, weak):
            self.assertIsNone(move.linked_bar(self.linked_rt(fix=fix), "starsea"))
        rt = self.linked_rt(confirm=False)
        other = self.Reader(Fix(*self.POINT, 0.8, 30.0, 1.0, True))
        other.map_id = "miraland"
        move.confirm_link(rt, "starsea", object(), other)  # a reader of another map confirms nothing
        self.assertIsNone(move.linked_bar(rt, "starsea"))
        rt = self.linked_rt()
        move.note_teleport(rt, "starsea", self.POINT, "星海", "星海")  # a later teleport drops the linkage
        self.assertIsNone(move.linked_bar(rt, "starsea"))

    def test_only_that_name_only_bar_passes_its_words_not_judged(self):
        reader = FakeReader(World((0, 0)))
        link = move.linked_bar(self.linked_rt(), "starsea")
        verdict, _reason, shape = move.first_frame_rule(self.name_only(), reader, "starsea", linked=link)
        self.assertEqual((verdict, shape.name, shape.name_only), ("ok", BAR_NAME_30, True))
        # (ii), adopted 12-07: on 星海 a positively recognised name-only bar passes without the linkage and whatever
        # its words; off 星海 the linkage is still needed
        for label, obs, linked in (("no linkage", self.name_only(), None),
                                   ("another name", self.name_only("前往别处看看大喵的神秘计划"), link)):
            with self.subTest(label):
                self.assertEqual(move.first_frame_rule(obs, reader, "starsea", linked=linked)[0], "ok")
                self.assertEqual(move.first_frame_rule(obs, reader, "miraland")[:2], ("stop", move.NAME_ONLY_DENIED))
        with self.subTest("a near link"):  # the linkage's own branch still refuses a near far bar
            self.assertEqual(move.first_frame_rule(self.name_only("寻找唱诗蓝龙"), reader, "starsea",
                                                   linked=("寻找唱诗蓝龙", 150))[0], "stop")
        # the recorded name with any words passes (its words are not judged: the narrowing's fourth form)
        for name in ("前往银岸沙滩找大喵的神秘计划", "寻找唱诗蓝龙"):
            with self.subTest(name=name):
                verdict, _why, shape = move.first_frame_rule(self.name_only(name), reader, "starsea",
                                                             linked=(name, 1018))
                self.assertEqual((verdict, shape.name), ("ok", name))
                self.assertEqual(move.first_frame_rule(self.name_only(name + "吧"), reader, "miraland",
                                                       linked=(name, 1018))[0], "stop")  # not exactly it (off 星海)
        # no positive name-only structure: the word exception is not granted, the start stops (link round 1, 6)
        self.assertEqual(move.first_frame_rule(self.name_only(evidence=False), reader, "starsea", linked=link)[0],
                         "stop")
        # a distance row on the linked map stops, even the very distance kept (link round 1, finding 1)
        same = Observation(Frame(1, (0, 0)), "hud", 0.0, regions=(BAR_NAME_30, "#"), quest_distance=8944)
        self.assertEqual(move.first_frame_rule(same, reader, "starsea", linked=link)[:2],
                         ("stop", move.LINKED_DISTANCE))
        # "narration" is the old rule's kind (in shadow only since 2026-12-07; classify never gives it): refused
        self.assertEqual(move.first_frame_rule(self.name_only(kind="narration", evidence=False), reader, "starsea",
                                               linked=link)[0], "stop")

    def test_proposal_ii_the_start_burst_counts_reads_against_the_record_only_off_starsea(self):
        from unittest.mock import patch
        # (ii), adopted 12-07: on 星海 (and for the map-opening tap) the record or linkage no longer names the bar;
        # elsewhere settle_start's exact reads must still be its name (Codex p7-float-u4-r1 finding 2)
        self.assertTrue(move.name_only_free("starsea"))
        self.assertTrue(move.name_only_free(None, True))
        self.assertFalse(move.name_only_free(None))
        self.assertFalse(move.name_only_free("miraland", True))
        seen = []

        def capture(rt, burst, rule, expected=None):
            seen.append(expected)
            return burst[-1][0], ("stop", "测试", None)
        for map_id, expected in (("starsea", None), ("miraland", None)):
            rt = self.linked_rt()
            rt.android_bar_glyph = None
            walk, io = walker(World((0, 0), yaw=0.0), map_id=map_id)
            io.rt = rt
            io.regions = lambda n: ("别的任务名字很长",)
            io.name_only = lambda n: True
            with patch("android.move.settle_start", side_effect=capture):
                walk.walk([Goal(0, -6)], (0, 0), 60)
        # Codex p7-nameonly-l34-r1 finding 2: a far bar the run's ledger kept is the name to expect anywhere (the
        # ledger stops on any other name); without one, 星海 expects none
        self.assertEqual(seen, [BAR_NAME_30, BAR_NAME_30])
        seen.clear()
        for map_id in ("starsea", "miraland"):
            rt = self.linked_rt(bar=None)
            rt.android_bar_glyph = None
            walk, io = walker(World((0, 0), yaw=0.0), map_id=map_id)
            io.rt = rt
            io.regions = lambda n: ("别的任务名字很长",)
            io.name_only = lambda n: True
            with patch("android.move.settle_start", side_effect=capture):
                walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertEqual(seen, [None, None])  # the linkage is for 星海 only, so off 星海 there is none to expect
        seen.clear()
        rt = self.linked_rt()
        rt.android_bar_glyph = None
        walk, io = walker(World((0, 0), yaw=0.0), map_id="miraland")
        io.rt = rt
        with patch("android.move.settle_start", side_effect=capture), \
                patch("android.move.linked_bar", return_value=(BAR_NAME_30, 8944)):
            walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertEqual(seen, [BAR_NAME_30])

    def test_the_walkers_start_burst_takes_a_name_change_refusal_as_an_unconfirmed_read(self):
        # Codex p7-nameonly-l34-r1 finding 2: the far bar kept by the map flow, one OCR miss in the walk's burst
        from types import SimpleNamespace
        from unittest.mock import patch
        seen = []

        def capture(rt, burst, rule, expected=None):
            seen.append(([judged for _o, judged in burst], [o.kind for o, _j in burst], expected))
            return burst[-1][0], ("stop", "测试", None)
        rt = SimpleNamespace(android_quest_bar=(BAR_NAME_30, 8944), android_bar_glyph=None)
        walk, io = walker(World((0, 0), yaw=0.0), map_id="starsea")
        io.rt = rt
        io.regions = lambda n: (BAR_NAME_30[1:],) if n == 2 else (BAR_NAME_30,)
        io.name_only = lambda n: True
        original = io.observe
        io.observe = lambda: move.bar_ledger(rt, original())
        with patch("android.move.settle_start", side_effect=capture):
            walk.walk([Goal(0, -6)], (0, 0), 60)
        judged, kinds, expected = seen[0]
        self.assertEqual(len(judged), move.START_FRAMES)
        self.assertEqual(judged[1], ("wait", move.LEDGER_NAME_CHANGED, None))
        self.assertEqual(kinds, ["hud"] * 3)
        self.assertEqual(expected, BAR_NAME_30)
        self.assertEqual(io.steps, [])

    def test_an_unconfirmed_read_with_text_by_the_joystick_is_a_transition(self):
        # the fix check (r2): joystick_wait ran on the ledger's "other"; the restored kind answers to it again
        from types import SimpleNamespace
        from unittest.mock import patch
        seen = []

        def capture(rt, burst, rule, expected=None):
            seen.append([judged for _o, judged in burst])
            return burst[-1][0], ("stop", "测试", None)
        rt = SimpleNamespace(android_quest_bar=(BAR_NAME_30, 8944), android_bar_glyph=None)
        walk, io = walker(World((0, 0), yaw=0.0), map_id="starsea")
        io.rt = rt
        io.regions = lambda n: (BAR_NAME_30[1:],) if n == 2 else (BAR_NAME_30,)
        io.name_only = lambda n: True
        io.fragments = lambda n: (((300, 600, 312, 620), "1"),) if n == 2 else ()
        original = io.observe
        io.observe = lambda: move.bar_ledger(rt, original())
        with patch("android.move.settle_start", side_effect=capture):
            walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertNotIn(("wait", move.LEDGER_NAME_CHANGED, None), seen[0])  # frame 2 waited through, not counted
        self.assertEqual(io.observed, 4)

    def test_the_bells_start_burst_takes_a_name_change_refusal_as_an_unconfirmed_read(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from android import teleport
        rt = SimpleNamespace(android_quest_bar=(BAR_NAME_30, 8944), android_bar_glyph=None, stopped=False,
                             pause=lambda s: True, log=lambda *a, **k: None)
        frames = iter([BAR_NAME_30, BAR_NAME_30[1:], BAR_NAME_30])
        tp = teleport.Teleport.__new__(teleport.Teleport)
        tp.rt, tp._reader = rt, FakeReader(World((0, 0)))
        tp._io = SimpleNamespace(observe=lambda: move.bar_ledger(rt, Observation(
            Frame(1, (0, 0)), "hud", 0.0, regions=(next(frames),), name_only=True)))
        seen = []

        def capture(rt_, burst, rule, expected=None):
            seen.append(([judged for _o, judged in burst], expected))
            return burst[-1][0], ("stop", "测试", None)
        with patch("android.move.settle_start", side_effect=capture), self.assertRaises(teleport.Stop):
            tp.clean_hud("按铃", "starsea", ((0, 0), 10), contact="bell")
        self.assertEqual(seen[0][0][1], ("wait", move.LEDGER_NAME_CHANGED, None))
        self.assertEqual(seen[0][1], BAR_NAME_30)

    def test_nothing_tracked_is_refused_in_plain_words(self):
        from unittest.mock import patch
        reader = FakeReader(World((0, 0)))
        empty = Observation(Frame(1, (0, 0)), "hud", 0.0, regions=())
        for map_id in ("starsea", "miraland", None):
            with self.subTest(map_id=map_id):
                self.assertEqual(move.first_frame_rule(empty, reader, map_id, map_unknown_ok=True)[:2],
                                 ("wait", move.NO_QUEST_TRACKED))
        from types import SimpleNamespace
        rt = SimpleNamespace(log=lambda *a, **k: None)
        burst = [(empty, ("wait", move.NO_QUEST_TRACKED, None))] * 3
        with patch("android.far_bar.stored_glyph", return_value=None):
            self.assertEqual(move.settle_start(rt, burst, lambda o: burst[0][1])[1], ("stop", move.NO_QUEST_TRACKED, None))
            mixed = burst[:2] + [(empty, ("wait", "别的", None))]
            self.assertEqual(move.settle_start(rt, mixed, lambda o: mixed[2][1])[1], ("stop", move.START_NOT_EXACT, None))
        walk, io = walker(World((0, 0), yaw=0.0), map_id="starsea")
        io.regions = lambda n: ()
        result = walk.walk([Goal(0, -6)], (0, 0), 60)
        self.assertEqual((result.outcome, io.steps), ("refused", []))
        self.assertTrue(result.message.startswith(move.NO_QUEST_TRACKED), result.message)

    def test_a_distance_appearing_on_the_new_map_stops_through_the_ledger(self):
        from types import SimpleNamespace
        rt = SimpleNamespace(android_quest_bar=(BAR_NAME_30, 8944))
        here = Observation(Frame(1, (0, 0)), "hud", 0.0, regions=(BAR_NAME_30, "#"), quest_distance=640)
        self.assertEqual(move.bar_ledger(rt, here).kind, "other")
        alone = Observation(Frame(1, (0, 0)), "hud", 0.0, regions=(BAR_NAME_30,), name_only=True)
        self.assertEqual(move.bar_ledger(rt, alone).kind, "hud")  # the name alone: the linkage decides

    def test_the_walker_reads_the_linkage_of_its_runtime(self):
        # (ii), adopted: on 星海 the name-only bar starts with or without the linkage, with its start message
        for linked, outcome in ((True, None), (False, None)):
            walk, io = walker(World((0, 0), yaw=0.0), map_id="starsea")
            io.rt = self.linked_rt(confirm=linked)
            io.regions = lambda n: (BAR_NAME_30,)
            io.name_only = lambda n: True
            result = walk.walk([Goal(0, -6)], (0, 0), 60)
            with self.subTest(linked=linked):
                if outcome is None:
                    self.assertTrue(result.ok, result.message)
                    self.assertIn(move.NAME_ONLY_START.format(name=BAR_NAME_30), [text for _d, text in io.logs])
                else:
                    self.assertEqual((result.outcome, io.steps), (outcome, []))
                    self.assertTrue(result.message.startswith(move.NAME_ONLY_DENIED))

    def test_wrapped_name_only_rows_are_joined_only_under_the_linkage(self):
        # the rows stay separate (link round 1, finding 2); with the wrapped shape's evidence they read as one name
        rows = tuple(text.lstrip("·") for text, _box in BAR_30[:2])
        self.assertEqual(verdict_with(*HUD_30, *BAR_30[:2]).regions, rows)
        wrapped = Observation(Frame(1, (0, 0)), "hud", 0.0, regions=rows, name_only=True)
        self.assertEqual(move.shown_name(wrapped), BAR_NAME_30)
        reader = FakeReader(World((0, 0)))
        verdict, _why, shape = move.first_frame_rule(wrapped, reader, "starsea",
                                                     linked=move.linked_bar(self.linked_rt(), "starsea"))
        self.assertEqual((verdict, shape.name, shape.lines), ("ok", BAR_NAME_30, rows))
        later = Observation(Frame(2, (0, 0)), "hud", 0.0, regions=rows, name_only=True)
        self.assertTrue(move.tracker_kept(later, shape))
        self.assertFalse(move.tracker_kept(Observation(Frame(2, (0, 0)), "hud", 0.0, regions=(BAR_NAME_30,)), shape))
        # unlinked ((ii), adopted): on 星海 and for the map-opening tap a wrapped name-only bar starts with its rows;
        # off 星海 it stops as before
        verdict, _why, shape = move.first_frame_rule(wrapped, reader, "starsea")
        self.assertEqual((verdict, shape.name, shape.lines), ("ok", BAR_NAME_30, rows))
        self.assertEqual(move.first_frame_rule(wrapped, reader, "miraland")[:2], ("stop", move.NAME_ONLY_DENIED))
        plain = Observation(Frame(1, (0, 0)), "hud", 0.0, regions=("登上鸣鸣列车和", "银岸的大船"), name_only=True)
        self.assertEqual(move.first_frame_rule(plain, reader, "starsea")[0], "ok")
        self.assertEqual(move.first_frame_rule(plain, reader, None, map_unknown_ok=True)[0], "ok")
        self.assertEqual(move.first_frame_rule(plain, reader, None)[0], "stop")
        self.assertEqual(move.first_frame_rule(plain, reader, "miraland")[0], "stop")

    def test_the_ledger_reads_the_wrapped_rows_as_the_kept_name(self):
        # the linked wrapped bar (two rows, name-only evidence) is the kept name, not another quest; without the
        # wrapped shape's evidence the two rows are not that name and stop
        from types import SimpleNamespace
        rows = tuple(text.lstrip("·") for text, _box in BAR_30[:2])
        rt = SimpleNamespace(android_quest_bar=(BAR_NAME_30, 8944))
        self.assertEqual(move.bar_ledger(rt, Observation(Frame(1, (0, 0)), "hud", 0.0, regions=rows,
                                                         name_only=True)).kind, "hud")
        self.assertEqual(move.bar_ledger(rt, Observation(Frame(1, (0, 0)), "hud", 0.0, regions=rows)).kind, "other")

    def test_a_single_name_only_row_counts_only_at_the_bars_place(self):
        # link round 1, finding 3: a name row centred in the tracker region but outside the bar's place is no bar
        flat = _tracker_frame("move_tracker_starsea.jpg")
        self.assertTrue(tracker_verdict(flat, (STARSEA_NAME[0], [126, 231, 126, 23]))[2])
        # (the name without its bullet: a bullet-boxed name left of the place is placed without the bullet, see
        # test_a_bullet_boxed_name_is_placed_without_the_bullet)
        for box in ([32, 190, 126, 23], [126, 250, 126, 23], [159, 231, 126, 23], [119, 231, 126, 23],
                    [126, 231, 280, 23]):
            with self.subTest(box=box):
                self.assertFalse(tracker_verdict(flat, ("登上鸣鸣列车", box))[2])
        for box in ([32, 190, 126, 23], [126, 250, 126, 23], [159, 231, 126, 23], [126, 231, 280, 23]):
            with self.subTest(box=box, bullet=True):
                self.assertFalse(tracker_verdict(flat, (STARSEA_NAME[0], box))[2])

    def test_a_name_split_at_its_comma_on_one_row_is_one_name(self):
        # 12-07 15:34-15:35 by the square's kerb (lead 36): OCR boxed 「前往锈舌巷，」 and 「与阿轮商讨对策」 on one row,
        # the second box 11 px inside the first's right edge or 4 px past it (orchestrator 12-07 16:4x, (a))
        flat = _tracker_frame("move_tracker_starsea.jpg")
        joined = ("hud", ("前往锈舌巷与阿轮商讨对策",), True)
        self.assertEqual(tracker_verdict(flat, ("前往锈舌巷，", [138, 231, 111, 23]), ("与阿轮商讨对策", [238, 231, 136, 23])),
                         joined)
        self.assertEqual(tracker_verdict(flat, ("前往锈舌巷，", [142, 231, 98, 23]), ("与阿轮商讨对策", [244, 231, 132, 23])),
                         joined)
        self.assertEqual(tracker_verdict(flat, ("前往锈舌巷，", [138, 231, 111, 23]), ("与阿轮商讨对策", [237, 234, 136, 23]))[2],
                         True)  # tops 3 px apart
        # lead 40 (12-07 21:52-21:55, standing on line 13 by the hub): the comma dropped, a 14 px gap, the first box
        # 5 px shorter and 3 px lower (centres 0.5 px apart)
        self.assertEqual(tracker_verdict(flat, ("前往锈舌巷", [136, 234, 98, 18]), ("与阿轮商讨对策", [248, 231, 126, 23])),
                         joined)
        self.assertEqual(tracker_verdict(flat, ("前往锈舌巷", [134, 234, 100, 18]), ("与阿轮商讨对策", [248, 231, 126, 23])),
                         joined)
        self.assertEqual(tracker_verdict(flat, ("前往锈舌巷", [142, 231, 96, 23]), ("与阿轮商讨对策", [256, 231, 120, 23]))[2],
                         True)  # a gap of exactly one character
        cases = {
            "the gap past one character and a punctuation mark": (("前往锈舌巷", [142, 231, 96, 23]),
                                                                  ("与阿轮商讨对策", [263, 231, 120, 23])),
            "overlapping by more than 12": (("前往锈舌巷，", [138, 231, 111, 23]), ("与阿轮商讨对策", [236, 231, 136, 23])),
            "heights 7 px apart": (("前往锈舌巷", [141, 235, 97, 16]), ("与阿轮商讨对策", [238, 231, 135, 23])),
            "centres 4 px apart": (("前往锈舌巷，", [138, 231, 111, 23]), ("与阿轮商讨对策", [238, 235, 136, 23])),
            "centres 3.5 px apart": (("前往锈舌巷", [136, 236, 98, 18]), ("与阿轮商讨对策", [248, 230, 126, 23])),
            "a third box on the row": (("前往锈舌巷，", [138, 231, 70, 23]), ("与阿轮", [210, 231, 60, 23]),
                                       ("商讨对策", [272, 231, 100, 23])),
            "the first box not at the bar's place": (("前往锈舌巷，", [160, 231, 111, 23]), ("与阿轮商讨对策", [260, 231, 120, 23])),
            "a row under the name": (("前往锈舌巷，", [138, 231, 111, 23]), ("与阿轮商讨对策", [238, 231, 136, 23]),
                                     ("2ND", [160, 258, 30, 18])),  # (at 150 it would be the wrapped shape)
        }
        for label, rows in cases.items():
            with self.subTest(label):
                self.assertFalse(tracker_verdict(flat, *rows)[2])
        rows = move.read_rows(Ocr([Row(*row) for row in cases["a third box on the row"]]))
        self.assertEqual(rows.regions, ("前往锈舌巷", "与阿轮", "商讨对策"))  # nothing merged
        # the first box off the bar's place or row: the two stay two rows
        for first in ([160, 231, 111, 23], [118, 231, 111, 23], [138, 244, 111, 23]):
            with self.subTest(first=first):
                rows = move.read_rows(Ocr([Row("前往锈舌巷，", first),
                                           Row("与阿轮商讨对策", [first[0] + first[2], first[1], 120, 23])]))
                self.assertEqual(rows.regions, ("前往锈舌巷", "与阿轮商讨对策"))
        # another row reading the same name (at any score) in the tracker: not the bar alone
        self.assertFalse(tracker_verdict(flat, ("前往锈舌巷，", [138, 231, 111, 23]), ("与阿轮商讨对策", [238, 231, 136, 23]),
                                         ("前往锈舌巷与阿轮商讨对策", [20, 190, 100, 15], 0.3))[2])
        # with a distance row under it the tracker keeps the far bar's own geometry: no bar from a split name
        rows = move.read_rows(Ocr([Row("前往锈舌巷，", [138, 231, 111, 23]), Row("与阿轮商讨对策", [238, 231, 136, 23]),
                                   Row("1018米", [132, 255, 70, 22])]))
        self.assertEqual(rows.regions, ("前往锈舌巷", "与阿轮商讨对策", move.TRACKER_DISTANCE))
        self.assertIsNone(rows.quest_distance)

    def test_a_name_split_with_its_commas_cell_between_the_pieces_is_one_name(self):
        # risk 555 (12-11, the 星海 hub): 「深入锈舌巷，与阿轮会合」 split at the comma with gaps of 19-21 px, the boxes
        # as recorded on the three split frames (16:46 lead 75's product run aside: 19:17 x2, 22:51 after-01)
        flat = _tracker_frame("move_tracker_starsea.jpg")
        joined = ("hud", ("深入锈舌巷与阿轮会合",), True)
        for rows in ((("深入锈舌巷", [142, 231, 96, 23]), ("与阿轮会合", [258, 232, 78, 19])),
                     (("深入锈舌巷", [142, 231, 96, 23]), ("与阿轮会合", [257, 232, 79, 19])),
                     (("深入锈舌巷", [140, 235, 92, 13]), ("与阿轮会合", [253, 234, 81, 18]))):
            with self.subTest(rows=rows):
                self.assertEqual(tracker_verdict(flat, *rows), joined)
        self.assertEqual(tracker_verdict(flat, ("深入锈舌巷", [142, 231, 96, 23]), ("与阿轮会合", [262, 232, 78, 19])),
                         joined)  # a gap of exactly BAR_SPLIT_GAP_MAX
        refused = {
            "a gap one past the bound": (("深入锈舌巷", [142, 231, 96, 23]), ("与阿轮会合", [263, 232, 78, 19])),
            "a second piece where no name continues": (("深入锈舌巷", [142, 231, 96, 23]), ("与阿轮会合", [300, 232, 78, 19])),
            "three pieces": (("深入锈舌巷", [142, 231, 96, 23]), ("与阿轮", [257, 232, 46, 19]), ("会合", [306, 232, 30, 19])),
            "two pieces on different lines": (("深入锈舌巷", [142, 231, 96, 23]), ("与阿轮会合", [257, 237, 79, 19])),
            "heights 7 px apart": (("深入锈舌巷", [140, 235, 92, 12]), ("与阿轮会合", [253, 232, 81, 19])),
        }
        for label, rows in refused.items():
            with self.subTest(label):
                self.assertFalse(tracker_verdict(flat, *rows)[2])
        # the half reads of the hub frames are not made whole: one piece is one (shorter) name, never the full one
        self.assertNotEqual(tracker_verdict(flat, ("·深入锈舌巷", [132, 235, 100, 15]))[1], joined[1])
        self.assertFalse(tracker_verdict(flat, ("与阿轮会合", [257, 234, 77, 18]))[2])  # not at the bar's place

    def test_a_split_names_raw_boxes_stay_the_huds_own(self):
        rows = move.read_rows(Ocr([Row("前往锈舌巷，", [138, 231, 111, 23]), Row("与阿轮商讨对策", [238, 231, 136, 23])]))
        first, second = rows.raw[0][1], rows.raw[1][1]
        self.assertEqual(rows.tracker_rows, (("前往锈舌巷与阿轮商讨对策", [138, 231, 236, 23]),))
        self.assertEqual(len(rows.tracker_raw_boxes), 1)
        self.assertTrue(rows.tracker_raw_boxes[0][0] is first and rows.tracker_raw_boxes[0][1] is second)
        self.assertTrue(any(box is first for box in rows.hud_own) and any(box is second for box in rows.hud_own))

    def test_a_bullet_boxed_name_is_placed_without_the_bullet(self):
        # 12-07 14:01 by the square's kerb (lead 35): 「·前往锈舌巷，与阿轮商讨对策」 boxed from x 96-100, where the
        # name without the bullet starts at 138-146 (orchestrator 12-07 16:4x, (b))
        flat = _tracker_frame("move_tracker_starsea.jpg")
        name = "·前往锈舌巷，与阿轮商讨对策"
        for box in ([100, 231, 274, 23], [97, 230, 276, 22], [96, 231, 278, 23]):
            with self.subTest(box=box):
                self.assertEqual(tracker_verdict(flat, (name, box)), ("hud", ("前往锈舌巷与阿轮商讨对策",), True))
        rows = move.read_rows(Ocr([Row(name, [100, 231, 274, 23])]))
        self.assertEqual(rows.tracker_rows, (("前往锈舌巷与阿轮商讨对策", [140, 231, 234, 23]),))
        # the distance row is looked for under the name without the bullet: a row at x 104-120 under the bullet
        # is not in it, one at x 130 is
        self.assertTrue(tracker_verdict(flat, (name, [100, 231, 274, 23]), ("C", [104, 257, 16, 20]))[2])
        self.assertFalse(tracker_verdict(flat, (name, [100, 231, 274, 23]), ("C", [130, 257, 16, 20]))[2])
        cases = {
            "no bullet": ("前往锈舌巷，与阿轮商讨对策", [100, 231, 274, 23]),
            "another leading mark": ("•前往锈舌巷，与阿轮商讨对策", [100, 231, 274, 23]),
            "still left of the place without it": (name, [60, 231, 274, 23]),
            "past the place without it": (name, [118, 231, 300, 23]),
            "below the bar's row": (name, [100, 250, 274, 23]),
        }
        for label, row in cases.items():
            with self.subTest(label):
                self.assertFalse(tracker_verdict(flat, row)[2])
                self.assertEqual(move.read_rows(Ocr([Row(*row)])).tracker_rows[0][1], row[1])  # the box as read
        self.assertFalse(tracker_verdict(flat, (name, [100, 231, 274, 23]),
                                         ("前往锈舌巷与阿轮商讨对策", [20, 190, 100, 15], 0.3))[2])  # read twice
        # a bullet boxed at the place itself is left as it is (phase0's 「·登上鸣鸣列车」 at 126)
        self.assertEqual(move.read_rows(Ocr([Row(*STARSEA_NAME)])).tracker_rows, (("登上鸣鸣列车", [126, 231, 126, 23]),))
        # with a distance row the far bar's geometry is kept: the bullet-boxed name at 116 over 1045米 is no bar
        rows = move.read_rows(Ocr([Row("·登上鸣鸣列车", [116, 231, 124, 23]), Row("1045米", [130, 256, 63, 20])]))
        self.assertIsNone(rows.quest_distance)
        self.assertEqual(rows.tracker_rows[0][1], [116, 231, 124, 23])

    def test_a_name_only_row_read_late_on_a_bright_background_still_counts(self):
        # 12-06 17:56 by 无界枢纽 in daylight: the walk started on the bar read at x 144-146; on its second frame the
        # name's OCR box started at 153 (move_tracker_starsea_hub_day.jpg, cut from that frame), past BAR_NAME_X0,
        # and the walk stopped on "the tracker changed". The name-only evidence takes NAME_ONLY_X0 (up to 158).
        day = _tracker_frame("move_tracker_starsea_hub_day.jpg")
        self.assertEqual(tracker_verdict(day, ("·寻找唱诗蓝龙", [153, 232, 96, 19], 0.95)),
                         ("hud", ("寻找唱诗蓝龙",), True))
        self.assertTrue(tracker_verdict(day, ("·寻找唱诗蓝龙", [158, 232, 96, 19], 0.95))[2])
        self.assertFalse(tracker_verdict(day, ("·寻找唱诗蓝龙", [159, 232, 96, 19], 0.95))[2])
        # the far bar's structure keeps BAR_NAME_X0: a name line at 153 with a distance under it is no far bar
        self.assertIsNone(move.quest_bar([(232, 153, "寻找唱诗蓝龙", [153, 232, 96, 19], "寻找唱诗蓝龙"),
                                          (256, 150, move.TRACKER_DISTANCE, [150, 256, 70, 20], "1018米")]))
        self.assertIsNotNone(move.quest_bar([(232, 145, "寻找唱诗蓝龙", [145, 232, 96, 19], "寻找唱诗蓝龙"),
                                             (256, 142, move.TRACKER_DISTANCE, [142, 256, 70, 20], "1018米")]))

    def test_an_unconfirmed_linkage_ends_with_its_arrival_wait(self):
        rt = self.linked_rt(confirm=False)
        move.drop_pending_link(rt)
        self.assertIsNone(rt.android_bar_link)
        rt = self.linked_rt()
        move.drop_pending_link(rt)
        self.assertIsNotNone(move.linked_bar(rt, "starsea"))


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


class FloatStepTests(unittest.TestCase):
    """The float step (orchestrator 2026-12-07 13:35, the maintainer: 「漂浮跳的手势上限你来定」): only at a point the
    route marks as a float, the hold from the model per segment within the cap, a refusal with numbers before any
    input, the jump key's template and clearance on the deciding frame, the airborne frames waited through, the
    landing recognised, the displacement checked, never a second float for one point."""

    ROUTE = [Goal(0, -1), Goal(0, -10, 1.25, jump=True, jump_mode="float")]

    def setUp(self):
        # the step's mechanics on 9-12 u segments, under the model's earlier 3.2 s bound; the verified-hold bound
        # (2.0 s since lead 40) has its own test
        from unittest.mock import patch
        bound = patch.object(move, "FLOAT_MAX_HOLD_S", 3.2)
        bound.start()
        self.addCleanup(bound.stop)

    def test_only_holds_flown_clean_are_planned(self):
        # the orchestrator 12-08 19:1x (lead 42): screen-up floats up to 3.0 s (lead 40's bound was 2.0 s); route 2's
        # 8.39 u and 13.3 u fit, 14.2 u and 17.25 u do not
        from unittest.mock import patch
        real = round(min(move.FLOAT_MAX_S - move.HOLD_MARGIN_S, move.FLOAT_MODEL_HOLD_S), 3)
        self.assertEqual((move.FLOAT_MODEL_HOLD_S, move.FLOAT_ANY_DIRECTION_HOLD_S, real), (3.0, 2.0, 3.0))
        bound = patch.object(move, "FLOAT_MAX_HOLD_S", real)  # setUp's 3.2 lifted for this test
        bound.start()
        self.addCleanup(bound.stop)
        self.assertEqual(move.float_hold(8.39, 1.25)[0], round((8.39 - 0.37) / 4.41, 3))
        self.assertIsNotNone(move.float_hold(13.3, 1.25)[0])
        self.assertIsNotNone(move.float_hold(move.float_distance(3.0), 1.25)[0])
        for distance in (14.2, 17.25):
            with self.subTest(distance=distance):
                hold, predicted, why = move.float_hold(distance, 1.25)
                self.assertIsNone(hold)
                self.assertIn("最长按住 3.0 秒（更长的漂浮还没有验证）", why)
                self.assertAlmostEqual(predicted, move.float_distance(3.0))

    def walk(self, goals=None, world=None, timeout=60, **options):
        world = world or World((0, 0), yaw=0.0)
        walk, io = walker(world, allow_jump=True, allow_float=True, **options)
        return walk.walk(goals or self.ROUTE, (0, 0), timeout), io, world

    def assert_aligned_once(self, io):
        """The walk's joystick steps were exactly one alignment step, before one float, along the float's angle."""
        records = [r for kind, r in io.records if kind == "step"]
        self.assertEqual(len(io.floats), 1)
        self.assertEqual(len(io.steps), 1)
        self.assertEqual((records[0].get("aim"), records[0]["turn"]), ("align", None))
        self.assertLess(io.steps[0]["frame"].number, io.floats[0]["frame"].number)
        self.assertAlmostEqual(io.steps[0]["angle"], io.floats[0]["angle"], places=6)

    def test_the_hold_comes_from_the_model_and_a_segment_that_does_not_fit_is_named(self):
        hold, predicted, why = move.float_hold(9.5, 1.25)  # route 2's longest float
        self.assertEqual((hold, why), (round((9.5 - 0.37) / 4.41, 3), None))
        self.assertAlmostEqual(predicted, 9.5, places=6)
        self.assertEqual(move.float_hold(6.0, 1.0)[0], move.FLOAT_MIN_HOLD_S)  # overshoots 0.32 u, inside 1.0
        hold, predicted, why = move.float_hold(3.34, 1.15)  # route 2's point 31
        self.assertIsNone(hold)
        self.assertIn("会冲过这个点 2.98 单位", why)
        hold, predicted, why = move.float_hold(17.25, 1.2)  # route 8's longest
        self.assertIsNone(hold)
        self.assertIn(f"最长按住 {move.FLOAT_MAX_HOLD_S} 秒", why)
        self.assertEqual(move.FLOAT_MIN_HOLD_S, 1.35)
        self.assertLessEqual(move.FLOAT_MAX_HOLD_S, move.FLOAT_MAX_S - move.HOLD_MARGIN_S)

    def test_routes_are_checked_whole_before_anything(self):
        from navigation.models import load_route
        route2 = move.route_goals(load_route(ROOT / "resource", "xinghai_crystal_2"))
        self.assertIsNone(move.float_plan(route2))  # under 3.2 s, its 3.34 u point 31 a half push (lead 41)
        route = [Goal(0, 0), Goal(0, -1), Goal(0, -3.2, 1.15, jump=True, jump_mode="float")]  # 2.2 u: under the range
        self.assertIn("第 2 个点", move.float_plan(route))
        self.assertIsNone(move.float_plan(self.ROUTE))
        self.assertIn("第一个点", move.float_plan([Goal(0, -5, jump=True, jump_mode="float")]))
        result, io, _world = self.walk(route)
        self.assertEqual((result.outcome, io.observed, io.floats, io.steps), ("refused", 0, [], []))
        self.assertIn("第 2 个点", result.message)
        # without allow_float a float point is refused as before; single hops are no floats
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True)
        result = walk.walk(self.ROUTE, (0, 0), 60)
        self.assertEqual((result.outcome, result.message, io.observed), ("refused", move.FLOAT_REFUSAL, 0))

    def test_one_float_lands_on_the_point(self):
        result, io, world = self.walk()
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(io.floats), 1)
        aligned = move.expected_distance(move.align_seconds())  # from standstill: the alignment step first
        self.assertEqual(io.floats[0]["seconds"], round((10 - aligned - 0.37) / 4.41, 3))
        self.assert_aligned_once(io)  # no correction step needed: the landing was within the radius
        record = [r for kind, r in io.records if kind == "step"][-1]
        self.assertTrue(record["float"])
        self.assertAlmostEqual(record["along"], 10.0 - aligned, places=1)

    def test_airborne_frames_are_waited_through_without_input(self):
        world = World((0, 0), yaw=0.0)
        reader = FakeReader(world)
        result, io, _world = self.walk(world=world, reader=reader)
        airborne = {f.number for f in io.frames if getattr(f, "hidden", ())}
        self.assertTrue(result.ok)
        self.assertGreater(len(airborne), 0)  # frames in the air were seen, nothing sent on them
        self.assertEqual((len(io.floats), len(io.steps)), (1, 1))  # the alignment step and the float
        after = [number for number, _hint, _radius in reader.calls if number > io.floats[0]["frame"].number]
        self.assertTrue(after and after[0] not in airborne)  # the landing fix: a frame with the jump key back

    def test_a_float_hanging_under_the_umbrella_is_waited_for(self):
        # 12-10 00:06: the first real float hung 3.9-4.4 s after the lift and was stopped at the old 4.5 s; a float
        # down from a height hangs longer (the orchestrator: 8.0 s, the upper end unmeasured, risk 499)
        self.assertEqual(move.FLOAT_LAND_WAIT_S, 12.0)  # 8 s until 12-10 (lead 54: route 3 landed 6.7-8.4 s after)
        for air in (4.4, 6.5):
            walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True, allow_float=True)
            io.FLOAT_AIR_S = air
            with self.subTest(air=air):
                result = walk.walk(self.ROUTE, (0, 0), 60)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(len(io.floats), 1)
                self.assertEqual(io.steps[1:], [])  # nothing but the alignment step was sent around the float

    def test_a_landing_under_pickup_notices_is_a_landing_and_the_pickup_wait_follows(self):
        # 12-10 05:35 and 05:47 (route 3): every HUD template back, the jump key's included, only the pickup rows by
        # the joystick; the old landing wait ran out under them (lead 54)
        rows = (((66, 509, 165, 528), "星光结晶×1"), ((65, 543, 165, 566), "星光微尘×1"))
        for air, shown, landed in ((3.0, move.FLOAT_LAND_WAIT_S + 2.0, True),  # landed, notices past the old wait
                                   (move.FLOAT_LAND_WAIT_S + 1.0, move.FLOAT_LAND_WAIT_S + 3.0, False),  # in the air
                                   # landed, the notices outlasting their own wait: the landing never checked, so the
                                   # stop is of the landing class (the resume needs the landing band)
                                   (3.0, 3.0 + move.PICKUP_WAIT_S + 3.0, False)):
            clock = Clock()
            walk, io = walker(World((0, 0), yaw=0.0), clock=clock, allow_jump=True, allow_float=True)
            io.FLOAT_AIR_S = air
            lift = []

            def fragments(n, io=io, clock=clock, lift=lift, shown=shown):
                if not io.floats:
                    return ()
                lift.append(lift[0] if lift else clock())
                return rows if clock() - lift[0] < shown else ()
            io.fragments = fragments
            with self.subTest(air=air):
                result = walk.walk(self.ROUTE, (0, 0), 90)
                self.assertEqual(result.ok, landed, result.message)
                self.assertEqual(len(io.floats), 1)
                if not landed:
                    self.assertIn("没有认出落地" if air > 3.0 else "拾取提示", result.message)
                    self.assertEqual(result.transient, "landing")
                    self.assertIsNotNone(result.flight)

    def test_no_landing_within_the_wait_stops(self):
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world, allow_jump=True, allow_float=True)
        io.FLOAT_AIR_S = move.FLOAT_LAND_WAIT_S + 2
        result = walk.walk(self.ROUTE, (0, 0), 60)
        self.assertEqual(result.outcome, "screen")
        self.assertIn("没有认出落地", result.message)
        self.assert_aligned_once(io)
        for air, landed in ((move.FLOAT_LAND_WAIT_S - 1.0, True), (move.FLOAT_LAND_WAIT_S + 0.3, False)):
            walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True, allow_float=True)
            io.FLOAT_AIR_S = air  # counted from the lift, not from the first frame in the air
            with self.subTest(air=air):
                self.assertEqual(walk.walk(self.ROUTE, (0, 0), 60).ok, landed)
        # a transition class of its own (another hidden element) counts against the same wait from the lift
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True, allow_float=True)
        io.FLOAT_AIR_S = 0.0
        sent = io.float_step

        def then_transitions(*args, **kwargs):
            done = sent(*args, **kwargs)
            io.kinds = [move.TRANSITION] * 30
            return done
        io.float_step = then_transitions
        result = walk.walk(self.ROUTE, (0, 0), 60)
        self.assertIn("没有认出落地", result.message)
        self.assertEqual(len(io.floats), 1)

    def test_unrecognised_frames_while_gliding_are_in_the_air(self):
        # 12-10 06:55:07 (route 3, the float from point 21 to 22): gliding, neither the duck nor a back arrow matched;
        # the walk stopped on that first frame as an unknown screen
        from android import actions, pages
        self.assertEqual(move.AIRBORNE_UNRECOGNISED, f"{pages.SCREEN_KINDS['unknown']}（{actions.UNRECOGNISED}）")
        gliding = ("other", move.AIRBORNE_UNRECOGNISED)
        for frames, ok in ((4, True), (40, False)):
            walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True, allow_float=True)
            io.FLOAT_AIR_S = 0.0
            sent = io.float_step

            def then_gliding(*args, io=io, sent=sent, frames=frames, **kwargs):
                done = sent(*args, **kwargs)
                io.kinds = [gliding] * frames
                return done
            io.float_step = then_gliding
            with self.subTest(frames=frames):
                result = walk.walk(self.ROUTE, (0, 0), 60)
                self.assertEqual(result.ok, ok, result.message)
                self.assertEqual((len(io.floats), len(io.steps)), (1, 1))  # nothing sent on the gliding frames
                if not ok:  # past the landing's deadline: the landing class (resumed only within its band)
                    self.assertIn("没有认出落地", result.message)
                    self.assertEqual(result.transient, "landing")
        # outside a landing, and any other unrecognised reason in one, still stops on its first frame
        for kinds, before_float in (([gliding], True), ([("other", "认不出的画面（大世界的鸭子图标被压暗了，前面可能有认不出的弹窗）")],
                                                        False)):
            walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True, allow_float=True)
            io.FLOAT_AIR_S = 0.0
            name = "step" if before_float else "float_step"  # after the alignment step / after the float
            sent = getattr(io, name)

            def then_other(*args, io=io, sent=sent, kinds=kinds, **kwargs):
                done = sent(*args, **kwargs)
                io.kinds = list(kinds)
                return done
            setattr(io, name, then_other)
            with self.subTest(kinds=kinds):
                result = walk.walk(self.ROUTE, (0, 0), 60)
                self.assertEqual((result.outcome, result.transient), ("screen", ""), result.message)
                self.assertIn("认不出的画面", result.message)

    def test_a_short_landing_stops_as_blocked_and_a_long_or_sideways_one_as_lost(self):
        for gain, side, outcome, words in ((0.42, 0.0, "blocked", "只飞了"), (1.4, 0.0, "lost", "远得多"),
                                           (1.0, 3.5, "lost", "偏离")):
            world = World((0, 0), yaw=0.0)
            world.float_gain, world.float_side = gain, side
            with self.subTest(gain=gain, side=side):
                result, io, _world = self.walk(world=world)
                self.assertEqual(result.outcome, outcome, result.message)
                self.assertIn(words, result.message)
                self.assert_aligned_once(io)

    def test_every_landed_float_gets_its_class(self):
        # item 3 (12-10): long = the first frame after the lift already landed; short = frames in the air and under
        # SHORT_CLASS_FRACTION of the model; otherwise normal
        for gain, air, kind in ((1.0, 1.5, "normal"), (0.85, 1.5, "short"), (0.93, 1.5, "normal"),
                                (1.0, 0.0, "long"), (0.85, 0.0, "long")):
            world = World((0, 0), yaw=0.0)
            world.float_gain = gain
            walk, io = walker(world, allow_jump=True, allow_float=True)
            io.FLOAT_AIR_S = air
            with self.subTest(gain=gain, air=air):
                result = walk.walk(self.ROUTE, (0, 0), 60)
                self.assertTrue(result.ok, result.message)
                self.assertEqual([entry["class"] for entry in walk.float_classes], [kind])
                entry = walk.float_classes[0]
                self.assertEqual(entry["point"], 1)
                self.assertEqual(entry["air_frames"] > 0, air > 0)
                moved = [r for k, r in io.records if k == "moved" and r.get("landed")]
                self.assertEqual([r["float_class"] for r in moved], [kind])
                # a class other than normal keeps every airborne frame it captured (log only); normal and long none
                kept = [(stage, frame) for stage, _reason, frame in io.saved if stage == "android_move_float_air"]
                self.assertEqual(len(kept), entry["air_frames"] if kind == "short" else 0)
                if kept:
                    self.assertTrue(all(frame is not None for _stage, frame in kept))
                    details = [d for d in io.details if d.get("float_class")]
                    self.assertEqual([d["air_index"] for d in details], list(range(1, len(kept) + 1)))
                    self.assertEqual({d["point"] for d in details}, {1})

    def test_the_air_frames_held_per_flight_are_capped(self):
        world = World((0, 0), yaw=0.0)
        world.float_gain = 0.85
        walk, io = walker(world, allow_jump=True, allow_float=True)
        io.FLOAT_AIR_S = 4.0
        with patch.object(move, "AIR_KEEP_MAX", 1):
            self.assertTrue(walk.walk(self.ROUTE, (0, 0), 60).ok)
        self.assertGreater(walk.float_classes[0]["air_frames"], 1)
        self.assertEqual([s for s, _r, _f in io.saved if s == "android_move_float_air"], ["android_move_float_air"])

    def test_a_stopped_landing_still_gets_its_class_and_a_plain_walk_none(self):
        world = World((0, 0), yaw=0.0)
        world.float_gain = 0.42
        walk, io = walker(world, allow_jump=True, allow_float=True)
        result = walk.walk(self.ROUTE, (0, 0), 60)
        self.assertEqual(result.outcome, "blocked")
        self.assertEqual([entry["class"] for entry in walk.float_classes], ["very_short"])  # 42 %: risk 544's kind
        kept = [stage for stage, _reason, _frame in io.saved if stage == "android_move_float_air"]
        self.assertEqual(len(kept), walk.float_classes[0]["air_frames"])  # kept before the stop
        self.assertGreater(len(kept), 0)
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True, allow_float=True)
        self.assertTrue(walk.walk([Goal(0, -3), Goal(0, -6)], (0, 0), 60).ok)
        self.assertEqual(walk.float_classes, [])

    def test_float_class_and_airborne(self):
        self.assertEqual(move.float_class(0, 12.0, 12.0), "long")
        self.assertEqual(move.float_class(2, 0.91 * 12.0, 12.0), "short")
        self.assertEqual(move.float_class(2, 0.92 * 12.0, 12.0), "normal")
        self.assertEqual(move.float_class(1, 14.0, 12.0), "normal")
        self.assertEqual(move.float_class(4, 6.6, 13.22), "very_short")  # risk 544: 12-10 18:12, 50 %

    def test_air_frames_kept_are_bounded(self):
        walk, io = walker(World((0, 0), yaw=0.0))
        frames = [(0.1 * n, object()) for n in range(move.AIR_KEEP_MAX)]
        walk._keep_air(3, "short", 2.0, 80.0, frames)
        self.assertEqual([frame for _s, _r, frame in io.saved], [frame for _t, frame in frames])
        self.assertEqual(io.details[-1]["air_frames"], move.AIR_KEEP_MAX)
        self.assertEqual(move.float_class(2, 0.69 * 12.0, 12.0), "very_short")
        self.assertEqual(move.float_class(2, 0.70 * 12.0, 12.0), "short")
        air = Frame(1, (0, 0))
        air.hidden = ("jump",)
        ground = Frame(2, (0, 0))
        self.assertTrue(move.airborne(Observation(air, "hud", 0.0)))
        self.assertTrue(move.airborne(Observation(air, move.TRANSITION, 0.0, move.HUD_HIDDEN)))
        self.assertFalse(move.airborne(Observation(ground, "hud", 0.0)))
        self.assertFalse(move.airborne(Observation(air, "other", 0.0, "对话")))
        self.assertFalse(move.airborne(Observation(None, "blank", 0.0)))
        self.assertTrue(move.airborne(Observation(ground, "other", 0.0, move.AIRBORNE_UNRECOGNISED)))

    def test_a_landing_captured_after_the_wait_is_never_decided_on(self):
        # Codex l36-r1 finding 1: the wait is one deadline from the lift, checked before every capture, not only on
        # transitions: a clean frame after it (the first capture delayed, or after an airborne one) stops the walk
        for delay, air in ((move.FLOAT_LAND_WAIT_S + 0.5, 0.0), (move.FLOAT_LAND_WAIT_S - 0.4, move.FLOAT_LAND_WAIT_S)):
            walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True, allow_float=True)
            io.FLOAT_AFTER_S, io.FLOAT_AIR_S = delay, air
            with self.subTest(delay=delay, air=air):
                result = walk.walk(self.ROUTE, (0, 0), 60)
                self.assertEqual(result.outcome, "screen")
                self.assertIn("没有认出落地", result.message)
                self.assert_aligned_once(io)

    def test_short_or_long_within_the_model_walks_the_rest_and_never_floats_twice(self):
        # 0.817: 1.83 u short of a 1.25 u radius (flight 3a's sideways error): the correction step is 0.595 s, long
        # enough for a hop, and still hops never (Codex l36-r1 finding 2)
        for gain in (0.85, 1.15, 0.817):
            world = World((0, 0), yaw=0.0)
            world.float_gain = gain
            with self.subTest(gain=gain):
                result, io, _world = self.walk(world=world)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(len(io.floats), 1)
                self.assertGreater(len(io.steps), 0)
                self.assertTrue(all(step["jump_at"] is None for step in io.steps))

    def test_each_float_point_gets_its_own_float(self):
        goals = [Goal(0, -1), Goal(0, -9, 1.2, jump=True, jump_mode="float"),
                 Goal(0, -17, 1.2, jump=True, jump_mode="float")]
        result, io, _world = self.walk(goals)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(io.floats), 2)

    def test_a_float_is_decided_on_a_settled_fix(self):
        # the float point not the last one: a last point is settled for its own arrival anyway
        goals = [Goal(0, -4), Goal(0, -13, 1.25, jump=True, jump_mode="float"), Goal(0, -15)]
        result, io, _world = self.walk(goals)
        self.assertTrue(result.ok, result.message)
        first_float = io.floats[0]["frame"]
        before = [step for step in io.steps if step["frame"].number < first_float.number]
        self.assertGreater(len(before), 0)
        last_step_end = io.captured[before[-1]["frame"].number] + before[-1]["seconds"] + io.OVERHEAD_S
        self.assertGreaterEqual(io.started[first_float.number] - last_step_end, move.SETTLE_S - 1e-9)

    def test_the_jump_key_must_be_whole_and_clear_on_the_deciding_frame(self):
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world, allow_jump=True, allow_float=True)
        observe = io.observe

        def hidden_jump():
            obs = observe()
            obs.frame.hidden = ("jump",)
            return replace(obs, kind="hud")  # whatever the class says: the template decides
        io.observe = hidden_jump
        result = walk.walk(self.ROUTE, (0, 0), 60)
        self.assertEqual((result.outcome, io.floats), ("screen", []))
        self.assertIn("跳跃键没有完整露出", result.message)
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True, allow_float=True)
        io.fragments = lambda number: (((900, 600, 960, 625), "确认"),)  # text by the jump key (not its icon's noise)
        result = walk.walk(self.ROUTE, (0, 0), 60)
        self.assertEqual((result.outcome, io.floats), ("screen", []))
        self.assertIn("按键上或旁边有文字", result.message)

    def test_an_expired_decision_sends_nothing_and_decides_again(self):
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world, allow_jump=True, allow_float=True)
        io.float_results = [move.DecisionExpired("aged out"), True]
        result = walk.walk(self.ROUTE, (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(io.floats), 1)

    def test_a_mistimed_press_stops_the_walk(self):
        from android.gesture import GestureMistimed
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world, allow_jump=True, allow_float=True)
        io.float_results = [GestureMistimed("late press")]
        result = walk.walk(self.ROUTE, (0, 0), 60)
        self.assertEqual(result.outcome, "stopped")
        self.assertIn("没按准时间", result.message)
        self.assertEqual((io.floats, len(io.steps)), ([], 1))  # only the alignment step went out before it
        self.assertEqual(result.steps[-1]["mistimed"], "late press")

    def test_a_float_needs_time_for_itself_and_its_landing(self):
        result, io, _world = self.walk(timeout=4.0)
        self.assertEqual((result.outcome, io.floats), ("timeout", []))

    def test_a_cut_short_float_stops(self):
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world, allow_jump=True, allow_float=True)
        io.float_results = [False]
        result = walk.walk(self.ROUTE, (0, 0), 60)
        self.assertEqual((result.outcome, len(io.floats)), ("stopped", 1))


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


class StuckTests(unittest.TestCase):
    """Caught in the terrain at a take-off point (risk 529, the orchestrator 12-10 11:1x): after STUCK_STALLS of the
    float point's own steps under the STALL threshold, one probe step back along the arrival segment, one jump in
    place (the stick at STUCK_JUMP_MAGNITUDE the same way back), the probe once more, then the stop; moved at either
    probe: the next gesture may turn at most STUCK_TURN_MAX_DEG from the probe; once per float point."""

    TAKEOFF, POINT = Goal(0, 0, 1.25), Goal(0, -10, 1.25, jump=True, jump_mode="float")

    @staticmethod
    def near(angle, target):
        return move.turn_angle(angle, target) < 45

    def walk(self, moves, goals=None, start=(0, 0), arrival=None, prompts=None, state=None):
        """``moves(k, angle, magnitude)``: whether the k-th joystick step (from 0) moves the character (a number: it
        moves that many times the model's distance, a slide; risk 529's probe counts as moved only above the jitter)."""
        world = World(start, yaw=0.0)
        walk, io = walker(world, allow_jump=True, allow_float=True)
        walk.arrival_from = arrival
        walk._stuck.update(state or {})
        sent = io.step

        def step(frame, angle, seconds, jump_at, **kwargs):
            went = moves(len(io.steps), angle, kwargs.get("magnitude", 1.0))
            world.blocked, gain = not went, world.gain
            if not isinstance(went, bool):
                world.gain = float(went)
            try:
                return sent(frame, angle, seconds, jump_at, **kwargs)
            finally:
                world.blocked, world.gain = False, gain
        io.step = step
        if prompts is not None:
            io.prompts = lambda number: prompts(io)
        result = walk.walk(goals or [self.TAKEOFF, self.POINT], start, 60)
        records = [r for kind, r in io.records if kind == "step"]
        aims = [("float" if r.get("float") else r.get("aim", "")) for r in records]
        return result, io, records, aims

    def test_constants(self):
        self.assertEqual((move.STUCK_STALLS, move.STUCK_JUMP_MAGNITUDE, move.STUCK_TURN_MAX_DEG), (2, 0.05, 60.0))
        self.assertGreater(move.STUCK_JUMP_S, move.JUMP_AT_S + 0.2)
        self.assertEqual(move.STUCK_STOP, "角色卡在地形里，推摇杆位置不变")

    def test_nothing_moves_probe_jump_probe_then_the_stop(self):
        # arrived from the west (the route point before the take-off point): back = west (screen left, 180)
        north = lambda k, angle, magnitude: not self.near(angle, 270) and not self.near(angle, 180)
        result, io, records, aims = self.walk(north, goals=[Goal(-8, 0), self.TAKEOFF, self.POINT], start=(-8, 0))
        self.assertEqual(result.outcome, "blocked", result.message)
        self.assertTrue(result.message.startswith(move.STUCK_STOP), result.message)
        self.assertEqual(aims[-5:], ["align", "align", "probe", "jump", "probe"])
        self.assertEqual(io.floats, [])
        probe, jump, again = io.steps[-3:]
        for gesture in (probe, jump, again):
            self.assertAlmostEqual(move.turn_angle(gesture["angle"], 180.0), 0.0, places=6)  # never forward/sideways
        self.assertEqual((probe["magnitude"], probe["jump_at"], probe["seconds"]), (1.0, None, move.align_seconds()))
        self.assertEqual((jump["magnitude"], jump["jump_at"], jump["seconds"]),
                         (move.STUCK_JUMP_MAGNITUDE, move.JUMP_AT_S, move.STUCK_JUMP_S))
        self.assertEqual(records[-2]["magnitude"], move.STUCK_JUMP_MAGNITUDE)
        self.assertEqual(again["magnitude"], 1.0)
        self.assertEqual(io.saved[-1][0], "android_move_blocked")
        self.assertEqual(io.details[-1]["point"], 2)
        # each step of the way out judged on a settled frame
        for k in (-3, -2, -1):
            lift = io.captured[io.steps[k]["frame"].number] + io.steps[k]["seconds"] + io.OVERHEAD_S
            later = [f for f in io.frames if io.started[f.number] >= lift]
            self.assertTrue(any(io.started[f.number] - lift >= move.SETTLE_S - 1e-9 for f in later))

    def test_the_first_probe_moves_and_a_wide_turn_after_it_stops(self):
        north = lambda k, angle, magnitude: 2.0 if self.near(angle, 180) else not self.near(angle, 270)  # a slide
        result, io, records, aims = self.walk(north, goals=[Goal(-8, 0), self.TAKEOFF, self.POINT], start=(-8, 0))
        self.assertEqual(result.outcome, "blocked", result.message)
        self.assertTrue(result.message.startswith(move.STUCK_TURN_STOP), result.message)
        self.assertEqual(aims[-3:], ["align", "align", "probe"])
        self.assertEqual(io.floats, [])

    def test_the_second_probe_after_the_jump_moves(self):
        wests = []

        def moves(k, angle, magnitude):
            if self.near(angle, 180):
                wests.append(k)
                return 2.0 if len(wests) >= 3 else False  # the probe and the jump stuck, the second probe slides
            return not self.near(angle, 270)
        result, io, records, aims = self.walk(moves, goals=[Goal(-8, 0), self.TAKEOFF, self.POINT], start=(-8, 0))
        self.assertTrue(result.message.startswith(move.STUCK_TURN_STOP), result.message)
        self.assertEqual(aims[-5:], ["align", "align", "probe", "jump", "probe"])

    def test_a_probe_that_moves_within_60_degrees_of_the_float_floats(self):
        # a walk starting at the take-off point (a cut or resumed walk): the arrival segment from arrival_from
        moves = lambda k, angle, magnitude: 2.0 if k >= 2 else False  # the probe slides 1.24 u
        result, io, records, aims = self.walk(moves, arrival=Goal(0.5, -6))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(aims, ["align", "align", "probe", "float"])
        self.assertAlmostEqual(records[2]["bearing"], round(move.bearing(0.5, -6), 1), places=1)

    def test_the_minimap_jitter_decides_moved_and_did_not_move(self):
        self.assertEqual(move.MINIMAP_JITTER_U, 1.0)
        self.assertEqual(move.stuck_threshold(move.align_seconds()), 1.0)  # 0.62 u: never measurable alone
        # a probe that went the model's 0.62 u (or read one pixel in both axes) is "did not move": jump, probe, stop
        for gain in (1.0, 1.6):  # 0.62 and 0.99 u
            with self.subTest(gain=gain):
                moves = lambda k, angle, magnitude: gain if self.near(angle, 180) else not self.near(angle, 270)
                result, io, records, aims = self.walk(moves, goals=[Goal(-8, 0), self.TAKEOFF, self.POINT],
                                                      start=(-8, 0))
                self.assertTrue(result.message.startswith(move.STUCK_STOP), result.message)
                self.assertEqual(aims[-3:], ["probe", "jump", "probe"])

    def test_an_own_step_between_the_stall_threshold_and_the_jitter_leaves_the_count(self):
        # align steps reading 0.0, then 0.45 (above the STALL threshold, under the jitter and under the float's lead:
        # cannot tell), then 0.0: the way out after the third (before 12-10 14:5x the 0.45 reset the count)
        reads = {0: 0.0, 1: 0.45 / 0.62, 2: 0.0}
        aligns = []

        def moves(k, angle, magnitude):
            if self.near(angle, 270):
                aligns.append(k)
                went = reads.get(len(aligns) - 1, 0.0)
                return went if went else False
            return not self.near(angle, 180)
        result, io, records, aims = self.walk(moves, goals=[Goal(-8, 0), self.TAKEOFF, self.POINT], start=(-8, 0))
        self.assertEqual(aims.count("align"), 3, aims)
        self.assertEqual(aims[aims.index("probe") - 1], "align")

    def test_no_arrival_segment_no_probe(self):
        result, io, records, aims = self.walk(lambda k, angle, magnitude: False)
        self.assertEqual(result.outcome, "blocked")
        self.assertTrue(result.message.startswith(move.STUCK_STOP + "（不知道"), result.message)
        self.assertEqual(aims, ["align", "align"])

    def test_once_per_float_point(self):
        result, io, records, aims = self.walk(lambda k, angle, magnitude: False, arrival=Goal(0.5, -6),
                                              state={1: ["done", 0.0]})
        self.assertEqual(aims, ["align", "align", "align"])
        self.assertIn(f"连续 {move.STALL_STEPS} 步几乎没有移动", result.message)

    def test_text_on_the_jump_key_stops_before_the_probe(self):
        jx, jy = move.DEFAULT_LAYOUT.jump
        extent = (jx - 10, jy - 10, jx + 10, jy + 10)
        self.assertTrue(move.controls_clear(extent, jump=False))
        self.assertFalse(move.controls_clear(extent, jump=True))
        result, io, records, aims = self.walk(lambda k, angle, magnitude: False, arrival=Goal(0.5, -6),
                                              prompts=lambda io: (extent,) if len(io.steps) >= 2 else ())
        self.assertEqual(result.outcome, "screen", result.message)
        self.assertEqual(aims, ["align", "align"])
        self.assertEqual(len(io.steps), 2)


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


class TakeoffOverrideTests(unittest.TestCase):
    """Android-side take-off positions (the orchestrator 12-10 14:5x): route 1's point 6 beside the pier's corner."""

    def test_route_1_point_6_stands_north_of_the_pier_and_nothing_else_changes(self):
        # the table is empty since risk 537 (point 6 back at its recorded place); the mechanism as 535 left it
        from navigation.models import load_route
        from android.paths import RESOURCE_ROOT
        route = load_route(RESOURCE_ROOT / "resource", "xinghai_crystal_1")
        self.assertEqual(move.TAKEOFF_OVERRIDES, {})
        recorded = move.route_goals(route)[6]
        self.assertEqual((recorded.x, recorded.y, recorded.radius), (1587.2, 1154.8, 1.2))
        with patch.dict(move.TAKEOFF_OVERRIDES, {("xinghai_crystal_1", 6): (1587.4, 1153.2, 1.0)}):
            goals = move.route_goals(route)
            self.assertEqual((goals[6].x, goals[6].y, goals[6].radius, goals[6].action), (1587.4, 1153.2, 1.0, "wait"))
            for index, (goal, point) in enumerate(zip(goals, route.points)):
                if index != 6:
                    self.assertEqual((goal.x, goal.y, goal.radius), (point.x, point.y, point.radius), index)
            self.assertIsNone(move.float_plan(goals))
            line = math.dist((goals[6].x, goals[6].y), (goals[7].x, goals[7].y))
            self.assertAlmostEqual(line, 12.67, places=2)  # the float line from the override
            self.assertEqual(move.float_push(line, goals[7].radius)[3], None)
            for other in (2, 3, 5):
                plain = load_route(RESOURCE_ROOT / "resource", f"xinghai_crystal_{other}")
                self.assertEqual([(g.x, g.y, g.radius) for g in move.route_goals(plain)],
                                 [(p.x, p.y, p.radius) for p in plain.points])

    def test_an_override_off_a_plain_take_off_point_refuses_the_route(self):
        from navigation.models import load_route
        from android.paths import RESOURCE_ROOT
        route = load_route(RESOURCE_ROOT / "resource", "xinghai_crystal_1")
        for index in (7, 8, 53, 4, 37):  # a float point, not before a float, the last, before a hop, a float before a float
            with self.subTest(index=index), \
                    patch.dict(move.TAKEOFF_OVERRIDES, {("xinghai_crystal_1", index): (0.0, 0.0, 1.0)}, clear=True):
                with self.assertRaises(ValueError):
                    move.route_goals(route)


class HopLeadTests(unittest.TestCase):
    """Risk 537: route 1's hop at point 5 onto the raised platform pressed later in the push (HOP_LEADS)."""

    def test_route_1_point_5_hops_later_and_nothing_else_changes(self):
        from navigation.models import load_route
        self.assertEqual(move.HOP_LEADS, {("xinghai_crystal_1", 5): 1.6})
        route = load_route(ROOT / "resource", "xinghai_crystal_1")
        goals = move.route_goals(route)
        self.assertEqual((goals[5].jump, goals[5].jump_mode, goals[5].hop_lead), (True, "single", 1.6))
        self.assertEqual([i for i, g in enumerate(goals) if g.hop_lead], [5])
        self.assertEqual([(g.x, g.y, g.radius) for g in goals], [(p.x, p.y, p.radius) for p in route.points])
        for other in (2, 3, 5):
            plain = move.route_goals(load_route(ROOT / "resource", f"xinghai_crystal_{other}"))
            self.assertFalse(any(g.hop_lead for g in plain), other)

    def test_routes_2_and_3_hops_are_as_before(self):
        # 537 changes the hop's time only at (route 1, point 5): every jump point of routes 2 and 3 keeps all its
        # fields, no hop lead, and hop_at gives JUMP_AT_S for it whatever the step
        from dataclasses import astuple
        from navigation.models import load_route
        for number in (2, 3):
            route = load_route(ROOT / "resource", f"xinghai_crystal_{number}")
            goals = move.route_goals(route)
            with patch.dict(move.HOP_LEADS, {}, clear=True):
                before = move.route_goals(route)
            self.assertEqual([astuple(g) for g in goals], [astuple(g) for g in before], number)
            for goal in goals:
                if goal.jump:
                    self.assertEqual(goal.hop_lead, 0.0)
                    for seconds, remaining in ((0.6, 2.0), (0.95, 4.03), (1.2, 7.0)):
                        self.assertEqual(move.hop_at(seconds, remaining, goal.hop_lead), move.JUMP_AT_S)

    def test_a_lead_off_a_single_hop_point_refuses_the_route(self):
        from navigation.models import load_route
        route = load_route(ROOT / "resource", "xinghai_crystal_1")
        for index, lead in ((4, 1.6), (7, 1.6), (6, 1.6), (54, 1.6), (5, 0.0)):  # plain, float, plain, past the end, none
            with self.subTest(index=index, lead=lead), \
                    patch.dict(move.HOP_LEADS, {("xinghai_crystal_1", index): lead}, clear=True):
                with self.assertRaises(ValueError):
                    move.route_goals(route)

    def test_hop_at(self):
        self.assertEqual(move.hop_at(0.95, 4.03, 0.0), move.JUMP_AT_S)
        self.assertAlmostEqual(move.hop_at(0.95, 4.03, 1.6), move.DEAD_S + (4.03 - 1.6) / move.SPEED_U_S, places=3)
        self.assertEqual(move.hop_at(0.95, 1.0, 1.6), move.JUMP_AT_S)  # already within the lead: as early as allowed
        self.assertEqual(move.hop_at(0.7, 4.03, 1.6), round(0.7 - move.HOP_TAIL_S, 3))  # the push goes on after it

    def test_the_walker_sends_the_later_hop(self):
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True)
        self.assertTrue(walk.walk([Goal(0, -4.03, jump=True, jump_mode="single", hop_lead=1.6)], (0, 0), 60).ok)
        step = io.steps[0]
        self.assertGreater(step["jump_at"], move.JUMP_AT_S + 0.2)
        self.assertEqual(step["jump_at"], move.hop_at(step["seconds"], 4.03, 1.6))
        self.assertLessEqual(step["jump_at"] + move.HOP_TAIL_S, step["seconds"] + 1e-9)
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True)
        self.assertTrue(walk.walk([Goal(0, -4.03, jump=True, jump_mode="single")], (0, 0), 60).ok)
        self.assertEqual(io.steps[0]["jump_at"], move.JUMP_AT_S)  # without a lead: as before


class EdgeHopTests(unittest.TestCase):
    """Risk 539: every step towards route 3's point 12 that starts within EDGE_HOP_U of it carries the single hop at
    JUMP_AT_S, at most EDGE_HOP_STEPS of them; nothing else of routes 2 and 3 changes."""

    POINT = Goal(0, -3.0, 1.2, edge_hop_u=3.5, edge_hop_steps=3)

    def test_route_3_point_12_only_and_nothing_else_changes(self):
        from dataclasses import astuple
        from navigation.models import load_route
        self.assertEqual(move.EDGE_HOPS, {("xinghai_crystal_3", 12): (5.0, 3)})
        for number in (1, 2, 3, 5):
            route = load_route(ROOT / "resource", f"xinghai_crystal_{number}")
            goals = move.route_goals(route)
            with patch.dict(move.EDGE_HOPS, {}, clear=True):
                before = move.route_goals(route)
            marked = [i for i, g in enumerate(goals) if g.edge_hop_u or g.edge_hop_steps]
            self.assertEqual(marked, [12] if number == 3 else [], number)
            if number == 3:
                self.assertEqual((goals[12].edge_hop_u, goals[12].edge_hop_steps), (5.0, 3))
                self.assertEqual(replace(goals[12], edge_hop_u=0.0, edge_hop_steps=0), before[12])
                goals = goals[:12] + goals[13:]
                before = before[:12] + before[13:]
            self.assertEqual([astuple(g) for g in goals], [astuple(g) for g in before], number)

    def test_an_entry_off_a_plain_point_refuses_the_route(self):
        from navigation.models import load_route
        route = load_route(ROOT / "resource", "xinghai_crystal_3")
        for index, value in ((13, (3.5, 3)), (99, (3.5, 3)), (12, (1.2, 3)), (12, (3.5, 0))):  # jump, past, radius, 0
            with self.subTest(index=index, value=value), \
                    patch.dict(move.EDGE_HOPS, {("xinghai_crystal_3", index): value}, clear=True):
                with self.assertRaises(ValueError):
                    move.route_goals(route)

    def test_a_step_from_within_the_bound_hops_at_jump_at_s(self):
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True)
        self.assertTrue(walk.walk([self.POINT], (0, 0), 60).ok)
        self.assertEqual(io.steps[0]["jump_at"], move.JUMP_AT_S)
        self.assertGreaterEqual(io.steps[0]["seconds"], move.UNSTUCK_MIN_S)
        records = [record for kind, record in io.records if kind == "step"]
        self.assertEqual(records[0].get("edge_hop"), 1)
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True)  # from the edge, a short step: held for the hop
        self.assertTrue(walk.walk([replace(self.POINT, y=-1.6)], (0, 0), 60).ok)
        self.assertLess(move.step_seconds(1.6), move.UNSTUCK_MIN_S)
        self.assertEqual((io.steps[0]["jump_at"], io.steps[0]["seconds"]), (move.JUMP_AT_S, move.UNSTUCK_MIN_S))

    def test_no_hop_from_beyond_the_bound_nor_without_jumps_nor_without_the_entry(self):
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True)
        self.assertTrue(walk.walk([replace(self.POINT, y=-3.6)], (0, 0), 60).ok)
        self.assertIsNone(io.steps[0]["jump_at"])
        walk, io = walker(World((0, 0), yaw=0.0))
        self.assertTrue(walk.walk([self.POINT], (0, 0), 60).ok)
        self.assertTrue(all(step["jump_at"] is None for step in io.steps))
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True)
        self.assertTrue(walk.walk([Goal(0, -3.0, 1.2)], (0, 0), 60).ok)
        self.assertTrue(all(step["jump_at"] is None for step in io.steps))

    def test_the_step_from_the_edge_hops_too_and_at_most_three(self):
        world = World((0, 0), yaw=0.0, blocked=True)
        walk, io = walker(world, allow_jump=True)
        result = walk.walk([self.POINT], (0, 0), 60)
        self.assertEqual(result.outcome, "blocked")
        records = [record for kind, record in io.records if kind == "step"]
        self.assertEqual([r.get("edge_hop") for r in records if r.get("edge_hop")], [1, 2, 3])
        self.assertEqual([step["jump_at"] for step in io.steps[:3]], [move.JUMP_AT_S] * 3)
        self.assertTrue(all(r.get("edge_hop") is None for r in records[3:]))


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
            walk._lift_at = 5.0
            walk._push_yaw = (5.0, 10.0, True)
            nudge = walk._weak_nudge(1, Goal(0, 0, 0.95), replace(point, water=water), fix)
            with self.subTest(water=water):
                self.assertEqual(nudge if nudge is None else nudge[0], expected)


class ReachTests(unittest.TestCase):
    """Over-travel (the orchestrator's decision of 12-07 21:1x): the joystick's end at JOYSTICK_REACH x the ring, cut
    back per direction to stay on the screen and clear of the other controls, never under the ring; the clearance rule
    covers the whole travel; every step logs its reach."""

    def test_every_direction_gets_the_full_reach_with_the_default_layout_but_below_the_ring(self):
        # lead 40's device check: an end below the ring's lowest point (y 645) loses the push, so a downward
        # direction gets the largest reach whose end stays at or above it; every other direction the full 1.8
        self.assertEqual(move.JOYSTICK_REACH, 1.8)
        for angle in range(360):
            reach = move.joystick_reach(angle)
            sin = math.sin(math.radians(angle))
            x = 212 + reach * 73 * math.cos(math.radians(angle))
            y = 572 + reach * 73 * sin
            want = 1.8 if sin <= 1 / 1.8 else math.floor(round(1 / sin / 0.05, 6)) * 0.05
            with self.subTest(angle=angle):
                self.assertAlmostEqual(reach, round(max(1.0, want), 3))
                self.assertTrue(80 <= x <= 344 and 440 <= y <= 645 + 1e-6)
        for angle, reach in ((90, 1.0), (45, 1.4), (135, 1.4), (30, 1.8), (0, 1.8), (270, 1.8), (180, 1.8)):
            with self.subTest(angle=angle):
                self.assertEqual(move.joystick_reach(angle), reach)
        self.assertAlmostEqual(move.joystick_travel_px(), 131.4)

    def test_a_direction_is_cut_back_at_the_edge_and_by_another_control_never_under_the_ring(self):
        L = move.DEFAULT_LAYOUT
        cases = [(replace(L, joystick=(1150, 300)), 0, 1.7),    # the right edge: x <= 1275
                 (replace(L, joystick=(212, 600)), 90, 1.0),    # below the ring's own lowest point
                 (replace(L, joystick=(212, 600)), 270, 1.8),
                 (replace(L, joystick=(750, 537)), 0, 1.4),     # the jump button's badge box (x 893) + 40 px
                 (replace(L, joystick=(800, 537)), 0, 1.0),     # no reach clears it: the ring itself
                 (replace(L, joystick=(160, 300)), 270, 1.0),   # the minimap
                 (replace(L, joystick=(420, 612)), 0, 1.7),     # the bell's box (x 586) - 40 px
                 (replace(L, joystick=(1087, 450)), 90, 1.0)]   # the sprint button's box
        for layout, angle, reach in cases:
            with self.subTest(centre=layout.joystick, angle=angle):
                self.assertEqual(move.joystick_reach(angle, layout), reach)

    def test_the_runtime_step_sends_and_the_walker_logs_the_reach(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from android import gesture
        io = move.RuntimeIo(SimpleNamespace())
        with patch.object(gesture, "joystick_step", return_value=True) as sent, \
                patch.object(move, "joystick_reach", return_value=1.35):
            self.assertTrue(io.step("frame", 200.0, 1.0, None, not_after=5.0))
        self.assertEqual(sent.call_args.kwargs, {"not_after": 5.0, "reach": 1.35})
        walk, fake = walker(World((0, 0), yaw=0.0))
        self.assertTrue(walk.walk([Goal(0, -6)], (0, 0), 60).ok)
        records = [r for kind, r in fake.records if kind == "step"]
        self.assertTrue(records and all(r["reach"] == 1.8 for r in records))
        walk, fake = walker(World((0, 0), yaw=0.0), allow_jump=True, allow_float=True)
        self.assertTrue(walk.walk([Goal(0, -1), Goal(0, -8.5, 1.25, jump=True, jump_mode="float")], (0, 0), 60).ok)
        self.assertEqual([r.get("reach") for kind, r in fake.records if kind == "step"], [1.8, 1.8])

    def test_the_clearance_covers_the_whole_travel(self):
        # a prompt or dropped text 150 px from the joystick's centre: outside the old ring's clearance (113 px),
        # inside the travel's (171 px)
        near, far = (212 - 150 - 20, 560, 212 - 150, 580), (212 - 175 - 20, 560, 212 - 175, 580)
        self.assertFalse(move.controls_clear(near))
        self.assertTrue(move.controls_clear(far))
        frame = object()
        # the bottom-left corner's own readings (the UID row, the ping, the badge) are icon noise, as on the jump key;
        # there only Latin letters and digits: any CJK glyph (a dialogue's, a prompt's) or other sign there stops, and
        # so does Latin text reaching out of the boxes
        for extent, text, clear in (((0, 692, 98, 719), "UID123456789", True), ((0, 692, 98, 719), "UID:123456789", True),
                                    ((120, 696, 170, 717), "Hms", True), ((120, 696, 170, 717), "43 ms", True),
                                    ((44, 652, 77, 681), "Q", True), ((120, 696, 170, 717), "确认", False),
                                    ((120, 696, 170, 717), "跳", False), ((44, 652, 77, 681), "继", False),
                                    ((44, 652, 77, 681), "Q!", False), ((120, 696, 170, 717), "", False),
                                    ((120, 660, 170, 717), "Hms", False), ((30, 652, 77, 681), "Q", False)):
            obs = move.Observation(frame, "hud", 0.0, fragments=((extent, text),))
            with self.subTest(text=text):
                self.assertEqual(move.contacts_clear(obs), clear)
        for extent, clear in ((near, False), (far, True)):
            obs = move.Observation(frame, "hud", 0.0, fragments=((extent, "X"),))
            with self.subTest(extent=extent):
                self.assertEqual(move.contacts_clear(obs), clear)


def _frame(name):
    import cv2
    import numpy as np
    crop = cv2.imread(str(FIXTURES / name))
    frame = np.zeros((720, 1280, 3), np.uint8)
    frame[11:211, 60:260] = crop  # where it was cut from (minimap pivot (159.6, 110.8))
    return frame


TRACKER_CROP_AT = (100, 220)  # where the move_tracker_*.jpg crops were cut from their 1280x720 frames
STARSEA_NAME = ("·登上鸣鸣列车", [126, 231, 126, 23], 0.971)  # phase0/hud-1280x720.png (星海), as read
HUD_WITHOUT_TRACKER = tuple(row for row in HUD_TEXT if row[0] not in ("登上鸣鸣列车", "1049米"))


def _tracker_frame(name):
    """A 1280x720 frame (flat grey) with a saved tracker crop at its place."""
    import cv2
    import numpy as np
    crop = cv2.imread(str(FIXTURES / name))
    frame = np.full((720, 1280, 3), 90, np.uint8)
    x, y = TRACKER_CROP_AT
    frame[y:y + crop.shape[0], x:x + crop.shape[1]] = crop
    return frame


def tracker_verdict(frame, *rows):
    from android.actions import Screen
    verdict = move.classify_text(Screen("hud", {"duck": [30, 18, 54, 54]}),
                            lambda node, override=None: Ocr([Row(*row) for row in (*HUD_WITHOUT_TRACKER, *rows)]),
                            frame)
    return verdict.kind, verdict.regions, verdict.name_only


class NameOnlyTrackerTests(unittest.TestCase):
    """星海: the tracked quest is in another map and the tracker shows its name without a distance row (phase0 and
    the survey frames). Such a first frame walks only with the distance row positively empty; later frames keep the
    shape exactly. Crops: move_tracker_starsea.jpg (phase0), move_tracker_starsea_shore.jpg (survey/jump/j4, the
    shoreline behind the row), move_tracker_distance_unread.jpg (m2-rl10b t18: 「1040米」 drawn, OCR read no
    distance)."""

    @classmethod
    def setUpClass(cls):
        cls.starsea = _tracker_frame("move_tracker_starsea.jpg")

    def test_the_real_starsea_tracker_is_a_name_with_positively_no_distance(self):
        self.assertEqual(tracker_verdict(self.starsea, STARSEA_NAME), ("hud", ("登上鸣鸣列车",), True))
        shore = _tracker_frame("move_tracker_starsea_shore.jpg")
        self.assertEqual(tracker_verdict(shore, ("登上鸣鸣列车", [144, 231, 106, 23], 0.913))[2], True)

    def test_the_tree_platforms_floor_is_still_an_empty_row(self):
        # 12-06 19:46: the floor stripes of the round platform by the 星忆晶树 behind the empty row (0.0995) stopped
        # the walk at point 5; the threshold 0.14 (orchestrator) passes them and still refuses a drawn distance
        floor = _tracker_frame("move_tracker_starsea_tree_platform.jpg")
        edges = move.edge_fraction(floor, move.distance_area([144, 231, 108, 23]))
        self.assertTrue(0.08 < edges <= move.DISTANCE_EDGE_MAX, edges)
        self.assertTrue(tracker_verdict(floor, ("·寻找唱诗蓝龙", [144, 231, 108, 23], 0.95))[2])
        # (12-10, option A for one night: 0.17, under the drawn-but-unread 0.22; the drawn and read ones from 0.148 are
        # refused by their OCR row)
        self.assertLess(move.DISTANCE_EDGE_MAX, 0.22)

    def test_an_unread_distance_is_not_an_empty_row(self):
        frame = _tracker_frame("move_tracker_distance_unread.jpg")
        self.assertEqual(tracker_verdict(frame, ("·登上呜鸣列车", [134, 227, 120, 28], 0.872)),
                         ("hud", ("登上鸣鸣列车",), False))
        self.assertGreater(move.edge_fraction(frame, move.distance_area([134, 227, 120, 28])),
                           move.DISTANCE_EDGE_MAX)

    def test_the_name_row_must_be_a_plain_quest_name(self):
        for text in ("交谈", "鸣鸣列车"[:3]):  # too short: no name-only evidence
            with self.subTest(text):
                self.assertFalse(tracker_verdict(self.starsea, (text, [126, 231, 126, 23]))[2])
        # (ii), adopted: on 星海 a deny word no longer refuses a name-only bar; a tap prompt (TAP_WORDS) still does,
        # and off 星海 the deny word refuses as before
        for text, on_starsea in (("前往鸣鸣列车", "ok"), ("点击继续游戏", "stop"), ("点按鸣鸣列车", "stop")):
            with self.subTest(text):
                kind, regions, name_only = tracker_verdict(self.starsea, (text, [126, 231, 126, 23]))
                self.assertTrue(name_only)
                obs = Observation(Frame(1, (0, 0)), kind, 0.0, regions=regions, name_only=name_only)
                self.assertEqual(move.first_frame_rule(obs, FakeReader(World((0, 0))), "starsea")[0], on_starsea)
                self.assertEqual(move.first_frame_rule(obs, FakeReader(World((0, 0))), "miraland")[:2],
                                 ("stop", move.NAME_ONLY_DENIED))

    def test_anything_else_in_the_tracker_or_its_distance_row_is_no_empty_row(self):
        cases = {
            "a weak marker glyph over the tracker": (("▼", [256, 236, 14, 14], 0.4),),
            "a weak row in the distance row": (("1", [140, 258, 10, 18], 0.3),),
            "the distance read": (("1044米", [129, 255, 79, 24], 1.0),),
            "two name rows": (("登上鸣鸣列车", [126, 205, 126, 23]),),
        }
        for name, rows in cases.items():
            with self.subTest(name):
                self.assertFalse(tracker_verdict(self.starsea, STARSEA_NAME, *rows)[2])
        self.assertFalse(tracker_verdict(None, STARSEA_NAME)[2])  # no frame, no evidence
        flat = _tracker_frame("move_tracker_starsea.jpg")
        flat[258:278, 130:200:6] = 255  # stroke-like pixels in the distance row OCR did not read
        self.assertFalse(tracker_verdict(flat, STARSEA_NAME)[2])

    def test_a_short_distance_row_is_a_distance(self):
        # Route review round 2, finding 6: 1米 / 3米 (two characters, under counts_as_text's floor) count as the
        # distance row instead of being dropped as noise, so the tracker is no name-only tracker.
        for text in ("1米", "3米", "12米"):
            with self.subTest(text):
                self.assertEqual(tracker_verdict(self.starsea, STARSEA_NAME, (text, [129, 255, 30, 24], 0.9)),
                                 ("hud", ("登上鸣鸣列车", move.TRACKER_DISTANCE), False))
        # at any score: the row is recognised before the score and counts_as_text filters
        for text, score in (("3米", 0.3), ("◆1米", 0.5)):
            with self.subTest(text=text, score=score):
                self.assertEqual(tracker_verdict(self.starsea, STARSEA_NAME, (text, [129, 255, 30, 24], score)),
                                 ("hud", ("登上鸣鸣列车", move.TRACKER_DISTANCE), False))
        # a lone digit there is still noise, not a distance (and the row is no longer positively empty)
        self.assertEqual(tracker_verdict(self.starsea, STARSEA_NAME, ("3", [129, 255, 12, 24], 0.9))[:2],
                         ("hud", ("登上鸣鸣列车",)))

    def test_a_name_only_first_frame_walks_and_later_frames_keep_that_shape(self):
        walk, io = walker(World((0, 0), yaw=0.0), map_id="starsea")
        io.regions, io.name_only = (lambda n: ("登上鸣鸣列车",)), (lambda n: True)
        result = walk.walk([Goal(0, -12)], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(any("没有距离" in text for _detail, text in io.logs))
        for changed in (("登上鸣鸣列车", move.TRACKER_DISTANCE), ("离开鸣鸣列车",), ("登上鸣鸣列车", "任务开始"), ()):
            with self.subTest(changed=changed):
                walk, io = walker(World((0, 0)), map_id="starsea")
                io.regions = lambda n, changed=changed: ("登上鸣鸣列车",) if n == 1 else changed
                io.name_only = lambda n: True
                result = walk.walk([Goal(0, -20)], (0, 0), 60)
                self.assertEqual((result.outcome, len(io.steps), io.observed), ("screen", 1, 4))  # two text-class re-captures (TEXT_RECAPTURES)
                self.assertEqual([(s[0], s[2].number) for s in io.saved], [("android_move_text_recapture", 2), ("android_move_text_recapture", 3), ("android_move_screen", 4)])

    def test_the_name_only_shape_is_only_for_starsea(self):
        # Route review round 2, finding 6: off 星海 (or with the map unknown) a name-only tracker never starts a walk.
        for map_id in (None, "miraland"):
            with self.subTest(map_id=map_id):
                walk, io = walker(World((0, 0)), map_id=map_id)
                io.regions, io.name_only = (lambda n: ("登上鸣鸣列车",)), (lambda n: True)
                result = walk.walk([Goal(0, -6)], (0, 0), 60)
                self.assertEqual((result.outcome, io.steps), ("refused", []))

    def test_a_quest_instruction_never_starts_a_walk(self):
        # Route review round 2, finding 6: native OCR read 「与大喵交谈」 in the tracker on constructed pixels and the
        # walker took it for a name-only tracker. 交谈 is an instruction word (NARRATION_DENY): refused off 星海; on
        # 星海 (ii) (adopted 12-07) accepts a positively recognised name-only bar whatever its words (as the real
        # quest 「与梅琳和爱斯黛拉对话」); the walk then stops on any change of the bar.
        for map_id, outcome in ((None, "refused"), ("miraland", "refused"), ("starsea", "arrived")):
            with self.subTest(map_id=map_id):
                walk, io = walker(World((0, 0)), map_id=map_id)
                io.regions, io.name_only = (lambda n: ("与大喵交谈",)), (lambda n: True)
                result = walk.walk([Goal(0, -6)], (0, 0), 60)
                self.assertEqual(result.outcome, outcome, result.message)
        from types import SimpleNamespace
        reader = SimpleNamespace(present=lambda frame: True)
        alone = move.Observation("f", "hud", 0.0, "", regions=("登上鸣鸣列车",), blocks=(), name_only=True)
        self.assertEqual(move.first_frame_rule(alone, reader, "starsea")[0], "ok")
        for map_id in (None, "miraland"):  # refused at once, not waited through: the evidence will not change
            self.assertEqual(move.first_frame_rule(alone, reader, map_id)[0], "stop")
        # route review round 3, finding 9: the map-opening tap (map not known, map_unknown_ok) may use it; a known
        # other map never
        self.assertEqual(move.first_frame_rule(alone, reader, None, map_unknown_ok=True)[0], "ok")
        self.assertEqual(move.first_frame_rule(alone, reader, "miraland", map_unknown_ok=True)[0], "stop")

    def test_a_distance_appearing_after_a_name_only_start_stops(self):
        # Route review round 2, finding 6: a new 3米 row read on a later frame (recognised at any score) is a change.
        walk, io = walker(World((0, 0)), map_id="starsea")
        io.regions = lambda n: ("登上鸣鸣列车",) if n == 1 else ("登上鸣鸣列车", move.TRACKER_DISTANCE)
        io.name_only = lambda n: n == 1
        result = walk.walk([Goal(0, -20)], (0, 0), 60)
        self.assertEqual((result.outcome, len(io.steps), io.observed), ("screen", 1, 4))  # two text-class re-captures (TEXT_RECAPTURES)
        self.assertEqual([(s[0], s[2].number) for s in io.saved], [("android_move_text_recapture", 2), ("android_move_text_recapture", 3), ("android_move_screen", 4)])

    def test_the_empty_distance_evidence_is_rechecked_on_every_later_frame(self):
        # Route review round 2, finding 6: the distance row must stay positively empty, not merely unread.
        walk, io = walker(World((0, 0)), map_id="starsea")
        io.regions, io.name_only = (lambda n: ("登上鸣鸣列车",)), (lambda n: n == 1)
        result = walk.walk([Goal(0, -20)], (0, 0), 60)
        self.assertEqual((result.outcome, len(io.steps), io.observed), ("screen", 1, 4))  # two text-class re-captures (TEXT_RECAPTURES)
        self.assertIn("距离那一行", result.message)

    def test_a_name_only_first_frame_without_the_evidence_or_too_short_never_steps(self):
        for name, regions, name_only in (("no positive evidence", ("登上鸣鸣列车",), False),
                                         ("交谈 even if flagged", ("交谈",), True),
                                         ("a tap prompt even if flagged", ("点击鸣鸣列车",), True)):
            with self.subTest(name):
                walk, io = walker(World((0, 0)), map_id="starsea")
                io.regions, io.name_only = (lambda n, r=regions: r), (lambda n, f=name_only: f)
                result = walk.walk([Goal(0, -6)], (0, 0), 60)
                self.assertEqual((result.outcome, io.steps), ("refused", []))


class RealFrameTests(unittest.TestCase):
    """The minimap reader on crops of the saved m2-goto2 frames (positions and camera yaw as the device session read
    them with the offline adapter, .build/android/phase-e-measure/m2-goto2/results.jsonl)."""

    reader = None

    @classmethod
    def setUpClass(cls):
        from android.minimap import MinimapReader
        cls.reader = MinimapReader("miraland", ROOT / "resource")

    def test_the_first_fix_with_a_hint_reads_the_logged_position_and_camera_yaw(self):
        fix = self.reader.fix(_frame("move_minimap_goto_start.jpg"), (9878.3, 10011.5), move.FIRST_FIX_RADIUS)
        self.assertTrue(fix.reliable)
        self.assertLessEqual(math.dist((fix.x, fix.y), (9886.88, 10005.58)), 0.3)
        self.assertAlmostEqual(fix.heading, 69.7, delta=2)
        other = self.reader.fix(_frame("move_minimap_plaza_south.jpg"), (9880, 10010), move.FIRST_FIX_RADIUS)
        self.assertLessEqual(math.dist((other.x, other.y), (9879.02, 10012.23)), 0.3)
        self.assertAlmostEqual(other.heading, 147.4, delta=2)

    def test_a_wrong_hint_is_refused_not_walked_from(self):
        frame = _frame("move_minimap_goto_start.jpg")
        world = World((0, 0))
        clock = Clock()
        io = FakeIo(world, clock)
        io.observe = lambda: Observation(frame, "hud", clock())
        result = Walker(io, self.reader, clock=clock).walk([Goal(10300, 10005)], (10290, 10005), 60)
        self.assertEqual(result.outcome, "refused")
        self.assertEqual(io.steps, [])

    def test_no_hint_means_no_search(self):
        from navigation.models import NavigationError
        with self.assertRaises(NavigationError):
            self.reader.fix(_frame("move_minimap_goto_start.jpg"), None, 75)

    def test_an_out_of_map_hint_is_refused_in_chinese_not_an_opencv_assertion(self):
        from navigation.models import NavigationError
        with self.assertRaisesRegex(NavigationError, "地图之外"):
            self.reader.fix(_frame("move_minimap_goto_start.jpg"), (-500.0, 99999.0), 40)
        self.assertFalse(self.reader.within(-1, 10))
        self.assertTrue(self.reader.within(9886, 10005))

    def test_the_chevron_check(self):
        import numpy as np
        self.assertTrue(self.reader.present(_frame("move_minimap_goto_start.jpg")))
        self.assertFalse(self.reader.present(np.full((720, 1280, 3), 90, np.uint8)))

    def test_a_step_decided_and_tracked_on_real_frames(self):
        """From the m2-goto2 start toward the measurement start (9878.3, 10011.5): the first step's angle and
        duration, then the frame captured right after the device's step tracks as a plausible fix."""
        frames = [_frame("move_minimap_goto_start.jpg"), _frame("move_minimap_goto_step0_after.jpg"),
                  _frame("move_minimap_goto_step0_settled.jpg"), _frame("move_minimap_goto_step1_settled.jpg")]
        clock = Clock()
        io = FakeIo(World((0, 0)), clock, step_results=[True, False])
        queue = list(frames)

        def observe():
            frame = queue.pop(0)
            io.frames.append(frame)
            at = clock()
            clock.t += 0.3
            return Observation(frame, "hud", at, regions=TRACKER)
        io.observe = observe
        io.step = lambda frame, angle, seconds, jump_at, not_after=None: (io.steps.append((angle, seconds)),
                                                                           clock.__setattr__("t", clock.t + seconds
                                                                                             + 0.1),
                                                                           len(io.steps) < 2)[-1]
        result = Walker(io, self.reader, clock=clock).walk([Goal(9878.3, 10011.5)], (9886, 10006), 60)
        angle, seconds = io.steps[0]
        self.assertAlmostEqual(angle, 75.7, delta=1.5)  # what the device run sent toward the same point
        self.assertEqual(seconds, move.MAX_STEP_S)  # 10.4 u away: a full-length step
        moved = [record for kind, record in io.records if kind == "moved"]
        self.assertLessEqual(math.dist((moved[0]["after"]["x"], moved[0]["after"]["y"]), (9884.08, 10007.73)), 0.3)
        self.assertEqual(result.outcome, "stopped")  # the second gesture "returned False": nothing further


class UnstuckJumpTests(unittest.TestCase):
    """The unstuck jump (upstream engine's "unstuck" recovery, narrowed by the orchestrator 2026-12-09; device
    12-08 20:53, route 2 before point 10): after UNSTUCK_AFTER blocked steps towards a point, one step with a single
    hop straight at it; at most UNSTUCK_JUMPS per point; only with jumps allowed; never towards a float point."""

    def blocked_walk(self, world, goals, *, until_jump=None, **options):
        """A walk whose world stays blocked; with ``until_jump``, the first ``until_jump`` hops do not free it, the
        next one does (the character mounts the step)."""
        walk, io = walker(world, **options)
        original = io.step
        hops = []

        def step(frame, angle, seconds, jump_at, **kw):
            if jump_at is not None:
                hops.append(seconds)
                if until_jump is not None and len(hops) > until_jump:
                    world.blocked = False
            return original(frame, angle, seconds, jump_at, **kw)
        io.step = step
        return walk.walk(goals, (0, 0), 60), io, hops

    def records(self, io):
        return [record for kind, record in io.records if kind == "step"]

    def test_two_blocked_steps_then_a_hop_straight_at_the_point_and_the_walk_goes_on(self):
        world = World((0, 0), yaw=0.0, blocked=True)
        result, io, hops = self.blocked_walk(world, [Goal(0, -6)], until_jump=0, allow_jump=True)
        self.assertTrue(result.ok, result.message)
        self.assertEqual([step["jump_at"] for step in io.steps[:3]], [None, None, move.JUMP_AT_S])
        self.assertEqual(len(hops), 1)
        self.assertAlmostEqual(io.steps[2]["angle"], move.screen_angle(0.0, 0.0))  # straight at the point
        self.assertTrue(move.UNSTUCK_MIN_S <= hops[0] <= move.UNSTUCK_MAX_S)
        self.assertEqual([r.get("unstuck") for r in self.records(io)][:3], [None, None, 1])

    def test_at_most_two_hops_per_point_then_the_stall_stop_as_before(self):
        world = World((0, 0), yaw=0.0, blocked=True)
        result, io, hops = self.blocked_walk(world, [Goal(0, -6)], allow_jump=True)
        self.assertEqual(result.outcome, "blocked")
        self.assertEqual([step["jump_at"] is not None for step in io.steps],
                         [False, False, True, False, True, False, False, False])
        self.assertEqual(len(hops), move.UNSTUCK_JUMPS)
        self.assertIn(f"连续 {move.STALL_STEPS} 步几乎没有移动", result.message)

    def test_no_hop_without_jumps_allowed(self):
        world = World((0, 0), yaw=0.0, blocked=True)
        result, io, hops = self.blocked_walk(world, [Goal(0, -6)])
        self.assertEqual((result.outcome, len(io.steps), hops), ("blocked", move.STALL_STEPS, []))

    def test_a_hop_that_moved_far_needs_two_blocked_steps_again(self):
        world = World((0, 0), yaw=0.0, blocked=True)
        walk, io = walker(world, allow_jump=True)
        original = io.step

        def step(frame, angle, seconds, jump_at, **kw):
            if jump_at is None:
                return original(frame, angle, seconds, jump_at, **kw)
            world.blocked = False  # the hop goes 1+ u, then the next rock
            try:
                return original(frame, angle, 0.5, jump_at, **kw)
            finally:
                world.blocked = True
        io.step = step
        result = walk.walk([Goal(0, -30)], (0, 0), 60)
        self.assertEqual(result.outcome, "blocked")
        self.assertEqual([s["jump_at"] is not None for s in io.steps][:6], [False, False, True, False, False, True])

    def test_a_hop_that_moved_sideways_needs_two_blocked_steps_again(self):
        # 1 u to the side: no progress, but the character moved (UNSTUCK_MOVED_U): the count starts again at 0
        world = World((0, 0), yaw=0.0, blocked=True)
        walk, io = walker(world, allow_jump=True)
        original = io.step

        def step(frame, angle, seconds, jump_at, **kw):
            ok = original(frame, angle, seconds, jump_at, **kw)
            if jump_at is not None:
                x, y = world.position
                world.position = (x + 1.0, y)
            return ok
        io.step = step
        result = walk.walk([Goal(0, -30)], (0, 0), 60)
        self.assertEqual(result.outcome, "blocked")
        self.assertEqual([s["jump_at"] is not None for s in io.steps][:6], [False, False, True, False, False, True])

    def test_the_hop_count_is_per_point(self):
        # blocked twice before point 0, a hop frees it; blocked again before point 1: its own hop
        world = World((0, 0), yaw=90.0, blocked=True)
        walk, io = walker(world, allow_jump=True)
        original = io.step
        state = {"hops": 0}

        def step(frame, angle, seconds, jump_at, **kw):
            if jump_at is not None:
                state["hops"] += 1
                world.blocked = False
            ok = original(frame, angle, seconds, jump_at, **kw)
            if jump_at is not None and state["hops"] == 1:
                world.blocked = True  # past point 0, blocked again
            return ok
        io.step = step
        with unittest.mock.patch.object(move, "UNSTUCK_JUMPS", 1):
            result = walk.walk([Goal(5, 0, 1.25), Goal(14, 0)], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertEqual([r.get("unstuck") for r in self.records(io) if r.get("unstuck")], [1, 1])
        self.assertEqual(sorted({r["goal"] for r in self.records(io) if r.get("unstuck")}), [0, 1])

    def test_slow_steps_that_still_close_in_are_not_blocked(self):
        world = World((0, 0), yaw=0.0, gain=0.18)  # 1.1 u per 1.3 s step: under 0.95 u/s, but 0.5 u closer each time
        walk, io = walker(world, allow_jump=True)
        result = walk.walk([Goal(0, -200)], (0, 0), 20)
        self.assertEqual(result.outcome, "timeout")
        self.assertTrue(all(step["jump_at"] is None for step in io.steps))

    def test_fast_steps_that_go_sideways_are_not_blocked(self):
        # full-length steps that end level with where they began (sliding along a wall): no progress, but moving
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world, allow_jump=True)
        original = io.step

        def step(frame, angle, seconds, jump_at, **kw):
            x, y = world.position
            ok = original(frame, angle, seconds, jump_at, **kw)
            side = 1 if len(io.steps) % 2 else -1
            world.position = (x + side * move.expected_distance(seconds), y)
            return ok
        io.step = step
        result = walk.walk([Goal(0, -30)], (0, 0), 60)
        self.assertEqual(result.outcome, "blocked")
        self.assertIn("连续多步没有靠近目标", result.message)
        self.assertTrue(all(step["jump_at"] is None for step in io.steps))

    def test_slow_steps_that_close_in_after_a_setback_are_not_blocked(self):
        # the first step throws the character 6 u back; the slow steps after it close in (1.1 u each) but do not
        # beat the best distance yet
        world = World((0, 0), yaw=0.0, gain=0.18)
        walk, io = walker(world, allow_jump=True)
        original = io.step

        def step(frame, angle, seconds, jump_at, **kw):
            ok = original(frame, angle, seconds, jump_at, **kw)
            if len(io.steps) == 1:
                x, y = world.position
                world.position = (x, y + 6.0)
            return ok
        io.step = step
        result = walk.walk([Goal(0, -30)], (0, 0), 9)
        self.assertEqual(result.outcome, "timeout")
        self.assertGreaterEqual(len(io.steps), 4)
        self.assertTrue(all(step["jump_at"] is None for step in io.steps))

    def test_blocked_just_outside_the_radius_is_not_a_reason_to_hop(self):
        world = World((0, 0), yaw=0.0, blocked=True)
        result, io, hops = self.blocked_walk(world, [Goal(0, -2.0, 1.8)], allow_jump=True)
        self.assertEqual((result.outcome, hops), ("blocked", []))

    def test_a_step_stalled_just_outside_a_plain_intermediate_point_passes_it(self):
        # 12-10 09:33, route 3: three 0.00 u pushes against a ledge 1.287 u from point 43 (radius 1.25), then the stop
        world = World((0, 0), yaw=0.0, blocked=True)
        walk, io = walker(world)
        original = io.step

        def step(frame, angle, seconds, jump_at, **kw):
            ok = original(frame, angle, seconds, jump_at, **kw)
            world.blocked = False  # only the first push meets the ledge
            return ok
        io.step = step
        result = walk.walk([Goal(0, -1.5, 1.25), Goal(0, -8, 1.25)], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        passed = [text for detail, text in io.logs if detail and text.startswith("passed point 0")]
        self.assertEqual(passed, ["passed point 0: the step stalled 1.50 u from it (radius 1.25)"])
        self.assertLessEqual(math.dist(world.position, (0, -8)), 1.25)

    def test_a_stall_beyond_the_margin_or_at_another_point_does_not_pass_it(self):
        for goals in ([Goal(0, -1.7, 1.25), Goal(0, -8)],  # 0.45 u outside the radius
                      [Goal(0, -1.5, 1.25)],  # the route's last point
                      [Goal(0, -1.5, 1.25, action="wait", params={"seconds": 0.5}), Goal(0, -8)]):
            with self.subTest(goals=goals):
                world = World((0, 0), yaw=0.0, blocked=True)
                walk, io = walker(world)
                result = walk.walk(goals, (0, 0), 60)
                self.assertEqual(result.outcome, "blocked")
                self.assertFalse([text for detail, text in io.logs if text.startswith("passed point")])
        self.assertTrue(move.near_pass(Goal(0, 0, 1.25), 1.6, last=False))
        self.assertFalse(move.near_pass(Goal(0, 0, 1.25), 1.61, last=False))
        self.assertFalse(move.near_pass(Goal(0, 0, 1.25), 1.3, last=True))
        self.assertFalse(move.near_pass(Goal(0, 0, 1.25, jump=True), 1.3, last=False))
        self.assertFalse(move.near_pass(Goal(0, 0, 1.25, jump=True, jump_mode="float"), 1.3, last=False))
        self.assertFalse(move.near_pass(Goal(0, 0, 1.25, action="bell"), 1.3, last=False))

    def test_progress_resets_the_blocked_count(self):
        # blocked, moving, blocked, moving ...: never two blocked steps in a row
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world, allow_jump=True)
        original = io.step

        def step(frame, angle, seconds, jump_at, **kw):
            world.blocked = len(io.steps) % 2 == 0
            return original(frame, angle, seconds, jump_at, **kw)
        io.step = step
        result = walk.walk([Goal(0, -30)], (0, 0), 60)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(all(step["jump_at"] is None for step in io.steps))

    def test_the_hop_is_held_within_its_bounds(self):
        for start, goal in (((0, 0), Goal(0, -40)), ((0, 0), Goal(0, -1.5, 0.5))):  # 1.5 u: a 0.54 s step
            world = World(start, yaw=0.0, blocked=True)
            with self.subTest(goal=goal):
                result, io, hops = self.blocked_walk(world, [goal], until_jump=0, allow_jump=True)
                self.assertTrue(hops)
                self.assertTrue(all(move.UNSTUCK_MIN_S <= h <= move.UNSTUCK_MAX_S for h in hops), hops)

    def test_never_towards_a_float_point(self):
        world = World((0, 0), yaw=0.0)
        world.float_gain = 0.817  # short: a correction step towards the float point follows
        walk, io = walker(world, allow_jump=True, allow_float=True)
        original = io.float_step

        def float_step(*args, **kwargs):
            ok = original(*args, **kwargs)
            world.blocked = True  # the correction steps are blocked
            return ok
        io.float_step = float_step
        with unittest.mock.patch.object(move, "FLOAT_MAX_HOLD_S", 3.2):
            result = walk.walk(FloatStepTests.ROUTE, (0, 0), 60)
        self.assertEqual(result.outcome, "blocked")
        self.assertEqual(len(io.floats), 1)
        self.assertGreaterEqual(len(io.steps), 3)
        self.assertTrue(all(step["jump_at"] is None for step in io.steps))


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
        walk.position = (0.0, 0.0)
        fix = SimpleFix(8.0, 0.0)
        self.assertFalse(walk._good(fix, (0.0, 0.0), 0.805, None))
        self.assertFalse(walk._good(fix, (0.0, 0.0), 0.805, None, None, 2.0))  # under PLAUSIBLE_SLACK_U: no change
        self.assertTrue(walk._good(fix, (0.0, 0.0), 0.805, None, None, 4.28))


class RidgeReader(FakeReader):
    """Frames numbered ``from_frame`` on read as on a featureless shore: the reading itself slid ``slide`` u along x
    (not reliable), with the outside-cone candidate ``offset`` (u, along x) from the true position, or none."""

    def __init__(self, world, *, from_frame=2, slide=10.0, offset=0.0, candidate=True, **kw):
        super().__init__(world, **kw)
        self.from_frame, self.slide, self.offset, self.candidate = from_frame, slide, offset, candidate

    def fix(self, frame, hint, search_radius):
        plain = super().fix(frame, hint, search_radius)
        if frame.number < self.from_frame:
            return plain
        x, y = frame.position
        offset = self.offset(frame.number) if callable(self.offset) else self.offset
        return replace(plain, x=x + self.slide, reliable=False, ridge=(25.0, 4.0, 90.0),
                       ridge_candidate=(x + offset, y, 0.99) if self.candidate else None)


class RidgeWalkTests(unittest.TestCase):
    """Risk 501 (route 2, points 37-42, 12-10 00:36-00:38): on a ridge reading the walker takes the outside-cone
    candidate only near the position predicted from its last trusted fix and the step (move.RIDGE_SLACK_U), never the
    reading itself, and never starts from one."""

    def walk(self, **ridge):
        world = World((0, 0), yaw=0.0)
        reader = RidgeReader(world, **ridge)
        walk, io = walker(world, reader=reader)
        return walk.walk([Goal(0, -20)], (0, 0), 60), io, world

    def test_the_candidate_near_the_prediction_is_the_position(self):
        result, io, world = self.walk()
        self.assertTrue(result.ok, result.message)
        after = [r["after"] for kind, r in io.records if kind == "moved"]
        self.assertTrue(after and all(a["position_method"] == "ridge_outside_camera_cone" for a in after))
        self.assertTrue(all(a["ridge"] == [25.0, 4.0, 90.0] for a in after))
        self.assertLessEqual(math.dist(result.position, world.position), 0.01)  # the candidate, not the slid reading

    def test_a_candidate_beyond_the_gate_stops_the_walk(self):
        result, io, _world = self.walk(offset=6.0)  # a full step's gate: 3.5 + 0.3 x 6.2 = 5.36 u
        self.assertEqual(result.outcome, "lost", result.message)
        self.assertEqual(len(io.steps), 1)
        self.assertTrue(any("ridge candidate" in text for _d, text in io.logs))

    def test_a_ridge_reading_without_a_candidate_stops_the_walk(self):
        result, io, _world = self.walk(candidate=False)
        self.assertEqual(result.outcome, "lost", result.message)
        self.assertEqual(len(io.steps), 1)

    def test_the_first_fix_is_never_taken_on_a_ridge(self):
        result, io, _world = self.walk(from_frame=1)
        self.assertEqual(result.outcome, "refused", result.message)
        self.assertIn("前后位置", result.message)
        self.assertEqual(io.steps, [])

    def test_the_gate_after_a_step_and_without_input(self):
        seen = []
        original = Walker._on_ridge

        def spy(walk, fix, prediction):
            seen.append(prediction)
            return original(walk, fix, prediction)
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world, reader=RidgeReader(world))
        with patch.object(Walker, "_on_ridge", spy):
            result = walk.walk([Goal(0, -8)], (0, 0), 60)  # one full step, then a settled refix near the goal
        self.assertTrue(result.ok, result.message)
        (px, py), gate = seen[0]
        self.assertAlmostEqual(px, 0.0, places=6)
        self.assertAlmostEqual(py, -move.expected_distance(io.steps[0]["seconds"]), places=6)
        self.assertAlmostEqual(gate, move.RIDGE_SLACK_U + move.RIDGE_MODEL_FRACTION * 6.2, places=6)
        anchor, gate = seen[1]  # no input since the step's fix: its anchor and the no-input shift
        self.assertEqual(gate, move.REFIX_SHIFT_U)
        self.assertLessEqual(math.dist(anchor, (0.0, -6.2)), 0.01)

    def test_the_gate_edge(self):
        walk, _io = walker(World((0, 0)))
        ridge = Fix(10.0, 0.0, 0.96, 0.0, 1.0, False, "luma", ridge=(25.0, 4.0, 90.0),
                    ridge_candidate=(5.3, 0.0, 0.99))
        inside = walk._on_ridge(ridge, ((0.0, 0.0), 5.36))
        self.assertTrue(inside.reliable)
        self.assertEqual((inside.x, inside.y, inside.score), (5.3, 0.0, 0.99))
        self.assertFalse(walk._on_ridge(replace(ridge, ridge_candidate=(5.4, 0.0, 0.99)), ((0.0, 0.0), 5.36)).reliable)
        self.assertFalse(walk._on_ridge(ridge, None).reliable)  # no prediction (a first fix)


class BeachRidgeTests(unittest.TestCase):
    """The reader on minimap crops of the 12-10 beach frames (route 2, android_route 20261210-003637 and -003817; the
    positions as the device and the offline replay read them, .build/tools/l48)."""

    reader = None

    @classmethod
    def setUpClass(cls):
        from android.minimap import MinimapReader
        cls.reader = MinimapReader("starsea", ROOT / "resource")

    def test_a_clean_frame_reads_as_before(self):
        fix = self.reader.fix(_frame("move_minimap_beach_clean.png"), (860.33, 964.77), move.TRACK_SEARCH)
        self.assertTrue(fix.reliable)
        self.assertIsNone(fix.ridge)
        self.assertLessEqual(math.dist((fix.x, fix.y), (860.33, 964.77)), 0.05)

    def test_a_slid_reading_on_the_shore_is_a_ridge_with_the_cone_top(self):
        for name, hint, slid, cone in (("beach_ridge_slid", (900.33, 937.42), (900.33, 937.42), (895.58, 941.58)),
                                       ("beach_ridge_slid2", (898.6, 937.3), (908.33, 928.23), (898.77, 936.52)),
                                       ("beach_ridge_cone", (890.42, 945.58), (890.42, 945.58), (890.42, 945.58))):
            with self.subTest(name):
                fix = self.reader.fix(_frame(f"move_minimap_{name}.png"), hint, move.TRACK_SEARCH)
                self.assertFalse(fix.reliable)
                long_u, short_u, axis = fix.ridge
                self.assertGreater(long_u, 20)
                self.assertLess(short_u, 6)
                self.assertLess(abs(axis - 45), 6)  # along the shore, as the route runs there
                self.assertLessEqual(math.dist((fix.x, fix.y), slid), 0.05)  # what the device read (and refused)
                self.assertLessEqual(math.dist(fix.ridge_candidate[:2], cone), 0.05)
                self.assertGreater(fix.ridge_candidate[2], 0.99)

    def test_the_surfaces_are_the_locators_own(self):
        import numpy as np
        from android.minimap import to_pc
        for name, hint in (("beach_clean", (860.33, 964.77)), ("beach_ridge_slid", (900.33, 937.42))):
            frame = _frame(f"move_minimap_{name}.png")
            self.reader.fix(frame, hint, move.TRACK_SEARCH)
            diagnostics = self.reader.locator.heading_diagnostics
            surfaces = self.reader.surfaces(to_pc(frame), hint, move.TRACK_SEARCH, diagnostics)
            self.assertEqual(set(surfaces), {"luma", "outside_camera_cone"})
            for method, (rates, (ox, oy), anchor) in surfaces.items():
                match = diagnostics["position_matches"][method]
                x, y = match["position"][0] - anchor[0] - ox, match["position"][1] - anchor[1] - oy
                near = rates[math.floor(y) - 1:math.floor(y) + 3, math.floor(x) - 1:math.floor(x) + 3].max()
                with self.subTest(name=name, method=method):
                    self.assertLess(abs(float(near) - match["score"]), 0.01)
                    if name == "beach_clean":  # a sharp peak: the surface's top is the locator's
                        iy, ix = np.unravel_index(np.argmax(rates), rates.shape)
                        self.assertLessEqual(math.dist((ix, iy), (x, y)), 0.75)

    def test_the_plateau_shape(self):
        import numpy as np
        from android.minimap import is_ridge, plateau
        yy, xx = np.indices((41, 41), dtype=np.float32)
        line = 1 - 0.002 * np.abs(xx - 20) / 20 - 0.05 * np.abs(yy - 20)  # flat along x, steep across
        long_u, short_u, axis = plateau(line)
        self.assertTrue(is_ridge((long_u, short_u, axis)))
        self.assertAlmostEqual(axis, 90.0, delta=1)
        disc = 1 - 0.0004 * ((xx - 20) ** 2 + (yy - 20) ** 2) ** .5 * 2  # wide but round: no direction is untold
        self.assertGreater(plateau(disc)[0], move.TRACK_SEARCH)
        self.assertFalse(is_ridge(plateau(disc)))
        peak = 1 - 0.05 * ((xx - 20) ** 2 + (yy - 20) ** 2) ** .5
        self.assertFalse(is_ridge(plateau(peak)))
        self.assertIsNone(plateau(np.full((5, 5), -1, np.float32)))

    def test_surfaces_that_cannot_be_built_leave_the_reading_untrusted(self):
        import cv2
        frame = _frame("move_minimap_beach_clean.png")
        with patch.object(self.reader, "surfaces", side_effect=cv2.error("window")):
            fix = self.reader.fix(frame, (860.33, 964.77), move.TRACK_SEARCH)
        self.assertFalse(fix.reliable)
        self.assertIsNotNone(fix.ridge)
        self.assertIsNone(fix.ridge_candidate)

    def test_a_weak_cone_top_is_no_candidate(self):
        import numpy as np
        from android import minimap
        yy, xx = np.indices((41, 41), dtype=np.float32)
        line = 1 - 0.002 * np.abs(xx - 20) / 20 - 0.05 * np.abs(yy - 20)
        surfaces = {"luma": (line, (0, 0), (0, 0)), "outside_camera_cone": (line, (0, 0), (0, 0))}
        reader = minimap.MinimapReader("starsea", locator=object())
        for score, expected in ((0.64, None), (0.66, (3.0, 4.0, 0.66))):
            diagnostics = {"position_matches": {"outside_camera_cone": {"position": [3.0, 4.0], "score": score}}}
            with self.subTest(score=score), patch.object(reader, "surfaces", return_value=surfaces):
                ridge, candidate = reader.ridge(None, (0, 0), 12, diagnostics)
                self.assertIsNotNone(ridge)
                self.assertEqual(candidate, expected)


TREE_TOAST = ("星忆晶树暂无可凝结的星光结晶.", [444, 111, 357, 30])  # 12-10 00:13:45, as read (00:29:59: no dots)


class HudFoldTests(unittest.TestCase):
    """Risk 536: the game's own few-second HUD change (12-10 15:05:28-32: the top-right row folded by itself, two
    entirely black captures) is waited through as a transition, so a walk that runs out of it stops resumable."""

    def classify(self, reason, frame=None, kind="unknown"):
        from android.actions import Screen
        seen = []

        def recognize(node, override=None):
            seen.append(node)
            return Ocr([Row(*row) for row in LABEL_ROW])  # the label row read: no notice, no pickup rows
        verdict = move.classify(Screen(kind, {}, reason=reason), recognize, frame)
        if verdict.kind == move.TRANSITION:
            self.assertEqual(seen, [])  # decided without any recognition
        return verdict

    def test_the_lit_duck_with_its_row_unread_is_a_transition(self):
        from android import actions
        verdict = self.classify(actions.HUD_TEXT_UNREAD)
        self.assertEqual((verdict.kind, verdict.reason), (move.TRANSITION, move.HUD_ROW_UNREAD))
        self.assertNotIn(verdict.kind, move.MOVE_KINDS)

    def test_read_screen_and_classify_together(self):
        # the observe path: read_screen on a frame with the lit duck and no label row read, then classify
        from types import SimpleNamespace
        from android import actions

        def recognize(node, override=None):
            hit = node in (actions.HUD_DUCK, actions.HUD_DUCK_LIT)
            return SimpleNamespace(hit=hit, box=[30, 18, 54, 54] if hit else None, best_result=None)
        screen = actions.read_screen(recognize)
        self.assertEqual((screen.kind, screen.reason), ("unknown", actions.HUD_TEXT_UNREAD))
        self.assertEqual(move.classify(screen, recognize, None).kind, move.TRANSITION)

    def test_an_entirely_black_frame_with_nothing_recognised_is_a_transition(self):
        import numpy as np
        from android import actions
        black = np.zeros((720, 1280, 3), np.uint8)
        verdict = self.classify(actions.UNRECOGNISED, black)
        self.assertEqual((verdict.kind, verdict.reason), (move.TRANSITION, move.BLACK_FRAME))
        dim = black.copy()
        dim[700, 10] = (move.BLACK_MAX, 0, 0)
        self.assertEqual(self.classify(actions.UNRECOGNISED, dim).kind, move.TRANSITION)
        lit = black.copy()
        lit[700, 10] = (move.BLACK_MAX + 1, 0, 0)  # one pixel brighter: something is shown
        self.assertEqual(self.classify(actions.UNRECOGNISED, lit).kind, "other")
        self.assertEqual(self.classify(actions.UNRECOGNISED, np.zeros((360, 640, 3), np.uint8)).kind, "other")
        self.assertEqual(self.classify(actions.UNRECOGNISED, None).kind, "other")

    def test_other_reasons_stay_stops_even_on_a_black_frame(self):
        import numpy as np
        black = np.zeros((720, 1280, 3), np.uint8)
        for reason in ("画面上有弹窗，但认不出是哪一个（没有确认过它的关闭按钮）", "大世界的鸭子图标被压暗了，前面可能有认不出的弹窗",
                       "左上角图标的检查没能完成", "返回箭头被压暗了，前面可能有认不出的弹窗"):
            with self.subTest(reason=reason):
                self.assertEqual(self.classify(reason, black).kind, "other")
                self.assertEqual(self.classify(reason).kind, "other")
        from android import actions
        verdict = move.classify(actions.Screen(actions.DUPLICATE_LOGIN_KIND, {}, reason=actions.DUPLICATE_LOGIN_STOP),
                                lambda node, override=None: None, black)
        self.assertEqual(verdict.kind, "other")  # the stop screen still wins

    def test_a_walk_through_the_fold_goes_on_and_one_that_outlasts_it_stops_resumable(self):
        folded, black = (move.TRANSITION, move.HUD_ROW_UNREAD), (move.TRANSITION, move.BLACK_FRAME)
        walk, io = walker(World((0, 0), yaw=0.0), kinds=["hud"] * 4 + [folded, folded, black, black, folded])
        result = walk.walk([move.Goal(0, -6)], (0, 0), 120)
        self.assertTrue(result.ok, result.message)
        walk, io = walker(World((0, 0), yaw=0.0), kinds=["hud"] * 4 + [folded, black] * 20)
        result = walk.walk([move.Goal(0, -30)], (0, 0), 120)
        self.assertEqual((result.outcome, result.transient), ("screen", "hud_wait"))
        self.assertIn(result.transient, move.TRANSIENT_STOPS)


class TreeNoticeTests(unittest.TestCase):
    """Risk 496: the 星忆晶树's toast with its purple edge glow is a recognised wait (move.NOTICE), never a step."""

    def verdict(self, screen_kind, reason, rows, frame=None):
        from android.actions import Screen

        def recognize(node, override=None):
            assert node == move.SCREEN_TEXT
            return Ocr([Row(*row) for row in rows])
        return move.classify(Screen(screen_kind, {"duck": [30, 18, 54, 54]} if screen_kind == "hud" else {},
                                    reason=reason), recognize, frame)

    def test_the_toast_over_a_dimmed_or_unseen_hud_is_a_notice(self):
        for reason in move.NOTICE_SCREENS:
            with self.subTest(reason=reason):
                self.assertEqual(self.verdict("unknown", reason, (*LABEL_ROW, TREE_TOAST)).kind, move.NOTICE)
                self.assertEqual(self.verdict("unknown", reason, LABEL_ROW).kind, "other")

    def test_pickup_notices_over_a_faded_hud_are_a_pickup_wait(self):
        # risk 507: route 3, 12-10 05:34 and 05:38, the HUD half transparent for a moment under 2-3 pickup rows
        rows = (("星光微尘×1", [66, 508, 100, 22]), ("星光微尘 ×1", [66, 543, 100, 22]), ("星光微尘×1", [66, 577, 100, 26]))
        for reason in move.NOTICE_SCREENS:
            with self.subTest(reason=reason):
                verdict = self.verdict("unknown", reason, (*LABEL_ROW, *rows))
                self.assertEqual((verdict.kind, verdict.reason), (move.TRANSITION, move.PICKUP_TEXT))
        reason = move.NOTICE_SCREENS[1]
        for extra in ((),  # no pickup row
                      (("星光微尘×1", [66, 450, 100, 22]),),  # a fourth row
                      (("点击继续", [560, 650, 120, 24]),),  # an action word
                      (("你好呀，旅行者", [500, 300, 200, 24]),)):  # other text beyond the HUD
            with self.subTest(extra=extra):
                shown = (*LABEL_ROW, *extra) if not extra else (*LABEL_ROW, *rows, *extra)
                self.assertEqual(self.verdict("unknown", reason, shown).kind, "other")
        self.assertEqual(self.verdict("unknown", reason, (*LABEL_ROW, rows[0], ("点击领取×1", [66, 543, 100, 22]))).kind,
                         "other")  # an action word in a pickup row's shape
        self.assertEqual(self.verdict("unknown", reason, rows).kind, "other")  # the label row not read: no HUD seen
        self.assertEqual(self.verdict("unknown", "画面上有弹窗，但认不出是哪一个（没有确认过它的关闭按钮）",
                                      (*LABEL_ROW, *rows)).kind, "other")  # a popup: never waited on

    def test_the_reasons_are_read_screens_own(self):
        from android import actions
        source = Path(actions.__file__).read_text(encoding="utf-8")
        for reason in move.NOTICE_SCREENS:
            self.assertTrue(f'reason="{reason}"' in source or reason == actions.UNRECOGNISED, reason)
        self.assertIn("reason=UNRECOGNISED", source)

    def test_only_the_exact_toast_in_its_place(self):
        reason = move.NOTICE_SCREENS[1]
        for rows in (((TREE_TOAST[0], [444, 400, 357, 30]),),  # elsewhere
                     (("星忆晶树暂无可凝结", [444, 111, 200, 30]),),  # a part
                     (("星忆晶树暂无可凝结的星光结晶，点击继续", [444, 111, 420, 30]),)):  # more
            with self.subTest(rows=rows):
                self.assertEqual(self.verdict("unknown", reason, (*LABEL_ROW, *rows)).kind, "other")
        self.assertEqual(self.verdict("unknown", "画面上有弹窗，但认不出是哪一个（没有确认过它的关闭按钮）",
                                      (*LABEL_ROW, TREE_TOAST)).kind, "other")  # a popup: never waited on

    def test_a_hidden_hud_with_the_toast_is_a_notice_without_it_a_transition(self):
        frame = Frame(1, (0, 0))  # no pixels: the HUD's elements count as hidden
        self.assertEqual(self.verdict("hud", "", (*HUD_WITHOUT_UID, TREE_TOAST), frame).kind, move.NOTICE)
        self.assertEqual(self.verdict("hud", "", HUD_WITHOUT_UID, frame).kind, move.TRANSITION)

    def exposed(self, rows):
        import numpy as np
        frame = np.zeros((720, 1280, 3), np.uint8)
        with patch.object(walk_hud, "missing", return_value=()), \
                patch("android.minimap.chevron_at_pivot", return_value=True):
            return self.verdict("hud", "", (*HUD_WITHOUT_UID, *rows), frame)

    def test_the_toast_over_an_exposed_hud_is_a_notice_its_dots_no_continue_mark(self):
        # risk 541: 12-10 17:01, route 2 by the tree after 3/3: the toast over the full HUD, its 「……」 read as a glyph
        for toast in (TREE_TOAST, ("星忆晶树暂无可凝结的星光结晶……", [444, 111, 390, 30]),
                      ("星忆晶树暂无可凝结的星光结晶.....", [444, 111, 390, 30]), ("星忆晶树暂无可凝结的星光结晶", [444, 111, 356, 30])):
            with self.subTest(toast=toast[0]):
                self.assertEqual((self.exposed((toast,)).kind, self.exposed((toast,)).reason), (move.NOTICE, move.NOTICE_REASON))
        self.assertEqual(self.exposed(()).kind, "hud")

    def test_any_other_glyph_or_action_word_with_the_toast_stays_final(self):
        toast = ("星忆晶树暂无可凝结的星光结晶……", [444, 111, 390, 30])
        for extra, reason in (((("▼", [700, 420, 24, 20]),), move.GLYPH_REASON),
                              ((("……", [600, 400, 60, 20]),), move.GLYPH_REASON),
                              ((("星忆晶树暂无可凝结的星光结晶……", [444, 300, 390, 30]),), move.GLYPH_REASON),  # elsewhere
                              ((toast,), move.GLYPH_REASON),  # a second toast row: only the first is the toast
                              ((("点击继续", [560, 650, 120, 24]),), move.ACTION_REASON)):
            with self.subTest(extra=extra):
                verdict = self.exposed((toast, *extra))
                self.assertEqual((verdict.kind, verdict.reason), ("other", reason))
        for wrong in (("星忆晶树暂无可凝结……", [444, 111, 300, 30]),  # a part of the text
                      ("星忆晶树暂无可凝结的星光结晶……", [300, 111, 390, 30])):  # off centre
            with self.subTest(wrong=wrong):
                verdict = self.exposed((wrong,))
                self.assertEqual((verdict.kind, verdict.reason), ("other", move.GLYPH_REASON))

    def notice_walk(self, seconds, first=False):
        """A walk whose frames after the first (or from the first) show the toast until ``seconds`` have passed."""
        world = World((0, 0), yaw=0.0)
        walk, io = walker(world)
        original = io.observe
        start = {}

        def observe():
            n = io.observed + 1
            if n >= (1 if first else 2):
                start.setdefault("t", io.clock())
                if io.clock() - start["t"] < seconds:
                    io.kinds.insert(0, (move.NOTICE, move.NOTICE_REASON))
            return original()
        io.observe = observe
        return walk.walk([Goal(0, -10)], (0, 0), 120), io

    def test_a_walk_waits_through_the_toast_with_nothing_sent(self):
        result, io = self.notice_walk(30.0)
        self.assertTrue(result.ok, result.message)
        notice = [n for n, kind in io.kinds_seen.items() if kind == move.NOTICE]
        self.assertGreater(len(notice), 20)
        self.assertFalse(any(step["frame"].number in notice for step in io.steps))

    def test_a_toast_that_stays_stops_the_walk(self):
        result, io = self.notice_walk(move.NOTICE_WAIT_S + 5)
        self.assertEqual((result.outcome, result.message.startswith(move.NOTICE_STOP)), ("screen", True))

    def test_the_start_waits_through_the_toast(self):
        result, io = self.notice_walk(20.0, first=True)
        self.assertTrue(result.ok, result.message)
        result, io = self.notice_walk(move.NOTICE_WAIT_S + 5, first=True)
        self.assertEqual((result.outcome, io.steps), ("refused", []))
        self.assertIn("没有开始移动", result.message)


class ItemPipsTests(unittest.TestCase):
    """12-10 00:24:57: the item button's two pips read as text next to the jump key on a jumping step."""

    PIPS = ((946, 610, 977, 626), "oo")
    ICON = ((949, 630, 988, 651), "++")  # 01:34:57: the button's own sparkles

    def jump_walk(self, fragments):
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True)
        io.fragments = fragments
        return walk.walk([Goal(0, -3, jump=True, jump_mode="single"), Goal(0, -6)], (0, 0), 60), io

    def test_the_pips_alone_are_captured_again(self):
        result, io = self.jump_walk(lambda n: (self.PIPS,) if n == 1 else (self.ICON,) if n == 2 else ())
        self.assertTrue(result.ok, result.message)
        self.assertEqual(io.steps[0]["frame"].number, 3)
        self.assertEqual(io.steps[0]["jump_at"], move.JUMP_AT_S)

    def test_pips_that_stay_stop_the_walk(self):
        result, io = self.jump_walk(lambda n: (self.PIPS,) if n >= 1 else ())
        self.assertEqual((result.outcome, result.message.startswith(move.PIP_STOP), io.steps), ("screen", True, []))
        self.assertEqual(io.observed, 1 + move.PIP_RECAPTURES)

    def test_other_text_by_the_jump_key_still_stops_at_once(self):
        for fragments in ((((900, 600, 960, 625), "确认"),), (self.PIPS, ((900, 600, 960, 625), "确认")),
                          (((930, 600, 990, 640), "oo"),)):  # beyond the slot
            with self.subTest(fragments=fragments):
                result, io = self.jump_walk(lambda n, f=fragments: f if n >= 1 else ())
                self.assertEqual((result.outcome, io.steps), ("screen", []))
                self.assertFalse(result.message.startswith(move.PIP_STOP))
                self.assertEqual(io.observed, 1)

    def float_walk(self, pips_frames):
        """A float route whose float decision frames show the pips: on the first ``pips_frames`` frames after the
        alignment step (None: on every frame)."""
        from unittest.mock import patch
        bound = patch.object(move, "FLOAT_MAX_HOLD_S", 3.2)
        bound.start()
        self.addCleanup(bound.stop)
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True, allow_float=True)
        shown = set()

        def fragments(n):
            if not io.steps or (pips_frames is not None and n not in shown and len(shown) >= pips_frames):
                return ()
            shown.add(n)
            return (self.PIPS,)
        io.fragments = fragments
        return walk.walk(FloatStepTests.ROUTE, (0, 0), 60), io, shown

    def test_a_float_waits_out_the_pips_too(self):
        # 12-10 06:45:38 (route 2 before the float at point 20): the pips alone stopped the float's decision at once
        result, io, shown = self.float_walk(2)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(io.floats), 1)
        self.assertGreater(io.floats[0]["frame"].number, max(shown))
        self.assertEqual(len(self.float_waits(io)), 1)  # the settle frame after the alignment step, then one wait

    def test_pips_that_stay_before_a_float_stop_it(self):
        result, io, shown = self.float_walk(None)
        self.assertEqual((result.outcome, result.message.startswith(move.PIP_STOP), io.floats), ("screen", True, []))
        self.assertEqual(len(self.float_waits(io)), move.PIP_RECAPTURES)

    @staticmethod
    def float_waits(io):
        return [text for detail, text in io.logs if detail and "before a float: captured again" in text]

    def test_recognised_pips_never_hold_a_float(self):
        # risk 543: the pips recognised by their pixels (item_pips) are left out of the float's text check
        with patch.object(move, "item_pips", return_value=(943, 604, 990, 657)) as seen:
            result, io, shown = self.float_walk(None)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((len(io.floats), self.float_waits(io)), (1, []))
        self.assertTrue(seen.called)
        masked = [r["pips_masked"] for k, r in io.records if k == "step" and r.get("float") and "pips_masked" in r]
        self.assertEqual(masked[0], {"box": [943, 604, 990, 657], "left_out": [[list(self.PIPS[0]), "oo"]]})
        self.assertTrue([text for detail, text in io.logs if detail and "pips recognised" in text])

    def test_a_fragment_reaching_outside_the_pips_box_is_judged_as_before(self):
        with patch.object(move, "item_pips", return_value=(943, 616, 990, 657)):  # PIPS start at y 610: outside
            result, io, shown = self.float_walk(None)
        self.assertEqual((result.outcome, result.message.startswith(move.PIP_STOP), io.floats), ("screen", True, []))
        with patch.object(move, "item_pips", return_value=None):  # not recognised: as before
            result, io, shown = self.float_walk(None)
        self.assertEqual((result.outcome, result.message.startswith(move.PIP_STOP), io.floats), ("screen", True, []))

    def test_the_mask_is_the_float_s_only(self):
        with patch.object(move, "item_pips", return_value=(943, 604, 990, 657)):
            result, io = self.jump_walk(lambda n: (self.PIPS,) if n >= 1 else ())
        self.assertEqual((result.outcome, result.message.startswith(move.PIP_STOP)), ("screen", True))

    def test_a_step_without_a_jump_ignores_the_pips(self):
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True)
        io.fragments = lambda n: (self.PIPS,)
        self.assertTrue(walk.walk([Goal(0, -10)], (0, 0), 60).ok)
        self.assertEqual(io.steps[0]["frame"].number, 1)


class PipPixelTests(unittest.TestCase):
    """Risk 543: the item key's pips recognised by their pixels (the template crop pasted on synthetic ground)."""

    def frame(self, dy=0, pips=True, seed=1):
        import numpy as np
        rng = np.random.default_rng(seed)
        frame = np.zeros((720, 1280, 3), np.uint8)
        frame[:] = (120, 90, 150)
        frame[:] = np.clip(frame.astype(int) + rng.integers(-12, 13, frame.shape), 0, 255).astype(np.uint8)
        if pips:
            crop = walk_hud._read(walk_hud.template_dir() / f"{move.ITEM_PIPS_TEMPLATE}.png")
            x0, y0, x1, y1 = move.PIP_CROP
            frame[y0 + dy:y1 + dy, x0:x1] = crop
        return frame

    def obs(self, frame, *extents):
        verdict = move.Verdict("hud", "", fragments=tuple((extent, "oo") for extent in extents))
        return move.observation_of(frame, 0.0, verdict)

    STOPS = ((945, 618, 977, 632), (946, 635, 988, 655),  # 17:26, route 2 point 24
             (961, 619, 976, 631), (950, 636, 961, 649))  # 15:53, route 3 point 32

    def test_the_pips_are_recognised_where_they_stand(self):
        self.assertEqual(move.item_pips(self.frame()), (943, 616, 990, 657))
        self.assertEqual(move.item_pips(self.frame(dy=-8)), (943, 608, 990, 649))  # 12-08 / 12-10 morning place
        self.assertEqual(move.item_pips(self.frame(dy=6)), (943, 622, 990, 663))

    def test_no_pips_no_box(self):
        import cv2
        self.assertIsNone(move.item_pips(self.frame(pips=False)))
        erased = self.frame()
        erased[612:640, 940:985] = cv2.GaussianBlur(erased[612:640, 940:985], (0, 0), 6)  # the pair blurred away
        self.assertIsNone(move.item_pips(erased))
        self.assertIsNone(move.item_pips(Frame(1, (0, 0))))  # no pixels
        self.assertIsNone(move.item_pips(self.frame()[:, :, 0]))  # not a 1280x720 colour frame
        moved = self.frame(dy=40)  # far below the search window
        self.assertIsNone(move.item_pips(moved))

    def test_the_stop_frames_fragments_are_left_out_and_nothing_else(self):
        frame = self.frame()
        masked = move.pips_masked(self.obs(frame, *self.STOPS))
        self.assertEqual(masked.fragments, ())
        self.assertTrue(move.contacts_clear(masked, jump=True))
        self.assertFalse(move.contacts_clear(self.obs(frame, *self.STOPS), jump=True))
        for reaching in ((940, 618, 977, 632), (946, 635, 995, 655), (946, 612, 977, 632), (946, 640, 977, 660)):
            with self.subTest(reaching=reaching):
                kept = move.pips_masked(self.obs(frame, self.STOPS[0], reaching)).fragments
                self.assertEqual([extent for extent, _text in kept], [reaching])
        unrecognised = self.obs(self.frame(pips=False), *self.STOPS)
        self.assertIs(move.pips_masked(unrecognised), unrecognised)
        # the pips' fragments left out, other text by the jump key still stops the float
        other = (905, 600, 935, 625)
        kept = move.pips_masked(self.obs(frame, *self.STOPS, other))
        self.assertEqual([extent for extent, _text in kept.fragments], [other])
        self.assertFalse(move.contacts_clear(kept, jump=True))

    def test_a_prompt_by_the_keys_still_stops(self):
        frame = self.frame()
        verdict = move.Verdict("hud_prompt", "", prompts=((900, 600, 1040, 640),),
                               fragments=(((946, 610, 1030, 640), "拾取"),))
        obs = move.pips_masked(move.observation_of(frame, 0.0, verdict))
        self.assertEqual(obs.prompts, ((900, 600, 1040, 640),))
        self.assertFalse(move.contacts_clear(obs, jump=True))

    def test_a_score_under_the_bound_is_no_match(self):
        with patch.object(move, "PIP_SCORE", 1.01):
            self.assertIsNone(move.item_pips(self.frame()))
        self.assertEqual(move.PIP_SCORE, 0.75)


class SimpleFix:
    def __init__(self, x, y, reliable=True):
        self.x, self.y, self.reliable = x, y, reliable


class DevEntryTests(unittest.TestCase):
    """The dev-only walk entry: run by the runner only, through the agent's Runtime, never offered to a user."""

    ENTRY = "MaaNikki_AndroidWalkProbe"

    def test_the_agent_allows_the_entry_only_when_the_runner_names_it(self):
        # The old wrapper's admission (host.android.task_allowed) is android.dev_actions.dev_entries now; the old task
        # list is the overlay, which never names it (test_no_interface_task_list_or_package_offers_it).
        from unittest.mock import patch
        from android import dev_actions as android
        self.assertIn(self.ENTRY, android.DEV_ENTRIES)
        env = {k: v for k, v in os.environ.items() if k != android.DEV_ENTRIES_ENV}
        with patch.dict(os.environ, env, clear=True):
            self.assertNotIn(self.ENTRY, android.dev_entries())
        for value, allowed in ((self.ENTRY, True), (f"MaaNikki_Other, {self.ENTRY}", True),
                               ("MaaNikki_Other", False), ("", False)):
            with self.subTest(value=value), patch.dict(os.environ, {**env, android.DEV_ENTRIES_ENV: value}, clear=True):
                self.assertEqual(self.ENTRY in android.dev_entries(), allowed)
                self.assertNotIn("MaaNikki_Other", android.dev_entries())  # only names of the fixed set count

    def test_no_interface_task_list_or_package_offers_it(self):
        # (The old task list and the Windows package file list are gone: the overlay is the list, and no Windows
        # package carries an Android task yet, docs/android-on-upstream-design.md 4.3 item 6.)
        for path in ("interface.json", "build/android/interface-overlay.json"):
            self.assertNotIn(self.ENTRY, (ROOT / path).read_text(encoding="utf-8"), path)

    def test_the_runner_turns_options_into_the_parameters_and_enables_only_that_agent(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import runner
        override = runner.dev_override(self.ENTRY, {"hint": "9880.5,10010.6", "target": "9884.5,10016.5",
                                                    "timeout": "45", "leash": "12"})
        self.assertEqual(override, [{self.ENTRY: {"custom_action_param": {
            "kind": "android_walk_probe", "map": "miraland", "hint": [9880.5, 10010.6], "target": [9884.5, 10016.5],
            "timeout": 45.0, "leash": 12.0}}}])
        for bad in ({"target": "1,2"}, {"hint": "1,2", "target": "3"}, {"hint": "1,2", "target": "3,4", "x": "1"},
                    {"hint": "1,2", "target": "3,4", "timeout": "soon"}):
            with self.subTest(options=bad), self.assertRaises(runner.RunnerError):
                runner.dev_override(self.ENTRY, bad)
        with self.assertRaises(runner.RunnerError):  # not an interface task: the ordinary path refuses it
            runner.task_override(runner.android_interface(), self.ENTRY, {})
        tasks, _options = runner.interface_options(runner.android_interface())
        self.assertNotIn(self.ENTRY, [task.get("entry") for task in tasks])
        controller = {"name": "nikki_android"}
        from unittest.mock import patch
        with patch.dict(os.environ, {runner.DEV_ENTRIES_ENV: self.ENTRY}):
            self.assertNotIn(runner.DEV_ENTRIES_ENV, runner.agent_environment(controller, Path("/tmp/d")))
            self.assertEqual(runner.agent_environment(controller, Path("/tmp/d"), self.ENTRY)[runner.DEV_ENTRIES_ENV],
                             self.ENTRY)
        from android import dev_actions
        self.assertEqual(runner.DEV_ENTRIES_ENV, dev_actions.DEV_ENTRIES_ENV)

    def test_the_action_runs_it_only_for_its_entry_and_kind_and_only_when_enabled(self):
        # nikki.android.walk_probe: the old nikki.gameplay binding (entry and kind) and the old admission (the
        # runner's switch); the old third condition (an Android target) always holds in the Android agent.
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from android import dev_actions, walk_probe
        runtime = SimpleNamespace(stopped=False, log=Mock(), main=Mock())
        param = json.dumps({"kind": "android_walk_probe", "hint": [1, 2], "target": [3, 4]})

        def run(entry, raw, enabled=self.ENTRY):
            argv = SimpleNamespace(custom_action_param=raw, task_detail=SimpleNamespace(entry=entry))
            with patch("android.runtime.AndroidRuntime", return_value=runtime), \
                    patch.dict(os.environ, {dev_actions.DEV_ENTRIES_ENV: enabled}), \
                    patch.object(walk_probe, "run", return_value=True) as walk:
                return dev_actions.WalkProbeAction.run.__wrapped__(None, None, argv), walk
        result, walk = run(self.ENTRY, param)
        self.assertTrue(result)
        walk.assert_called_once()
        self.assertIs(walk.call_args.args[0], runtime)
        self.assertEqual(walk.call_args.args[1]["target"], [3, 4])
        for entry, raw, enabled in ((self.ENTRY, json.dumps({"kind": "main"}), self.ENTRY),
                                    ("MaaNikki_Android_Mailbox", param, self.ENTRY),
                                    ("MaaNikki_AndroidCrystalRoute", param, "MaaNikki_AndroidCrystalRoute"),
                                    (self.ENTRY, param, ""), (self.ENTRY, param, "MaaNikki_AndroidCrystalRoute")):
            with self.subTest(entry=entry, raw=raw, enabled=enabled):
                result, walk = run(entry, raw, enabled)
                self.assertFalse(result)
                walk.assert_not_called()
        runtime.main.assert_not_called()

    def test_the_parameters_are_checked_before_anything_runs(self):
        from android.walk_probe import Params
        good = {"map": "miraland", "hint": [9880.5, 10010.6], "target": [9884.5, 10016.5]}
        self.assertEqual((Params(good).timeout, Params(good).leash, Params(good).radius), (60.0, 12.0, 1.8))
        self.assertIsNone(Params(good).jump)
        self.assertEqual(Params({**good, "jump": "single"}).jump, "single")
        for change in ({"map": ""}, {"hint": [1]}, {"target": [1, float("nan")]}, {"timeout": 500},
                       {"leash": 50}, {"radius": 9}, {"target": [9900, 10010.6]}, {"jump": "float"}, {"jump": True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                Params({**good, **change})

    def test_the_float_parameters(self):
        from android.walk_probe import Params
        good = {"map": "starsea", "hint": [835.0, 1018.0], "target": [841.0, 1018.0]}
        self.assertIsNone(Params(good).float)
        self.assertEqual((Params({**good, "float": 2}).float, Params({**good, "float": 3}).float), (2, 3))
        self.assertEqual((Params(good).float_at, Params(good).observe), (0.35, 6.0))
        self.assertEqual(Params({**good, "float_at": 1.1}).float_at, 1.1)  # a run-up before the first press
        self.assertEqual((Params({**good, "float": 3}).reach, Params({**good, "float": 3, "reach": 1.8}).reach), (1.0, 1.8))
        for change in ({"reach": 1.5}, {"float": 3, "reach": 0.9}, {"float": 3, "reach": 1.9}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                Params({**good, **change})
        self.assertIsNone(Params({**good, "float": 3}).hold)
        self.assertEqual(Params({**good, "float": 3, "hold": 4.5}).hold, 4.5)  # up to the float's own cap
        for change in ({"float": 1}, {"float": 4}, {"float": "2"}, {"float": True}, {"float": 2.0},
                       {"float": 2, "jump": "single"}, {"float": 2, "float_at": 0.01}, {"float": 2, "float_at": 1.25},
                       {"float": 2, "observe": 11}, {"float": 2, "observe": 0.5}, {"hold": 3.0},
                       {"float": 3, "hold": 0.5}, {"float": 3, "hold": 4.6}, {"float": 3, "hold": "3"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                Params({**good, **change})

    def test_the_route_style_float_and_the_magnitude_parameters(self):
        from android.walk_probe import Params
        good = {"map": "starsea", "hint": [835.0, 1018.0], "target": [846.0, 1018.0]}
        self.assertIsNone(Params(good).via)
        self.assertEqual(Params({**good, "via": [836.0, 1018.0]}).via, (836.0, 1018.0))
        self.assertEqual(Params(good).magnitude, 1.0)
        self.assertEqual(Params({**good, "float": 3, "magnitude": 0.3}).magnitude, 0.3)
        for change in ({"via": [836.0, 1018.0], "float": 3}, {"via": [836.0, 1018.0], "jump": "single"},
                       {"via": [860.0, 1018.0]}, {"via": [1]}, {"magnitude": 0.5}, {"float": 3, "magnitude": 0.1},
                       {"float": 3, "magnitude": 1.2}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                Params({**good, **change})

    def test_the_route_style_float_walks_to_via_then_floats_to_the_target(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from android import walk_probe
        seen = {}

        class Recorder:
            def __init__(self, io, reader, **options):
                seen.update(options)
                self.deadline = None

            def walk(self, goals, hint, timeout):
                seen["goals"] = goals
                return move.WalkResult("refused", "x")
        rt = SimpleNamespace(stopped=False, log=lambda *a, **k: None)
        with tempfile.TemporaryDirectory() as folder, \
                patch("android.paths.android_output_dir", return_value=Path(folder)), \
                patch("android.move.Walker", Recorder), patch("android.minimap.MinimapReader", lambda map_id: None), \
                patch("android.registration.write_message"), patch.object(walk_probe, "_show"), \
                patch.object(walk_probe.DiagnosticIo, "stopped", lambda self: False):
            walk_probe.run(rt, {"map": "starsea", "hint": [835.0, 1018.0], "via": [836.0, 1018.0],
                                "target": [845.0, 1018.0], "radius": 1.2})
        self.assertEqual((seen["allow_float"], seen["allow_jump"]), (True, True))
        self.assertEqual([(g.x, g.y, g.jump, g.jump_mode) for g in seen["goals"]],
                         [(836.0, 1018.0, False, ""), (845.0, 1018.0, True, "float")])

    def test_the_runtime_float_is_three_presses_at_full_deflection(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from android import gesture
        io = move.RuntimeIo(SimpleNamespace())
        with patch.object(gesture, "float_step", return_value=True) as sent:
            self.assertTrue(io.float_step("frame", 200.0, 2.1, not_after=5.0))
        self.assertEqual(sent.call_args.args[1:7], ("frame", 200.0, 1.0, 2.1, 3, gesture.FLOAT_AT_S))
        self.assertEqual(sent.call_args.kwargs, {"not_after": 5.0, "reach": move.JOYSTICK_REACH})
        with patch.object(gesture, "float_step", return_value=True) as sent:  # a half push: at the ring, as measured
            self.assertTrue(io.float_step("frame", 270.0, 2.0, not_after=5.0, magnitude=0.4))
        self.assertEqual(sent.call_args.args[1:7], ("frame", 270.0, 0.4, 2.0, 3, gesture.FLOAT_AT_S))
        self.assertEqual(sent.call_args.kwargs, {"not_after": 5.0, "reach": 1.0})

    def float_io(self, folder, presses=2, float_at=0.35, sends=(True,), prompts=(), fragments=(), hold=None):
        import numpy as np
        from types import SimpleNamespace
        from android import walk_probe
        frame = np.zeros((720, 1280, 3), np.uint8)
        rt = SimpleNamespace(_fresh_device_frame=lambda: np.zeros((720, 1280, 3), np.uint8), stopped=False)
        io = walk_probe.FloatIo(rt, Path(folder), presses, float_at, 0.05, hold)
        io.last = move.Observation(frame, "hud", 0.0, prompts=tuple(prompts), fragments=tuple(fragments))
        io.stopped = lambda: False
        return io, frame

    def test_the_float_mode_sends_one_float_then_frames_only(self):
        from unittest.mock import patch
        from android import gesture
        with tempfile.TemporaryDirectory() as folder:
            io, frame = self.float_io(folder, presses=3, float_at=0.2)
            with patch.object(gesture, "float_step", return_value=True) as sent, \
                    patch.object(gesture, "LAST_TIMINGS", [{"step": 0, "kind": "down"}]):
                with self.assertRaises(move.Halt) as caught:
                    io.step(frame, 214.0, 1.3, None, not_after=99.0)
            self.assertEqual(caught.exception.result.outcome, "float_sent")
            sent.assert_called_once()
            self.assertEqual(sent.call_args.args[1:7], (frame, 214.0, 1.0, 1.3, 3, 0.2))
            self.assertEqual(sent.call_args.kwargs, {"not_after": 99.0, "reach": 1.0})
            lines = [json.loads(line) for line in (Path(folder) / "walk.jsonl").read_text(encoding="utf-8").splitlines()]
            kinds = [line["kind"] for line in lines]
            self.assertEqual(kinds[:2], ["float", "float_result"])
            self.assertEqual(lines[1]["timings"], [{"step": 0, "kind": "down"}])
            self.assertTrue(set(kinds[2:]) == {"air"} and len(kinds) > 2)
            with self.assertRaises(move.Halt) as again:  # never a second gesture
                io.step(frame, 214.0, 1.3, None, not_after=99.0)
        # the dev reach never goes beyond the product's end for the direction (lead 40: not below the ring)
        for angle, used in ((270.0, 1.8), (90.0, 1.0), (135.0, 1.4)):
            with tempfile.TemporaryDirectory() as folder, self.subTest(angle=angle):
                io, frame = self.float_io(folder, presses=3, float_at=0.2)
                io.reach = 1.8
                with patch.object(gesture, "float_step", return_value=True) as sent:
                    with self.assertRaises(move.Halt):
                        io.step(frame, angle, 1.3, None, not_after=99.0)
                self.assertEqual(sent.call_args.kwargs["reach"], used)
                first = json.loads((Path(folder) / "walk.jsonl").read_text(encoding="utf-8").splitlines()[0])
                self.assertEqual((first["reach"], first["reach_asked"]), (used, 1.8))
            self.assertEqual(again.exception.result.outcome, "refused")

    def test_the_float_mode_with_a_hold_sends_that_hold(self):
        from unittest.mock import patch
        from android import gesture
        with tempfile.TemporaryDirectory() as folder:
            io, frame = self.float_io(folder, presses=3, hold=3.0)
            with patch.object(gesture, "float_step", return_value=True) as sent, self.assertRaises(move.Halt):
                io.step(frame, 214.0, 1.3, None, not_after=99.0)
            self.assertEqual(sent.call_args.args[1:7], (frame, 214.0, 1.0, 3.0, 3, 0.35))
        with tempfile.TemporaryDirectory() as folder:  # a half push (the next flat-ground session)
            io, frame = self.float_io(folder, presses=3, hold=2.0)
            io.magnitude = 0.5
            with patch.object(gesture, "float_step", return_value=True) as sent, self.assertRaises(move.Halt):
                io.step(frame, 214.0, 1.3, None, not_after=99.0)
            self.assertEqual(sent.call_args.args[1:7], (frame, 214.0, 0.5, 2.0, 3, 0.35))

    def test_the_float_mode_with_a_cancel_press(self):
        # walking lead 41 (12-07 23:1x): the cancel press at a given time, the hold following from it
        from unittest.mock import patch
        from android import gesture, walk_probe
        with tempfile.TemporaryDirectory() as folder:
            io, frame = self.float_io(folder, presses=3)
            io.cancel = 1.4
            with patch.object(gesture, "float_step", return_value=True) as sent, self.assertRaises(move.Halt):
                io.step(frame, 270.0, 1.3, None, not_after=99.0)
            self.assertAlmostEqual(sent.call_args.args[4], 1.4 + gesture.JUMP_TAP_S + gesture.CANCEL_LIFT_S)
            self.assertEqual(sent.call_args.kwargs["cancel_at_s"], 1.4)
            first = json.loads((Path(folder) / "walk.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(first["cancel"], 1.4)
        with tempfile.TemporaryDirectory() as folder:  # before the third press is up: refused, nothing sent
            io, frame = self.float_io(folder, presses=3)
            io.cancel = 1.3
            with patch.object(gesture, "float_step", side_effect=AssertionError("never sent")), \
                    self.assertRaises(move.Halt) as caught:
                io.step(frame, 270.0, 1.3, None, not_after=99.0)
            self.assertEqual(caught.exception.result.outcome, "refused")
        base = {"map": "starsea", "hint": [835.0, 1018.0], "target": [838.0, 1018.0]}
        self.assertEqual(walk_probe.Params({**base, "float": 3, "cancel": 1.8}).cancel, 1.8)
        for bad in ({"cancel": 1.8}, {"float": 3, "cancel": 1.8, "hold": 2.0}, {"float": 3, "cancel": 0.5},
                    {"float": 3, "cancel": 4.4}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                walk_probe.Params({**base, **bad})

    def camera_io(self, folder, degrees=60, fragments=(), headings=(10.0, 70.0)):
        import numpy as np
        from types import SimpleNamespace
        from android import walk_probe
        frame = np.zeros((720, 1280, 3), np.uint8)
        rt = SimpleNamespace(_fresh_device_frame=lambda: np.zeros((720, 1280, 3), np.uint8), stopped=False)
        readings = list(headings)
        reader = SimpleNamespace(fix=lambda f, hint, radius: SimpleNamespace(
            x=835.0, y=1018.0, reliable=True, heading=readings.pop(0) if len(readings) > 1 else readings[0]))
        io = walk_probe.CameraIo(rt, Path(folder), degrees, 0.05, reader, (835.0, 1018.0))
        io.last = move.Observation(frame, "hud", 0.0, fragments=tuple(fragments))
        io.stopped = lambda: False
        return io, frame

    def test_the_camera_mode_sends_one_drag_then_reads_the_cone(self):
        from unittest.mock import patch
        from android import gesture
        with tempfile.TemporaryDirectory() as folder:
            io, frame = self.camera_io(folder, degrees=60)
            with patch.object(gesture, "camera_drag", return_value=True) as sent, self.assertRaises(move.Halt) as caught:
                io.step(frame, 214.0, 1.3, None, not_after=99.0)
            self.assertEqual(caught.exception.result.outcome, "camera_sent")
            sent.assert_called_once()
            begin, end, px = move.camera_plan(60)
            self.assertEqual(sent.call_args.args[1:5], (frame, begin, end, move.CAMERA_DRAG_S))
            self.assertEqual(sent.call_args.kwargs, {"not_after": 99.0, "end_hold_s": move.CAMERA_HOLD_S})
            lines = [json.loads(line) for line in (Path(folder) / "walk.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([line["kind"] for line in lines[:3]], ["camera", "camera_result", "cone"])
            self.assertEqual((lines[0]["px"], lines[2]["heading"], lines[2]["after_lift"]), (px, 10.0, None))
            self.assertTrue(all(line["kind"] == "cone" and line["heading"] == 70.0 for line in lines[3:]) and lines[3:])
            with self.assertRaises(move.Halt) as again:  # never a second gesture
                io.step(frame, 214.0, 1.3, None, not_after=99.0)
            self.assertEqual(again.exception.result.outcome, "refused")

    def test_the_camera_mode_refuses_text_on_its_path_and_bad_options(self):
        from unittest.mock import patch
        from android import gesture, walk_probe
        with tempfile.TemporaryDirectory() as folder:
            io, frame = self.camera_io(folder, fragments=[((600, 220, 640, 240), "x")])
            with patch.object(gesture, "camera_drag", side_effect=AssertionError("never sent")), \
                    self.assertRaises(move.Halt) as caught:
                io.step(frame, 214.0, 1.3, None, not_after=99.0)
            self.assertEqual(caught.exception.result.outcome, "screen")
        base = {"map": "starsea", "hint": [835.0, 1018.0], "target": [838.0, 1018.0]}
        self.assertEqual(walk_probe.Params({**base, "camera": -90}).camera, -90)
        for bad in ({"camera": 2}, {"camera": 200}, {"camera": "90"}, {"camera": 90, "float": 3},
                    {"camera": 90, "via": [836.0, 1018.0]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                walk_probe.Params({**base, **bad})

    def test_the_runtime_camera_drag_holds_still_before_the_lift(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from android import gesture
        io = move.RuntimeIo(SimpleNamespace())
        with patch.object(gesture, "camera_drag", return_value=True) as sent:
            self.assertTrue(io.camera_drag("frame", (520, 230), (800, 230), 0.4, end_hold_s=0.3, not_after=5.0))
        self.assertEqual(sent.call_args.args[1:5], ("frame", (520, 230), (800, 230), 0.4))
        self.assertEqual(sent.call_args.kwargs, {"not_after": 5.0, "end_hold_s": 0.3})

    def test_the_float_mode_refuses_before_sending(self):
        from unittest.mock import patch
        from android import gesture
        cases = {
            "another frame": dict(frame_changed=True),
            "a prompt by the jump button": dict(prompts=((930, 500, 1000, 560),)),
            "a fragment on the jump button": dict(fragments=(((930, 527, 1000, 547), "点击继续"),)),
            "too short for two presses": dict(seconds=0.9),
            "too short for three": dict(presses=3, seconds=1.3),
            "a single hop asked": dict(jump_at=0.35),
        }
        for name, case in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                io, frame = self.float_io(folder, presses=case.get("presses", 2), prompts=case.get("prompts", ()),
                                          fragments=case.get("fragments", ()))
                with patch.object(gesture, "float_step") as sent, self.assertRaises(move.Halt) as caught:
                    io.step(object() if case.get("frame_changed") else frame, 214.0, case.get("seconds", 1.3),
                            case.get("jump_at"), not_after=99.0)
                sent.assert_not_called()
                self.assertIn(caught.exception.result.outcome, ("refused", "screen"))

    def test_the_float_mode_on_a_mistimed_press_or_a_stop(self):
        from unittest.mock import patch
        from android import gesture
        with tempfile.TemporaryDirectory() as folder:
            io, frame = self.float_io(folder)
            with patch.object(gesture, "float_step", side_effect=gesture.GestureMistimed("x")), \
                    self.assertRaises(move.Halt) as caught:
                io.step(frame, 214.0, 1.3, None, not_after=99.0)
            self.assertEqual(caught.exception.result.outcome, "float_sent")
            self.assertIn("没按准", caught.exception.result.message)
        with tempfile.TemporaryDirectory() as folder:
            io, frame = self.float_io(folder)
            with patch.object(gesture, "float_step", return_value=False), self.assertRaises(move.Halt) as caught:
                io.step(frame, 214.0, 1.3, None, not_after=99.0)
            self.assertEqual(caught.exception.result.outcome, "stopped")
            self.assertFalse(list(Path(folder).glob("air-*.png")))  # no frames after a stop

    def test_without_the_runners_switch_it_refuses_before_anything_else(self):
        # The old «off Android» refusal is structural now (this package runs only in the Android agent); the switch
        # is what refuses here, before the map is loaded or anything is captured.
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from android import dev_actions
        rt = SimpleNamespace(log=Mock(), stopped=False, capture=Mock(side_effect=AssertionError("no capture")))
        argv = SimpleNamespace(custom_action_param=json.dumps({"kind": "android_walk_probe", "map": "miraland",
                                                               "hint": [1, 2], "target": [3, 4]}),
                               task_detail=SimpleNamespace(entry=self.ENTRY))
        env = {k: v for k, v in os.environ.items() if k != dev_actions.DEV_ENTRIES_ENV}
        with patch.dict(os.environ, env, clear=True), patch("android.runtime.AndroidRuntime", return_value=rt), \
                patch("android.minimap.MinimapReader", side_effect=AssertionError("no map load")):
            self.assertFalse(dev_actions.WalkProbeAction.run.__wrapped__(None, None, argv))
        rt.log.assert_called_once()
        self.assertIn("安卓模拟器暂不开放这个任务", rt.log.call_args.args[0])

    def test_a_stop_before_the_final_report_reports_nothing_and_returns_false(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from android import walk_probe
        arrived = move.WalkResult("arrived", "已到达目标位置。", (3, 4), [{"confirmed": True}])
        rt = SimpleNamespace(log=Mock(), stopped=False)
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MAANIKKI_DATA_DIR": folder}), \
                patch("android.minimap.MinimapReader"), \
                patch.object(move.Walker, "walk", return_value=arrived), \
                patch("android.device.android_user_stop", return_value=True):  # stop.request seen at the final checks
            self.assertFalse(walk_probe.run(rt, {"map": "miraland", "hint": [1, 2], "target": [3, 4]}))
            rt.log.assert_not_called()
            line = json.loads(next(Path(folder).rglob("walk.jsonl")).read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual((line["kind"], line["outcome"], line["attempted"], line["confirmed"]),
                             ("result", "stopped", 1, 1))

    def test_a_stop_published_during_the_result_write_reports_nothing(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from android import walk_probe
        arrived = move.WalkResult("arrived", "已到达目标位置。", (3, 4), [{"confirmed": True}])
        rt = SimpleNamespace(log=Mock(), stopped=False)
        stop = {"now": False}
        original = walk_probe.DiagnosticIo.record

        def record(io, kind, data, frame):
            path = original(io, kind, data, frame)
            if kind == "result":
                stop["now"] = True  # stop.request published inside the write, the tasker still running
            return path
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MAANIKKI_DATA_DIR": folder}), \
                patch("android.minimap.MinimapReader"), \
                patch.object(move.Walker, "walk", return_value=arrived), \
                patch.object(walk_probe.DiagnosticIo, "record", record), \
                patch("android.device.android_user_stop", side_effect=lambda *a, **k: stop["now"]):
            self.assertFalse(walk_probe.run(rt, {"map": "miraland", "hint": [1, 2], "target": [3, 4]}))
        rt.log.assert_not_called()

    def test_the_jump_option_makes_the_target_a_single_hop_point(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from android import walk_probe
        seen = {}

        def fake_walk(walker, goals, *args, **kwargs):
            seen.update(allow=walker.allow_jump, goals=goals)
            return move.WalkResult("arrived", "已到达目标位置。", (3, 4), [])
        for option, allow, goal in ((None, False, (False, "")), ("single", True, (True, "single"))):
            rt = SimpleNamespace(log=Mock(), stopped=False, context=SimpleNamespace(run_task=Mock()))
            options = {"map": "miraland", "hint": [1, 2], "target": [3, 4], **({"jump": option} if option else {})}
            with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MAANIKKI_DATA_DIR": folder}), \
                    patch("android.minimap.MinimapReader"), patch.object(move.Walker, "walk", fake_walk), \
                    patch("android.device.android_user_stop", return_value=False), \
                    patch("android.registration.write_message", return_value=True):
                walk_probe.run(rt, options)
            with self.subTest(option=option):
                self.assertEqual(seen["allow"], allow)
                self.assertEqual([(g.jump, g.jump_mode) for g in seen["goals"]], [goal])

    def _probe_run(self, *, record_hook=None, log_hook=None, deadline_in=None, stop=lambda: False, write_ok=True):
        """walk_probe.run with an arrived walk; returns (result, rt, the walk.jsonl lines)."""
        import time as real_time
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from android import walk_probe
        arrived = move.WalkResult("arrived", "已到达目标位置。", (3, 4), [{"confirmed": True}])

        def fake_walk(walker, *args, **kwargs):
            walker.deadline = None if deadline_in is None else real_time.monotonic() + deadline_in
            return arrived
        rt = SimpleNamespace(log=Mock(side_effect=log_hook), stopped=False,
                             context=SimpleNamespace(run_task=Mock()))
        original = walk_probe.DiagnosticIo.record

        def record(io, kind, data, frame):
            path = original(io, kind, data, frame)
            if record_hook and kind == "result":
                record_hook()
            return path
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MAANIKKI_DATA_DIR": folder}), \
                patch("android.minimap.MinimapReader"), \
                patch.object(move.Walker, "walk", fake_walk), patch.object(walk_probe.DiagnosticIo, "record", record), \
                patch("android.device.android_user_stop", side_effect=lambda *a, **k: stop()), \
                patch("android.registration.write_message", side_effect=lambda *a, **k: (log_hook and log_hook(), write_ok)[1]) \
                as written:
            result = walk_probe.run(rt, {"map": "miraland", "hint": [1, 2], "target": [3, 4]})
            rt.written = written
            record, = Path(folder).rglob("walk.jsonl")
            # under logs/android/, never the debug/ tree the desktop collector uploads (intended difference 4)
            self.assertEqual(record.relative_to(folder).parts[:3], ("logs", "android", "android_walk"))
            lines = [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]
        return result, rt, lines

    def test_6_a_stop_inside_the_message_file_write_shows_nothing(self):
        flag = {"stop": False}
        result, rt, lines = self._probe_run(log_hook=lambda *a, **k: flag.update(stop=True), stop=lambda: flag["stop"])
        self.assertFalse(result)
        rt.context.run_task.assert_not_called()  # the arrival was never displayed
        self.assertEqual((lines[-1]["outcome"], lines[-1]["corrects"]), ("stopped", "arrived"))

    def test_6_a_deadline_passed_inside_the_result_write_is_no_arrival_anywhere(self):
        import time as real_time

        def slow():
            end = real_time.monotonic() + 0.1
            while real_time.monotonic() < end:
                pass
        result, rt, lines = self._probe_run(record_hook=slow, deadline_in=0.05)
        self.assertFalse(result)
        self.assertEqual((lines[-1]["outcome"], lines[-1]["corrects"]), ("timeout", "arrived"))
        rt.context.run_task.assert_called_once()
        self.assertNotIn("已到达", str(rt.context.run_task.call_args))  # the timeout text is shown instead
        self.assertIn("超时", str(rt.context.run_task.call_args))

    def test_6_an_arrival_with_both_rechecks_passing_is_shown_once(self):
        result, rt, lines = self._probe_run(deadline_in=60)
        self.assertTrue(result)
        self.assertEqual(lines[-1]["outcome"], "arrived")
        rt.context.run_task.assert_called_once()
        rt.log.assert_not_called()  # the file copy went straight to the message file: no Runtime.log fallback
        self.assertIsNone(rt.written.call_args.args[1])  # written as a file-only message
        # route review round 3, finding 13: marked as a report, so the dev runner prints it (fixed text, no OCR)
        self.assertEqual(rt.written.call_args.kwargs["report"], rt.written.call_args.args[0])

    def test_6_a_failed_message_file_append_with_a_stop_shows_nothing(self):
        flag = {"stop": False}
        result, rt, lines = self._probe_run(log_hook=lambda: flag.update(stop=True), stop=lambda: flag["stop"],
                                            write_ok=False)
        self.assertFalse(result)
        rt.context.run_task.assert_not_called()
        self.assertEqual(lines[-1]["outcome"], "stopped")

    def test_6_expiry_inside_the_post_write_stop_query_is_no_arrival(self):
        import time as real_time
        calls = {"n": 0}

        def slow_stop_query():  # the stop query asked after the result write outlasts the deadline
            calls["n"] += 1
            if calls["n"] == 2:
                end = real_time.monotonic() + 0.1
                while real_time.monotonic() < end:
                    pass
            return False
        result, rt, lines = self._probe_run(deadline_in=0.05, stop=slow_stop_query)
        self.assertFalse(result)
        self.assertEqual(lines[-1]["outcome"], "timeout")
        self.assertNotIn("已到达", str(rt.context.run_task.call_args))

    def test_bad_runner_options_are_reported_in_chinese(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import runner
        for bad in ({"target": "1,2"}, {"hint": "1,2", "target": "3"}, {"hint": "1,2", "target": "3,4", "x": "1"},
                    {"hint": "1,2", "target": "3,4", "timeout": "soon"}, {"hint": "nan,2", "target": "3,4"}):
            with self.subTest(options=bad), self.assertRaises(runner.RunnerError) as caught:
                runner.dev_override(self.ENTRY, bad)
            self.assertTrue(any("一" <= ch <= "鿿" for ch in str(caught.exception)), str(caught.exception))

    def test_each_step_and_its_frame_go_to_the_walk_folder_with_both_uids_masked(self):
        import numpy as np
        import cv2
        from android.walk_probe import DiagnosticIo
        with tempfile.TemporaryDirectory() as folder:
            io = DiagnosticIo(object(), Path(folder) / "walk")
            frame = np.full((720, 1280, 3), 200, np.uint8)
            name = io.record("step", {"step": 0, "fix": {"x": 1.0}, "angle": 75.7, "seconds": 1.5}, frame)
            io.record("moved", {"step": 0, "moved": 4.2}, None)
            saved = cv2.imread(str(Path(folder) / "walk" / name))
            self.assertEqual(int(saved[710, 10].max()), 0)  # the UID corner is blacked out
            self.assertEqual(int(saved[312, 1000].max()), 0)  # and the menu's (android.session.masked_frame)
            self.assertEqual(int(saved[360, 640].min()), 200)
            lines = [json.loads(line) for line in (Path(folder) / "walk/walk.jsonl").read_text(encoding="utf-8")
                     .splitlines()]
            self.assertEqual([(line["kind"], line["frame"]) for line in lines], [("step", name), ("moved", None)])
            self.assertEqual(lines[0]["angle"], 75.7)


# The label rows full-frame OCR read on the 11 saved prompt frames, in move_prompt_column.jpg's order (m2-rl10
# t00-b-hud, t00-b, t01-a, t04-b-hud, t04-b, t05-a; m2-rl10b t14-b-hud, t14-b; m4-jump4 t00-b-hud, t00-b;
# phase-e-walk2's stop frame), as scripts/android/move_frames.py --all-frames reads them through the real nodes.
PROMPT_ROWS = (("查看", [794, 329, 55, 31]),) * 6 + (("拾取", [793, 328, 57, 32]), ("拾取", [790, 326, 62, 35]),
                                                   ("查看", [794, 329, 56, 31]), ("查看", [794, 329, 56, 31]),
                                                   ("查看", [793, 329, 57, 31]))


def _prompt_frame(index):
    """A 1280x720 frame (flat grey) with the prompt column of saved prompt frame ``index`` at its place."""
    import cv2
    import numpy as np
    strip = cv2.imread(str(FIXTURES / "move_prompt_column.jpg"))
    x0, y0, x1, y1 = PROMPT_CROP
    frame = np.full((720, 1280, 3), 90, np.uint8)
    frame[y0:y1, x0:x1] = strip[index * (y1 - y0):(index + 1) * (y1 - y0)]
    return frame


def frame_verdict(frame, *rows):
    """classify() on a recognised HUD whose full-frame OCR reads the HUD's own text and ``rows``, on ``frame``."""
    from android.actions import Screen
    return move.classify_text(Screen("hud", {"duck": [30, 18, 54, 54]}),
                         lambda node, override=None: Ocr([Row(*row) for row in (*HUD_TEXT, *rows)]), frame)


class PromptColumnTests(unittest.TestCase):
    """The interaction-prompt column (coordinator's decision, 2026-11-26): the game's interaction prompt does not
    block movement; it is judged by position and shape (the label's box, the hexagon icon, the gold line), never by
    its words, and never tapped. Anything else in the column or beyond the HUD still stops. Pixels: the prompt column
    of the 11 saved frames with a prompt (move_prompt_column.jpg); the real nodes on them: FrameworkTests."""

    def test_the_saved_prompts_allow_movement(self):
        self.assertEqual(len(PROMPT_ROWS), 11)
        for index, row in enumerate(PROMPT_ROWS):
            with self.subTest(index):
                verdict = frame_verdict(_prompt_frame(index), row)
                self.assertEqual((verdict.kind, verdict.reason), ("hud_prompt", ""))
                self.assertEqual(len(verdict.prompts), 1)
                self.assertTrue(move.controls_clear(verdict.prompts[0], jump=True, bell=move.RuntimeIo.BELL_POINT))
                self.assertIn(verdict.kind, move.MOVE_KINDS)

    def test_a_world_label_with_a_prompt_stops(self):
        # orchestrator 2026-12-06 00:45: the world label 「点亮」 with any other text beyond the HUD but a remark stops
        frame = _prompt_frame(0)
        self.assertEqual(frame_verdict(frame, PROMPT_ROWS[0]).kind, "hud_prompt")
        self.assertEqual(frame_verdict(frame, PROMPT_ROWS[0], ("点亮", [957, 209, 29, 17])).kind, "other")

    def test_its_words_are_not_read(self):
        frame = _prompt_frame(0)
        for text, width in (("交谈", 55), ("采集", 55), ("大喵", 55), ("旅行商人雅兰", 165)):  # NPC names, labels
            with self.subTest(text):
                self.assertEqual(frame_verdict(frame, (text, [794, 329, width, 31])).kind, "hud_prompt")
        # OCR boxing the icon and the bar with the label (as on the composites FrameworkTests reads)
        for box in ([742, 316, 118, 55], [737, 313, 247, 65], [741, 308, 215, 74]):
            with self.subTest(box=box):
                self.assertEqual(frame_verdict(frame, ("查看", box)).kind, "hud_prompt")

    def test_another_shape_in_the_column_stops(self):
        import numpy as np
        frame = _prompt_frame(0)
        cases = {
            "the label elsewhere in the column": (frame, (("查看", [900, 335, 55, 31]),)),
            "a block taller than the row": (frame, (("查看", [794, 300, 55, 90]),)),
            "a block below the row's middle": (frame, (("查看", [794, 350, 55, 31]),)),
            "a label running past the bar": (frame, (("查看", [794, 329, 240, 31]),)),
            "two rows (two prompts)": (frame, (PROMPT_ROWS[0], ("拾取", [880, 329, 57, 31]))),
            "a glyph in the column": (frame, (PROMPT_ROWS[0], ("▶", [1000, 335, 20, 20]))),
            "the label without the icon and line": (np.full((720, 1280, 3), 90, np.uint8), (PROMPT_ROWS[0],)),
            "no frame to check the shape on": (None, (PROMPT_ROWS[0],)),
        }
        no_icon, no_line = frame.copy(), frame.copy()
        no_icon[330:365, 755:792] = 90
        no_line[318:330, 740:1040] = 90
        cases["the label and line without the icon"] = (no_icon, (PROMPT_ROWS[0],))
        cases["the label and icon without the line"] = (no_line, (PROMPT_ROWS[0],))
        for name, (image, rows) in cases.items():
            with self.subTest(name):
                verdict = frame_verdict(image, *rows)
                self.assertEqual(verdict.kind, "other")
                self.assertTrue(verdict.reason)
                self.assertFalse(any(text in verdict.reason for text, _box in rows))  # no OCR text for the user

    def test_text_outside_the_column_still_stops(self):
        frame = _prompt_frame(0)
        cases = {
            "a banner": (("获得新的服装", [500, 140, 280, 40]),),
            "a tap prompt below": (("点击继续", [560, 560, 160, 28]),),
            "a prompt-like block on the jump control": (("查看", [938, 521, 55, 31]),),
            "a remark with the prompt": WIND,
            "a prompt in the 心誓 bar": (("心誓5 点击领取", [520, 668, 240, 22]),),
        }
        for name, rows in cases.items():
            with self.subTest(name):
                verdict = frame_verdict(frame, PROMPT_ROWS[0], *rows)
                self.assertIn(verdict.kind, NO_MOVE)
                self.assertTrue(verdict.reason)
        self.assertEqual(frame_verdict(frame, ("查看", [938, 521, 55, 31])).kind, "other")  # alone, off the column

    def test_dialogue_and_narration_rules_are_unchanged(self):
        frame = _prompt_frame(0)
        self.assertEqual(frame_verdict(frame, *WIND).kind, "narration")  # pixels in the column but no text there
        self.assertEqual(frame_verdict(frame, *BELL).kind, "narration")
        self.assertEqual(frame_verdict(frame).kind, "hud")
        for rows in ((("暖暖，你看那边", [480, 556, 300, 28]), ("好像有什么东西", [480, 578, 300, 28])),
                     (("我知道了", [900, 420, 160, 30]),)):
            self.assertEqual(frame_verdict(frame, *rows).kind, "other")

    def test_the_column_is_clear_of_every_movement_control(self):
        self.assertTrue(move.controls_clear(move.PROMPT_COLUMN, jump=True, bell=move.RuntimeIo.BELL_POINT))
        over_jump = (900, 500, 1010, 560)
        self.assertFalse(move.controls_clear(over_jump, jump=True))
        self.assertTrue(move.controls_clear(over_jump, jump=False))  # a step that does not jump never touches it
        self.assertFalse(move.controls_clear((250, 540, 300, 600)))  # on the joystick ring
        self.assertFalse(move.controls_clear((300, 560, 340, 580)))  # next to it (within CONTROL_CLEAR_PX)
        self.assertFalse(move.controls_clear((600, 600, 640, 640), bell=move.RuntimeIo.BELL_POINT))

    def test_the_saved_lines_are_thin_and_the_saved_icons_hexagons(self):
        for index in range(len(PROMPT_ROWS)):
            with self.subTest(index):
                frame = _prompt_frame(index)
                self.assertTrue(move.line_thin(frame))
                self.assertIsNotNone(move.prompt_icon(frame))

    def test_a_thick_header_or_a_white_l_is_no_prompt(self):
        # Route review round 3, finding 2: a 29 px thick red panel header and a white L passed the line and hexagon
        # checks; with a 点击继续 row in the column the classifier returned hud_prompt. Now neither passes.
        frame = _prompt_frame(0)
        header, letter = frame.copy(), frame.copy()
        header[300:329, 740:1040] = (40, 40, 210)  # red, warm enough for the gold test on every row
        letter[330:365, 755:792] = 90
        letter[337:357, 767:775] = 255  # an L: a 8 x 20 bar
        letter[349:357, 767:791] = 255  # and a 24 x 8 foot (288 px, fill 0.6 of its 24 x 20 box)
        self.assertIsNotNone(move.prompt_line(frame))
        self.assertIsNone(move.prompt_line(header))
        self.assertFalse(move.line_thin(header))
        self.assertIsNone(move.prompt_icon(letter))
        both = header.copy()
        both[330:365, 740:1040] = letter[330:365, 740:1040]
        row = ("点击继续", [794, 329, 110, 31])
        for name, image in (("header", header), ("letter", letter), ("both", both)):
            with self.subTest(name):
                self.assertEqual(frame_verdict(image, row).kind, "other")
        self.assertEqual(frame_verdict(frame, row).kind, "hud_prompt")  # the seen shape: words are not read

    def test_single_characters_near_a_contact_are_text_there(self):
        # Route review round 3, finding 2: 「确」 and 「认」 over the jump button, each a single high-score character,
        # were dropped one by one and the walker put the jump contact down inside 认. Now the dropped fragments are
        # kept (adjacent ones as one block) and any of them near a contact the gesture uses stops.
        frame = _prompt_frame(0)
        verdict = frame_verdict(frame, PROMPT_ROWS[0], ("确", [940, 525, 22, 24], 0.97), ("认", [964, 525, 22, 24], 0.97))
        self.assertEqual(verdict.kind, "hud_prompt")  # still too short to count as text on its own
        self.assertEqual(verdict.fragments, (((940, 525, 986, 549), "确认"),))  # judged together
        obs = move.Observation(frame, verdict.kind, 0.0, prompts=verdict.prompts, fragments=verdict.fragments)
        self.assertFalse(move.contacts_clear(obs, jump=True))
        self.assertTrue(move.contacts_clear(obs, jump=False))  # far from the joystick and the bell
        low = frame_verdict(frame, ("确认", [940, 525, 46, 24], 0.2))  # a low-score row is kept the same way
        self.assertFalse(move.contacts_clear(move.Observation(frame, low.kind, 0.0, fragments=low.fragments),
                                             jump=True))
        far = frame_verdict(frame, ("丶", [640, 140, 12, 12], 0.9))
        self.assertTrue(move.contacts_clear(move.Observation(frame, far.kind, 0.0, fragments=far.fragments),
                                            jump=True, bell=move.RuntimeIo.BELL_POINT))

    def test_the_controls_own_readings_are_not_text_by_them(self):
        # The saved frames (move_frames.py --all-frames, text_by_a_contact): OCR reads noise on the jump figure (2A1,
        # 以, ...), on the bell (Q, 口, ...) and drops pieces of the 心誓 bar next to the bell; 175 of 483 movable
        # frames would have stopped. Those are the HUD's own readings; two CJK characters on an icon, or anything
        # elsewhere in a clearance, still stop.
        def clear(rows, **contacts):
            verdict = frame_verdict(_prompt_frame(0), *rows)
            return move.contacts_clear(move.Observation(None, verdict.kind, 0.0, fragments=verdict.fragments),
                                       **contacts)
        bell = {"bell": move.RuntimeIo.BELL_POINT}
        for rows, contacts in (((("2A1", [941, 493, 53, 80], 0.3),), {"jump": True}),  # m2-rl10 t04-b
                               ((("以", [942, 497, 50, 65], 0.6),), {"jump": True}),
                               ((("Q", [598, 595, 30, 35], 0.5),), bell),  # m2-fb10 t00-b
                               ((("口", [592, 591, 46, 46], 0.4),), bell),
                               ((("3", [598, 672, 32, 14], 0.4),), bell),  # the 心誓 bar's dropped piece
                               ((("33", [570, 668, 40, 22], 0.4),), bell),
                               ((("口", [897, 485, 35, 35], 0.9),), {"jump": True}),  # the jump badge (m2-fb05 t16)
                               ((("K", [1056, 571, 62, 73], 0.88),), {"jump": True})):  # the sprint shoe (t01-a)
            with self.subTest(rows=rows):
                self.assertTrue(clear(rows, **contacts))
        for rows, contacts in (((("确", [940, 525, 22, 24], 0.97), ("认", [964, 525, 22, 24], 0.97)), {"jump": True}),
                               ((("确定", [596, 600, 40, 24], 0.3),), bell),  # two CJK on the bell icon
                               ((("口", [870, 560, 20, 20], 0.5),), {"jump": True}),  # in its ring, off every icon
                               ((("好", [560, 560, 20, 20], 0.9),), bell),  # by the bell, off its icon
                               ((("1", [300, 600, 10, 20], 0.9),), {})):  # by the joystick (never read there)
            with self.subTest(stop=rows):
                self.assertFalse(clear(rows, **contacts))

    def test_the_walker_stops_on_text_by_a_contact_it_would_touch(self):
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True)
        io.fragments = lambda n: (((940, 525, 986, 549), "确认"),)  # over the jump button, the step jumps
        result = walk.walk([Goal(0, -5, jump=True)], (0, 0), 60)
        self.assertEqual((result.outcome, io.steps), ("screen", []))
        self.assertEqual(io.saved[0][2].number, 1)
        self.assertIn("文字", result.message)
        # text by the joystick (every step's contact) is a transition (joystick_wait): waited through, never decided
        # on; it never clears here, so the start refuses with nothing sent (accepted departure 2, 12-07 02:10)
        walk, io = walker(World((0, 0), yaw=0.0))
        io.fragments = lambda n: (((300, 600, 312, 620), "1"),)
        result = walk.walk([Goal(0, -12)], (0, 0), 60)
        self.assertEqual((result.outcome, io.steps), ("refused", []))
        # once it clears the walk goes on
        walk, io = walker(World((0, 0), yaw=0.0))
        io.fragments = lambda n: (((300, 600, 312, 620), "1"),) if n <= 2 else ()
        self.assertTrue(walk.walk([Goal(0, -12)], (0, 0), 60).ok)
        walk, io = walker(World((0, 0), yaw=0.0))
        io.fragments = lambda n: (((940, 525, 986, 549), "确认"),)  # by the jump button, the step does not jump
        self.assertTrue(walk.walk([Goal(0, -5)], (0, 0), 60).ok)

    def test_a_pickup_notice_by_the_joystick_is_waited_through_up_to_its_own_bound(self):
        # risk 507: route 3, 12-10 05:14, the crystal's two stacked rows by the joystick showed ~6 s (past HUD_WAIT_S)
        rows = (((66, 509, 165, 528), "星光结晶×1"), ((65, 543, 165, 566), "星光微尘×1"))

        def shown(io, clock, seconds, what=rows):
            start = []

            def fragments(n):
                if not io.steps:
                    return ()
                start.append(start[0] if start else clock())
                return what if clock() - start[0] < seconds else ()
            return fragments
        for seconds, ok in ((8.0, True), (move.PICKUP_WAIT_S + 3, False)):
            with self.subTest(seconds=seconds):
                clock = Clock()
                walk, io = walker(World((0, 0), yaw=0.0), clock=clock)
                io.fragments = shown(io, clock, seconds)
                result = walk.walk([Goal(0, -30)], (0, 0), 120)
                self.assertEqual(result.ok, ok, result.message)
                if not ok:
                    self.assertTrue(result.message.startswith(move.PICKUP_STOP), result.message)
                    self.assertEqual(io.saved[-1][0], "android_move_screen")
        # anything else by the joystick keeps HUD_WAIT_S: a third row of another form, or one row and a stray glyph
        for what in (rows + (((70, 470, 160, 490), "点击继续"),), rows[:1] + (((300, 600, 312, 620), "1"),),
                     tuple(rows * 2)):
            with self.subTest(what=what):
                clock = Clock()
                walk, io = walker(World((0, 0), yaw=0.0), clock=clock)
                io.fragments = shown(io, clock, 8.0, what)
                result = walk.walk([Goal(0, -30)], (0, 0), 120)
                self.assertFalse(result.ok)
                self.assertTrue(result.message.startswith(move.HUD_WAIT_STOP), result.message)
        # a row mixing runs: each run its own bound, the row both together (05:20: something else, then the notice)
        stray = (((300, 600, 312, 620), "1"),)

        def runs(io, clock, plan):
            start = []

            def fragments(n):
                if not io.steps:
                    return ()
                start.append(start[0] if start else clock())
                elapsed = clock() - start[0]
                for what, seconds in plan:
                    if elapsed < seconds:
                        return what
                    elapsed -= seconds
                return ()
            return fragments
        for plan, ok, message in (([(stray, 3.0), (rows, 8.0)], True, None),
                                  ([(rows, 8.0), (stray, 3.0)], True, None),
                                  ([(stray, 6.0), (rows, 2.0)], False, move.HUD_WAIT_STOP),
                                  ([(rows, 4.0), (stray, 6.0)], False, move.HUD_WAIT_STOP),
                                  # the row's bound HUD_WAIT_S + PICKUP_WAIT_S (25 s since 12-10, lead 54)
                                  ([(stray, 4.5), (rows, 17.0), (stray, 4.5)], False, move.HUD_WAIT_STOP),
                                  ([(stray, 4.5), (rows, 10.0), (stray, 4.5), (rows, 10.0)], False, move.PICKUP_STOP)):
            with self.subTest(plan=[(len(what), seconds) for what, seconds in plan]):
                clock = Clock()
                walk, io = walker(World((0, 0), yaw=0.0), clock=clock)
                io.fragments = runs(io, clock, plan)
                result = walk.walk([Goal(0, -30)], (0, 0), 120)
                self.assertEqual(result.ok, ok, result.message)
                if message:
                    self.assertTrue(result.message.startswith(message), result.message)

    def test_pickup_only_reads_the_notice_rows_alone(self):
        obs = move.Observation(object(), "hud", 0.0, fragments=(((66, 509, 165, 528), "星光结晶 ×1"),))
        self.assertTrue(move.pickup_only(obs))
        self.assertEqual((move.joystick_wait(obs).kind, move.joystick_wait(obs).reason),
                         (move.TRANSITION, move.PICKUP_TEXT))
        three = (((66, 543, 166, 566), "星光结晶×1"), ((66, 577, 166, 603), "星光结晶×1"), ((68, 508, 166, 530), "星光结晶×1"))
        self.assertTrue(move.pickup_only(replace(obs, fragments=three)))  # 12-10 05:25, the third row's bottom at 603
        self.assertFalse(move.pickup_only(replace(obs, fragments=(((66, 612, 166, 637), "星光结晶×1"),))))
        dropped = (((65, 543, 140, 566), "星光微尘"), ((66, 508, 166, 530), "星光微尘×1"))  # 12-10 05:31
        self.assertTrue(move.pickup_only(replace(obs, fragments=dropped)))
        for fragments in ((dropped[0],),  # no full row beside it
                          (((75, 543, 150, 566), "星光微尘"), dropped[1]),  # not in its column
                          (((65, 543, 140, 566), "点击继续吧"), dropped[1]),  # an action word
                          (((65, 560, 140, 583), "星光微尘"), dropped[1]),  # not one row's pitch below it
                          (((65, 612, 140, 637), "星光微尘"), ((65, 543, 165, 566), "星光微尘×1"))):  # below the zone
            with self.subTest(dropped=fragments):
                self.assertFalse(move.pickup_only(replace(obs, fragments=fragments)))
        for fragments in ((((66, 509, 165, 528), "星光结晶"),),  # no count
                          (((300, 409, 400, 428), "星光结晶×1"),),  # out of its zone
                          ()):
            with self.subTest(fragments=fragments):
                self.assertFalse(move.pickup_only(replace(obs, fragments=fragments)))

    def test_nothing_in_the_walk_taps(self):
        source = Path(move.__file__).read_text(encoding="utf-8")
        # the one swipe: the camera drag before a float (decision 1, 12-07 22:4x), through the io and its gesture only
        self.assertEqual(len(re.findall(r"\.camera_drag\(", source)), 2)
        self.assertIn("done = self.io.camera_drag(obs.frame, begin, end, CAMERA_DRAG_S", source)
        self.assertIn("return bool(gesture.camera_drag(self.rt, frame, begin, end, seconds", source)
        source = re.sub(r"\.camera_drag\(", ".", source)
        self.assertNotRegex(source, r"\.(action|click|tap|swipe|camera_drag|post_click)\(")
        self.assertFalse({"tap", "click", "action", "swipe"} & set(dir(move.RuntimeIo)))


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


class FreshHeadingTests(unittest.TestCase):
    """A step is planned only with the camera yaw read from its own deciding frame (coordinator's decision B).
    Frames: the minimap of phase-e-walk2 run 2 (move_minimap_walk2_0.jpg, its first frame, on which step 0 was
    decided; move_minimap_walk2_1.jpg, step 1's), each reading yaw 73.2 on its own; ``withheld`` captures read with
    the view-cone reading failing."""

    @classmethod
    def setUpClass(cls):
        from android.minimap import MinimapReader
        cls.reader = MinimapReader("miraland", ROOT / "resource")
        cls.frames = [_frame("move_minimap_walk2_0.jpg"), _frame("move_minimap_walk2_1.jpg")]

    def _walk(self, captures, withheld=(), steps=2):
        from types import SimpleNamespace
        from unittest.mock import patch
        from android.minimap import MinimapReader
        clock = Clock()
        io = FakeIo(World((0, 0)), clock)
        queue, shots, sent = list(captures), [], []

        def observe():  # every capture a new image (a copy), as on the device
            frame = self.frames[queue.pop(0) if queue else captures[-1]].copy()
            shots.append(frame)
            io.frames.append(frame)
            at = clock()
            clock.t += 0.3
            return Observation(frame, "hud", at, regions=TRACKER)

        def step(frame, angle, seconds, jump_at, not_after=None):
            sent.append((frame, angle))
            clock.t += seconds + 0.1
            return len(sent) < steps

        def fix(frame, hint, radius):
            number = next(n for n, shot in enumerate(shots, 1) if shot is frame)
            if number in withheld:
                with patch.object(self.reader.locator, "camera_heading", lambda *a, **k: (None, 0.0)):
                    return MinimapReader.fix(self.reader, frame, hint, radius)
            return MinimapReader.fix(self.reader, frame, hint, radius)
        io.observe, io.step = observe, step
        reader = SimpleNamespace(present=self.reader.present, within=self.reader.within, fix=fix)
        result = Walker(io, reader, clock=clock).walk([Goal(9880.48, 10010.62)], (9883.52, 10015.73), 60)
        return result, io, shots, sent

    def test_each_step_uses_the_yaw_read_from_its_own_frame(self):
        result, io, shots, sent = self._walk([0, 1, 1])
        self.assertEqual(result.outcome, "stopped")  # the second gesture "returned False"
        self.assertEqual([frame for frame, _angle in sent], [shots[0], shots[2]])  # 2: before the settle wait
        records = [record for kind, record in io.records if kind == "step"]
        for (frame, angle), record, device in zip(sent, records, (166.2, 160.4)):  # what the device run sent
            own = self.reader.fix(frame, (record["fix"]["x"], record["fix"]["y"]), move.TRACK_SEARCH)
            self.assertAlmostEqual(own.heading, 73.2, delta=0.5)
            self.assertEqual(record["heading"], round(own.heading, 1))
            self.assertEqual(record["fix"]["heading"], round(own.heading, 1))
            self.assertAlmostEqual(angle, device, delta=0.3)
            self.assertGreater(record["fix"]["heading_strength"], 1000)
            runner_yaw, runner_strength = record["fix"]["heading_runner_up"]
            self.assertLess(runner_strength, record["fix"]["heading_strength"] / 5)
            self.assertEqual(record["fix"]["position_method"], "outside_camera_cone")
            self.assertNotIn("method", record["fix"])

    def test_a_frame_whose_cone_read_fails_yields_no_step(self):
        # After step 0: three captures without a yaw (the settle frame, then one recapture): no step, the walk stops.
        result, io, shots, sent = self._walk([0, 1, 1, 1], withheld={2, 3, 4})
        self.assertEqual([frame for frame, _angle in sent], [shots[0]])
        self.assertEqual(result.outcome, "lost")
        self.assertIn("镜头朝向", result.message)
        self.assertIs(io.saved[-1][2], shots[-1])
        self.assertEqual(len(shots), 4)
        # The first frame without a yaw: nothing is sent on it; the recapture reads one and the step uses that frame.
        result, io, shots, sent = self._walk([0, 0, 1], withheld={1}, steps=1)
        self.assertEqual([frame for frame, _angle in sent], [shots[1]])
        self.assertEqual(result.outcome, "stopped")

    def test_a_withheld_reading_carries_nothing_from_the_frame_before(self):
        from unittest.mock import patch
        self.reader.fix(self.frames[0], (9883.52, 10015.73), 12)  # a reading with a yaw first
        with patch.object(self.reader.locator, "camera_heading", lambda *a, **k: (None, 0.0)):
            fix = self.reader.fix(self.frames[1], (9884.27, 10015.77), 12)
        self.assertEqual((fix.heading, fix.heading_strength, fix.heading_runner_up), (None, None, None))

    def test_a_fix_from_another_frame_never_plans_a_step(self):
        walk, io = walker(World((0, 0)))
        first, second = io.observe(), io.observe()
        fix = walk._fix_on(first, (0, 0), move.TRACK_SEARCH)
        self.assertEqual(walk._step_heading(first, fix), 30.0)
        with self.assertRaises(move.Halt) as caught:
            walk._step_heading(second, fix)
        self.assertEqual(caught.exception.result.outcome, "lost")
        self.assertIs(io.saved[-1][2], second.frame)


FRAMEWORK_CHECK = r"""
import json, sys
from pathlib import Path
import cv2
import numpy as np
from maa.controller import CustomController
from maa.custom_action import CustomAction
from maa.resource import Resource
from maa.tasker import Tasker

repo = Path(sys.argv[1])
sys.path.insert(0, str(repo / "agent"))
from android import actions, move

fixtures = repo / "scripts/fixtures/android"
crop = lambda name: cv2.imread(str(fixtures / name))
duck = cv2.imread(str(repo / "resource_android/image/android/menu_duck.png"))
row, settings = crop("hud_label_row.png"), crop("page_title.png")
wind, bell = crop("move_narration_wind.jpg"), crop("move_narration_bell.jpg")
strip = crop("move_prompt_column.jpg")  # (740, 310)-(1040, 380) of the 11 saved prompt frames, stacked
x0, y0, x1, y1 = 740, 310, 1040, 380

def hud():
    frame = np.full((720, 1280, 3), 90, np.uint8)
    frame[18:72, 30:84], frame[50:100, 600:1280] = duck, row
    return frame

frames = {"hud": hud(), "blank": np.full((720, 1280, 3), 90, np.uint8)}
for name, image, x, y in (("wind", wind, 240, 495), ("bell", bell, 240, 495)):
    frames[name] = hud()
    frames[name][y:y + image.shape[0], x:x + image.shape[1]] = image
for i in range(strip.shape[0] // (y1 - y0)):
    frames[f"prompt {i}"] = hud()
    frames[f"prompt {i}"][y0:y1, x0:x1] = strip[i * (y1 - y0):(i + 1) * (y1 - y0)]
frames["wind and prompt"] = frames["wind"].copy()
frames["wind and prompt"][y0:y1, x0:x1] = strip[:y1 - y0]
frames["prompt without its icon"] = frames["prompt 0"].copy()
frames["prompt without its icon"][330:365, 755:792] = 90  # the label alone: not the seen shape
frames["starsea tracker"] = hud()
# the crop's border replicated, so the detector sees no crop edge (on flat grey it boxed the row from x 101; on the
# device frames 125-141)
frames["starsea tracker"][190:322, 40:330] = cv2.copyMakeBorder(crop("move_tracker_starsea.jpg"), 30, 30, 60, 60,
                                                                cv2.BORDER_REPLICATE)
frames["hud 3.0"] = np.full((720, 1280, 3), 90, np.uint8)  # 12-05 crops: top strip (2ND badge), quest bar, 心誓 bar
frames["hud 3.0"][0:95] = crop("hud_top_strip_2nd.png")
frames["hud 3.0"][215:310, 100:400] = crop("move_tracker_bar_30.png")
frames["hud 3.0"][650:705, 500:760] = crop("move_hearts_30.png")
frames["hud 3.0 without the distance"] = frames["hud 3.0"].copy()
frames["hud 3.0 without the distance"][272:302, 120:230] = 90
frames["page"] = np.full((720, 1280, 3), 90, np.uint8)
frames["page"][10:10 + settings.shape[0], 0:settings.shape[1]] = settings
current, results = {}, {}

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-move-test"
    def screencap(self): return current["frame"]
    def refuse(self, *args): return False
    start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = refuse
    click_key = input_text = key_down = key_up = refuse

class Judge(CustomAction):
    def run(self, context, argv):
        image = context.tasker.controller.post_screencap().wait().get()
        def recognize(node, override=None):
            return context.run_recognition(node, image, {node: override} if override else None)
        verdict = move.classify_text(actions.read_screen(recognize), recognize, image)
        results[current["name"]] = [verdict.kind, verdict.reason]
        results[current["name"] + "/tracker"] = [list(verdict.regions), verdict.name_only]
        results[current["name"] + "/distance"] = verdict.quest_distance
        results[current["name"] + "/prompts"] = [list(extent) for extent in verdict.prompts]
        return CustomAction.RunResult(success=True)

resource = Resource()
resource.use_cpu()
for bundle in (repo / "resource", repo / "resource_android"):
    assert resource.post_bundle(bundle).wait().succeeded, bundle
action = Judge()
assert resource.register_custom_action("judge", action)
controller = Frame()
assert controller.post_connection().wait().succeeded
tasker = Tasker()
assert tasker.bind(resource, controller)
entry = {"Judge": {"recognition": "DirectHit", "action": "Custom", "custom_action": "judge", "next": []}}
for name, frame in frames.items():
    current.update(name=name, frame=frame)
    tasker.post_task("Judge", entry).wait()
print(json.dumps(results, ensure_ascii=False))
"""


@unittest.skipUnless((ROOT / "maafw").exists(), "needs the MaaFramework runtime in ./maafw")
class FrameworkTests(unittest.TestCase):
    """The screen classes through the real nodes and full-frame OCR (both layers), on frames composed from device
    crops: the HUD label row and duck; the subtitle band of the two saved narration frames over the HUD (「暖暖」 /
    「起风了——大喵小心，别被吹跑啦。」, m2-goto1; 「大喵」 / 「暖暖，星之铃似乎在闪烁呢！摇动它试试吧？」, phase0); the
    interaction-prompt column of every saved frame with a prompt (move_prompt_column.jpg, top to bottom: m2-rl10
    t00-b-hud, t00-b, t01-a, t04-b-hud, t04-b, t05-a, m2-rl10b t14-b-hud, t14-b (拾取), m4-jump4 t00-b-hud, t00-b,
    phase-e-walk2's stop frame; 查看 on the others)."""

    def test_the_hud_the_narration_band_and_other_screens(self):
        if not (ROOT / "resource_android").is_dir():
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        env = {**os.environ, "MAAFW_BINARY_PATH": str(ROOT / "maafw")}
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import framework_state  # noqa: E402
        result = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", "-c",
                                 FRAMEWORK_CHECK + framework_state.CHILD, str(ROOT)],
                                capture_output=True, text=True, encoding="utf-8", timeout=300, env=env,
                                cwd=tempfile.gettempdir())
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        outcome = json.loads(result.stdout.strip().splitlines()[-1])
        state = framework_state.describe(result.stderr)
        self.assertEqual(outcome["hud"], ["hud", ""], state)
        self.assertEqual(outcome["starsea tracker"], ["hud", ""])  # 星海: the quest name alone, real OCR
        self.assertEqual(outcome["starsea tracker/tracker"], [["登上鸣鸣列车"], True])
        self.assertEqual(outcome["hud/tracker"], [[], False])
        # game 3.0 (12-05 crops): the 2ND badge and the 心誓 number are the HUD, the wrapped bar one name 8943 m away
        self.assertEqual(outcome["hud 3.0"], ["hud", ""], state)
        self.assertEqual(outcome["hud 3.0/tracker"], [["前往银岸沙滩了解大喵的神秘计划", "#"], False])
        self.assertEqual(outcome["hud 3.0/distance"], 8943)
        self.assertIsNone(outcome["hud 3.0 without the distance/distance"])
        # without its distance line: two rows of the wrapped shape with name-only evidence (wrapped_name); joined
        # and its 「前往」 granted only under the run's own linkage (first_frame_rule, Game30LinkTests)
        self.assertEqual(outcome["hud 3.0 without the distance/tracker"], [["前往银岸沙滩了解大喵的神秘", "计划"], True])
        self.assertEqual(outcome["wind"], ["narration", ""])
        self.assertEqual(outcome["bell"], ["narration", ""])
        for i in range(11):  # every real prompt: movement allowed, nothing tapped
            with self.subTest(prompt=i):
                self.assertEqual(outcome[f"prompt {i}"], ["hud_prompt", ""])
                (extent,) = outcome[f"prompt {i}/prompts"]
                self.assertTrue(move.controls_clear(extent, jump=True, bell=move.RuntimeIo.BELL_POINT))
        self.assertEqual(outcome["wind and prompt"][0], "other")  # narration with anything else: stop
        self.assertEqual(outcome["prompt without its icon"][0], "other")
        self.assertEqual(outcome["hud/prompts"], [])
        self.assertEqual(outcome["blank"][0], "other")
        self.assertEqual(outcome["page"][0], "other")
        self.assertTrue(outcome["page"][1].startswith("另一个页面"))

    def test_the_screen_text_node_reads_the_whole_frame(self):
        nodes = json.loads((ROOT / "resource_android/pipeline/android_move.json").read_text(encoding="utf-8"))
        self.assertEqual(list(nodes), [move.SCREEN_TEXT])
        node = nodes[move.SCREEN_TEXT]
        self.assertEqual((node["recognition"], node["action"], node["roi"]), ("OCR", "DoNothing", [0, 0, 1280, 720]))
        self.assertLessEqual(node["threshold"], min(move.TEXT_SCORE, move.ASCII_SCORE))  # Python applies the floors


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
