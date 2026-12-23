"""Android movement backend (android.move) offline: the float step, the unstuck jump, the item key's pips.
python/python.exe -B scripts/test_android_move_float.py.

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
import unittest.mock
from unittest.mock import patch
from dataclasses import replace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))  # android_test_support (the embedded Python has no script dir)
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

from android import move  # noqa: E402
from android.move import Goal, Observation  # noqa: E402
from android import walk_hud  # noqa: E402
from android_test_support.walk import Clock, FakeReader, Frame, World, walker  # noqa: E402 (the simulator)
from android_test_support.move_hud import (  # noqa: E402,F401  (setUpModule: the module fixture)
    setUpModule)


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


if __name__ == "__main__":
    unittest.main()
