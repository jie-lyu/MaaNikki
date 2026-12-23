"""Android big-map teleport and the 星海 crystal route entry offline (agent/android/teleport.py, crystal_route.py): the
teleport flow on the scripted map (Teleport.run and its steps, the 星海 sea views).
python/python.exe -B scripts/test_android_teleport_flow.py

Runs on any OS without an emulator. The map localisation, the blank-terrain check and the drag planning run on a crop of
a real max-zoom map frame (scripts/fixtures/android/map_terrain_max.jpg, from .build/android/map-survey 05b); the flows
run against scripted screens reacting to the taps and swipes the real flow sends; the nodes and OCR run through the
real MaaFramework (both resource layers) on frames composed from UID-free crops of the survey frames.
scripts/android/teleport_frames.py repeats the recognition and decisions on the full saved frames (local only).

Split by test class from test_android_teleport.py (refactor lead 122); the map instance, the account
stand-ins, the route's clock and the setUpModule these files share are in
android_test_support/teleport_fixtures.py.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))  # Windows CI's maa package has no bin of its own
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from android import crystal_route, move, pages, teleport  # noqa: E402
from android.teleport import Card, Pose, Stop  # noqa: E402
from android_test_support.teleport import (FakeWorld, Frame, Game, HUB, HUD, HudIo, MAIN, MISS, NOT_RUNG,  # noqa: E402
                                           READER, patched, scripted_rt, teleporter, transport)
from android_test_support.teleport_fixtures import (  # noqa: E402,F401  (setUpModule: the module fixture)
    setUpModule, WORLD)


# ---- the scripted map ----


class SeaWorld(FakeWorld):
    """Every view after the first located one is a 星海 sea view the whole-map match cannot tell from a look-alike
    (12-05 22:18 on the device: best 0.79-0.83, runner-up 0.78-0.81): untrusted by margin; ``offset`` world px added
    to where the match lands, ``score`` its score."""

    def __init__(self, offset=(0.0, 0.0), score=.83, near_score=.83):
        super().__init__()
        self.offset, self.score, self.calls, self.near_score = offset, score, 0, near_score

    def locate(self, frame, scale=teleport.MAX_ZOOM_SCALE, roi=None):
        self.calls += 1
        if self.calls == 1:
            return Pose(frame.view[0], frame.view[1], .98, .7, scale)
        return Pose(frame.view[0] + self.offset[0], frame.view[1] + self.offset[1], self.score, .81, scale)


class TeleportFlowTests(unittest.TestCase):
    def test_the_arrival_waits_through_the_tree_toast_with_the_hud_dimmed(self):
        # risk 505: 12-10 03:23 the arrival at 无界枢纽 showed the toast with the duck dimmed (state "other"), 02:45 with
        # nothing else recognised and an NPC's 「交互」 (state "transition", its text read as a prompt): both stopped
        for kind in ("notice dim", "notice glow"):
            with self.subTest(kind=kind):
                game = Game(zoom="max", view=(1394.5, 1010.4), after_teleport=("loading", kind, kind, "hud"))
                result, _rt, error = transport(game)
                self.assertIsNone(error)
                self.assertEqual(result, (MAIN["x"], MAIN["y"]))
        for kind in ("notice dim", "notice glow"):  # it never goes: the notice's own stop, not the unknown wait's
            with self.subTest(never=kind):
                game = Game(zoom="max", view=(1394.5, 1010.4), after_teleport=("loading", kind))
                _result, _rt, error = transport(game)
                self.assertIsInstance(error, Stop)
                self.assertIn(move.NOTICE_STOP, str(error))
        game = Game(zoom="max", view=(1394.5, 1010.4), after_teleport=("loading", "other"))  # anything else stops
        _result, _rt, error = transport(game)
        self.assertIsInstance(error, Stop)
        self.assertNotIn(move.NOTICE_STOP, str(error))

    def test_the_tree_toasts_wait_restarts_on_each_run_of_notice_frames(self):
        # risk 505: a notice ended by another frame, or one before an earlier arrival, never counts toward a later one
        game = Game(zoom="max", view=(1394.5, 1010.4))
        rt = scripted_rt(game)
        with patched(game), patch("android.move.NOTICE_WAIT_S", 6.0):
            tp = teleporter(rt)
            game.where, game.queue = "hud", ["notice dim"] * 6 + ["loading"] + ["notice dim"] * 6 + ["hud"]
            self.assertIsNotNone(tp.await_hud("到达", 60))
            game.queue = ["notice dim", "hud"]
            self.assertIsNotNone(tp.await_hud("到达", 60))
            for _ in range(80):  # 20 s pass between the two arrivals
                time.monotonic()
            game.queue = ["notice dim", "hud"]
            self.assertIsNotNone(tp.await_hud("到达", 60))
            game.queue = ["notice dim"] * 40
            with self.assertRaises(Stop):
                tp.await_hud("到达", 60)

    def test_from_the_hud_on_starsea(self):
        game = Game()
        result, rt, error = transport(game)
        self.assertIsNone(error)
        self.assertEqual(result, (MAIN["x"], MAIN["y"]))
        self.assertEqual(game.taps[:2], ["minimap", "zoom"])
        self.assertEqual(game.taps[2][0], "swipe")
        self.assertEqual(game.taps[3:], ["pillar main", "teleport"])
        self.assertIn("已传送到「星梦群屿·主岛」。", rt.logs)

    def test_every_map_input_is_sent_with_the_freshness_rule_from_the_confirming_frame(self):
        # Review round 1, finding 8: the gesture freshness rule (latest capture, after every input) on each input.
        game = Game()
        transport(game)
        self.assertEqual(len(game.calls), 5)
        self.assertTrue(all(call["movement"] for call in game.calls))

    def test_an_aged_confirmation_is_decided_again_and_never_sent(self):
        game = Game(where="map", zoom="max", view=(1394.5, 1010.4))
        _result, _rt, error = transport(game, step=2.0)  # every confirmation older than MAX_DECISION_AGE_S
        self.assertIsInstance(error, Stop)
        self.assertEqual(game.calls, [])

    def test_from_another_region_through_the_menu_collapsing_the_province_first(self):
        game = Game(region="纪念山地")
        result, _rt, error = transport(game)
        self.assertIsNone(error)
        self.assertEqual(game.taps[:5], ["minimap", "card title", "collapse", "starsea", "zoom"])
        self.assertEqual(game.taps[-2:], ["pillar main", "teleport"])

    def test_from_a_3_0_西西亚_region_the_card_title_is_tapped_too(self):
        game = Game(region="西西亚城")
        result, _rt, error = transport(game)
        self.assertIsNone(error)
        self.assertEqual(game.taps[:3], ["minimap", "card title", "collapse"])
        self.assertEqual(game.taps[-2:], ["pillar main", "teleport"])

    def test_the_list_is_read_again_after_the_last_collapse(self):
        # Review round 1, finding 11: the third collapse reveals 星海, which is then tapped.
        game = Game(region="纪念山地", collapses_needed=teleport.MAX_COLLAPSES)
        _result, _rt, error = transport(game)
        self.assertIsNone(error)
        self.assertEqual(game.taps.count("collapse"), teleport.MAX_COLLAPSES)
        self.assertIn("starsea", game.taps)
        game = Game(region="纪念山地", collapses_needed=teleport.MAX_COLLAPSES + 1)
        _result, _rt, error = transport(game)
        self.assertIsInstance(error, Stop)
        self.assertTrue(error.frames)
        self.assertNotIn("starsea", game.taps)

    def test_a_region_title_that_is_no_region_is_not_tapped(self):
        # Review round 1, finding 6: 详情 read where the card's title should be.
        game = Game(region="纪念山地", region_text="详情")
        _result, _rt, error = transport(game)
        self.assertIsInstance(error, Stop)
        self.assertEqual(game.taps, ["minimap", "back"])  # the map closed by its back arrow (transport)

    def test_a_stop_on_the_map_page_closes_the_map_and_says_so(self):
        # the orchestrator 12-10 07:5x: 07:41 the hub teleport stopped on "icon not as expected" with the map left open
        game = Game(zoom="max", view=(1394.5, 1010.4), pillar_shift=(30, 0))
        _result, _rt, error = transport(game)
        self.assertIsInstance(error, Stop)
        self.assertEqual(game.taps[-1], "back")
        self.assertNotIn("pillar main", game.taps)
        self.assertTrue(str(error).endswith(teleport.MAP_CLOSED), str(error))
        self.assertTrue(error.frames)  # the stop's own frames are kept
        self.assertIsInstance(error.__cause__, Stop)

    def test_after_a_stop_nothing_more_is_tapped_on_a_user_stop_or_another_screen(self):
        game = Game(zoom="max", view=(1394.5, 1010.4), pillar_shift=(30, 0))
        original = game.action

        def stop_published_then(*args, **kwargs):
            done = original(*args, **kwargs)
            stops.append(True)
            return done
        stops = []
        game.action = stop_published_then
        with patch("android.device.android_user_stop", side_effect=lambda *a, **k: bool(stops)):
            _result, _rt, error = transport(game)
        self.assertIsInstance(error, Stop)
        self.assertNotIn("back", game.taps)
        self.assertNotIn(teleport.MAP_CLOSED, str(error))
        game = Game()  # a stop on a prompt frame: not closed even when the next frame would be the map
        game.queue = ["tracker prompt", "map"]
        _result, _rt, error = transport(game)
        self.assertIsInstance(error, Stop)
        self.assertEqual(game.taps, [])

    def test_a_close_that_fails_keeps_the_stop_that_counts(self):
        for failure in (Stop("返回箭头不在"), RuntimeError("boom"), None):
            with self.subTest(failure=failure):
                game = Game(zoom="max", view=(1394.5, 1010.4), pillar_shift=(30, 0))

                def leave(self_, map_id=teleport.STARSEA_MAP, *, map_unknown_ok=False):
                    if failure is not None:
                        raise failure
                    return None
                with patch.object(teleport.Teleport, "leave", leave):
                    _result, rt, error = transport(game)
                self.assertIsInstance(error, Stop)
                self.assertNotIn(teleport.MAP_CLOSED, str(error))
                self.assertIsNone(error.__cause__)
                self.assertNotIn("back", game.taps)

    def test_the_hub_is_dragged_in_from_off_screen(self):
        game = Game(zoom="max", view=(1394.5, 1010.4))  # survey 05b: the hub ~1160 px left of the screen
        result, _rt, error = transport(game, HUB)
        self.assertIsNone(error)
        self.assertEqual(result, (HUB["x"], HUB["y"]))
        swipes = [t for t in game.taps if isinstance(t, tuple)]
        self.assertGreaterEqual(len(swipes), 2)
        for _kind, begin, end in swipes:
            for x, y in (begin, end):
                self.assertTrue(teleport.in_zone((x, y), teleport.DRAG_ZONE))

    def test_a_sea_view_after_a_drag_is_taken_where_the_drag_predicts_it(self):
        # 12-05 22:18: the view after the first drag toward 无界枢纽 had no margin over a look-alike elsewhere
        game = Game(zoom="max", view=(1394.5, 1010.4))
        result, _rt, error = transport(game, HUB, world_=SeaWorld())
        self.assertIsNone(error)
        self.assertEqual(result, (HUB["x"], HUB["y"]))
        self.assertIn("teleport", game.taps)
        # the whole-map best on a look-alike far away: the predicted view matched in its window carries on
        game = Game(zoom="max", view=(1394.5, 1010.4))
        result, _rt, error = transport(game, HUB, world_=SeaWorld(offset=(900.0, 300.0)))
        self.assertIsNone(error)
        self.assertIn("teleport", game.taps)
        # nothing at the prediction scores enough (in its window, or the whole-map best agreeing): stop
        for world_ in (SeaWorld(offset=(900.0, 300.0), near_score=.74), SeaWorld(score=.74, near_score=.74)):
            game = Game(zoom="max", view=(1394.5, 1010.4))
            _result, _rt, error = transport(game, HUB, world_=world_)
            self.assertIsInstance(error, Stop)
            self.assertNotIn("teleport", game.taps)
            self.assertLessEqual(len([t for t in game.taps if isinstance(t, tuple)]), 1)  # nothing after the drag

    def test_no_drag_leaves_a_view_of_open_sea(self):
        # risk 527 (12-10 10:00 and 10:01): from 星梦群屿·主岛 a shortened first drag put the second drag's view on the
        # open sea between the islands (x 1100-1200), not recognised; the drags now keep every view off it
        world_ = FakeWorld()
        world_.sea = (1060.0, 1220.0)
        game = Game(zoom="max", view=(1353.5, 1108.4))
        result, _rt, error = transport(game, HUB, world_=world_)
        self.assertIsNone(error)
        self.assertEqual(result, (HUB["x"], HUB["y"]))
        self.assertIn("teleport", game.taps)
        self.assertFalse(any(world_.at_sea(x) for x, _y in game.views))
        # no length of drag keeps the view off the sea: no drag at all, the map closed
        world_ = FakeWorld()
        world_.sea = (700.0, 1340.0)
        game = Game(zoom="max", view=(1353.5, 1108.4))
        _result, _rt, error = transport(game, HUB, world_=world_)
        self.assertIsInstance(error, Stop)
        self.assertIn("不全是海", str(error))
        self.assertEqual([t for t in game.taps if isinstance(t, tuple)], [])
        self.assertNotIn("teleport", game.taps)

    def test_the_view_texture_on_the_world_map(self):
        # rendered views on the line 星梦群屿·主岛 -> 无界枢纽: the failed view of 10:01, the recognised ones of 09:26
        scale = teleport.MAX_ZOOM_SCALE
        texture = {x: WORLD.view_texture(Pose(x, y, 1.0, 0.0, scale))
                   for x, y in ((1103.5, 1077.4), (1150.0, 1080.0), (1037.5, 1069.4), (1288.5, 1101.4), (859.5, 1047.4),
                                (1541.5, 1132.4))}
        self.assertLess(texture[1103.5], teleport.VIEW_TEXTURE_MIN)
        self.assertLess(texture[1150.0], teleport.VIEW_TEXTURE_MIN)
        for x in (1037.5, 1288.5, 859.5, 1541.5):
            self.assertGreaterEqual(texture[x], teleport.VIEW_TEXTURE_MIN, x)
        self.assertEqual((teleport.VIEW_TEXTURE_WINDOW, teleport.VIEW_TEXTURE_SPREAD, teleport.VIEW_TEXTURE_MIN),
                         (15, 6.0, 0.03))
        blank = np.zeros((720, 1280), np.float32)
        full = teleport.plan_drag(blank, (-2000, 300))
        short = teleport.plan_drag(blank, (-2000, 300), viewable=lambda move: move[0] <= 300)
        self.assertGreater(full[1][0] - full[0][0], 300)
        self.assertLessEqual(short[1][0] - short[0][0], 300)
        self.assertGreaterEqual(short[1][0] - short[0][0], teleport.DRAG_MIN)
        self.assertIsNone(teleport.plan_drag(blank, (-2000, 300), viewable=lambda move: False))

    def test_a_drag_moving_the_map_unlike_expected(self):
        # 12-05 23:52: 3.0's map slid on after a fast drag (1.22x); a view trusted on its own is re-planned from,
        # one that needs the prediction stops when the map moved elsewhere
        for gain in (0.6, 1.6):
            game = Game(zoom="max", view=(1394.5, 1010.4), drag_gain=gain)
            self.assertIsNone(transport(game, HUB)[2])
            self.assertIn("teleport", game.taps)
            game = Game(zoom="max", view=(1394.5, 1010.4), drag_gain=gain)
            _result, _rt, error = transport(game, HUB, world_=SeaWorld())
            self.assertIsInstance(error, Stop)
            self.assertNotIn("teleport", game.taps)
        game = Game(zoom="max", view=(1394.5, 1010.4))
        self.assertIsNone(transport(game, HUB)[2])
        drags = [call for call in game.calls if call.get("name") == "Swipe"]
        self.assertTrue(drags and all(call.get("end_hold") == teleport.DRAG_HOLD_MS for call in drags))

    def test_the_prediction_agreement_rule(self):
        expected = Pose(1000.0, 1000.0, .98, .7)
        px = teleport.MAX_ZOOM_SCALE
        self.assertTrue(teleport.agrees(Pose(1000.0 + 39 * px, 1000.0, .75, .74), expected))
        self.assertFalse(teleport.agrees(Pose(1000.0 + 41 * px, 1000.0, .83, .81), expected))
        self.assertFalse(teleport.agrees(Pose(1000.0, 1000.0, .749, .7), expected))

    def test_a_drag_is_never_decided_on_another_page(self):
        # Review round 1, finding 7: the exact title (地图册 is not 地图), no fabricated screen.
        game = Game(where="map", zoom="max", title="地图册")
        _result, _rt, error = transport(game)
        self.assertIsInstance(error, Stop)
        self.assertEqual(game.taps, [])

    def test_a_rejected_panel_stops_at_once_with_nothing_tapped(self):
        # Review round 1, finding 4: no close tap; every text in the button band accounted for.
        for case in ({"panel_title": "星梦群屿·海滩"}, {"buttons": ("详情", "传送", "立即前往")},
                     {"buttons": ("详情", "追踪")}, {"buttons": ("立即前往",)}, {"buttons": ("详情", "传送", "OK")}):
            with self.subTest(case=case):
                game = Game(zoom="max", view=(1394.5, 1010.4), **case)
                _result, rt, error = transport(game)
                self.assertIsInstance(error, Stop)
                self.assertEqual(game.taps[-1], "pillar main")
                self.assertTrue(error.frames)
                self.assertIn("没有点任何按钮", str(error))

    def test_the_teleport_tap_is_never_repeated(self):
        game = Game(after_teleport=["map"] * 200)
        _result, _rt, error = transport(game)
        self.assertIsInstance(error, Stop)
        self.assertEqual(game.taps.count("teleport"), 1)
        self.assertEqual(game.taps[-2:], ["teleport", "back"])  # the map still showing is closed, nothing else

    def test_arrival_accepts_loading_and_the_destinations_own_panel(self):
        game = Game(after_teleport=["panel lingering", "loading", "loading", "hud"])
        result, _rt, error = transport(game)
        self.assertIsNone(error)
        self.assertEqual(result, (MAIN["x"], MAIN["y"]))

    def test_arrival_waits_through_the_cross_fade_into_the_destination(self):
        # 12-06 17:36: the frame after 传送 showed the panel fading over the destination's scene (no page title, a
        # stray 「冈」 among the buttons); the arrival wait stopped on it although the teleport went through
        game = Game(after_teleport=["fade", "fade", "loading", "hud"])
        result, _rt, error = transport(game)
        self.assertIsNone(error)
        self.assertEqual(result, (MAIN["x"], MAIN["y"]))
        for sequence in (["fade wrong", "hud"], ["fade word", "hud"], ["fade no close", "hud"]):
            with self.subTest(sequence=sequence):
                game = Game(after_teleport=sequence)
                _result, _rt, error = transport(game)
                self.assertIsInstance(error, Stop)
                self.assertEqual(game.taps[-1], "teleport")
        # 12-10 00:59 (risk 498): the page title still read, so a "panel" frame; its buttons with a stray
        game = Game(after_teleport=["fade titled", "loading", "hud"])
        result, _rt, error = transport(game)
        self.assertIsNone(error)
        self.assertEqual(result, (MAIN["x"], MAIN["y"]))
        for sequence in (["fade titled wrong", "hud"], ["fade titled word", "hud"]):
            with self.subTest(sequence=sequence):
                _result, _rt, error = transport(Game(after_teleport=sequence))
                self.assertIsInstance(error, Stop)
                self.assertIn("别的地点的详情", str(error))
        # only within MAP_LINGER
        with patch.object(teleport, "MAP_LINGER", -1):
            _result, _rt, error = transport(Game(after_teleport=["fade titled", "hud"]))
            self.assertIsInstance(error, Stop)
        with patch.object(teleport, "MAP_LINGER", -1):
            _result, _rt, error = transport(Game(after_teleport=["fade", "hud"]))
            self.assertIsInstance(error, Stop)

    def test_arrival_stops_at_the_first_recognised_unexpected_screen(self):
        # Review round 1, finding 5: a wrong panel, a HUD with a prompt, a popup.
        for sequence in (["loading", "wrong panel", "hud"], ["loading", "prompt", "hud"], ["loading", "other", "hud"]):
            with self.subTest(sequence=sequence):
                game = Game(after_teleport=sequence)
                _result, _rt, error = transport(game)
                self.assertIsInstance(error, Stop)
                self.assertEqual(error.frames[0].where, {"wrong panel": "panel"}.get(sequence[1], sequence[1]))
                self.assertEqual(game.taps[-1], "teleport")

    def test_an_unknown_frame_with_text_is_given_a_bounded_wait(self):
        game = Game(after_teleport=["loading text"] * 400)
        _result, _rt, error = transport(game)
        self.assertIsInstance(error, Stop)
        self.assertIn(f"{teleport.UNKNOWN_WAIT} 秒", str(error))

    def test_no_blank_terrain_means_no_drag(self):
        game = Game(zoom="max")
        _result, _rt, error = transport(game, world_=FakeWorld(blank=False))
        self.assertIsInstance(error, Stop)
        self.assertEqual(game.taps, ["minimap", "back"])

    def test_a_list_without_starsea_or_a_province_to_collapse_is_not_swiped(self):
        game = Game(region="纪念山地", menu_has_chevron=False)
        _result, _rt, error = transport(game)
        self.assertIsInstance(error, Stop)
        self.assertEqual(game.taps, ["minimap", "card title"])

    def test_a_pillar_away_from_the_point_is_not_tapped(self):
        game = Game(zoom="max", view=(1394.5, 1010.4), pillar_shift=(30, 0))
        _result, _rt, error = transport(game)
        self.assertIsInstance(error, Stop)
        self.assertNotIn("pillar main", game.taps)

    def test_the_minimap_is_tapped_only_from_clean_hud_frames(self):
        # Review round 1, finding 3: the walker's clean-HUD checks on both tap frames, the minimap in place.
        # Since 12-05 23:10 the confirming frame is read only for what the tap needs (confirm_minimap): a frame the
        # deciding side would refuse there no longer stops the tap by itself (ConfirmMinimapTests); here the
        # deciding frame's refusals.
        for io, reader in ((HudIo(kinds=["other"]), READER),
                           (HudIo(regions=[("登上鸣鸣列车", "点击继续")]), READER),
                           (HudIo(), SimpleNamespace(present=lambda frame: False))):
            with self.subTest(kinds=io.kinds, regions=io.regions):
                game = Game()
                _result, _rt, error = transport(game, io=io, reader=reader)
                self.assertIsInstance(error, Stop)
                self.assertEqual(game.taps, [])
        game = Game()
        result, _rt, error = transport(game, io=HudIo(kinds=[move.TRANSITION, move.TRANSITION]))
        self.assertIsNone(error)  # a transition (the HUD not fully exposed) is waited through
        self.assertEqual(game.taps[0], "minimap")

    def test_a_far_quest_bar_pair_keeps_its_distance_across_a_restart(self):
        # P7 walk review round 1, finding 2: the far bar's distance (move.Shape.distance) is read on both frames and
        # never jumps, also across a pair restarted by a blank confirmation.
        bar = ("前往银岸沙滩了解大喵的神秘计划", "#")
        # Since 12-05 23:10 the minimap tap's confirming frame is not classified (confirm_minimap): the far bar's
        # distance is read on the deciding frame, through the run's ledger, and on every later open-world frame.
        cases = (
            (["hud"], [150], True),  # under 200 m: the walk's to refuse, not the teleport away (adopted 12-07)
            (["blank", "hud"], [None, 8943], True),  # a blank capture waited through, then decided
            (["hud"], [8943], True),
            ([move.TRANSITION, "hud"], [8943, 8943], True),
        )
        for kinds, distances, taps in cases:
            with self.subTest(kinds=kinds, distances=distances):
                game = Game()
                io = HudIo(kinds=kinds, regions=[bar] * len(kinds), distances=distances)
                _result, _rt, error = transport(game, io=io)
                if taps:
                    self.assertIsNone(error)
                    self.assertEqual(game.taps[0], "minimap")
                else:
                    self.assertIsInstance(error, Stop)
                    self.assertEqual(game.taps, [])

    def test_a_teleport_from_another_region_waits_the_longer_bound_and_never_sends_teleport_twice(self):
        # Risk 549: the arrival's bound follows the region the teleport leaves (the card read here, or the caller's
        # start_region when it switched the map itself); the far bar's linkage gets that same region.
        def run(game, start_region=None):
            rt = scripted_rt(game)
            with patched(game), patch.object(teleport.Teleport, "await_hud", autospec=True,
                                             side_effect=teleport.Teleport.await_hud) as waited, \
                    patch("android.move.note_teleport", wraps=move.note_teleport) as noted:
                try:
                    result, error = teleporter(rt).transport(MAIN, start_region=start_region), None
                except Stop as caught:
                    result, error = None, caught
            return result, error, waited.call_args.args[2], noted.call_args.args[3]
        for region, start_region, bound, left in (
                ("星海", None, teleport.ARRIVE_WAIT, "星海"),
                ("纪念山地", None, teleport.ARRIVE_CROSS_WAIT, "纪念山地"),
                ("星海", "纪念山地", teleport.ARRIVE_CROSS_WAIT, "纪念山地")):
            with self.subTest(region=region, start_region=start_region):
                game = Game(region=region)
                result, error, seconds, noted = run(game, start_region)
                self.assertIsNone(error)
                self.assertEqual((seconds, noted), (bound, left))
                self.assertEqual(game.taps.count("teleport"), 1)
        self.assertGreater(teleport.ARRIVE_CROSS_WAIT, teleport.ARRIVE_WAIT)
        # a loading that never ends stops with its frame once the bound ran out: 传送 sent once, nothing after it
        game = Game(region="纪念山地", after_teleport=["loading"] * 4000)
        _result, error, seconds, _noted = run(game)
        self.assertIsInstance(error, Stop)
        self.assertIn(f"{teleport.ARRIVE_CROSS_WAIT} 秒内没有回到干净的大世界", str(error))
        self.assertTrue(error.frames)
        self.assertEqual(game.taps[-1], "teleport")
        self.assertEqual(game.taps.count("teleport"), 1)

    def test_the_fade_into_the_world_is_waited_on_after_teleport_only_until_the_world_shows(self):
        # Risk 549 (12-11 16:48, the orchestrator 16:5x): an almost black frame after 传送 is a loading frame
        def dark(frame):
            return getattr(frame, "where", None) == "dark"
        with patch.object(teleport, "dark_frame", side_effect=dark):
            game = Game(after_teleport=["loading", "dark", "dark", "hud"])
            result, _rt, error = transport(game)
            self.assertIsNone(error)
            self.assertEqual(result, (MAIN["x"], MAIN["y"]))
            self.assertEqual(game.taps.count("teleport"), 1)
            # once the world showed (a HUD the walker waits through), a dark frame is judged as before: a stop
            game = Game(after_teleport=["loading", "transition", "dark", "hud"])
            _result, _rt, error = transport(game)
            self.assertIsInstance(error, Stop)
            self.assertEqual(error.frames[0].where, "dark")
            # a lit frame of anything else still stops on first sight
            game = Game(after_teleport=["loading", "dark", "other", "hud"])
            _result, _rt, error = transport(game)
            self.assertEqual(error.frames[0].where, "other")
            # never longer than the arrival's own bound; 传送 sent once
            game = Game(after_teleport=["dark"] * 4000)
            _result, _rt, error = transport(game)
            self.assertIn(f"{teleport.ARRIVE_WAIT} 秒内没有回到干净的大世界", str(error))
            self.assertEqual(game.taps.count("teleport"), 1)
            # not without a 传送 (the wait after the bell: no destination)
            game = Game()
            game.queue = ["dark", "hud"]
            rt = scripted_rt(game)
            with patched(game):
                with self.assertRaises(Stop) as stopped:
                    teleporter(rt).await_hud("按铃之后", 30)
            self.assertEqual(stopped.exception.frames[0].where, "dark")

    def test_a_dark_frame_is_almost_black_everywhere(self):
        fade = np.full((720, 1280, 3), 11, np.uint8)
        fade[::7, ::5] = 16
        self.assertTrue(teleport.dark_frame(fade))
        self.assertTrue(teleport.dark_frame(np.full((720, 1280), 29, np.uint8)))
        self.assertFalse(teleport.dark_frame(np.full((720, 1280), 30, np.uint8)))  # the mean bound (strict; 20 to 12-14)
        lit = np.full((720, 1280), 8, np.uint8)
        lit[600:640, 0:360] = 40  # 1.6 % of the frame at 40: the 99th percentile reaches it
        self.assertFalse(teleport.dark_frame(lit))  # the percentile bound (strict)
        dialog = np.full((720, 1280, 3), 6, np.uint8)
        dialog[300:420, 440:840] = 230  # a dialog's panel (5 % of the frame) over the dark scene
        self.assertFalse(teleport.dark_frame(dialog))
        self.assertFalse(teleport.dark_frame(None))
        self.assertFalse(teleport.dark_frame(SimpleNamespace(where="dark")))

    def test_the_teleport_records_the_region_it_left_and_the_arrival_confirms_the_linkage(self):
        # The same-run linkage: note_teleport gets the card's region from before any switch, once 传送 went out.
        for region, start in (("纪念山地", "纪念山地"), ("星海", "星海")):
            game = Game(region=region)
            with patch("android.move.note_teleport", wraps=move.note_teleport) as noted:
                _result, rt, error = transport(game)
            with self.subTest(region=region):
                self.assertIsNone(error)
                noted.assert_called_once()
                self.assertEqual(noted.call_args.args[1:], ("starsea", (MAIN["x"], MAIN["y"]), start, "星海"))
                self.assertIsNone(getattr(rt, "android_bar_link"))  # no far bar kept in this run: no linkage
        # hud_verdict on 星海: the arrival fix confirms the linkage only near the point; the name-only 「前往」 bar
        # passes either way under (ii) (adopted 12-07: on 星海 no linkage needed)
        from android.minimap import Fix
        bar = ("前往银岸沙滩了解大喵的神秘计划",)
        for fix, expected in ((Fix(MAIN["x"] + 1, MAIN["y"], 0.8, 0.0, 1.0, True), "linked"),
                              (Fix(MAIN["x"] + 20, MAIN["y"], 0.8, 0.0, 1.0, True), "unlinked")):
            rt = SimpleNamespace(stopped=False, logs=[], android_quest_bar=(bar[0], 8944))
            move.note_teleport(rt, "starsea", (MAIN["x"], MAIN["y"]), "心愿原野", "星海")
            reader = SimpleNamespace(map_id="starsea", present=lambda frame: True, fix=lambda *a: fix)
            tp = teleport.Teleport(rt, FakeWorld(), io=HudIo(), reader=reader)
            look = SimpleNamespace(screen=None, recognize=None, frame=None, at=0.0)
            with patch("android.move.classify", return_value=move.Verdict("hud", "", bar, (), True)):
                with self.subTest(fix=fix.x):
                    self.assertEqual(tp.hud_verdict(look, "传送之后"), "ok")
                    self.assertEqual(move.linked_bar(rt, "starsea") is not None, expected == "linked")

    def test_hud_verdict_frames_go_through_the_runs_ledger(self):
        # Walk review round 2: frames the map flow classifies itself (after 传送, after the bell) count too.
        bar = ("前往银岸沙滩了解大喵的神秘计划", "#")
        rt = SimpleNamespace(stopped=False, logs=[])
        tp = teleport.Teleport(rt, FakeWorld(), io=HudIo(), reader=READER)
        look = SimpleNamespace(screen=None, recognize=None, frame=None, at=0.0)
        verdicts = [move.Verdict("hud", "", bar, (), False, (), (), metres) for metres in (8940, 8791)]
        with patch("android.move.classify", side_effect=verdicts):
            self.assertEqual(tp.hud_verdict(look, "传送之后", "miraland"), "ok")
            with self.assertRaises(Stop):
                tp.hud_verdict(look, "传送之后", "miraland")

    def test_the_confirmations_expiry_reaches_the_dispatch(self):
        # Review round 2, finding 3: every map input carries its confirming frame's expiry (_not_after); one that
        # expires inside the dispatch is decided again on new frames.
        game = Game()
        transport(game)
        self.assertTrue(all(call["not_after"] is not None for call in game.calls))
        game = Game(where="map", zoom="max", view=(1394.5, 1010.4))
        game.expire = 1
        _result, _rt, error = transport(game)
        self.assertIsNone(error)
        self.assertEqual(game.taps, ["pillar main", "teleport"])
        self.assertEqual(len(game.calls), 3)  # the expired pillar tap, then the pillar and 传送

    def test_the_two_passes_must_agree_on_where_teleport_is(self):
        # Review round 2, finding 4; round 3, finding 1: the narrower pass reading 传送 elsewhere (on 详情's edge),
        # or over a wider box that holds the tap point but is centred elsewhere, stops before any tap.
        for narrow in ([900, 643, 14, 26], [913, 637, 150, 40]):
            with self.subTest(narrow=narrow):
                game = Game(zoom="max", view=(1394.5, 1010.4), narrow_box=narrow)
                _result, _rt, error = transport(game)
                self.assertIsInstance(error, Stop)
                self.assertNotIn("teleport", game.taps)

    def open_on(self, io, map_id="starsea"):
        game = Game()
        rt = scripted_rt(game)
        with patched(game):
            try:
                return teleporter(rt, io=io).open_map(map_id), game, None
            except Stop as error:
                return None, game, error

    def test_the_minimap_tap_follows_the_walkers_startup_and_confirmation_rules(self):
        # Review round 2, findings 7 and 13; phase B: the walker's own rules (move.first_frame_rule and
        # later_frame_rule), the name-only tracker only on 星海.
        alone = ("登上鸣鸣列车",)
        # Adopted 12-07: the tap needs the HUD and the minimap, not the bar's name (move.map_input_rule): what is not
        # a frame a step could be decided on still refuses; a tracker the walker would refuse no longer does
        for io, map_id in ((HudIo(kinds=["misread", "hud", "hud"]), "starsea"),  # not a move kind: refused
                           (HudIo(regions=[("点击继续",)] * 3), "starsea")):  # a tap prompt in the tracker
            with self.subTest(kinds=io.kinds, regions=io.regions[:2], map_id=map_id):
                _look, game, error = self.open_on(io, map_id)
                self.assertIsInstance(error, Stop)
                self.assertEqual(game.taps, [])
        for io in (HudIo(regions=[alone] * 40, name_only=[False] * 40), HudIo(regions=[("交谈",)] * 3),
                   HudIo(regions=[("与大喵交谈",)] * 3)):
            with self.subTest(tapped=io.regions[:1]):
                _look, game, error = self.open_on(io, "starsea")
                self.assertIsNone(error)
                self.assertEqual(game.taps, ["minimap"])
        _look, game, error = self.open_on(HudIo(regions=[alone] * 4))
        self.assertIsNone(error)  # a name-only tracker on 星海, its evidence on both frames
        self.assertEqual(game.taps, ["minimap"])
        _look, game, error = self.open_on(HudIo(kinds=[move.TRANSITION, "hud"]), None)
        self.assertIsNone(error)  # a transition on the deciding side is waited through; the tap carries the confirming frame
        self.assertTrue(game.calls[0]["source"].confirming)
        self.assertEqual(game.calls[0]["source"].index, 2)

    def test_a_restart_on_starsea_opens_the_map_on_its_name_only_tracker(self):
        # Route review round 3, finding 9: start, wait, stop on 星海 (the name-only tracker), start again: the
        # map-opening tap (map not known) may use the name-only tracker; the map must then show 星海 positively.
        alone = ("登上鸣鸣列车",)
        look, game, error = self.open_on(HudIo(regions=[alone] * 4), None)
        self.assertIsNone(error)
        self.assertEqual((game.taps, look.state), (["minimap"], "map"))
        # adopted 12-07: the bar plays no part in the tap: no evidence needed, and the map may open on any region
        # (no 星海 card check: the map flow does not move the character through the world)
        _look, game, error = self.open_on(HudIo(regions=[alone] * 40, name_only=[False] * 40), None)
        self.assertIsNone(error)
        self.assertEqual(game.taps, ["minimap"])
        self.assertFalse(hasattr(teleport.Teleport, "_name_only_card"))
        game = Game(region="心愿原野")
        rt = scripted_rt(game)
        with patched(game):
            look = teleporter(rt, io=HudIo(regions=[alone] * 6)).open_map(None)
        self.assertEqual((game.taps, look.state), (["minimap"], "map"))
        # the same HUD with its distance: no 星海 card needed
        game = Game(region="心愿原野")
        rt = scripted_rt(game)
        with patched(game):
            self.assertIsNotNone(teleporter(rt, io=HudIo()).open_map(None))

    def test_the_whole_restart_reaches_the_card(self):
        # The second start of start-wait-stop-start on 星海: Run.open_card(None) from the name-only HUD reads the card.
        game = Game()
        rt = scripted_rt(game)
        run = crystal_route.Run(rt, reader=READER, world=FakeWorld(), io=HudIo(regions=[("登上鸣鸣列车",)] * 4))
        with patched(game):
            card = run.open_card(None)
        self.assertEqual(card.kind, "not_rung")
        self.assertEqual(game.taps, ["minimap"])
        self.assertIsNotNone(run.map.card_day)

    def test_a_prompt_near_the_minimap_blocks_its_tap_one_elsewhere_does_not(self):
        # Phase B: hud_prompt is fine for the tap unless the prompt lies within 40 px + the minimap's radius.
        near, column = ((250, 120, 420, 160),), ((737, 320, 1040, 366),)  # extents x0, y0, x1, y1
        _look, game, error = self.open_on(HudIo(kinds=["hud_prompt", "hud_prompt"], prompts=[column, column]), None)
        self.assertIsNone(error)
        self.assertEqual(game.taps, ["minimap"])
        for prompts in ([near, near], [near]):  # on the deciding frame (a prompt only ever shows in its column)
            with self.subTest(prompts=prompts):
                _look, game, error = self.open_on(HudIo(kinds=["hud_prompt", "hud_prompt"], prompts=prompts), None)
                self.assertIsInstance(error, Stop)
                self.assertEqual(game.taps, [])

    def test_the_first_frame_of_each_phase_is_judged_and_kept(self):
        # Review round 2, finding 9: a popup at the start, a wrong panel for one frame after the pillar.
        game = Game()
        game.queue = ["other"]
        _result, _rt, error = transport(game)
        self.assertIsInstance(error, Stop)
        self.assertEqual((game.taps, error.frames[0].where), ([], "other"))
        game = Game(zoom="max", view=(1394.5, 1010.4))
        original = game.action

        def wrong_panel_first(*args, **kwargs):
            done = original(*args, **kwargs)
            if game.taps[-1] == "pillar main":
                game.queue = ["wrong panel"]
            return done
        game.action = wrong_panel_first
        _result, rt, error = transport(game)
        self.assertIsInstance(error, Stop)
        self.assertEqual(game.taps, ["minimap", "pillar main"])
        self.assertEqual(error.frames[0].where, "panel")

    def test_the_frame_in_hand_and_the_opening_transitions_are_judged(self):
        # Route review round 3, finding 4: a HUD with 点击继续 in the tracker as transport()'s first frame, and an
        # explicit 点击继续 on the first transition after the minimap tap: both stop with that frame saved, before
        # the pillar or 传送.
        game = Game()
        game.queue = ["tracker prompt"]
        _result, _rt, error = transport(game)
        self.assertIsInstance(error, Stop)
        self.assertEqual((game.taps, error.frames[0].where), ([], "tracker prompt"))
        game = Game()
        original = game.action

        def prompt_after_the_minimap(*args, **kwargs):
            done = original(*args, **kwargs)
            if game.taps[-1] == "minimap":
                game.queue = ["loading prompt", "map"]
            return done
        game.action = prompt_after_the_minimap
        _result, _rt, error = transport(game)
        self.assertIsInstance(error, Stop)
        self.assertEqual((game.taps, error.frames[0].where), (["minimap"], "loading prompt"))
        game = Game()  # a plain loading frame on the way is still waited through
        original_plain = game.action

        def loading_after_the_minimap(*args, **kwargs):
            done = original_plain(*args, **kwargs)
            if game.taps[-1] == "minimap":
                game.queue = ["loading", "map"]
            return done
        game.action = loading_after_the_minimap
        _result, _rt, error = transport(game)
        self.assertIsNone(error)

    def test_arrival_refuses_what_the_walker_refuses(self):
        for sequence in (["loading", "tracker prompt", "hud"], ["loading", "loading prompt", "hud"]):
            with self.subTest(sequence=sequence):
                game = Game(after_teleport=sequence)
                _result, _rt, error = transport(game)
                self.assertIsInstance(error, Stop)
                self.assertEqual(game.taps[-1], "teleport")

    def test_the_exit_needs_a_hud_the_walker_would_start_on(self):
        for after in (["prompt", "hud"], ["tracker prompt", "hud"], ["other", "hud"]):
            with self.subTest(after=after):
                game = Game(where="map")
                game.after_back = after
                rt = scripted_rt(game)
                with patched(game), self.assertRaises(Stop) as caught:
                    teleporter(rt).leave()
                self.assertEqual(caught.exception.frames[0].where, after[0])

    def test_the_map_opening_tap_reads_no_start_burst(self):
        # adopted 12-07: the start burst and the glyph reference belong to the walk and the bell, not the tap
        game = Game()
        rt = scripted_rt(game)
        del rt.android_bar_glyph
        io = HudIo()
        with patched(game), patch("android.move.settle_start", side_effect=AssertionError("burst")):
            teleporter(rt, io=io).open_map()
        self.assertEqual(game.taps, ["minimap"])
        self.assertIsNone(getattr(rt, "android_bar_glyph", None))

    def test_without_a_glyph_reference_the_frame_in_hand_is_judged_by_structure_only(self):
        # Codex p7-float-u4-r1 finding 5: before the run has a glyph reference, the frame in hand stops on structure
        # (a stop screen, a blocking word) at once, but its quest name is read by open_map's start burst, not here
        game = Game()
        game.queue = ["prompt"]
        rt = scripted_rt(game)
        del rt.android_bar_glyph
        io = HudIo()
        with patched(game), self.assertRaises(Stop) as caught:
            teleporter(rt, io=io).transport(MAIN)
        self.assertEqual((caught.exception.frames[0].where, io.frames, game.taps), ("prompt", [], []))
        # adopted 12-07: a tap prompt in the tracker still stops the frame in hand; a name the walker would refuse
        # does not (the map flow ignores the bar's name)
        game = Game()
        game.queue = ["tracker prompt"]
        rt = scripted_rt(game)
        del rt.android_bar_glyph
        with patched(game), self.assertRaises(Stop):
            teleporter(rt, io=HudIo()).transport(MAIN)
        self.assertEqual(game.taps, [])
        result, _rt, error = transport(Game(), io=HudIo(regions=[("前往锈舌巷与阿轮商讨对策",)] * 40,
                                                         name_only=[False] * 40))
        self.assertIsNone(error, error)
        self.assertEqual(result, (MAIN["x"], MAIN["y"]))

    def test_a_transition_row_is_timed_from_its_first_frame_whatever_the_gaps(self):
        # Codex p7-float-u4-r1 finding 7: transition frames 3.2 s apart are still one row; any other frame ends it
        game = Game()
        rt = scripted_rt(game)
        tp = teleporter(rt)
        hidden = move.Verdict(move.TRANSITION, move.HUD_HIDDEN + "（duck）", ("登上鸣鸣列车",), ())
        clean = move.Verdict("hud", "", ("登上鸣鸣列车",), (), True)

        def look(at):
            return teleport.Look(at, HUD, Frame(view=None, zoom=None, where="hud"), lambda n, override=None: MISS, "hud")
        with patched(game):
            self.assertEqual(tp.hud_verdict(look(0.0), "测试", verdict=hidden), "wait")
            self.assertEqual(tp.hud_verdict(look(3.2), "测试", verdict=hidden), "wait")
            with self.assertRaises(Stop):
                tp.hud_verdict(look(6.4), "测试", verdict=hidden)
            tp._transition = None
            self.assertEqual(tp.hud_verdict(look(10.0), "测试", verdict=hidden), "wait")
            self.assertEqual(tp.hud_verdict(look(13.0), "测试", verdict=clean), "ok")
            self.assertEqual(tp.hud_verdict(look(14.0), "测试", verdict=hidden), "wait")  # a new row
            self.assertEqual(tp.hud_verdict(look(18.9), "测试", verdict=hidden), "wait")

    def test_the_tree_toast_on_arrival_is_waited_through(self):
        # 2026-12-10 01:55 (risk 496): the teleport to 无界枢纽 arrived under the 星忆晶树's toast and stopped on it
        game = Game()
        rt = scripted_rt(game)
        tp = teleporter(rt)
        notice = move.Verdict(move.NOTICE, move.NOTICE_REASON)
        clean = move.Verdict("hud", "", ("登上鸣鸣列车",), (), True)

        def look(at):
            return teleport.Look(at, HUD, Frame(view=None, zoom=None, where="hud"), lambda n, override=None: MISS, "hud")
        with patched(game):
            for bar in (True, False):
                tp._notice = None
                self.assertEqual(tp.hud_verdict(look(0.0), "测试", verdict=notice, bar=bar), "wait")
                self.assertEqual(tp.hud_verdict(look(39.0), "测试", verdict=notice, bar=bar), "wait")
                with self.assertRaisesRegex(Stop, "星忆晶树的通知"):
                    tp.hud_verdict(look(40.0), "测试", verdict=notice, bar=bar)
            tp._notice = None
            self.assertEqual(tp.hud_verdict(look(50.0), "测试", verdict=notice), "wait")
            self.assertEqual(tp.hud_verdict(look(60.0), "测试", verdict=clean), "ok")
            self.assertEqual(tp.hud_verdict(look(95.0), "测试", verdict=notice), "wait")  # a new row
        self.assertEqual(game.taps, [])

    def test_the_bell_s_own_reading_in_world_text_does_not_refuse_the_bell(self):
        # Codex p7-float-u4-r1 finding 6: 「Q」 over the bell icon (m2-fb10) reaches Verdict.world
        bell = (crystal_route.BELL_POINT, move.BELL_RADIUS_PX)

        def obs(*world):
            return move.Observation(None, "hud", 0.0, world=tuple(world))
        self.assertTrue(teleport.prompt_clear(obs(("Q", [598, 595, 30, 35])), *bell, contact="bell"))
        self.assertFalse(teleport.prompt_clear(obs(("好", [560, 560, 20, 20])), *bell, contact="bell"))
        self.assertFalse(teleport.prompt_clear(obs(("确定", [596, 600, 40, 24])), *bell, contact="bell"))

    def test_the_quest_pointer_on_the_minimap_rim_does_not_refuse_the_minimap_tap(self):
        # risk 502: 12-10 02:41, 「#」 [224,63,13,13] on the rim (79.4 px out, minimap.RADIUS 83.25)
        disc = teleport.minimap_disc()

        def obs(*world):
            return move.Observation(None, "hud", 0.0, world=tuple(world))
        self.assertTrue(teleport.prompt_clear(obs(("#", [224, 63, 13, 13])), *disc))
        # the same reading by another control refuses, even one whose rim it would lie on
        self.assertFalse(teleport.prompt_clear(obs(("#", [224, 63, 13, 13])), (230, 69), 30))
        self.assertFalse(teleport.prompt_clear(obs(("#", [224, 63, 13, 13])), (159, 104), 80))
        for text, box in (("##", [224, 63, 13, 13]), ("好", [224, 63, 13, 13]), ("#", [220, 60, 24, 13]),
                          ("#", [215, 75, 13, 13]), ("#", [236, 52, 13, 13]), ("#", [180, 90, 13, 13])):
            with self.subTest(text=text, box=box):  # other text, too large, inside the disc or off the rim band
                self.assertFalse(teleport.prompt_clear(obs((text, box)), *disc))
        self.assertFalse(teleport.prompt_clear(obs(("#", [224, 63, 13, 13]), ("确定", [230, 120, 40, 24])), *disc))

    def test_the_day_night_sun_does_not_refuse_the_minimap_tap(self):
        # 12-10 09:12 at the hub: 「O」 [50,157,19,21] on the day/night widget refused the minimap tap (walking lead 56)
        disc = teleport.minimap_disc()

        def obs(*world):
            return move.Observation(None, "hud", 0.0, world=tuple(world))
        self.assertTrue(teleport.prompt_clear(obs(("O", [50, 157, 19, 21])), *disc))
        self.assertFalse(teleport.prompt_clear(obs(("交互", [50, 157, 30, 21])), *disc))
        self.assertFalse(teleport.prompt_clear(obs(("O", [50, 157, 19, 21]), ("确定", [230, 120, 40, 24])), *disc))

    def test_a_marker_on_the_minimap_does_not_refuse_the_minimap_tap(self):
        # 12-10 09:22 at route 3's end: 「T」 [165,41,12,7] on the icon at the disc's top (walking lead 56)
        disc = teleport.minimap_disc()

        def obs(*world):
            return move.Observation(None, "hud", 0.0, world=tuple(world))
        self.assertTrue(teleport.prompt_clear(obs(("T", [165, 41, 12, 7])), *disc))
        self.assertTrue(teleport.prompt_clear(obs(("A1", [150, 100, 16, 14])), *disc))
        for text, box in (("交", [165, 41, 12, 7]), ("T!", [165, 41, 12, 7]), ("TTT", [165, 41, 12, 7]),
                          ("T", [165, 41, 24, 7]), ("T", [165, 41, 12, 24]), ("T", [165, 20, 12, 7]),
                          ("T", [228, 80, 12, 7]), ("#", [180, 90, 13, 13])):
            with self.subTest(text=text, box=box):  # CJK, punctuation, too long or large, crossing the inset rim
                self.assertFalse(teleport.prompt_clear(obs((text, box)), *disc))
        self.assertFalse(teleport.prompt_clear(obs(("T", [165, 41, 12, 7])), (171, 45), 20))  # another control
        self.assertFalse(teleport.prompt_clear(obs(("T", [165, 41, 12, 7]), ("确定", [230, 120, 40, 24])), *disc))

    def test_risk_547_the_widget_s_glyph_and_the_minimap_s_drawing_do_not_refuse_the_minimap_tap(self):
        # 12-10 20:02:53 the sun read 「à」 [46,154,24,26]; 「中」 [152,46,26,24] (07:33, 07:34) and 「X」 [114,58,38,38]
        # (17:28, 17:31) were the minimap's own drawing: each refused the tap (the boxes from the refusals' logs)
        import numpy as np
        import cv2
        from android import minimap
        disc = teleport.minimap_disc()
        chevron = np.zeros((720, 1280, 3), np.uint8)
        cv2.circle(chevron, (round(minimap.CENTER[0]), round(minimap.CENTER[1])), 5, (255, 255, 0), -1)  # cyan
        self.assertTrue(minimap.chevron_at_pivot(chevron))

        def obs(*world, frame=chevron):
            return move.Observation(frame, "hud", 0.0, world=tuple(world))
        sun, middle, cross = ("à", [46, 154, 24, 26]), ("中", [152, 46, 26, 24]), ("X", [114, 58, 38, 38])
        for world in (sun, middle, cross):
            with self.subTest(world=world):
                self.assertTrue(teleport.prompt_clear(obs(world), *disc))
        self.assertEqual(teleport.prompt_left_out(obs(sun, middle, cross), *disc),
                         [("daynight", (46, 154, 70, 180), "à"), ("minimap_drawing", (152, 46, 178, 70), "中"),
                          ("minimap_drawing", (114, 58, 152, 96), "X")])
        # (a) one character of any script wholly inside the widget's box (36,144-84,192), no chevron needed
        self.assertTrue(teleport.prompt_clear(obs(("交", [46, 154, 24, 26]), frame=None), *disc))
        self.assertTrue(teleport.prompt_clear(obs(("à", [36, 144, 48, 48]), frame=None), *disc))
        for world in (("à交", [46, 154, 24, 26]), ("交互", [46, 154, 30, 26]), ("à", [46, 154, 39, 26]),
                      ("à", [35, 154, 24, 26]), ("à", [46, 143, 24, 26]), ("à", [46, 154, 24, 39])):
            with self.subTest(world=world):  # two characters (not ICON_LATIN), or partly outside the box
                self.assertFalse(teleport.prompt_clear(obs(world, frame=None), *disc))
        self.assertTrue(teleport.prompt_clear(obs(("Oo", [46, 154, 24, 26]), frame=None), *disc))  # ICON_LATIN stays
        # (b) at most two characters wholly inside the circle less the inset, with the chevron at the pivot
        self.assertTrue(teleport.prompt_clear(obs(("中心", [140, 90, 30, 20])), *disc))
        for world, frame in ((middle, None), (cross, None), (("中心", [140, 90, 30, 20]), None),
                             (("中心区", [140, 90, 40, 20]), chevron), (("中", [152, 26, 26, 24]), chevron),
                             (("X", [80, 58, 38, 38]), chevron), (("中", [205, 130, 26, 24]), chevron)):
            with self.subTest(world=world, chevron=frame is not None):  # no chevron, three characters, crossing the rim
                self.assertFalse(teleport.prompt_clear(obs(world, frame=frame), *disc))
        # the inset: a corner exactly RADIUS - INSET from the centre is inside, one pixel further is not
        cx, cy = minimap.CENTER
        edge = minimap.RADIUS - teleport.MINIMAP_DRAWING_INSET
        self.assertTrue(teleport.minimap_drawing((cx, cy - edge, cx, cy - edge + 5), "中", *disc, chevron))
        self.assertFalse(teleport.minimap_drawing((cx, cy - edge - 1, cx, cy - edge + 5), "中", *disc, chevron))
        # both rules for the minimap tap alone; another prompt still refuses
        for world in (sun, middle, cross):
            with self.subTest(other_control=world):
                self.assertFalse(teleport.prompt_clear(obs(world), (150, 120), 120))
        self.assertFalse(teleport.prompt_clear(obs(sun, middle, ("确定", [230, 120, 40, 24])), *disc))

    def test_proposal_the_map_flow_ignores_the_bar_the_bell_does_not(self):
        # adopted 12-07: the record, the linkage, the name-only acceptance and the ledger gate joystick gestures and
        # the bell only: nothing tracked, another name than the record's, a near far bar: the tap and the teleport
        # still go; the bell's pair (clean_hud with the bar) refuses nothing tracked in plain words
        for regions, distances in (([()] * 40, None), ([("前往锈舌巷与阿轮商讨对策",)] * 40, None),
                                   ([("前往银岸沙滩了解大喵的神秘计划", "#")] * 40, [150] * 40)):
            with self.subTest(regions=regions[0]):
                game = Game()
                with patch.object(teleport, "_recorded", return_value=("寻找唱诗蓝龙", 9075)):
                    result, _rt, error = transport(game, io=HudIo(regions=regions, distances=distances))
                self.assertIsNone(error, error)
                self.assertIn("teleport", game.taps)
        game = Game()
        rt = scripted_rt(game)
        with patched(game), self.assertRaises(Stop) as caught:
            teleporter(rt, io=HudIo(regions=[()] * 80)).clean_hud("按铃", "starsea", (crystal_route.BELL_POINT, 30),
                                                                  contact="bell")
        self.assertIn(move.NO_QUEST_TRACKED, str(caught.exception))
        self.assertEqual(game.taps, [])

    def test_the_map_flow_waits_ignore_a_bar_the_walker_refuses(self):
        # adopted 12-07: the frame in hand, the landing and the frame after leaving the map are judged without the
        # bar's name (hud_verdict bar=False); the same frame refuses the walker's first-frame rule
        self.assertEqual(move.first_frame_rule(stub_obs := move.Observation(None, "hud", 0.0, regions=("交谈",),
                                                                           name_only=True), READER, "starsea")[0],
                         "stop")
        self.assertEqual(move.map_input_rule(stub_obs, READER)[0], "ok")
        self.assertEqual(move.map_input_rule(stub_obs, SimpleNamespace(present=lambda frame: False))[0], "stop")
        game = Game()
        game.queue = ["short"]  # the frame in hand
        result, _rt, error = transport(game)
        self.assertIsNone(error, error)
        game = Game(after_teleport=("loading", "short"))  # the landing
        result, _rt, error = transport(game)
        self.assertIsNone(error, error)
        game = Game(where="map")
        game.after_back = ["short"]  # after leaving the map
        rt = scripted_rt(game)
        with patched(game):
            look = teleporter(rt).leave()
        self.assertEqual(look.frame.where, "short")

    def test_the_arrival_wait_ignores_the_bar_and_still_stops_on_structure(self):
        # adopted 12-07: hud_verdict for the map flow (bar=False): a far bar under 200 m, kept by the ledger, does not
        # stop the arrival; a frame that is not the HUD still does
        game = Game()
        rt = scripted_rt(game)
        rt.android_quest_bar = ("前往银岸沙滩了解大喵的神秘计划", 8944)
        tp = teleporter(rt)
        near = move.Verdict("hud", "", ("前往银岸沙滩了解大喵的神秘计划", "#"), (), False, quest_distance=150)

        def look():
            return teleport.Look(0.0, HUD, Frame(view=None, zoom=None, where="hud"), lambda n, override=None: MISS, "hud")
        with patched(game):
            self.assertEqual(tp.hud_verdict(look(), "测试", bar=False, verdict=near), "ok")
            with self.assertRaises(Stop):
                tp.hud_verdict(look(), "测试", verdict=near)  # the walker's view (bar=True) refuses it
            with self.assertRaises(Stop):
                tp.hud_verdict(look(), "测试", bar=False, verdict=move.Verdict("other", "弹窗"))

    def test_a_transition_after_the_map_is_waited_through_then_stops(self):
        # the 2026-12-07 rule: a HUD frame not fully exposed (the duck fading in after the map) is never decided on;
        # waited through up to move.HUD_WAIT_S in a row (it replaces the text-class re-captures of 12-06)
        game = Game(where="map")
        game.after_back = ["transition", "transition", "hud"]
        rt = scripted_rt(game)
        with patched(game):
            look = teleporter(rt).leave()
        self.assertEqual((look.frame.where, game.taps, rt.diagnostic.call_count), ("hud", ["back"], 0))
        game = Game(where="map")
        game.after_back = ["transition"] * 80
        rt = scripted_rt(game)
        with patched(game), self.assertRaises(Stop) as caught:
            teleporter(rt).leave()
        self.assertIn("没有完整露出", str(caught.exception))
        self.assertEqual(game.taps, ["back"])

    def test_the_card_needs_two_agreeing_frames_and_stops_when_unreadable(self):
        for card, kind in ((NOT_RUNG, "not_rung"), (("1/3", "5/30", "9/100"), "rung")):
            with self.subTest(card=card):
                game = Game(where="map", card=card)
                rt = scripted_rt(game)
                with patched(game):
                    self.assertEqual(teleporter(rt).card().kind, kind)
        game = Game(where="map", card=("12/30",))
        rt = scripted_rt(game)
        with patched(game), self.assertRaises(Stop):
            teleporter(rt).card()
        self.assertEqual(game.taps, [])
        # unknown_ok (crystal_scan's read after a drag, lead 42): the unreadable card comes back as "unknown"
        game = Game(where="map", card=("12/30",))
        rt = scripted_rt(game)
        with patched(game):
            self.assertEqual(teleporter(rt).card(unknown_ok=True).kind, "unknown")
        self.assertEqual(game.taps, [])

    def test_an_unknown_card_frame_is_read_again_up_to_three_times(self):
        # risk 540: 12-10 16:46, one unknown frame among good ones ended route=3; now only three unknowns end the read
        rung, unknown = Card("rung", 30, ((3, 3), (30, 30), (100, 100))), Card("unknown")
        for sequence, expected, reads in (([rung, unknown, rung], "rung", 3),
                                          ([unknown, unknown, rung, rung], "rung", 4),
                                          ([rung, unknown, unknown, rung], "rung", 4),
                                          ([unknown, unknown, unknown, rung, rung], None, 3),
                                          ([rung, unknown, unknown, unknown, rung], None, 4)):
            with self.subTest(sequence=[c.kind for c in sequence]):
                game = Game(where="map")
                rt = scripted_rt(game)
                with patched(game), patch.object(teleport, "card_state", side_effect=sequence) as state:
                    if expected is None:
                        with self.assertRaises(Stop) as caught:
                            teleporter(rt).card()
                        self.assertIn("读不出地图卡片", str(caught.exception))
                    else:
                        self.assertEqual(teleporter(rt).card().kind, expected)
                self.assertEqual(state.call_count, reads)
                self.assertEqual(game.taps, [])
                unknowns = sum(card.kind == "unknown" for card in sequence[:reads])
                rereads = [c for c in rt.pause.call_args_list if c.args and c.args[0] == teleport.CARD_REREAD_S]
                self.assertEqual(len(rereads), min(unknowns, teleport.CARD_UNKNOWN_READS - 1))
        game = Game(where="map")
        rt = scripted_rt(game)
        with patched(game), patch.object(teleport, "card_state", side_effect=[unknown] * 3) as state:
            self.assertEqual(teleporter(rt).card(unknown_ok=True).kind, "unknown")  # crystal_scan's read after a drag
        self.assertEqual(state.call_count, 3)
        game = Game(where="map")
        rt = scripted_rt(game)
        flip = [rung, unknown, Card("not_rung")]
        with patched(game), patch.object(teleport, "card_state", side_effect=flip), self.assertRaises(Stop) as caught:
            teleporter(rt).card()
        self.assertIn("前后读得不一样", str(caught.exception))  # a flip across an unknown still stops

    def test_a_slow_unknown_read_does_not_use_up_the_positive_wait(self):
        rung, unknown = Card("rung", 30, ((3, 3), (30, 30), (100, 100))), Card("unknown")
        game = Game(where="map")
        rt = scripted_rt(game)
        other = Card("rung", 29, ((3, 3), (30, 29), (100, 100)))  # the counter changing between two readings
        # on this fake clock the two unknown reads alone would carry the third reading past CARD_WAIT
        with patched(game, step=.3), \
                patch.object(teleport, "card_state", side_effect=[rung, unknown, unknown, other, other]):
            self.assertEqual(teleporter(rt).card(), other)

    def test_the_card_day_comes_from_its_own_captures(self):
        # Route review round 3, finding 6: the day is bound to the card's captures, not to when it is used; a pair
        # straddling the 04:00 reset stops.
        import datetime as dt
        from account_state import game_day
        utc = dt.timezone.utc
        before_reset = dt.datetime(2026, 11, 26, 19, 49, tzinfo=utc)  # 03:49 UTC+8 on the 27th: still the 26th
        after_reset = dt.datetime(2026, 11, 26, 20, 11, tzinfo=utc)  # 04:11: the 27th
        game = Game(where="map")
        rt = scripted_rt(game)
        tp = teleporter(rt)
        tp.now = iter([before_reset] * 4).__next__
        with patched(game):
            self.assertEqual(tp.card().kind, "not_rung")
        self.assertEqual(tp.card_day, game_day(before_reset))
        tp = teleporter(rt)
        tp.now = iter([before_reset, before_reset, after_reset, after_reset]).__next__  # paused after the 1st capture
        with patched(game), self.assertRaises(Stop) as caught:
            tp.card()
        self.assertIn("4 点重置", str(caught.exception))
        self.assertIsNone(tp.card_day)

    def test_leaving_the_map_ends_on_a_confirmed_hud(self):
        game = Game(where="map")
        rt = scripted_rt(game)
        with patched(game):
            self.assertIsNotNone(teleporter(rt).leave())
        self.assertEqual(game.taps, ["back"])

    def test_the_exit_is_guarded_by_map_words(self):
        # Review round 1, finding 6: a map word inside the back arrow's margin refuses the exit tap.
        game = Game(where="map", back_word=True)
        rt = scripted_rt(game)
        with patched(game), self.assertRaises(pages.GuardRefusal):
            teleporter(rt).leave()
        self.assertEqual(game.taps, [])



class DarkFadeTests(unittest.TestCase):
    """The arrival's fade frame of 12-14 15:56 (gray mean 20.7, 99th percentile 29, brightest 35), later in the fade
    than 12-11's (11.3 / 16 / 17): dark by DARK_MEAN 30, DARK_P99 40 and DARK_MAX 64 (the orchestrator 12-14 16:25)."""

    @staticmethod
    def fade(base=21, top=30):
        frame = np.full((720, 1280, 3), base, np.uint8)
        frame[::8, ::6] = top  # about 2 % of the frame at its 99th percentile
        frame[100, 100] = 35  # its brightest pixel
        return frame

    def test_the_later_fade_frame_is_dark(self):
        frame = self.fade()
        gray = frame[:, :, 0]
        self.assertEqual((round(float(gray.mean())), float(np.percentile(gray, 99)), int(gray.max())), (21, 30.0, 35))
        self.assertTrue(teleport.dark_frame(frame))

    def test_one_bright_region_on_a_dark_frame_is_not_dark(self):
        text = self.fade()
        text[330:342, 600:680] = 220  # a dialog's line of text on a dimmed screen: 0.1 % of the frame, p99 unmoved
        self.assertLess(float(np.percentile(text[:, :, 0], 99)), teleport.DARK_P99)
        self.assertFalse(teleport.dark_frame(text))
        for brightest, dark in ((63, True), (64, False)):  # the max bound (strict)
            frame = self.fade()
            frame[200, 200] = brightest
            self.assertEqual(teleport.dark_frame(frame), dark, brightest)
        button = self.fade(base=22)
        button[330:360, 600:700] = (255, 0, 0)  # a saturated blue button: gray about 29, its blue channel 255
        self.assertLess(int(cv2.cvtColor(button, cv2.COLOR_BGR2GRAY).max()), 64)
        self.assertFalse(teleport.dark_frame(button))

    def test_a_mean_of_30_is_not_dark(self):
        self.assertTrue(teleport.dark_frame(self.fade(base=29, top=30)))
        self.assertFalse(teleport.dark_frame(self.fade(base=30, top=30)))


if __name__ == "__main__":
    unittest.main()
