"""Android big-map teleport and the 星海 crystal route entry offline (agent/android/teleport.py, crystal_route.py): the
map's recognition: the localisation, terrain and zoom readings on crops of real map frames, the loading screen, the
arrival banner, the minimap confirmation, the zoom-out, the card's chevron template and the real MaaFramework nodes
and OCR on composed frames.
python/python.exe -B scripts/test_android_teleport_map.py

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

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))  # Windows CI's maa package has no bin of its own
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np  # noqa: E402
from android import actions, move, pages, teleport  # noqa: E402
from android.teleport import Pose, Stop  # noqa: E402
from android_test_support.teleport import (FakeWorld, Game, HUB, HudIo, MAIN, MISS, READER, hit, patched,  # noqa: E402
                                           rows, scripted_rt, teleporter, transport)
from android_test_support.teleport_fixtures import (  # noqa: E402,F401  (setUpModule: the module fixture)
    setUpModule, WORLD)


FIXTURES = ROOT / "scripts/fixtures/android"


COMPOSE = r'''
import cv2
import numpy as np

PLACES = {"map_title.png": (0, 0), "map_card_xinghai.jpg": (985, 75), "map_card_region.jpg": (985, 75),
          "map_zoom_default.jpg": (20, 640), "map_zoom_max.jpg": (20, 640), "map_terrain_max.jpg": (250, 110),
          "map_terrain_max_30.jpg": (250, 110), "map_terrain_hub_30.jpg": (250, 110), "map_terrain_edge_30.jpg": (250, 110),
          "map_terrain_min_30.jpg": (250, 110),
          "map_menu_expanded.jpg": (800, 0), "map_menu_collapsed.jpg": (800, 0), "map_panel.jpg": (100, 466),
          "hud_bell_purple.png": (576, 572), "hud_bell_waves.png": (576, 572)}
FRAMES = {
    "xinghai default": ("map_terrain_max.jpg", "map_title.png", "map_card_xinghai.jpg", "map_zoom_default.jpg"),
    "xinghai max": ("map_terrain_max.jpg", "map_title.png", "map_card_xinghai.jpg", "map_zoom_max.jpg"),
    "region": ("map_terrain_max.jpg", "map_title.png", "map_card_region.jpg", "map_zoom_default.jpg"),
    "menu expanded": ("map_terrain_max.jpg", "map_title.png", "map_menu_expanded.jpg", "map_zoom_default.jpg"),
    "menu collapsed": ("map_terrain_max.jpg", "map_title.png", "map_menu_collapsed.jpg", "map_zoom_default.jpg"),
    "panel": ("map_terrain_max.jpg", "map_title.png", "map_card_xinghai.jpg", "map_panel.jpg"),
    "bell purple": ("hud_bell_purple.png",),
    "bell waves": ("hud_bell_waves.png",),
}


def compose(fixtures, names, background=(78, 58, 66)):
    frame = np.zeros((720, 1280, 3), np.uint8)
    frame[:] = background
    for name in names:
        image = cv2.imread(str(fixtures / name))
        x, y = PLACES[name]
        frame[y:y + image.shape[0], x:x + image.shape[1]] = image
    return frame
'''


exec(COMPOSE)


def card_of(*texts):
    return teleport.card_state(lambda node, override=None: rows(*[(t, [1030, 130 + 30 * i, 120, 24])
                                                                  for i, t in enumerate(texts)])
                               if node == teleport.CARD_TEXT and texts else MISS)


class MapInputAgeTests(unittest.TestCase):
    def test_the_map_inputs_age_limit_is_the_tap_bound_itself(self):
        # orchestrator 2026-12-05 22:58 (risk 285): the map's taps use CONFIRM_DEADLINE_S, not a number of their own;
        # the walker's gesture age stays its own 1.6 s
        from android import actions, move
        self.assertIs(teleport.MAP_INPUT_AGE_S, actions.CONFIRM_DEADLINE_S)
        self.assertEqual(teleport.MAP_INPUT_AGE_S, 1.8)
        self.assertEqual(move.MAX_DECISION_AGE_S, 1.6)


SURVEY_2X_SCALE = 0.4655  # the max zoom where the survey crops were taken (2.x); 3.0's is the same (MAX_ZOOM_SCALE)


class LookTests(unittest.TestCase):
    """The pure checks, on the real crop and on scripted OCR rows."""

    def test_the_max_zoom_crop_is_located_on_the_world_map(self):
        frame = compose(FIXTURES, FRAMES["xinghai max"])
        pose = WORLD.locate(frame, SURVEY_2X_SCALE)
        self.assertTrue(pose.trusted, pose)
        self.assertLess(abs(pose.x - 1394.5) + abs(pose.y - 1010.4), 1.0)
        self.assertEqual([round(v) for v in pose.to_screen(MAIN["x"], MAIN["y"])], [724, 332])
        # the icon the survey tapped at (724,322): its centre (725,321), 1.8 px from where it should be
        self.assertLess(np.hypot(*(np.subtract(teleport.pillar_expected(pose, MAIN["x"], MAIN["y"]), (725, 321)))), 3)
        self.assertFalse(WORLD.locate(frame, 0.676).trusted)  # the default zoom's scale on a max-zoom frame
        self.assertFalse(WORLD.locate(np.full((720, 1280, 3), 90, np.uint8)).trusted)  # no terrain

    def test_a_real_3_0_view_is_located_with_the_masked_match(self):
        # 2026-12-05 22:45, 星海 by 无界枢纽 at the maximum zoom (the locate area only: terrain and the hub's label); the
        # hub's pillar was tapped at (348, 341) on the same view
        frame = compose(FIXTURES, ("map_terrain_max_30.jpg",))
        pose = WORLD.locate(frame)
        self.assertGreaterEqual(pose.score, 0.88)
        self.assertLess(abs(pose.x - 970.5) + abs(pose.y - 1028.4), 6)
        self.assertTrue(pose.trusted)
        self.assertGreater(pose.score - pose.second, 0.15)
        hub = pose.to_screen(HUB["x"], HUB["y"])
        self.assertLess(abs(hub[0] - 348) + abs(hub[1] - 341), 20)
        # in a window around a prediction: the view found where it is; a prediction 150 px off finds nothing
        radius = teleport.DRAG_TOLERANCE * teleport.MAX_ZOOM_SCALE
        near = WORLD.locate_near(frame, Pose(pose.x + 5, pose.y - 3, .9, .8), radius)
        self.assertGreaterEqual(near.score, 0.88)
        self.assertLess(abs(near.x - pose.x) + abs(near.y - pose.y), 2)
        self.assertLess(WORLD.locate_near(frame, Pose(pose.x + 150, pose.y, .9, .8), radius).score, 0.3)
        self.assertEqual(WORLD.locate_near(frame, Pose(5.0, 5.0, .9, .8), radius).score, -1.0)  # off the terrain box

    def test_the_view_opened_on_the_character_by_the_maps_edge_is_located(self):
        # 2026-12-05 23:4x: the map opened on 星海 from 无界枢纽, centred on the character by the map's western edge
        # (a third of the view off the map); unmasked, the best match fell elsewhere at 0.64
        frame = compose(FIXTURES, ("map_terrain_hub_30.jpg",))
        pose = WORLD.locate(frame)
        self.assertTrue(pose.trusted, pose)
        self.assertLess(abs(pose.x - 835.5) + abs(pose.y - 1018.4), 6)
        hub = pose.to_screen(HUB["x"], HUB["y"])
        self.assertLess(abs(hub[0] - 640) + abs(hub[1] - 360), 12)  # the character stands at the hub

    def test_a_view_by_the_maps_edge_is_located_with_the_edge_cover(self):
        # 2026-12-10 01:37 (risk 495): the map opened centred on the character north of 无界枢纽, (830.9, 936.0) by the
        # minimap; under half of the locate area lies on the world map's terrain, so LOCATE_COVER leaves the true pose
        # out (the best elsewhere at 0.427, the runner-up 0.406). The edge pass finds it.
        frame = compose(FIXTURES, ("map_terrain_edge_30.jpg",))
        pose = WORLD.locate(frame)
        self.assertTrue(pose.edge and pose.trusted, pose)
        self.assertLess(abs(pose.x - 830.9) + abs(pose.y - 936.0), 4)
        hub = pose.to_screen(HUB["x"], HUB["y"])
        self.assertLess(abs(hub[0] - 646) + abs(hub[1] - 536), 12)
        self.assertEqual(pose.log()["edge"], True)
        with patch("android.map_geometry.EDGE_COVER", teleport.LOCATE_COVER):  # no edge pass: the old failure
            self.assertFalse(WORLD.locate(frame).trusted)
        # followed with its own cover: the same frame in a window around it, the edge floor
        near = WORLD.locate_near(frame, pose, teleport.DRAG_TOLERANCE * pose.scale)
        self.assertTrue(near.edge)
        self.assertLess(abs(near.x - pose.x) + abs(near.y - pose.y), 2)
        self.assertGreaterEqual(near.score, teleport.EDGE_PRIOR_MIN)
        self.assertLess(WORLD.locate_near(frame, replace(pose, edge=False), 18.6).score, teleport.LOCATE_PRIOR_MIN)
        self.assertTrue(teleport.agrees(near, pose))
        self.assertFalse(teleport.agrees(replace(near, edge=False), replace(pose, edge=False)))
        self.assertIsNotNone(teleport.Teleport(Mock(), WORLD).view_of(frame, pose))  # the drag's same-view check
        self.assertIsNone(teleport.Teleport(Mock(), WORLD).view_of(frame, replace(pose, edge=False)))
        # a drag plan with both ends on blank terrain (the world map's no-data area is never blank)
        plan = teleport.plan_drag(WORLD.residual(frame, pose), hub)
        self.assertIsNotNone(plan)

    def test_the_lowest_zoom_level_is_located_at_its_scale_and_followed_by_the_western_edge(self):
        # walking lead 50, 12-10 02:46 (scan=zoom): the lowest level (zoom bar to x 148) at the hub; the map's western
        # edge holds the view at (875.8, 1018.0). At 03:00 locate_near scored -1 there (its window passed the terrain
        # box's 340 px pad) and the scan's drag was refused; the pad is 480 now.
        from android import crystal_markers as cm
        frame = compose(FIXTURES, ("map_terrain_min_30.jpg",))
        pose = WORLD.locate(frame, cm.SCAN_SCALE)
        self.assertTrue(pose.trusted, pose)
        self.assertLess(abs(pose.x - 875.8) + abs(pose.y - 1018.0), 4)
        self.assertGreater(pose.score, WORLD.locate(frame, teleport.MAX_ZOOM_SCALE).score)
        near = WORLD.locate_near(frame, pose, teleport.DRAG_TOLERANCE * pose.scale)
        self.assertGreaterEqual(near.score, pose.prior_min)
        self.assertIsNotNone(teleport.Teleport(Mock(), WORLD).view_of(frame, pose))

    def test_an_edge_pose_needs_its_own_floors_and_the_place_left_out(self):
        edge = Pose(0, 0, 0.6, 0.4, edge=True)
        self.assertTrue(edge.trusted)
        self.assertFalse(replace(edge, score=0.57, second=0.3).trusted)  # under EDGE_MIN
        self.assertFalse(replace(edge, second=0.43).trusted)  # lead under EDGE_MARGIN
        self.assertFalse(replace(edge, edge=False).trusted)
        self.assertEqual((edge.cover, edge.prior_min), (teleport.EDGE_COVER, teleport.EDGE_PRIOR_MIN))
        self.assertEqual((replace(edge, edge=False).cover, replace(edge, edge=False).prior_min),
                         (teleport.LOCATE_COVER, teleport.LOCATE_PRIOR_MIN))
        # a fully covered view is never taken by the edge floors: the view by the hub out at sea (0.917 / 0.743)
        # with LOCATE_MIN raised over its score is refused, not passed as an edge pose (the view opened on the
        # character at the hub, a third off the map, sits at LOCATE_COVER: its edge best lies 1 px into the place
        # left out and is an edge pose)
        frame = compose(FIXTURES, ("map_terrain_max_30.jpg",))
        with patch("android.map_geometry.LOCATE_MIN", 0.95):
            pose = WORLD.locate(frame)
            self.assertFalse(pose.trusted or pose.edge, pose)

    def test_the_off_map_area_does_not_count(self):
        # the masked match: a patch half over the map's no-data area scores on its terrain half only
        frame = compose(FIXTURES, ("map_terrain_max_30.jpg",))
        pose = WORLD.locate(frame)
        rates = teleport.WorldMap._masked_rates(np.full((40, 40), 100, np.float32), np.ones((40, 40), np.float32),
                                                np.full((40, 40), 1e4, np.float32), np.full((10, 10), 5, np.float32))
        self.assertTrue((rates == -1).all())  # nothing varies: no match
        self.assertTrue(pose.trusted)

    def test_blank_terrain_and_the_drag(self):
        frame = compose(FIXTURES, FRAMES["xinghai max"])
        pose = WORLD.locate(frame, SURVEY_2X_SCALE)
        residual = WORLD.residual(frame, pose)
        self.assertTrue(teleport.blank_at(residual, (350, 400)))  # open sea
        for point in ((725, 321), (850, 506), (230, 400), (1000, 300)):  # pillar, label, outside the zone
            self.assertFalse(teleport.blank_at(residual, point), point)
        plan = teleport.plan_drag(residual, pose.to_screen(HUB["x"], HUB["y"]))
        self.assertEqual(plan, ((320, 320), (880, 282)))
        self.assertTrue(all(teleport.blank_at(residual, p) for p in plan))
        self.assertIsNone(teleport.plan_drag(np.full((720, 1280), 255, np.float32), (100, 300)))
        begin, end = teleport.plan_drag(np.zeros((720, 1280), np.float32), (-2000, 300))
        self.assertLessEqual(end[0] - begin[0], teleport.DRAG_MAX[0])

    def test_zoom_bar(self):
        for name, level in (("xinghai default", "below"), ("xinghai max", "max"), ("panel", None)):
            with self.subTest(frame=name):
                self.assertEqual(teleport.zoom_state(compose(FIXTURES, FRAMES[name])), level)

    def test_the_card_needs_a_whole_known_message(self):
        # Review round 1, finding 1: only the whole observed message (whitespace/punctuation aside) or the whole
        # counter set is a state; contradictory, partial or unfamiliar text is unknown.
        self.assertEqual(card_of("今日尚未进行召唤摇铃", "快前往流转之枢吧").kind, "not_rung")
        self.assertEqual(card_of("今日尚未进行 召唤摇铃。", "快前往流转之枢吧！").kind, "not_rung")
        rung = card_of("1/3", "12/30", "40/100")
        self.assertEqual((rung.kind, rung.crystals), ("rung", 12))
        self.assertEqual(card_of("12 / 30", "0/3", "100/100").crystals, 12)
        for texts in ((), ("昨日尚未摇铃，今日已进行召唤摇铃",), ("尚未解锁摇铃",), ("今日尚未进行召唤摇铃",),
                      ("今日尚未进行召唤摇铃", "快前往流转之枢吧", "1/3"), ("快前往流转之枢吧", "今日尚未进行召唤摇铃"),
                      ("今日已进行召唤摇铃",), ("7/8", "6/31"), ("12/30", "1/3"), ("1/3", "12/30", "40/100", "您"),
                      ("1/3", "718", "40/100"), ("1/3", "40/30", "40/100"), ("1/3", "12/30", "12/30")):
            with self.subTest(texts=texts):
                self.assertEqual(card_of(*texts).kind, "unknown")
        self.assertEqual(teleport.card_state(lambda node, override=None: None).kind, "unknown")

    def test_the_rung_card_on_3_0(self):
        # 12-06 18:57, after the day's bell: the three counters, a tree-status row and the 星之魄 icon read as 「资」
        def card(*rows_):
            return teleport.card_state(lambda node, override=None: rows(*rows_) if node == teleport.CARD_TEXT else MISS)
        seen = (("资", [1030, 132, 32, 29]), ("0/3", [1094, 130, 46, 31]), ("0/30", [1088, 182, 58, 28]),
                ("0/100", [1083, 223, 68, 28]), ("星忆晶树寻回中", [1037, 257, 147, 27]))
        rung = card(*seen)
        self.assertEqual((rung.kind, rung.crystals, rung.counters), ("rung", 0, ((3, 0), (30, 0), (100, 0))))
        self.assertEqual(card(*seen[1:4]).kind, "rung")
        live = (("s", [992, 250, 41, 40]), ("養", [1024, 126, 42, 40]), ("米", [1029, 185, 29, 25]),
                ("星忆晶树寻回中", [1040, 259, 142, 26]), ("0/100", [1084, 225, 66, 28]), ("0/30", [1090, 185, 54, 26]),
                ("0/3", [1096, 133, 42, 28]))  # 19:08, the same card on lossless captures
        self.assertEqual(card(*live).kind, "rung")
        self.assertEqual(card(*live, ("s", [970, 250, 41, 40])).kind, "unknown")  # left of the icon column
        for name, rows_ in {
            "two status rows": (*seen, ("星忆晶树寻回中", [1037, 285, 147, 10])),
            "another status": (*seen[:4], ("星忆晶树可收获", [1037, 257, 147, 27])),
            "a character outside the icon column": (*seen, ("资", [1150, 200, 20, 20])),
            "a counter missing": (seen[0], seen[1], seen[2], seen[4]),
        }.items():
            with self.subTest(name):
                self.assertEqual(card(*rows_).kind, "unknown")
        # the not-rung message is judged on the card's upper part (text below, the map's, as before not read)
        message = (("今日尚未进行召唤摇铃", [1023, 137, 176, 20]), ("快前往流转之枢吧", [1038, 162, 146, 23]))
        self.assertEqual(card(*message).kind, "not_rung")
        self.assertEqual(card(*message, ("繁星之滨", [1100, 250, 80, 20])).kind, "not_rung")
        self.assertEqual(card(*message, ("1/3", [1094, 185, 46, 20])).kind, "unknown")

    def test_the_stray_digits_above_the_soul_counter_are_the_icon(self):
        # risk 540: the five card frames of 12-10 as read (lead 67's re-run); 16:46:08 alone had the stray 「10」
        def card(*rows_):
            return teleport.card_state(lambda node, override=None: rows(*rows_) if node == teleport.CARD_TEXT else MISS)
        full = ((3, 3), (30, 30), (100, 100))
        stray = (("3/3", [1025, 127, 117, 38]), ("星忆晶树寻回中", [1036, 257, 148, 27]), ("100/100", [1069, 223, 97, 28]),
                 ("30/30", [1080, 183, 72, 27]), ("10", [1094, 120, 24, 16]))
        good = ((("米", [1030, 185, 28, 25]), ("D", [1034, 223, 21, 25]), ("星忆晶树寻回中", [1039, 258, 144, 26]),
                 ("100/100", [1069, 224, 96, 28]), ("30/30", [1083, 183, 69, 28]), ("3/3", [1096, 131, 44, 31])),
                (("星忆晶树寻回中", [1039, 258, 144, 26]), ("100/100", [1069, 224, 96, 27]), ("30/30", [1083, 182, 69, 27]),
                 ("3/3", [1097, 132, 42, 28])),
                (("5", [992, 256, 37, 28]), ("星忆晶树寻回中", [1039, 258, 144, 26]), ("100/100", [1067, 224, 99, 27]),
                 ("30/30", [1082, 185, 69, 24]), ("3/3", [1091, 131, 49, 30])))
        for frame in (stray, *good):
            with self.subTest(frame=frame[-1]):
                found = card(*frame)
                self.assertEqual((found.kind, found.crystals, found.counters), ("rung", 30, full))
        soul = stray[0]
        for name, extra in {
            "below the soul row": ("10", [1094, 150, 24, 16]),
            "three digits": ("100", [1094, 120, 28, 16]),
            "left of the count column": ("10", [1040, 120, 24, 16]),
            "right of the count column": ("10", [1150, 120, 24, 16]),
            "too high a box": ("10", [1094, 100, 24, 34]),
            "too wide a box": ("10", [1094, 120, 40, 16]),
            "not digits": ("1O", [1094, 120, 24, 16]),
            "full-width digits": ("１０", [1094, 120, 24, 16]),
            "a slash": ("1/", [1094, 120, 24, 16]),
        }.items():
            with self.subTest(name):
                self.assertEqual(card(*stray[:4], extra).kind, "unknown")
        self.assertEqual(card(*stray[1:4], ("10", [1094, 120, 24, 16])).kind, "unknown")  # no soul row: nothing dropped
        self.assertEqual(card(soul, ("3/3", [1025, 140, 117, 38]), *stray[1:]).kind, "unknown")  # two soul rows

    def test_digits_and_slashes_are_never_normalised_into_the_message(self):
        # Review round 2, finding 5: a counter glued to a message row; full-width digits; other punctuation.
        for texts in (("今日尚未进行召唤摇铃１／３０", "快前往流转之枢吧"), ("今日尚未进行召唤摇铃1/30", "快前往流转之枢吧"),
                      ("今日尚未进行召唤摇铃", "快前往流转之枢吧３"), ("今日尚未进行召唤摇铃~", "快前往流转之枢吧"),
                      ("１/３", "12/30", "40/100")):
            with self.subTest(texts=texts):
                self.assertEqual(card_of(*texts).kind, "unknown")
        self.assertEqual(card_of("今日尚未进行召唤摇铃，", "快前往流转之枢吧！").kind, "not_rung")

    def test_the_region_card_is_read_positively(self):
        def recognize(name, dropdown=True):
            return lambda node, override=None: {teleport.CARD_DROPDOWN: hit([1199, 90, 25, 22]) if dropdown else MISS,
                                                teleport.REGION_NAME: hit([1070, 84, 50, 27], name)}.get(node, MISS)
        with patch("android.paths.RESOURCE_ROOT", ROOT):
            self.assertEqual(teleport.region_card(recognize("星海")), "星海")
            self.assertEqual(teleport.region_card(recognize("纪念山地")), "纪念山地")
            self.assertEqual(teleport.region_card(recognize("西西亚城")), "西西亚城")  # 3.0, seen 12-05 22:09
            self.assertIsNone(teleport.region_card(recognize("西西亚城", dropdown=False)))
            for case in (recognize("详情"), recognize("传送"), recognize("星海", dropdown=False), recognize("")):
                self.assertIsNone(teleport.region_card(case))

    def test_panel_names_and_buttons(self):
        self.assertEqual(teleport.point_name("星梦群屿 · 主岛"), "星梦群屿·主岛")
        self.assertEqual(teleport.point_name("星梦群屿・主岛"), "星梦群屿·主岛")
        good = teleport.Panel("星梦群屿·主岛", ("传送", "详情"), (), [1000, 637, 70, 40], [766, 639, 74, 39], True,
                              [1000, 637, 70, 40])
        self.assertTrue(teleport.panel_ok(good, "星梦群屿·主岛"))
        self.assertFalse(teleport.panel_ok(good, "无界枢纽"))
        for change in ({"buttons": ("传送", "立即前往", "详情")}, {"buttons": ("OK", "传送", "详情")},
                       {"buttons": ("传送",)}, {"words": ("立即前往",)}, {"teleport": None}, {"detail": None},
                       {"detail": [990, 637, 20, 40]}, {"agree": False}, {"narrow": None},
                       {"narrow": [913, 637, 150, 40]}):
            with self.subTest(change=change):
                self.assertFalse(teleport.panel_ok(teleport.Panel(**{**good.__dict__, **change}), "星梦群屿·主岛"))

    def test_both_teleport_readings_must_contain_the_tap_point_and_agree(self):
        # Route review round 3, finding 1: the band's [900,643,14,26] and the narrow pass's [913,637,150,40] share a
        # pixel but not the tap point (906,655, on 详情's right edge): refused. The centres must agree too.
        self.assertFalse(teleport.readings_agree([900, 643, 14, 26], [913, 637, 150, 40]))
        self.assertTrue(teleport.readings_agree([1000, 637, 70, 40], [1000, 637, 70, 40]))
        self.assertTrue(teleport.readings_agree([1000, 637, 70, 40], [1006, 641, 68, 36]))  # centres 6 px apart
        self.assertFalse(teleport.readings_agree([1000, 637, 70, 40], [913, 637, 150, 40]))  # point in both, centres not
        self.assertFalse(teleport.readings_agree([1000, 637, 70, 40], [1036, 637, 70, 40]))  # point outside the narrow
        self.assertFalse(teleport.readings_agree([1000, 637, 70, 40], None))

    def test_province_headers(self):
        self.assertTrue(teleport.province_header([888, 100, 57, 32]))
        self.assertFalse(teleport.province_header([841, 161, 93, 32]))  # a region row (纪念山地)

    def test_touches_use_the_walkers_own_rules(self):
        # Phase B: no copy of the walker's screen rules in teleport; the prompt rule for the minimap and the bell.
        for name in ("first_shape", "confirm_shape", "hud_unclean", "tracker_parts"):
            self.assertFalse(hasattr(teleport, name), name)
        self.assertTrue(teleport.prompt_clear(SimpleNamespace(prompts=((737, 320, 1040, 366),)), (616, 613), 30))
        self.assertFalse(teleport.prompt_clear(SimpleNamespace(prompts=((560, 560, 600, 600),)), (616, 613), 30))
        self.assertTrue(teleport.prompt_clear(SimpleNamespace(prompts=()), (159.6, 110.8), 83.25))
        centre, radius = teleport.minimap_disc()
        from android import touch_point
        self.assertEqual((list(centre), radius), (touch_point(list(actions.MINIMAP)), 83.25))  # the tap's own point
        self.assertFalse(teleport.prompt_clear(SimpleNamespace(prompts=((250, 120, 420, 160),)), centre, radius))


class LoadingScreenTests(unittest.TestCase):
    TIP = (("牵手后，双方可以共同移动、共享收获的采集物，还可以一起收集未", [34, 608, 530, 23]),
           ("收集过的奇想星、宝箱和露珠。", [37, 632, 236, 19]))
    PERCENT = ("16%", [1189, 627, 48, 26])
    GLYPH = ("2", [1190, 549, 43, 61])

    def text(self, *rows):
        result = SimpleNamespace(hit=True, box=rows[0][1], best_result=None,
                                 filtered_results=[SimpleNamespace(text=t, box=b, score=.9) for t, b in rows],
                                 all_results=[SimpleNamespace(text=t, box=b, score=.9) for t, b in rows])
        return teleport.transition_text(lambda node, override=None: result)

    def test_3_0s_loading_screen_is_loading_whatever_its_tip_says(self):
        # 12-05 23:23, the arrival on 星海 (the tip holds 采集)
        self.assertEqual(self.text(*self.TIP, self.PERCENT, self.GLYPH), "none")
        self.assertEqual(self.text(*self.TIP, ("100％", [1185, 627, 60, 26])), "none")
        # 12-06 00:13, the arrival on 无界枢纽: at 0% only the glyph may be read (the tip holds 长按 and 按钮)
        hub = (("在流转之枢的光阵范围内，长按摇铃按钮，可以唤出星海中的星之", [36, 608, 510, 23]),
               ("魄，星光结晶与星光微尘。", [36, 630, 206, 22]))
        self.assertEqual(self.text(*hub, ("2", [1190, 549, 43, 62]), ("0%", [1194, 627, 38, 26])), "none")
        self.assertEqual(self.text(*hub, ("2", [1190, 549, 43, 62])), "none")
        # 12-06 00:24, the arrival on 星梦群屿·主岛: a tip with a heading (「去」, 「挑战」 in it)
        headed = (("旅者", [34, 579, 50, 31]), ("试炼之门映照着你已知悉的种种难关。去挑战它们吧。那是对过去的", [36, 608, 528, 23]),
                  ("审视，也是对未来的探索。", [37, 632, 203, 19]))
        self.assertEqual(self.text(*headed, ("8", [1190, 549, 43, 62]), ("0%", [1194, 627, 38, 26])), "none")
        self.assertEqual(self.text(("旅者", [34, 540, 50, 31]), *headed[1:], ("0%", [1194, 627, 38, 26])), "prompt")
        # 12-07 12:32, the arrival on 无界枢纽 from 西西亚城: the UID label read in its slot as well
        uid = ("UID 123456789", [0, 698, 89, 19])
        city = (("旅者", [36, 582, 46, 26]), ("「星之海」与你的命运像花藤般紧紧缠绕在一起......你注定要获得", [37, 607, 509, 24]),
                ("它,在某个过去、现在或者未来。", [36, 631, 257, 22]))
        self.assertEqual(self.text(uid, *city, ("2", [1190, 549, 42, 62]), ("0%", [1193, 627, 39, 26])), "none")
        self.assertEqual(self.text(uid, uid, *city, ("0%", [1193, 627, 39, 26])), "prompt")  # two UID rows
        self.assertEqual(self.text(("UID 123456789", [300, 698, 89, 19]), *city, ("0%", [1193, 627, 39, 26])),
                         "prompt")  # out of its slot
        self.assertEqual(self.text(("跳过", [0, 698, 40, 19]), *city, ("0%", [1193, 627, 39, 26])), "prompt")
        self.assertEqual(self.text(uid, *city), "prompt")  # the UID alone is no loading mark
        # 12-11 16:42, the arrival on 无界枢纽 from 纪念山地 (risk 549): the prefix read with a stray letter after it;
        # accepted on this screen only, in its slot only, once only, and only with digits after one stray character
        bubbles = (("进入了童话世界一样!", [36, 630, 168, 22]),
                   ("去泡泡梦屿看看吧。只要按下按钮，就会出现五彩斑斓的泡泡，像是", [37, 611, 524, 19]))
        stray = ("UIDT123456789", [0, 697, 89, 21])
        marks = (("2", [1190, 549, 42, 62]), ("0%", [1193, 627, 37, 26]))
        self.assertEqual(self.text(stray, *bubbles, *marks), "none")
        self.assertEqual(self.text(stray, uid, *bubbles, *marks), "prompt")  # two UID rows
        self.assertEqual(self.text(("UIDT123456789", [300, 697, 89, 21]), *bubbles, *marks), "prompt")  # out of slot
        for text in ("UIDTT123456789", "UIDT", "UID按123", "按下123456789"):
            with self.subTest(text=text):
                self.assertEqual(self.text((text, [0, 697, 89, 21]), *bubbles, *marks), "prompt")
        self.assertFalse(move.UID_FORM.fullmatch("UIDT123456789"))  # the walker's own form is unchanged
        for glyph in ("8", "B", "日", "8B"):  # the large glyph as OCR may read it
            with self.subTest(glyph=glyph):
                self.assertEqual(self.text(*headed, (glyph, [1190, 549, 43, 62])), "none")

    def test_the_huds_own_text_fading_in_is_not_a_prompt(self):
        # 12-07 12:38, the arrival on 无界枢纽 with the HUD fading in (risk 409): the quest bar 「前往…」 and the label
        # 「任务」 are the HUD's own text; the top notice and the banner are text, not prompts
        hud = [("UID 123456789", [1, 701, 87, 15]), ("43ms", [132, 701, 40, 15]),
               ("前往锈舌巷,与阿轮商讨对策", [134, 232, 240, 19]), ("6", [353, 30, 28, 29]),
               ("心誓", [521, 668, 41, 25]), ("商城", [637, 64, 39, 20]), ("2ND", [658, 46, 27, 14]),
               ("共鸣", [708, 64, 58, 19]), ("奇迹之旅活动大厅奇想日历无限之心", [758, 64, 288, 19]),
               ("任务", [1050, 64, 47, 19]), ("设计图", [1125, 63, 53, 20]), ("换装", [1202, 63, 39, 21])]
        arrival = [("星忆晶树暂无可凝结的星光结晶.", [444, 111, 357, 30]), ("点亮", [470, 357, 28, 16]),
                   ("无界枢纽", [590, 145, 98, 24]), ("............", [796, 120, 34, 16])]
        self.assertEqual(self.text(*hud, *arrival), "text")
        self.assertEqual(self.text(*hud), "none")
        # a prompt beyond the HUD, a deny word misread into a HUD region, or a tap marker still stop
        self.assertEqual(self.text(*hud, ("点击继续", [560, 400, 120, 30])), "prompt")
        self.assertEqual(self.text(*hud, ("请跟上我", [470, 650, 200, 28])), "prompt")  # in the hearts region
        self.assertEqual(self.text(*hud, ("前往码头", [560, 400, 120, 30])), "prompt")  # the bar's words elsewhere
        self.assertEqual(self.text(*hud, ("▶", [600, 360, 20, 20])), "prompt")
        self.assertEqual(self.text(*hud[:2], ("点击继续", [134, 232, 120, 19]), *hud[3:]), "prompt")  # on the bar
        # the bar's name split on one row (one name, read_rows' bar_name_boxes): its pieces are the HUD's own, unless
        # a piece holds a tap word, which is judged as before
        split = [("前往锈舌巷，", [138, 231, 111, 23]), ("与阿轮商讨对策", [238, 231, 136, 23])]
        self.assertEqual(self.text(*hud[:2], *split, *hud[3:]), "none")
        for tapped in ([("锈舌巷的阿轮，", [138, 231, 111, 23]), ("点击商讨对策", [238, 231, 136, 23])],
                       [("点击锈舌巷，", [138, 231, 111, 23]), ("阿轮的对策", [238, 231, 136, 23])]):
            with self.subTest(tapped=tapped[0][0]):
                self.assertEqual(self.text(*hud[:2], *tapped, *hud[3:]), "prompt")

    def test_anything_else_on_it_is_judged_as_before(self):
        cases = {
            "neither percentage nor glyph": self.TIP,
            "the percentage elsewhere": (*self.TIP, ("16%", [600, 300, 48, 26])),
            "a prompt in the middle": (*self.TIP, self.PERCENT, ("点击继续", [560, 400, 120, 30])),
            "a tip line out of its zone": (("共享收获的采集物", [34, 520, 300, 23]), self.PERCENT),
            "a word glyph above the percentage": (*self.TIP, self.PERCENT, ("跳过", [1190, 549, 43, 40])),
            "two percentages": (*self.TIP, self.PERCENT, ("17%", [1189, 600, 48, 20])),
        }
        for label, rows in cases.items():
            with self.subTest(label):
                self.assertEqual(self.text(*rows), "prompt")


class ArrivalBannerTests(unittest.TestCase):
    def test_the_arrival_banner_is_world_text_the_arrival_is_decided_by_the_screen_rule(self):
        # since 2026-12-07 the banner is world text (Codex p7-float-u4-r1 finding 8): the banner frame itself goes
        # through hud_verdict, which accepts the HUD with it; no shortcut waits on it any more
        self.assertFalse(hasattr(teleport, "arrival_banner"))
        game = Game(zoom="max", view=(1394.5, 1010.4), after_teleport=("loading", "banner"))
        result, _rt, error = transport(game)
        self.assertIsNone(error)
        self.assertEqual(result, (MAIN["x"], MAIN["y"]))
        game = Game(zoom="max", view=(1394.5, 1010.4), after_teleport=("loading", "prompt"))  # still stops at once
        _result, _rt, error = transport(game)
        self.assertIsInstance(error, teleport.Stop)


class ConfirmMinimapTests(unittest.TestCase):
    """The minimap tap's confirming frame, read only for what the tap needs (orchestrator 2026-12-05 23:10)."""

    def open_with(self, io=None, hits=(), reader=READER):
        game = Game()
        rt = scripted_rt(game)
        confirming_hits = set(hits)

        def recognizer(frame):
            def recognize(node, override=None):
                if getattr(frame, "confirming", False) and node == teleport.MAP_WORDS and node in confirming_hits:
                    row = SimpleNamespace(text="购买", box=[150, 90, 40, 20], score=.9)
                    return SimpleNamespace(hit=True, box=row.box, best_result=row, filtered_results=[row],
                                           all_results=[row])
                if getattr(frame, "confirming", False) and node in confirming_hits:
                    return hit([10, 10, 10, 10], "重复登录" if node == actions.DUPLICATE_LOGIN else "x")
                if getattr(frame, "confirming", False) and node == actions.HUD_LABEL and "banner" in confirming_hits:
                    return hit([300, 0, 200, 30], "是否跳过该引导")
                return MISS
            return recognize
        rt._recognizer_on = recognizer
        with patched(game):
            try:
                return teleporter(rt, io=io or HudIo(), reader=reader).open_map("starsea"), game, None
            except (Stop, pages.GuardRefusal) as error:
                return None, game, error

    def test_a_clean_confirmation_taps_with_the_confirming_frame(self):
        look, game, error = self.open_with()
        self.assertIsNone(error)
        self.assertEqual(game.taps, ["minimap"])
        self.assertTrue(game.calls[0]["source"].confirming)

    def test_each_stop_screen_on_the_confirming_frame_vetoes(self):
        for node in (actions.DUPLICATE_LOGIN, actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE, "banner"):
            with self.subTest(node=node):
                _look, game, error = self.open_with(hits={node})
                self.assertIsInstance(error, Stop)
                self.assertEqual(game.taps, [])
                self.assertTrue(error.frames[0].confirming)
        _look, _game, error = self.open_with(hits={actions.DUPLICATE_LOGIN})
        self.assertIn(actions.DUPLICATE_LOGIN_STOP, str(error))

    def test_a_check_that_could_not_run_vetoes(self):
        for node in (actions.DUPLICATE_LOGIN, actions.QUIT_TITLE, actions.MODAL_CLOSE):
            with self.subTest(node=node):
                self.assertTrue(teleport.minimap_vetoes(lambda n, override=None: None if n == node else MISS))
        self.assertEqual(teleport.minimap_vetoes(lambda n, override=None: MISS), "")

    def test_the_minimap_gone_or_a_contact_held_on_the_confirming_frame_stops(self):
        hidden = SimpleNamespace(present=lambda frame: not getattr(frame, "confirming", False))
        _look, game, error = self.open_with(reader=hidden)
        self.assertIsInstance(error, Stop)
        self.assertEqual(game.taps, [])
        _look, game, error = self.open_with(io=HudIo(confirms=[(True, False, True)]))
        self.assertIsInstance(error, Stop)
        self.assertEqual(game.taps, [])

    def test_a_danger_word_by_the_minimap_on_the_confirming_frame_stops(self):
        _look, game, error = self.open_with(hits={teleport.MAP_WORDS})
        self.assertIsNotNone(error)
        self.assertEqual(game.taps, [])

    def test_a_danger_word_by_the_minimap_on_the_deciding_frame_stops_before_any_confirmation(self):
        game = Game()
        rt = scripted_rt(game)
        row = SimpleNamespace(text="购买", box=[150, 90, 40, 20], score=.9)
        word = SimpleNamespace(hit=True, box=row.box, best_result=row, filtered_results=[row], all_results=[row])
        rt._recognizer_on = lambda frame: (lambda node, override=None: word if node == teleport.MAP_WORDS and
                                           not getattr(frame, "confirming", False) else MISS)
        io = HudIo()
        with patched(game), self.assertRaises(pages.GuardRefusal):
            teleporter(rt, io=io).open_map("starsea")
        self.assertEqual(game.taps, [])
        self.assertFalse(any(getattr(frame, "confirming", False) for frame in io.frames))

    def test_the_hud_templates_failing_on_the_confirming_frame_decide_again(self):
        # Codex p7-float-u4-r1 finding 1: the confirming frame must show the HUD's elements too
        look, game, error = self.open_with(io=HudIo(confirms=[(True, True, True, ("jump",)), (True, True, True)]))
        self.assertIsNone(error)
        self.assertEqual(game.taps, ["minimap"])
        self.assertEqual(game.calls[0]["source"].hidden, ())
        _look, game, error = self.open_with(io=HudIo(confirms=[(True, True, True, ("jump",))] * 3))
        self.assertIsInstance(error, Stop)
        self.assertEqual(game.taps, [])

    def test_a_blank_or_voided_confirmation_decides_again_on_new_frames(self):
        look, game, error = self.open_with(io=HudIo(confirms=[(False, True, True), (True, True, False)]))
        self.assertIsNone(error)
        self.assertEqual(game.taps, ["minimap"])
        _look, game, error = self.open_with(io=HudIo(confirms=[(False, True, True)] * 3))
        self.assertIsInstance(error, Stop)
        self.assertEqual(game.taps, [])


class ZoomOutTests(unittest.TestCase):
    """Teleport.zoom_out: one "−" tap per call, decided and confirmed like every map tap, seen to take effect."""

    def zoom_out(self, game, calls=1):
        rt = scripted_rt(game)
        tp = teleport.Teleport(rt, FakeWorld(), io=HudIo(), reader=READER)
        with patched(game):
            try:
                return [tp.zoom_out() for _ in range(calls)], None
            except (Stop, pages.GuardRefusal) as error:
                return None, error

    def test_each_call_taps_once_and_returns_the_new_right_end(self):
        game = Game(where="map", zoom="max")
        rights, error = self.zoom_out(game, 2)
        self.assertIsNone(error)
        self.assertEqual(rights, [248, 160])
        self.assertEqual(game.taps, ["zoom out", "zoom out"])
        self.assertTrue(all(call["movement"] for call in game.calls))

    def test_a_bar_that_does_not_move_stops_after_the_one_tap(self):
        for case in ({"zoom": "min"}, {"zoom": "max", "ignored": True}):
            with self.subTest(**case):
                game = Game(where="map", zoom=case["zoom"])
                game.minus_ignored = case.get("ignored", False)
                rights, error = self.zoom_out(game)
                self.assertIsInstance(error, Stop)
                self.assertIn("没有变小", str(error))
                self.assertEqual(game.taps, ["zoom out"])

    def test_nothing_is_tapped_off_the_map_or_without_the_bar_or_beside_a_map_word(self):
        for case in ({"title": "地图册"}, {"zoom": None}, {"word": True}, {"where": "panel"}):
            with self.subTest(**case):
                game = Game(where=case.get("where", "map"), zoom=case.get("zoom", "max"), title=case.get("title", "地图"))
                game.minus_word = case.get("word", False)
                rights, error = self.zoom_out(game)
                self.assertIsInstance(error, (Stop, pages.GuardRefusal))
                self.assertEqual(game.taps, [])

    def test_zoom_brings_the_lowest_level_back_to_the_maximum(self):
        game = Game(where="map", zoom="min")
        rt = scripted_rt(game)
        tp = teleport.Teleport(rt, FakeWorld(), io=HudIo(), reader=READER)
        with patched(game):
            self.assertTrue(tp.zoom())
        self.assertEqual((game.taps, game.zoom), (["zoom", "zoom"], "max"))


FRAMEWORK_CHECK = r"""
import json, sys
from pathlib import Path
from maa.controller import CustomController
from maa.custom_action import CustomAction
from maa.resource import Resource
from maa.tasker import Tasker

repo = Path(sys.argv[1])
sys.path.insert(0, str(repo / "agent"))
from android import actions, pages, teleport, touch_point
fixtures = repo / "scripts/fixtures/android"
exec(sys.argv[2])
frames = {name: compose(fixtures, names) for name, names in FRAMES.items()}
world = teleport.WorldMap(resource=repo / "resource")
current, results = {}, {}

class Rt:
    @staticmethod
    def _frame_still_valid(frame): return True

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-teleport-test"
    def screencap(self): return current["frame"]
    def refuse(self, *args): return False
    start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = refuse
    click_key = input_text = key_down = key_up = refuse

def tap(result):
    return touch_point(list(result.box)) if actions._hit(result) else None

class Judge(CustomAction):
    def run(self, context, argv):
        image = context.tasker.controller.post_screencap().wait().get()
        def recognize(node, override=None):
            return context.run_recognition(node, image, {node: override} if override else None)
        name = current["name"]
        if name.startswith("bell"):
            results[name] = {"bell": tap(recognize(teleport.HUD_BELL))}
            return CustomAction.RunResult(success=True)
        screen = actions.read_screen(recognize)
        out = {"kind": screen.kind, "title": screen.title, "state": teleport.map_state(Rt, screen, image, recognize)}
        if out["state"] in ("map", "panel"):
            card = teleport.card_state(recognize)
            out["region"] = teleport.region_name(recognize)
            out["card"] = [card.kind, card.crystals]
            title = recognize(teleport.REGION_NAME)
            out["title_tap"] = tap(title)
            out["title_guards"] = [pages._forbidden_near(recognize, list(title.box)),
                                   teleport.word_near(recognize, list(title.box))]
            out["words"] = [text for text, _box in teleport._rows(recognize(teleport.MAP_WORDS))]
        if out["state"] == "map":
            out["zoom_in"] = tap(recognize(teleport.ZOOM_IN))
            pose = world.locate(image, 0.4655)  # game 2.x survey frames (SURVEY_2X_SCALE)
            if pose.trusted:
                expected = teleport.pillar_expected(pose, 1433.676, 997.388)
                pillar = recognize(teleport.PILLAR, {"roi": teleport.pillar_window(expected)})
                out["pillar"] = tap(pillar)
                out["pillar_guards"] = pillar.box and [pages._forbidden_near(recognize, list(pillar.box)),
                                                      teleport.word_near(recognize, list(pillar.box))]
        if out["state"] == "menu":
            row = recognize(teleport.MENU_STARSEA)
            out["starsea"] = tap(row)
            out["header"] = actions._hit(row) and teleport.province_header(actions._box(row))
            out["collapse"] = tap(recognize(teleport.MENU_COLLAPSE))
        if out["state"] == "panel":
            panel = teleport.read_panel(recognize)
            out["panel"] = [panel.title, list(panel.buttons), list(panel.words), teleport.panel_ok(panel, "星梦群屿·主岛"),
                            teleport.panel_ok(panel, "无界枢纽")]
            out["teleport"] = touch_point(panel.teleport) if panel.teleport else None
            out["teleport_guards"] = [pages._forbidden_near(recognize, panel.teleport),
                                      teleport.word_near(recognize, panel.teleport)]
            out["close"] = tap(recognize(teleport.PANEL_CLOSE))
        results[name] = out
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
class CardDropdownTemplateTests(unittest.TestCase):
    def test_the_card_s_chevron_is_matched_on_its_own_pixels(self):
        # Risk 549 (12-11 16:38): the region card is translucent; on 纪念山地 a map icon behind the chevron dropped the
        # whole-template score to 0.797 (星海's cards 0.965-0.998). Matched on the chevron's own pixels (the rest
        # green, green_mask): 0.937 there, 0.981-0.984 on 星海's cards, at most 0.66 beside it and 0.72 on HUD frames.
        node = json.loads((ROOT / "resource_android" / "pipeline" / "android_teleport.json").read_text(
            encoding="utf-8"))[teleport.CARD_DROPDOWN]
        self.assertIs(node.get("green_mask"), True)
        self.assertEqual(node["threshold"], 0.85)
        template = cv2.imread(str(ROOT / "resource_android" / "image" / node["template"]))
        green = np.all(template == (0, 255, 0), axis=2)
        self.assertEqual(int((~green).sum()), 78)  # the chevron itself (gray >= 140 of the original crop)
        self.assertTrue(green[:5].all() and green[-4:].all())  # the card's own background left out


class FrameworkTests(unittest.TestCase):
    """The real nodes and OCR, both layers loaded, on frames composed from UID-free crops of the survey frames (in a
    fresh interpreter, as in test_android_daily_framework.py)."""

    def test_the_map_screens_targets_and_guards(self):
        if not (ROOT / "resource_android").is_dir():
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        env = {**os.environ, "MAAFW_BINARY_PATH": str(ROOT / "maafw")}
        # -X utf8: the child prints Chinese text, and -I ignores PYTHONUTF8 (Windows consoles default to cp1252).
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import framework_state  # noqa: E402
        result = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", "-c",
                                 FRAMEWORK_CHECK + framework_state.CHILD, str(ROOT), COMPOSE],
                                capture_output=True, text=True, encoding="utf-8", timeout=300, env=env,
                                cwd=tempfile.gettempdir())
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        out = json.loads(result.stdout.strip().splitlines()[-1])
        state = framework_state.describe(result.stderr)
        none2 = [None, None]
        for name in ("xinghai default", "xinghai max"):
            with self.subTest(frame=name):
                value = out[name]
                self.assertEqual((value["kind"], value["title"], value["state"], value["region"], value["card"]),
                                 ("page", "地图", "map", "星海", ["not_rung", None]), state)
                self.assertEqual((value["title_tap"], value["title_guards"]), ([1094, 98], none2))
                self.assertEqual(value["zoom_in"], [365, 668])
                self.assertEqual((value["pillar"], value["pillar_guards"]), ([725, 320], none2))
                self.assertEqual(value["words"], ["快前往流转之枢吧"])  # 57 px below the title: outside the margin
        region = out["region"]
        self.assertEqual((region["state"], region["region"], region["card"][0]), ("map", "纪念山地", "unknown"))
        self.assertEqual(region["title_guards"], none2)
        expanded, collapsed = out["menu expanded"], out["menu collapsed"]
        self.assertEqual((expanded["state"], expanded["starsea"], expanded["collapse"]), ("menu", None, [1218, 115]))
        self.assertEqual((collapsed["state"], collapsed["starsea"], collapsed["header"], collapsed["collapse"]),
                         ("menu", [916, 115], True, None))
        panel = out["panel"]
        self.assertEqual(panel["state"], "panel")
        self.assertEqual(panel["panel"], ["星梦群屿·主岛", ["传送", "详情"], [], True, False])
        self.assertEqual((panel["teleport"], panel["teleport_guards"], panel["close"]),
                         ([1034, 658], none2, [1092, 491]))
        self.assertEqual((out["bell purple"]["bell"], out["bell waves"]["bell"]), ([616, 613], [616, 613]))


if __name__ == "__main__":
    unittest.main()
