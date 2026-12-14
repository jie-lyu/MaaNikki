"""Android movement backend (android.move) offline: terrain and route cases: stuck at a take-off point, take-off overrides, hops (lead, edge), over-travel reach, ridge readings, the HUD fold, the tree's toast.
python/python.exe -B scripts/test_android_move_terrain.py.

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
from android.move import Goal, Walker  # noqa: E402
from android import walk_hud, walk_text  # noqa: E402
from android_test_support.walk import FakeReader, Frame, World, walker  # noqa: E402 (the simulator)
from android_test_support.move_hud import (  # noqa: E402,F401  (setUpModule: the module fixture)
    setUpModule, HUD_WITHOUT_UID, LABEL_ROW, Ocr, Row)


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

    # risk 558: 12-14, the toast's trailing dots split by OCR into their own row on its right (the two frames' rows)
    SPLIT_LOOK = (("星忆晶树暂无可凝结的星光结晶", [444, 111, 356, 30]), ("………", [801, 121, 29, 15]))
    SPLIT_STOP = (("星忆晶树暂无可凝结的星光结晶.", [444, 111, 361, 30]), ("………", [796, 121, 34, 15]))

    def assert_glyph_stop(self, rows):
        verdict = self.exposed(rows)
        self.assertEqual((verdict.kind, verdict.reason), ("other", move.GLYPH_REASON))

    def test_the_toasts_split_dots_beside_it_are_its_own(self):
        for rows in (self.SPLIT_LOOK, self.SPLIT_STOP, self.SPLIT_STOP[::-1]):
            with self.subTest(rows=rows):
                verdict = self.exposed(rows)
                self.assertEqual((verdict.kind, verdict.reason), (move.NOTICE, move.NOTICE_REASON))
        outside = [*self.SPLIT_LOOK, ("无界枢纽", [592, 145, 96, 24])]  # the look arrival's frame, with its banner
        self.assertEqual(move.without_top_notice(outside), [outside[2]])

    def test_split_dots_without_the_toast_or_away_from_it_stop(self):
        toast, dots = self.SPLIT_LOOK
        self.assert_glyph_stop((dots,))  # no toast on the frame
        self.assert_glyph_stop((("星忆晶树暂无可凝结", [444, 111, 200, 30]), dots))  # a part of the text: no toast
        for box in ([801, 150, 29, 15],  # below the toast's line
                    [801, 100, 29, 15],  # above it
                    [801, 113, 29, 15],  # on the line but off its baseline
                    [801, 110, 29, 23],  # above the toast's top only (review 12-14)
                    [400, 121, 29, 15],  # left of the toast
                    [830, 121, 29, 15],  # right of it, a gap of more than one glyph
                    [820, 121, 63, 15],  # past the zone's right edge (gap and width allowed)
                    [801, 121, 70, 15],  # too wide for dots
                    [801, 111, 29, 30],  # the toast's whole height: not its dots
                    [801, 131, 29, 5]):  # too short
            with self.subTest(box=box):
                self.assert_glyph_stop((toast, (dots[0], box)))

    def test_split_dots_with_anything_else_stop(self):
        toast, dots = self.SPLIT_LOOK
        for text in ("……▼", "……>", "▶", "……点击继续", "……好"):  # a marker, an arrow, other characters
            with self.subTest(text=text):
                verdict = self.exposed((toast, (text, dots[1])))
                self.assertEqual(verdict.kind, "other")
        self.assert_glyph_stop((toast, dots, ("……", [801, 121, 29, 15])))  # a second dots row: only one is the toast's
        self.assert_glyph_stop((toast, dots, ("……", [600, 600, 60, 20])))  # dialogue dots elsewhere still stop

    def test_the_dots_rule_bounds(self):
        notice = [444, 111, 356, 30]  # one glyph 25.43 px
        self.assertTrue(walk_text.notice_dots("…", [800 + 25, 121, 29, 15], notice))  # one glyph's gap
        self.assertFalse(walk_text.notice_dots("…", [800 + 26, 121, 29, 15], notice))
        self.assertTrue(walk_text.notice_dots("…", [800 - 12, 121, 29, 15], notice))  # half a glyph inside
        self.assertFalse(walk_text.notice_dots("…", [800 - 13, 121, 29, 15], notice))
        self.assertTrue(walk_text.notice_dots("…", [801, 126, 29, 15], notice))  # bottom on the toast's
        self.assertFalse(walk_text.notice_dots("…", [801, 127, 29, 15], notice))  # below the toast's box
        self.assertFalse(walk_text.notice_dots("", [801, 121, 29, 15], notice))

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


if __name__ == "__main__":
    unittest.main()
