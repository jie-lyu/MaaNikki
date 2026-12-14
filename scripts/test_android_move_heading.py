"""Android movement backend (android.move) offline: the camera yaw that cannot be used at a take-off (walking risk 563).

python/python.exe -B scripts/test_android_move_heading.py.

Runs on any OS: no emulator, adb or controller; the walk loop against the scripted world of android_test_support.walk.
The orchestrator's decision of 2026-12-14 18:5x: at a float take-off stand an aim step (alignment, back to the take-off
point, advance, the way out of the terrain) is never decided on the minimap cone finder's weak fallback: the frame is
unread; a missing yaw there, or such an unread frame, twice in a row takes risk 526's short step (walk_nudge) under its
conditions, from one budget of WEAK_NUDGES per float point; else the stop TAKEOFF_YAW_STOP. A step with a jump
elsewhere treats the weak fallback as unread under the present rule (once more, then JUMP_YAW_STOP; no short step).
Plain walking steps elsewhere still go out on it (unchanged).
"""
from __future__ import annotations

from dataclasses import replace
import math
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))  # android_test_support (the embedded Python has no script dir)
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

from android import move, walk_nudge  # noqa: E402
from android.move import Goal  # noqa: E402
from android_test_support.walk import FakeReader, World, walker  # noqa: E402 (the simulator)
from android_test_support.move_hud import (  # noqa: E402,F401  (setUpModule: the module fixture)
    setUpModule)

WEAK_STRENGTH = 5.0e11  # the fallback's strength (HEADING_WEAK_STRENGTH 1e7 lies between it and the 1e3-1e4 others)
UNREAD_MISSING = "no camera yaw read on this frame"
PIPS = ((946, 610, 977, 626), "oo")  # the item key's pips beside the jump key (test_android_move_float)
UNREAD_WEAK = "for a jump or an aim step: no step, captured once more"


def floating(x, y, radius=1.25):
    return Goal(x, y, radius, jump=True, jump_mode="float")


def unusable(reading, kind, wrong):
    if kind == "strong":
        return reading
    if kind == "missing":
        return replace(reading, heading=None, heading_strength=0.0)
    return replace(reading, heading=(reading.heading - wrong) % 360, heading_strength=WEAK_STRENGTH)


def walk_spot(goals, kind="weak", size=0.3, wrong=57.0, yaw=0.0, after=None, first=None, stuck=None, text=None):
    """Readings ``kind`` ("weak": the fallback ``wrong`` deg off; "missing": no yaw; or a function of the io giving
    one of them, or "strong") within ``size`` u of where the first such reading was read after the first step (``after``: once it
    returns true), strong elsewhere and after a float. ``first``: instead, the first ``first`` readings of the walk.
    ``stuck``: the walker's way out of the terrain set before the walk (Walker._stuck). ``text``: a fragment shown on
    every frame after the first step."""
    world = World((0, 0), yaw=yaw)
    reader = FakeReader(world)
    walk, io = walker(world, reader=reader, allow_jump=True, allow_float=True)
    walk._stuck.update(stuck or {})
    if text is not None:
        io.fragments = lambda number: (text,) if io.steps else ()
    fix, spot, count = reader.fix, [], [0]

    def spot_fix(frame, hint, radius):
        reading = fix(frame, hint, radius)
        count[0] += 1
        if first is not None:
            return unusable(reading, kind, wrong) if count[0] <= first else reading
        if not io.steps or io.floats or (after is not None and not after(io)):
            return reading
        if not spot:
            spot.append((reading.x, reading.y))
        if math.hypot(reading.x - spot[0][0], reading.y - spot[0][1]) < size:
            return unusable(reading, kind(io) if callable(kind) else kind, wrong)
        return reading
    reader.fix = spot_fix
    result = walk.walk(goals, (0, 0), 60)
    return result, io, [r for name, r in io.records if name == "step"]


def nudges(records):
    return [r for r in records if r.get("aim") == "weak"]


def details(io):
    return [text for detail, text in io.logs if detail]


class TakeoffHeadingTests(unittest.TestCase):
    """At a float take-off stand: no aim step on the weak fallback, the short step on a missing yaw (risk 563)."""

    C3 = [Goal(0, -2, 1.5), floating(7, -2)]  # north onto the stand, the float east: an alignment step first
    R2 = [Goal(0, -1, 0.9), floating(0, -8)]  # north onto the stand, the float north: no alignment step
    WIDE = [Goal(0, -1, 3.0), floating(0, -8)]  # a wide stand: every short step goes forward (the budget binds)

    def test_control_3_the_alignment_step_is_not_decided_on_the_weak_heading(self):
        # lead 135's control run 3 (point 21): an alignment step decided on the fallback 57 deg off the strong reading
        result, io, records = walk_spot(self.C3)
        self.assertTrue(result.ok, result.message)
        self.assertEqual([r for r in records if r.get("aim") != "weak" and abs(move.signed_turn(r["heading"], 303.0)) < 1], [])
        at_stand = [r for r in records if r["goal"] == 1]
        self.assertEqual(at_stand[0].get("aim"), "weak")  # the first gesture at the stand: the short step, not the turn
        self.assertAlmostEqual(at_stand[0]["read"], (0.0 - 57.0) % 360, delta=0.5)
        self.assertEqual(at_stand[0]["heading"], 0.0)  # steered by the carried strong yaw
        self.assertEqual(sum(UNREAD_WEAK in text for text in details(io)), 1)  # one more frame, then the short step
        self.assertEqual(len(io.floats), 1)
        # the fallback wherever the character stands: still no alignment step, no drag, no float
        result, io, records = walk_spot(self.C3, size=50.0)
        self.assertFalse(result.ok)
        self.assertEqual([r for r in records if r.get("aim") in ("align", "takeoff", "advance")], [])
        self.assertEqual((getattr(io, "cameras", []), io.floats), ([], []))
        self.assertLessEqual(len(nudges(records)), walk_nudge.WEAK_NUDGES)

    def test_run_2_no_yaw_one_short_step_then_a_strong_reading_floats(self):
        result, io, records = walk_spot(self.R2, kind="missing")
        self.assertTrue(result.ok, result.message)
        [step] = nudges(records)
        self.assertIsNone(step["read"])
        self.assertEqual(step["heading"], 0.0)
        self.assertAlmostEqual(step["seconds"], move.align_seconds())
        self.assertLessEqual(move.turn_angle(step["bearing"], 0.0), 1.0)  # along the float line
        self.assertEqual(sum(UNREAD_MISSING in text for text in details(io)), 1)  # look + one more, then the step
        self.assertEqual(len(io.floats), 1)

    def test_run_2_no_yaw_again_a_second_short_step(self):
        result, io, records = walk_spot([Goal(0, -1, 2.0), floating(0, -8)], kind="missing", size=0.9)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(nudges(records)), 2)
        self.assertEqual(len(io.floats), 1)

    def test_run_2_no_yaw_after_two_short_steps_stops(self):
        result, io, records = walk_spot(self.WIDE, kind="missing", size=50.0)
        self.assertEqual((result.outcome, result.message.startswith(walk_nudge.TAKEOFF_YAW_STOP)), ("lost", True))
        self.assertEqual([round(r["bearing"]) for r in nudges(records)], [0] * walk_nudge.WEAK_NUDGES)
        self.assertEqual(sum(UNREAD_MISSING in text for text in details(io)), 3)  # 1 + 1 between, 1 after the last
        self.assertEqual((getattr(io, "cameras", []), io.floats), ([], []))
        self.assertEqual(walk_nudge.WEAK_NUDGES, 2)

    def test_one_budget_for_weak_and_missing_readings(self):
        # the first short step off a weak spot (risk 526, _camera_align), then no yaw: one more, not two more
        result, io, records = walk_spot(self.WIDE, kind=lambda io: "weak" if not io.steps[1:] else "missing",
                                        size=50.0)
        self.assertEqual((result.outcome, result.message.startswith(walk_nudge.TAKEOFF_YAW_STOP)), ("lost", True))
        steps = nudges(records)
        self.assertEqual(len(steps), walk_nudge.WEAK_NUDGES)
        self.assertIsNotNone(steps[0]["read"])  # the weak one's
        self.assertIsNone(steps[1]["read"])
        self.assertEqual(io.floats, [])

    def test_a_short_step_on_a_weak_reading_equal_to_the_carried_yaw_still_carries(self):
        # the short step's own push is usable for the next one by what it is (a short step), not by its yaw differing
        result, io, records = walk_spot(self.WIDE, wrong=0.0, size=0.9)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(nudges(records)), 2)
        self.assertEqual(len(io.floats), 1)

    def test_an_unread_streak_belongs_to_its_goal(self):
        # GPT l137 round 1: a frame without a yaw before the take-off point was passed, then the first one at the
        # stand: one more frame, not the short step (nor the stop) at once
        from types import SimpleNamespace
        walk, io = walker(World((0, 0), yaw=0.0), allow_jump=True, allow_float=True)
        walk._pause, walk._look, walk._refix = (lambda *a: None), (lambda: "again"), (lambda obs, fix: (obs, "fix"))
        fix = SimpleNamespace(x=0.0, y=-1.0, heading=None, heading_strength=0.0)
        obs = SimpleNamespace(frame=None)
        walk._unread_goal = 0
        try:
            again = walk._unread(obs, fix, 2, self.R2, 1)
        except move.Halt as halt:  # a fault: the streak counted here (a FAIL, not an error)
            again = halt
        self.assertEqual(again, ("again", "fix"))
        self.assertEqual(walk._unread_goal, 1)
        with self.assertRaises(move.Halt):  # the second at the stand: no carried yaw, the stop
            walk._unread(obs, fix, 2, self.R2, 1)
        walk._unread_goal = 0  # away from a float point: the present rule counts the walk's streak as it is
        with self.assertRaises(move.Halt):
            walk._unread(obs, fix, 2, self.R2, None)

    def test_no_short_step_after_a_sideways_push(self):
        result, io, records = walk_spot(self.R2, kind="missing", size=50.0, yaw=90.0)
        self.assertEqual((result.outcome, result.message.startswith(walk_nudge.TAKEOFF_YAW_STOP)), ("lost", True))
        self.assertEqual((nudges(records), len(io.steps), io.floats), ([], 1, []))

    def test_no_short_step_while_the_way_out_of_the_terrain_is_under_way(self):
        # a probe of the way out next (risk 529): no short step besides it, and the probe not on an unread frame
        for kind in ("missing", "weak"):
            with self.subTest(kind=kind):
                result, io, records = walk_spot(self.R2, kind=kind, size=50.0, stuck={1: ["probe1", 180.0]})
                self.assertEqual((result.outcome, result.message.startswith(walk_nudge.TAKEOFF_YAW_STOP)),
                                 ("lost", True))
                self.assertEqual((nudges(records), len(io.steps), io.floats), ([], 1, []))

    def test_text_by_the_controls_still_stops_at_once_under_a_weak_aim_step(self):
        # GPT l137 round 2: a weak frame under an aim step stops where that step would have (its clearance), before
        # it is captured again: the way out's jump and probe (the jump key), an alignment step (the joystick)
        text = ((900, 600, 960, 625), "确认")  # beside the jump key
        for state in (["jump", 180.0], ["probe1", 180.0]):
            with self.subTest(state=state[0]):
                result, io, records = walk_spot(self.R2, size=50.0, stuck={1: state}, text=text)
                self.assertEqual((result.outcome, len(io.steps)), ("screen", 1), result.message)
                self.assertEqual(sum(UNREAD_WEAK in line for line in details(io)), 0)
        result, io, records = walk_spot(self.C3, size=50.0, text=((250, 540, 300, 600), "确认"))  # on the joystick ring
        self.assertEqual((result.outcome, len(io.steps)), ("screen", 1), result.message)
        self.assertEqual(sum(UNREAD_WEAK in line for line in details(io)), 0)  # at once: not captured again first
        # the item key's pips alone under the way out's jump: a recognised wait, never a stop of their own
        result, io, records = walk_spot(self.R2, size=50.0, stuck={1: ["jump", 180.0]}, text=PIPS)
        self.assertNotEqual(result.outcome, "screen", result.message)

    def test_no_short_step_after_a_camera_drag(self):
        goals = [Goal(0, -3, 0.5), floating(4, -7)]
        result, io, records = walk_spot(goals, kind="missing", size=50.0, after=lambda io: getattr(io, "cameras", []))
        self.assertEqual(len(io.cameras), 1)
        self.assertEqual((result.outcome, result.message.startswith(walk_nudge.TAKEOFF_YAW_STOP)), ("lost", True))
        self.assertEqual((nudges(records), io.floats), ([], []))

    def test_no_short_step_without_a_gesture_before(self):
        far = move.float_distance(move.FLOAT_MAX_HOLD_S)
        goals = [Goal(0, -0.95, 1.5), floating(0, -(0.95 + far - 0.05))]
        result, io, records = walk_spot(goals, first=50)
        self.assertEqual((result.outcome, result.message.startswith(walk_nudge.TAKEOFF_YAW_STOP)), ("lost", True))
        self.assertEqual((io.steps, io.floats), ([], []))

    def test_an_advance_on_an_unread_frame_is_not_counted(self):
        # two advances along the float line (FLOAT_ADVANCE_STEPS): the first decision's frame reads weak, the next
        # strong: both advances still go out on strong readings
        far = move.float_distance(move.FLOAT_MAX_HOLD_S)
        goals = [Goal(0, -0.95, 1.5), floating(0, -(0.95 + far - 0.05))]
        result, io, records = walk_spot(goals, first=1)
        self.assertTrue(result.ok, result.message)
        self.assertEqual([r.get("aim") for r in records if not r.get("float")], ["advance", "advance"])
        self.assertEqual([r for r in records if abs(move.signed_turn(r["heading"], 303.0)) < 1 or "read" in r], [])
        self.assertEqual(sum(UNREAD_WEAK in text for text in details(io)), 1)

    def test_away_from_a_take_off_stand_the_present_rule(self):
        goals = [Goal(0, -1, 0.3), Goal(0, -8, 0.5)]
        result, io, records = walk_spot(goals, kind="missing", size=50.0)
        self.assertEqual((result.outcome, result.message.startswith(walk_nudge.HEADING_STOP)), ("lost", True))
        self.assertEqual((nudges(records), len(io.steps)), ([], 1))
        self.assertEqual(sum(UNREAD_MISSING in text for text in details(io)), 1)
        # a plain step goes out on the weak fallback as before
        result, io, records = walk_spot(goals, size=50.0)
        self.assertTrue(any(abs(move.signed_turn(r["heading"], 303.0)) < 0.5 for r in records[1:]), records)


class JumpHeadingTests(unittest.TestCase):
    """A step with a jump away from a float point treats the weak fallback as unread (risk 563): once more, then the
    stop; never the short step."""

    ROUTE = [Goal(0, -1, 0.3), Goal(0, -3, 0.5, jump=True)]  # the second point within one step: its hop

    def test_weak_once_the_jump_on_the_next_strong_frame(self):
        world_calls = []

        def kind(io):
            world_calls.append(1)
            return "weak" if len(world_calls) <= 2 else "strong"  # the first frame after the step (read twice)
        result, io, records = walk_spot(self.ROUTE, kind=kind, size=50.0)
        self.assertTrue(result.ok, result.message)
        jumps = [s for s in io.steps if s["jump_at"] is not None]
        self.assertEqual(len(jumps), 1)
        [record] = [r for r in records if r.get("jump_at") is not None]
        self.assertEqual((record["heading"], "read" in record), (0.0, False))
        self.assertEqual(sum(UNREAD_WEAK in text for text in details(io)), 1)

    def test_text_by_the_jump_key_still_stops_at_once_on_a_weak_frame(self):
        text = ((900, 600, 960, 625), "确认")
        result, io, records = walk_spot(self.ROUTE, size=50.0, text=text)
        self.assertEqual((result.outcome, len(io.steps)), ("screen", 1), result.message)
        self.assertEqual(sum(UNREAD_WEAK in line for line in details(io)), 0)

    def test_weak_twice_stops_with_nothing_sent(self):
        result, io, records = walk_spot(self.ROUTE, size=50.0)
        self.assertEqual((result.outcome, result.message.startswith(walk_nudge.JUMP_YAW_STOP)), ("lost", True))
        self.assertEqual(len(io.steps), 1)  # the first step only
        self.assertEqual([s for s in io.steps if s["jump_at"] is not None], [])
        self.assertEqual(nudges(records), [])


class NudgeLeafTests(unittest.TestCase):
    """walk_nudge.nudge: the pure step decision."""

    TAKEOFF = Goal(0, 0, 1.0)
    POINT = Goal(0, -8, 1.25)

    def step(self, here=(0, 0), yaw=0.0, used=0, stuck=False, takeoff=TAKEOFF, point=POINT):
        return walk_nudge.nudge(here, takeoff, point, yaw, used, move.align_seconds(), move.step_seconds, stuck)

    def test_the_step_and_its_refusals(self):
        world, seconds = self.step()
        self.assertEqual((round(world, 1), seconds), (0.0, move.align_seconds()))
        self.assertIsNone(self.step(yaw=None))
        self.assertIsNone(self.step(used=walk_nudge.WEAK_NUDGES))
        self.assertIsNotNone(self.step(used=walk_nudge.WEAK_NUDGES - 1))
        self.assertIsNone(self.step(stuck=True))
        self.assertIsNone(self.step(takeoff=None))
        self.assertIsNone(self.step(here=(0, 1.05)))  # outside the take-off radius: never from there
        world, seconds = self.step(here=(0, -0.7))  # forward would leave the radius: back towards the take-off point
        self.assertEqual(round(world, 1), 180.0)
        self.assertEqual(seconds, move.step_seconds(0.7))
        water = replace(self.POINT, water=True)  # a float whose miss is water: the step counts at its upper spread
        self.assertIsNone(self.step(point=water))  # 1.4 u forward from the centre leaves the 1.0 u radius
        self.assertIsNotNone(self.step(here=(0, -0.7), point=water))  # 0.7 u back to the centre stays inside

    def test_the_texts(self):
        self.assertEqual(walk_nudge.unread_stop(3, None), walk_nudge.TAKEOFF_YAW_STOP)
        self.assertEqual(walk_nudge.unread_stop(3, 40.0), walk_nudge.TAKEOFF_YAW_STOP)
        self.assertEqual(walk_nudge.unread_stop(None, None), walk_nudge.HEADING_STOP)
        self.assertEqual(walk_nudge.unread_stop(None, 40.0), walk_nudge.JUMP_YAW_STOP)
        self.assertEqual(walk_nudge.HEADING_STOP, "读不出镜头朝向，已停止")  # the stop away from a stand: unchanged
        self.assertTrue(walk_nudge.unread_note(None).startswith(UNREAD_MISSING))


if __name__ == "__main__":
    unittest.main()
