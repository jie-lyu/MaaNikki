"""Android big-map teleport and the 星海 crystal route entry (agent/host/android/teleport.py, crystal_route.py):
python scripts/test_android_teleport.py

Runs on any OS without an emulator. The map localisation, the blank-terrain check and the drag planning run on a crop of
a real max-zoom map frame (scripts/fixtures/android/map_terrain_max.jpg, from .build/android/map-survey 05b); the flows
run against scripted screens reacting to the taps and swipes the real flow sends; the nodes and OCR run through the
real MaaFramework (both resource layers) on frames composed from UID-free crops of the survey frames.
scripts/android/teleport_frames.py repeats the recognition and decisions on the full saved frames (local only).
"""
from __future__ import annotations

import contextlib
import itertools
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))  # Windows CI's maa package has no bin of its own
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np  # noqa: E402

from android import account, actions, crystal_route, move, pages, teleport, teleport_look, walk_hud  # noqa: E402
from android.actions import Screen  # noqa: E402
from android.teleport import Card, Pose, Stop  # noqa: E402

FIXTURES = ROOT / "scripts/fixtures/android"
MAIN = {"name": "星梦群屿·主岛", "province": "星海", "region": "星海", "x": 1433.676, "y": 997.388}
HUB = {"name": "无界枢纽", "province": "星海", "region": "星海", "x": 834.327, "y": 1019.073}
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
WORLD = teleport.WorldMap(resource=ROOT / "resource")


def hit(box, text=""):
    return SimpleNamespace(hit=True, box=box, best_result=SimpleNamespace(text=text, box=box))


def rows(*items):
    found = [SimpleNamespace(text=text, box=box) for text, box in items]
    return SimpleNamespace(hit=True, box=found[0].box, best_result=found[0], filtered_results=found)


MISS = SimpleNamespace(hit=False, box=None, best_result=None, filtered_results=[])


def Row(text, box, score=0.99):
    return SimpleNamespace(text=text, box=box, score=score)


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
        with patch.object(teleport, "EDGE_COVER", teleport.LOCATE_COVER):  # no edge pass: the old failure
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
        with patch.object(teleport, "LOCATE_MIN", 0.95):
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


# ---- the scripted map ----

BACK = [37, 22, 40, 40]
TITLE_BOX = [1070, 84, 50, 27]
DROPDOWN_BOX = [1199, 90, 25, 22]
COLLAPSE_BOX = [1205, 105, 27, 21]
STARSEA_BOX = [888, 100, 57, 32]
ZOOM_BOX = [356, 659, 18, 18]
ZOOM_OUT_BOX = [19, 651, 33, 33]
ZOOM_RIGHT = {"max": 333, "below": 248, "min": 160}  # the zoom bar's orange segment's right end per level
CLOSE_BOX = [1067, 466, 51, 51]
TELEPORT_BOX = [1000, 637, 70, 40]
DETAIL_BOX = [766, 639, 74, 39]
BUTTON_BOXES = {"详情": DETAIL_BOX, "传送": TELEPORT_BOX, "立即前往": [1000, 637, 140, 40], "OK": [500, 640, 40, 30],
                "追踪": [1000, 637, 70, 40]}
NOT_RUNG = ("今日尚未进行召唤摇铃", "快前往流转之枢吧")
HUD = Screen("hud", {"duck": [30, 18, 54, 54]})
PROMPT_HUD = Screen("hud", {"duck": [30, 18, 54, 54]}, reason="prompt")  # the stub classifier reads a prompt on it
TRACKER_PROMPT_HUD = Screen("hud", {"duck": [30, 18, 54, 54]}, reason="tracker prompt")
MISREAD_HUD = Screen("hud", {"duck": [30, 18, 54, 54]}, reason="misread")
TEXT_HUD = Screen("hud", {"duck": [30, 18, 54, 54]}, reason="text")  # text beyond the HUD, of the text class
TRANSITION_HUD = Screen("hud", {"duck": [30, 18, 54, 54]}, reason="transition")  # the HUD not fully exposed
LOADING = Screen("unknown", reason="认不出当前画面")


class Frame(SimpleNamespace):
    pass


class FakeWorld:
    sea = None  # (x0, x1): views centred between them are open sea, untextured and never recognised (risk 527)

    def __init__(self, blank=True):
        self.blank = blank

    def at_sea(self, x):
        return self.sea is not None and self.sea[0] <= x <= self.sea[1]

    def view_texture(self, pose):
        return 0.0 if self.at_sea(pose.x) else 0.5

    def locate(self, frame, scale=teleport.MAX_ZOOM_SCALE, roi=None):
        if self.at_sea(frame.view[0]):
            return Pose(frame.view[0] + 11, frame.view[1], .457, .331, scale)
        return Pose(frame.view[0], frame.view[1], .98, .7, scale)

    def residual(self, frame, pose):
        return np.zeros((720, 1280), np.float32) if self.blank else np.full((720, 1280), 255, np.float32)

    def locate_near(self, frame, near, radius):
        """The true view when it lies within ``radius`` world px of ``near`` (scoring near_score), else a poor match."""
        x, y = frame.view
        if math.hypot(x - near.x, y - near.y) <= radius:
            return Pose(x, y, getattr(self, "near_score", .98), -1.0, near.scale)
        if self.at_sea(x):
            return Pose(x, y, .3, -1.0, near.scale)
        return Pose(near.x, near.y, .05, -1.0, near.scale)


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


def stub_classify(screen, recognize, frame=None):
    if screen.kind == "unknown" and screen.reason in move.NOTICE_SCREENS \
            and str(getattr(frame, "where", "")).startswith("notice"):
        return move.Verdict(move.NOTICE, move.NOTICE_REASON)
    if screen.reason == "prompt":
        return move.Verdict("other", "大世界以外的文字（可能是提示、横幅、任务或交互按钮）")
    if screen.reason == "misread":  # a permanent-HUD block read otherwise (one OCR flicker)
        return move.Verdict("misread", "大世界常驻界面的文字没有按原样读出", ("登上鸣鸣列车",), ())
    if screen.reason == "text":  # classify's text-class "other" (Verdict.text set)
        return move.Verdict("other", "大世界以外的文字（可能是提示、横幅、任务或交互按钮）", ("登上鸣鸣列车",), (),
                            text=(("直亮", [353, 187, 25, 18]),))
    if screen.reason == "transition":  # the HUD not fully exposed (the 2026-12-07 rule)
        return move.Verdict(move.TRANSITION, move.HUD_HIDDEN + "（duck）", ("登上鸣鸣列车",), ())
    if screen.reason == "short":  # a tracker the walker refuses (an instruction word, too short), the HUD clean
        return move.Verdict("hud", "", ("交谈",), (), True)
    if screen.reason == "banner":  # the arrival's place-name banner: world text, logged (the 2026-12-07 rule)
        return move.Verdict("hud", "", ("登上鸣鸣列车",), (), True, world=((MAIN["name"], [556, 141, 168, 28]),))
    if screen.reason == "tracker prompt":  # a tracker reading 点击继续 (the walker refuses it)
        return move.Verdict("hud", "", ("点击继续",), (), False)
    return move.Verdict("hud", "", ("登上鸣鸣列车",), (), True)


class Game:
    """The map screens of one teleport, reacting to the taps and swipes the real flow sends."""

    def __init__(self, *, where="hud", region="星海", zoom="below", view=(1230.5, 987.4), collapses_needed=1,
                 panel_title=None, buttons=("详情", "传送"), card=NOT_RUNG, title="地图",
                 after_teleport=("loading", "loading", "hud"), menu_has_chevron=True, pillar_shift=(0, 0),
                 region_text=None, back_word=False, narrow_box=None, drag_gain=teleport.DRAG_GAIN):
        self.where, self.region, self.zoom, self.view = where, region, zoom, view
        self.views = []  # every view a drag left (risk 527)
        self.drag_gain = drag_gain
        self.collapses_needed, self.collapses = collapses_needed, 0
        self.panel_title, self.buttons, self.card, self.title = panel_title, buttons, card, title
        self.after_teleport, self.menu_has_chevron = list(after_teleport), menu_has_chevron
        self.pillar_shift, self.region_text, self.back_word = pillar_shift, region_text, back_word
        self.narrow_box = narrow_box or TELEPORT_BOX
        self.taps, self.queue, self.calls = [], [], []
        self.shown_title, self.expire, self.after_back = None, 0, []

    @property
    def collapsed(self):
        return self.collapses >= self.collapses_needed

    def pillar_box(self, checkpoint):
        pose = Pose(self.view[0], self.view[1], .98, .7)
        x, y = teleport.pillar_expected(pose, checkpoint["x"], checkpoint["y"])
        x, y = x + self.pillar_shift[0], y + self.pillar_shift[1]
        return [round(x) - 14, round(y) - 20, 29, 40]

    def recognize_for(self, where):
        def recognize(node, override=None):
            if node == actions.BACK_ARROW:
                return hit(BACK) if where in ("map", "menu", "panel") else MISS
            if node == teleport.MAP_WORDS and where == "map" and self.back_word:
                return rows(("立即前往", [60, 70, 90, 30]))  # inside the back arrow's margin
            if where in ("map", "panel"):
                if node == teleport.CARD_DROPDOWN:
                    return hit(DROPDOWN_BOX)
                if node == teleport.REGION_NAME:
                    return hit(TITLE_BOX, self.region_text or self.region)
                if node == teleport.CARD_TEXT and self.region == "星海":
                    return rows(*[(t, [1024, 136 + 28 * i, 177, 22]) for i, t in enumerate(self.card)])
            if where == "map":
                if node == teleport.ZOOM_IN:
                    return hit(ZOOM_BOX)
                if node == teleport.ZOOM_OUT:
                    return hit(ZOOM_OUT_BOX)
                if node == teleport.MAP_WORDS and getattr(self, "minus_word", False):
                    return rows(("追踪", [60, 650, 50, 30]))  # beside the "−"
                if node == teleport.PILLAR:
                    for checkpoint in (MAIN, HUB):
                        box = self.pillar_box(checkpoint)
                        x, y, w, h = override["roi"]
                        if x <= box[0] + 14 <= x + w and y <= box[1] + 20 <= y + h:
                            return hit(box)
                    return MISS
            if where == "menu":
                if node == teleport.REGION_MENU:
                    return hit([824, 18, 92, 29], "地图切换")
                if node == teleport.MENU_STARSEA and self.collapsed:
                    return hit(STARSEA_BOX, "星海")
                if node == teleport.MENU_COLLAPSE and not self.collapsed and self.menu_has_chevron:
                    return hit([COLLAPSE_BOX[0], COLLAPSE_BOX[1] + 90 * self.collapses, 27, 21])
            if where == "panel":
                if node == teleport.PANEL_CLOSE:
                    return hit(CLOSE_BOX)
                if node == teleport.PANEL_TITLE:
                    return rows((self.shown_title, [177, 481, 177, 28]))
                if node == teleport.PANEL_BUTTONS:
                    return rows(*[(b, BUTTON_BOXES[b]) for b in self.buttons])
                if node == teleport.TELEPORT and "传送" in self.buttons:
                    return hit(self.narrow_box, "传送")
                if node == teleport.MAP_WORDS and "立即前往" in self.buttons:
                    return rows(("立即前往", BUTTON_BOXES["立即前往"]))
            if where == "loading text" and node == move.SCREEN_TEXT:
                return rows(("星海的风景图", [400, 650, 300, 30]))
            if where == "loading prompt" and node == move.SCREEN_TEXT:
                return rows(("点击继续", [560, 650, 160, 30]))
            return MISS
        return recognize

    def screen_now(self, rt):
        where = self.queue.pop(0) if self.queue else self.where
        if where == "panel lingering":
            where, self.shown_title = "panel", MAIN["name"]
        if where == "wrong panel":
            where, self.shown_title = "panel", "星梦群屿·海滩"
        frame = Frame(view=self.view, zoom=None if where == "panel" else self.zoom, where=where)
        if where == "banner":  # 3.0's arrival banner (the destination's name, top centre) over the HUD
            banner = Row(MAIN["name"], [556, 141, 168, 28])
            result = SimpleNamespace(hit=True, box=banner.box, best_result=banner, filtered_results=[banner],
                                     all_results=[banner])
            # (world text under the 2026-12-07 rule: stub_classify gives the HUD with it in Verdict.world)
            return Screen("hud", {"duck": [30, 18, 54, 54]}, reason="banner"), frame, \
                lambda node, override=None: result if node == move.SCREEN_TEXT else MISS
        if where in ("notice dim", "notice glow"):  # 3.0's 星忆晶树 toast over the arrival (12-10 03:23, 02:45)
            dim = where == "notice dim"
            toast = Row("星忆晶树暂无可凝结的星光结晶", [444, 111, 356, 30])
            words = SimpleNamespace(hit=True, box=toast.box, best_result=toast, filtered_results=[toast],
                                    all_results=[toast, Row("交互", [800, 330, 50, 25])])

            def noticed(node, override=None):
                if node == move.SCREEN_TEXT:
                    return words
                return hit([30, 18, 54, 54]) if dim and node == actions.HUD_DUCK else MISS
            return Screen("unknown", reason=move.NOTICE_SCREENS[0 if dim else 1]), frame, noticed
        if where == "short":
            return Screen("hud", {"duck": [30, 18, 54, 54]}, reason="short"), frame, lambda node, override=None: MISS
        if where in ("hud", "prompt", "tracker prompt", "misread", "text", "transition"):
            return {"hud": HUD, "prompt": PROMPT_HUD, "tracker prompt": TRACKER_PROMPT_HUD,
                    "misread": MISREAD_HUD, "text": TEXT_HUD, "transition": TRANSITION_HUD}[where], frame, \
                lambda node, override=None: MISS
        if where in ("loading", "loading text", "loading prompt"):
            return LOADING, frame, self.recognize_for(where)
        if where.startswith("fade"):  # 3.0's cross-fade after 传送 (12-06 17:36): page title gone, panel fading
            title = "星梦群屿·海滩" if "wrong" in where else MAIN["name"]

            def fading(node, override=None):
                if node == actions.BACK_ARROW:
                    return hit(BACK)
                if node == teleport.PANEL_CLOSE and where != "fade no close":
                    return hit(CLOSE_BOX)
                if node == teleport.PANEL_TITLE:
                    return rows((title, [177, 481, 177, 28]))
                if node == teleport.PANEL_BUTTONS:
                    return rows(("传送", BUTTON_BOXES["传送"]), ("冈", [330, 655, 22, 22]), ("详情", BUTTON_BOXES["详情"]))
                if node == teleport.MAP_WORDS and where.endswith("word"):
                    return rows(("立即前往", BUTTON_BOXES["立即前往"]))
                return MISS
            if "titled" in where:  # 12-10: the page title 地图 still read over the fading panel
                return Screen("page", {"back": BACK}, title=teleport.MAP_TITLE), frame, fading
            return Screen("unknown", reason=""), frame, fading
        if where == "dark":  # 3.0's fade into the world (12-11 16:48): almost black, one stray character read
            return Screen("unknown", reason=""), frame, \
                lambda node, override=None: rows(("金", [0, 0, 1280, 720])) if node == move.SCREEN_TEXT else \
                hit([30, 18, 54, 54]) if node == actions.HUD_DUCK else MISS  # something faint recognised: "other"
        if where == "other":
            return Screen("unknown", reason="画面上有弹窗"), frame, \
                lambda node, override=None: hit([900, 100, 40, 40]) if node == actions.MODAL_CLOSE else MISS
        return Screen("page", {"back": BACK}, title=self.title), frame, self.recognize_for(where)

    def action(self, name, target=None, begin=None, end=None, duration=None, source_frame=None, _movement=False,
               _not_after=None, end_hold=None):
        self.calls.append({"name": name, "movement": _movement, "source": source_frame, "not_after": _not_after,
                           "end_hold": end_hold})
        if self.expire:
            self.expire -= 1
            from android.gesture import DecisionExpired
            raise DecisionExpired("aged out inside dispatch")
        if name == "Swipe":
            self.taps.append(("swipe", tuple(begin), tuple(end)))
            s = teleport.MAX_ZOOM_SCALE * self.drag_gain  # 3.0's map slides on after the lift
            self.view = (self.view[0] - (end[0] - begin[0]) * s, self.view[1] - (end[1] - begin[1]) * s)
            self.views.append(self.view)
            return True
        target = list(target)
        if self.where == "hud" and target == [159, 104]:
            self.taps.append("minimap")
            self.where = "map"
        elif target == TITLE_BOX:
            self.taps.append("card title")
            self.where = "menu"
        elif self.where == "menu" and target[0] == COLLAPSE_BOX[0]:
            self.taps.append("collapse")
            self.collapses += 1
        elif target == STARSEA_BOX:
            self.taps.append("starsea")
            self.where, self.region = "map", "星海"
        elif target == ZOOM_BOX:
            self.taps.append("zoom")
            self.zoom = "max" if self.zoom in ("max", "below") else "below"
        elif target == ZOOM_OUT_BOX:
            self.taps.append("zoom out")
            if not getattr(self, "minus_ignored", False):
                self.zoom = {"max": "below"}.get(self.zoom, "min")
        elif target == CLOSE_BOX:
            self.taps.append("close")
            self.where = "map"
        elif target == TELEPORT_BOX:
            self.taps.append("teleport")
            self.queue = list(self.after_teleport)
            self.where = self.queue[-1] if self.queue else "map"
        elif target == BACK:
            self.taps.append("back")
            self.where = "hud"
            self.queue = list(self.after_back)
        elif self.where == "map" and target in (self.pillar_box(MAIN), self.pillar_box(HUB)):
            main = target == self.pillar_box(MAIN)
            self.taps.append("pillar " + ("main" if main else "hub"))
            self.where = "panel"
            self.shown_title = self.panel_title or (MAIN if main else HUB)["name"]
        else:
            raise AssertionError(f"unexpected tap {target} on {self.where}")
        return True


class HudIo:
    """move.RuntimeIo stand-in: each observation a HUD frame of ``kinds`` (then clean HUD frames), stamped with the
    (patched) clock; ``regions``: the tracker each shows."""

    def __init__(self, kinds=(), regions=None, prompts=None, name_only=None, fragments=None, distances=None,
                 confirms=None):
        self.kinds, self.regions, self.prompts = list(kinds), list(regions or []), list(prompts or [])
        self.confirms = list(confirms or [])  # confirm_capture per call: (valid, touch_clear, frame present)
        self.distances = list(distances or [])  # Verdict.quest_distance per frame (default None)
        self.ledger = SimpleNamespace()  # move.bar_ledger's run history, applied as RuntimeIo.observe does
        self.fragments = list(fragments or [])
        self.name_only = list(name_only or [])  # per frame; default: a name-only tracker shows its evidence
        self.frames = []

    def observe(self):
        import time
        kind = self.kinds.pop(0) if self.kinds else "hud"
        region = self.regions.pop(0) if self.regions else ("登上鸣鸣列车", "#")
        prompts = self.prompts.pop(0) if self.prompts else ()
        fragments = self.fragments.pop(0) if self.fragments else ()
        distance = self.distances.pop(0) if self.distances else None
        evidence = self.name_only.pop(0) if self.name_only else region == ("登上鸣鸣列车",)
        frame = Frame(view=None, zoom=None, where="hud", index=len(self.frames))
        self.frames.append(frame)
        return move.bar_ledger(self.ledger, move.Observation(
            frame, kind, time.monotonic(), "提示" if kind != "hud" else "", regions=region,
            blocks=(("labels", 600, 1270, 75, False),), name_only=kind in move.MOVE_KINDS and evidence,
            prompts=prompts, fragments=fragments, quest_distance=distance))

    def confirm_capture(self):
        import time
        entry = self.confirms.pop(0) if self.confirms else (True, True, True)
        valid, touch_clear, present = entry[:3]  # a fourth item: the HUD elements hidden on it (walk_hud.missing)
        at = time.monotonic()
        frame = Frame(view=None, zoom=None, where="hud", index=len(self.frames), confirming=True,
                      hidden=tuple(entry[3]) if len(entry) > 3 else ()) if present else None
        if frame is not None:
            self.frames.append(frame)
        return at, time.monotonic(), frame, valid, touch_clear


READER = SimpleNamespace(present=lambda frame: True)


_missing = walk_hud.missing


def _fake_missing(frame, **options):
    """The fake frames carry no pixels: the HUD's pixel check passes on them (real images go through walk_hud)."""
    return _missing(frame, **options) if hasattr(frame, "shape") else tuple(getattr(frame, "hidden", ()))


walk_hud.missing = _fake_missing


def scripted_rt(game):
    rt = SimpleNamespace(stopped=False, logs=[], _frame_still_valid=Mock(return_value=True),
                         pause=Mock(return_value=True),
                         diagnostic=Mock(return_value={"image_status": "saved"}), TOUCH_KEY_ATTEMPTS=3, action=game.action,
                         _recognizer_on=lambda frame: (lambda node, override=None: MISS))
    rt.log = lambda text, detail=False: rt.logs.append(text)
    rt.android_bar_glyph = object()  # the start burst's glyph reference: inert on frames without pixels
    return rt


def patched(game, step=.25):
    stack = contextlib.ExitStack()
    stack.enter_context(patch.object(pages, "screen_now", side_effect=game.screen_now))
    stack.enter_context(patch.object(teleport, "zoom_state",
                                     side_effect=lambda frame: "below" if frame.zoom == "min" else frame.zoom))
    stack.enter_context(patch.object(teleport, "zoom_right",
                                     side_effect=lambda frame: ZOOM_RIGHT.get(frame.zoom)))
    stack.enter_context(patch("android.move.classify", side_effect=stub_classify))
    stack.enter_context(patch("android.paths.RESOURCE_ROOT", ROOT))
    stack.enter_context(patch("time.monotonic", side_effect=itertools.count(0, step).__next__))
    # The fake frames carry no FrameClock: each is taken as dispatched when the capture returns (on the fake clock).
    stack.enter_context(patch("android.device.frame_dispatched", side_effect=lambda frame: time.monotonic()))
    return stack


def teleporter(rt, world_=None, io=None, reader=READER):
    return teleport.Teleport(rt, world_ or FakeWorld(), io=io or HudIo(), reader=reader)


def transport(game, checkpoint=MAIN, world_=None, io=None, reader=READER, step=.25):
    rt = scripted_rt(game)
    with patched(game, step):
        tp = teleporter(rt, world_, io, reader)
        try:
            return tp.transport(checkpoint), rt, None
        except (Stop, pages.FrameMismatch, pages.GuardRefusal) as error:
            return None, rt, error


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
        self.assertTrue(teleport.dark_frame(np.full((720, 1280), 19, np.uint8)))
        self.assertFalse(teleport.dark_frame(np.full((720, 1280), 20, np.uint8)))  # the mean bound (strict)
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


# ---- the route entry ----

MAP_LOOK = SimpleNamespace(state="map", recognize="星海", frame="map frame")  # the map's first frame (region_card stubbed)


class FakeMap:
    """Teleport stand-in for the route's runs: map opens, cards, teleports and leaves recorded in ``calls``.
    ``leave``: what every leave gives (True, False or an exception), or a list of them, one per leave (then True);
    ``states``: what each capture shows (then the open world); ``failing``: points whose teleport gives None."""

    def __init__(self, cards, *, leave=True, states=(), failing=()):
        self.cards, self.calls, self.card_frame = list(cards), [], "card frame"
        self._leave = list(leave) if isinstance(leave, list) else None
        self._leave_all = leave
        self.states, self.captured, self.failing = list(states), [], set(failing)
        self.card_day = None
        self.io = SimpleNamespace(observe=lambda: None)  # crystal_scan.Scan.watch wraps it (never called here)

    def open_map(self, map_id=None):
        self.calls.append(f"open {map_id}" if map_id else "open")
        return MAP_LOOK

    def region(self, name="星海", entry=None):
        self.calls.append("region")
        assert entry is MAP_LOOK  # the first map frame is carried in
        return True

    def card(self, *, unknown_ok=False):
        from account_state import game_day
        self.calls.append("card")
        card = self.cards.pop(0)
        if isinstance(card, Exception):
            raise card
        self.card_day = game_day(crystal_route.now_utc())  # the captures' own time (Teleport.card)
        return card

    def capture(self):
        state = self.states.pop(0) if self.states else "hud"
        self.captured.append(state)
        return SimpleNamespace(state=state, frame=f"{state} frame")

    def clean_hud(self, what, map_id, disc, **kwargs):
        self.calls.append("clean_hud")
        return SimpleNamespace(frame="hud frame"), None

    def transport(self, record):
        self.calls.append(f"transport {record['name']}")
        if record["name"] in self.failing:
            return None
        return float(record["x"]), float(record["y"])

    def await_hud(self, what, seconds, destination=None):
        self.calls.append("await")
        return "hud look"

    def leave(self, map_id=teleport.STARSEA_MAP, *, map_unknown_ok=False):
        self.calls.append("leave unknown_ok" if map_unknown_ok else "leave")
        outcome = (self._leave.pop(0) if self._leave else True) if self._leave is not None else self._leave_all
        if isinstance(outcome, Exception):
            raise outcome
        return "hud look" if outcome else None


ACCOUNT = "0123456789abcdef"  # the account key android.account.identify gives in these runs
CONFIRM_FRAME = SimpleNamespace(index=-1)  # the fresh HUD capture an account confirmation is made on


class Accounts:
    """Stand-in for android.account in the route's tests: ``identify(rt)`` (default: a Binding of ACCOUNT) and
    ``confirm(rt, binding)`` (default: the same account on CONFIRM_FRAME), the confirmations counted."""
    Unidentified = account.Unidentified
    refusal = staticmethod(account.refusal)

    def __init__(self, identify=None, confirm=None):
        self._identify = identify or (lambda rt: account.Binding(ACCOUNT, SimpleNamespace(index=-2)))
        self._confirm = confirm or (lambda rt, binding: account.Binding(binding.key, CONFIRM_FRAME))
        self.confirms = 0

    def identify(self, rt):
        return self._identify(rt)

    def confirm(self, rt, binding):
        self.confirms += 1
        return self._confirm(rt, binding)
SAFE_NOON = __import__("datetime").datetime(2026, 11, 26, 4, 0, tzinfo=__import__("datetime").timezone.utc)  # 12:00 UTC+8


SOULS3 = Card("rung", 30, ((3, 3), (30, 30), (100, 100)))  # 星之魄 3/3: the day's crystals collected


def route_run(cards, *, chosen=3, outcome="arrived", transient=None, ring=True, record=None, leave=True,
              user_stop=False, stop_after_walk=False, clock=None, identify=None, options=None, states=(),
              away=True, failing=(), refusal=None, walk_ends_at_hub=False):
    """crystal_route.run (the product flow, Run.run; ``options``: the dev options) with the map, the bells, the walk
    and the scan's marker part faked. The route choice is the real crystal_scan.Scan.choose(product=True) up to its
    zoomed scan: the card, the day's first press at the hub (``away``: the minimap fix puts the character elsewhere
    until a teleport to the hub) and its record and day rules. Scan.zoomed is a stand-in: the teleport to the scan
    point, one further press there, the map opened, the card read and kept, the outcome ("selected", ``chosen``) or,
    for None, ("nothing", None), the map left. ``refusal``: the walker's float plan refusing the chosen route;
    ``user_stop``: True, or a function of the map calls so far, for the published stop; ``walk_ends_at_hub``: the
    minimap fix after the walk puts the character at the hub.
    Returns (result, rt, map calls, rings) with rings [(point name, extra)]; rt.walks [(route, hint, len(calls) when
    the walk began)], rt.chooses (Scan.choose calls), rt.run (the Run) and rt.captured (the capture states)."""
    from android import crystal_markers, crystal_scan, route_resume
    Run, Scan = crystal_route.Run, crystal_scan.Scan
    rt = SimpleNamespace(stopped=False, logs=[], _frame_still_valid=Mock(return_value=True),
                         pause=Mock(return_value=True), diagnostic=Mock(), TOUCH_KEY_ATTEMPTS=3)
    rt.log = lambda text, detail=False: rt.logs.append(text)
    record = record or crystal_route.BellRecord(tempfile.mkdtemp(), ACCOUNT)
    run = Run(rt, reader=READER, world=FakeWorld(), io=HudIo(), record=record, accounts=Accounts(identify=identify))
    run.map = FakeMap(cards, leave=leave, states=states, failing=failing)
    calls = run.map.calls
    rings, rt.walks, rt.chooses, rt.run, rt.captured = [], [], [], run, run.map.captured
    times = list(clock) if clock is not None else [SAFE_NOON]
    original_choose = Scan.choose

    def fake_ring(self, point, day, *, extra=False):
        rings.append((point["name"], extra))
        if not extra:
            record.mark(day, "pressed")
        self.bell_lift = 0.0
        return ring

    def fake_at_point(self, obs, point):
        # at a point: after a teleport there with no walk or other teleport since; at the hub also (``away`` False)
        # from the start until the first walk or teleport elsewhere
        moves = [(i, c) for i, c in enumerate(calls) if c.startswith("transport ")]
        moves += [(w[2] - 0.5, f"transport {crystal_route.HUB}" if walk_ends_at_hub else "walk") for w in rt.walks]
        if not moves:
            return point["name"] == crystal_route.HUB and not away
        return max(moves)[1] == f"transport {point['name']}"

    def fake_zoomed(scan, choice, day, refusals):
        point = crystal_route.checkpoint(crystal_markers.SCAN_POINT)
        if scan.run.map.transport(point) is None or not scan.run.ring(point, day, extra=True):
            return False
        if not scan.starsea_map(teleport.STARSEA_MAP):
            return False
        card = scan.run.map.card(unknown_ok=True)
        scan.keep_card(card)
        scan.outcome = (crystal_markers.SELECTED, chosen) if chosen is not None else (crystal_markers.NOTHING, None)
        return scan.run.map.leave() is not None and chosen is not None

    def spied_choose(scan, product=False):
        rt.chooses.append(product)
        return original_choose(scan, product=product)

    def fake_walk(self, route, hint):
        rt.walks.append((route, hint, len(calls)))
        result = SimpleNamespace(outcome=outcome, ok=outcome == "arrived", transient=transient,
                                 message="已到达目标位置。", attempted=3, confirmed=3)
        return route_resume.RouteWalk(result)

    def published():
        if callable(user_stop):
            return user_stop(calls)
        return user_stop or (stop_after_walk and bool(rt.walks))
    with patch.object(Run, "ring", fake_ring), patch.object(Run, "walk", fake_walk), \
            patch.object(Run, "at_point", fake_at_point), patch.object(Scan, "zoomed", fake_zoomed), \
            patch.object(Scan, "choose", spied_choose), patch.object(Scan, "cinematic", lambda self: True), \
            patch.object(Scan, "keep", lambda self, name, frame: f"{name}.png"), \
            patch.object(crystal_markers, "templates", lambda resource=None: (None, None)), \
            patch.object(crystal_markers, "classify", lambda *a, **k: []), \
            patch("android.teleport.region_card", lambda recognize: recognize), \
            patch("android.paths.android_output_dir", side_effect=lambda *parts: Path(tempfile.mkdtemp())), \
            patch("android.device.android_user_stop", side_effect=lambda *a, **k: published()), \
            patch.object(crystal_route, "now_utc", side_effect=lambda: times.pop(0) if len(times) > 1 else times[0]), \
            patch.object(crystal_route, "Run", side_effect=lambda rt_: run), reports(rt), \
            (patch("android.move.float_plan", return_value=refusal) if refusal else contextlib.nullcontext()):
        result = crystal_route.run(rt, {"kind": "android_crystal_route", **(options or {})})
    return result, rt, calls, rings


def reports(rt, during_write=None):
    """teleport.announce's file write and display stubbed: shown texts go to rt.logs (as say's do);
    ``during_write()`` runs inside the write (a stop published then)."""
    stack = contextlib.ExitStack()
    stack.enter_context(patch("android.registration.write_message",
                              side_effect=lambda text, display, report=None: during_write and during_write()))
    stack.enter_context(patch.object(teleport, "show", side_effect=lambda rt_, text: rt_.logs.append(text)))
    return stack


RUNG4 = Card("rung", 4, ((3, 0), (30, 4), (100, 0)))
RUNG9 = Card("rung", 9, ((3, 1), (30, 9), (100, 3)))


class TeleportLookTests(unittest.TestCase):
    """The dev-only teleport-and-look (crystal-route entry with look=<point>): one teleport, frames saved and judged,
    nothing else (no bell, no walk, no second teleport, no tap after the arrival)."""

    def run_look(self, options, *, transport=None, frames=3, identified=None, fix=(1300.0, 997.4, True), state="hud"):
        from android.minimap import Fix
        if identified is None:
            identified = SimpleNamespace(key=account.account_key("123456789"))
        rt = SimpleNamespace(stopped=False, logs=[], diagnostic=Mock(), pause=Mock(return_value=True))
        rt.log = lambda text, detail=False: rt.logs.append(text)
        bar = ("前往银岸沙滩了解大喵的神秘计划",)
        look = teleport.Look(0.0, Screen("hud", {"duck": [30, 18, 54, 54]}), np.zeros((720, 1280, 3), np.uint8),
                             lambda *a: None, state)
        reader = SimpleNamespace(map_id="starsea", present=lambda f: True,
                                 fix=lambda *a: Fix(fix[0], fix[1], 0.8, 0.0, 1.0, fix[2]))
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MAANIKKI_DATA_DIR": folder}), \
                patch.object(teleport.Teleport, "transport", side_effect=transport or (lambda self, cp: (1, 2)),
                             autospec=True) as moved, \
                patch.object(teleport.Teleport, "capture", return_value=look) as captured, \
                patch("android.minimap.MinimapReader", return_value=reader), \
                patch("android.move.classify", return_value=move.Verdict("hud", "", bar, (), True)), \
                patch.object(crystal_route.Run, "ring") as ring, patch.object(crystal_route.Run, "walk") as walk, \
                patch.object(account, "identify", **({"side_effect": identified} if callable(identified)
                                                     else {"return_value": identified})) as told, reports(rt):
            result = crystal_route.run(rt, {"kind": "android_crystal_route", **options})
            records = [json.loads(line) for path in Path(folder).rglob("look.jsonl")
                       for line in path.read_text(encoding="utf-8").splitlines()]
            images = sorted(path.name for path in Path(folder).rglob("*-look.png"))
        ring.assert_not_called()
        walk.assert_not_called()
        self.told = told
        return result, rt, moved, captured, records, images

    def test_one_teleport_then_frames_saved_and_judged(self):
        result, rt, moved, captured, records, images = self.run_look({"look": "星梦群屿·主岛"})
        self.assertTrue(result, rt.logs)
        self.assertEqual(moved.call_count, 1)
        self.assertEqual(moved.call_args.args[1]["name"], "星梦群屿·主岛")
        self.assertEqual(captured.call_count, teleport_look.LOOK_FRAMES + 1)  # the already-there check's frame first
        self.assertEqual(images, ["00-look.png", "01-look.png", "02-look.png"])
        self.assertEqual([r["tracker"] for r in records], [["前往银岸沙滩了解大喵的神秘计划"]] * 3)
        self.assertTrue(all("first_frame_rule" in r and "fix" in r for r in records))

    def test_already_there_opens_no_map_and_sends_nothing_then_looks(self):
        # 12-11 22:51: look=无界枢纽 with the character at the hub opened the map and refused the icon its own arrow
        # covered; with a trusted fix within LOOK_THERE_U of the point nothing is sent and the frames are still taken
        result, rt, moved, captured, records, images = self.run_look({"look": "星梦群屿·主岛"}, fix=(1435.5, 998.5, True))
        self.assertTrue(result, rt.logs)
        self.assertEqual(moved.call_count, 0)
        self.assertEqual(captured.call_count, teleport_look.LOOK_FRAMES + 1)
        self.assertEqual(len(records), teleport_look.LOOK_FRAMES)
        self.assertTrue(any("已经在那里" in text for text in rt.logs), rt.logs)

    def test_not_already_there_teleports_as_before(self):
        # one mutation per condition of the check: the fix untrusted, beyond LOOK_THERE_U, the frame not the HUD
        for kwargs in ({"fix": (1433.7, 997.4, False)}, {"fix": (1433.7 + teleport_look.LOOK_THERE_U + 0.3, 997.4, True)},
                       {"fix": (1433.7, 997.4, True), "state": "map"}):
            with self.subTest(**kwargs):
                result, rt, moved, captured, records, images = self.run_look({"look": "星梦群屿·主岛"}, **kwargs)
                self.assertEqual(moved.call_count, 1)
                self.assertFalse(any("已经在那里" in text for text in rt.logs), rt.logs)

    def test_the_account_is_told_before_the_teleport_and_an_unknown_one_stops_before_any_tap(self):
        # the far-bar record is per account (android.far_bar): the look run identifies first, nothing sent
        result, rt, moved, captured, records, images = self.run_look({"look": "无界枢纽"})
        self.assertTrue(result, rt.logs)
        self.told.assert_called_once()
        self.assertEqual(rt.android_account_key, account.account_key("123456789"))

        def unknown(rt_):
            raise account.Unidentified("左下角没有读到 UID", [np.zeros((720, 1280, 3), np.uint8)])
        result, rt, moved, captured, records, images = self.run_look({"look": "无界枢纽"}, identified=unknown)
        self.assertFalse(result)
        self.assertEqual((moved.call_count, captured.call_count), (0, 0))

    def test_the_point_panels_first_frame_is_kept_masked_and_nothing_else_changes(self):
        frame = np.full((720, 1280, 3), 200, np.uint8)
        panel = teleport.Look(0.0, None, frame, None, "panel")
        rt = SimpleNamespace(stopped=False)
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MAANIKKI_DATA_DIR": folder}), \
                patch.object(teleport.Teleport, "select", return_value=panel) as base:
            tp = teleport_look.LookTeleport(rt)
            self.assertIs(tp.select("无界枢纽", 1.0, 2.0, "pose"), panel)
            base.assert_called_once_with("无界枢纽", 1.0, 2.0, "pose")
            saved = list(Path(folder).rglob("panel.png"))
            self.assertEqual(len(saved), 1)
            import cv2
            image = cv2.imread(str(saved[0]))
            self.assertEqual(int(image[700, 50].max()), 0)  # the HUD's UID corner masked
            self.assertEqual(int(image[310, 1000].max()), 0)  # the menu profile panel's UID place masked
        with patch.object(teleport.Teleport, "select", return_value=None):
            self.assertIsNone(teleport_look.LookTeleport(rt).select("无界枢纽", 1.0, 2.0, "pose"))

    def test_a_refused_arrival_stops_with_its_frame_saved_and_an_unknown_point_does_nothing(self):
        frame = np.zeros((720, 1280, 3), np.uint8)

        def refused(self, cp):
            raise Stop("传送之后大世界上任务栏的位置有多余的文字", [frame])
        result, rt, moved, captured, records, images = self.run_look({"look": "星梦群屿·主岛"}, transport=refused)
        self.assertFalse(result)
        rt.diagnostic.assert_called_once()
        self.assertEqual((captured.call_count, records, images), (1, [], []))  # only the already-there check's frame
        result, rt, moved, captured, records, images = self.run_look({"look": "不存在的点"})
        self.assertFalse(result)
        self.assertEqual((moved.call_count, captured.call_count), (0, 0))


class RouteTests(unittest.TestCase):
    """The crystals task (Run.run): the account, the route choice (crystal_scan.Scan.choose(product=True): the card,
    the day's first press, the zoomed scan), routes 2 and 3 walked, the card after, the hub."""

    def test_the_account_is_told_before_anything(self):
        # Account review round 1, finding 1: an unreadable or disagreeing UID stops the run before the map opens,
        # whatever the card would say: no capture, no transport, no press, no record, no scan.
        for reason in ("左下角没有读到 UID", "两张截图上读到的 UID 不一样"):
            def unidentified(rt_, reason=reason):
                raise account.Unidentified(reason, ["hud frame"])
            for cards in ([Card("not_rung")], [RUNG4, RUNG9], [SOULS3]):
                with self.subTest(reason=reason, card=cards[0].kind):
                    record = crystal_route.BellRecord(tempfile.mkdtemp(), ACCOUNT)
                    result, rt, calls, rings = route_run(cards, identify=unidentified, record=record)
                    self.assertFalse(result)
                    self.assertEqual((calls, rings, rt.captured, rt.chooses, rt.walks), ([], [], [], [], []))
                    self.assertIn(f"认不出现在登录的是哪个游戏账号（{reason}），不知道是哪个账号的按铃记录，没有开始",
                                  rt.logs[-1])
                    self.assertEqual(rt.diagnostic.call_args.kwargs["image"], "hud frame")
                    self.assertFalse(record.path.exists())
        result, rt, calls, rings = route_run([Card("not_rung")], identify=lambda rt_: None)  # stopped: nothing more
        self.assertEqual((result, calls, rings, rt.captured, rt.chooses), (False, [], [], [], []))
        # the dev route too
        result, rt, calls, rings = route_run([RUNG4], identify=lambda rt_: None, options={"route": "3"})
        self.assertEqual((result, calls, rt.captured), (False, [], []))

    def test_not_rung_first_press_at_the_hub_then_the_scan_and_route_3(self):
        result, rt, calls, rings = route_run([Card("not_rung"), RUNG4, RUNG4, RUNG9])
        self.assertTrue(result, rt.logs)
        self.assertEqual(rt.chooses, [True])  # the product's choice: its day limit, the account not told again
        self.assertEqual(rings, [("无界枢纽", False), (MAIN["name"], True)])
        self.assertEqual(calls, ["open", "card", "leave", "clean_hud", "transport 无界枢纽", "clean_hud",
                                 "open starsea", "card", "leave", "clean_hud",
                                 "transport 星梦群屿·主岛", "open starsea", "card", "leave",
                                 "open starsea", "region", "card", "leave", "transport 无界枢纽"])
        self.assertIn("星光结晶：路线前 4/30，路线后 9/30（本趟 +5）。星之魄 1/3。", rt.logs)
        self.assertIn("已传送回无界枢纽。", rt.logs)
        self.assertEqual(rt.run.extra_per_day, crystal_route.EXTRA_PER_DAY)

    def test_chosen_route_3_walks_from_the_scan_point_without_a_teleport(self):
        from navigation.models import load_route
        result, rt, calls, rings = route_run([RUNG4, RUNG4, RUNG9], chosen=3)
        self.assertTrue(result, rt.logs)
        self.assertEqual(rings, [(MAIN["name"], True)])  # rung: no first press, no hub before the scan
        (route, hint, at), = rt.walks
        self.assertEqual(route.id, "xinghai_crystal_3")
        expected = move.route_goals(load_route(ROOT / "resource", "xinghai_crystal_3"))
        self.assertEqual(move.route_goals(route), expected)
        self.assertEqual(hint, (MAIN["x"], MAIN["y"]))  # the scan point's x,y: the scan left the character there
        self.assertEqual(calls.count("transport 星梦群屿·主岛"), 1)  # the scan's own, none for the route's start
        self.assertEqual(calls[:at], ["open", "card", "leave", "transport 星梦群屿·主岛", "open starsea", "card",
                                      "leave"])
        self.assertEqual(calls[at:], ["open starsea", "region", "card", "leave", "transport 无界枢纽"])  # card, hub

    def test_chosen_route_2_teleports_to_its_start_first(self):
        result, rt, calls, rings = route_run([RUNG4, RUNG4, RUNG9], chosen=2)
        self.assertTrue(result, rt.logs)
        (route, hint, at), = rt.walks
        self.assertEqual(route.id, "xinghai_crystal_2")
        self.assertEqual(hint, (HUB["x"], HUB["y"]))
        self.assertEqual(calls[at - 1], "transport 无界枢纽")  # the route's start, right before the walk
        self.assertEqual(calls[at:], ["open starsea", "region", "card", "leave", "transport 无界枢纽"])

    def test_a_route_not_walked_is_announced_and_the_character_sent_to_the_hub(self):
        for chosen in (5, 1, 8):
            with self.subTest(chosen=chosen):
                result, rt, calls, rings = route_run([RUNG4, RUNG4], chosen=chosen)
                self.assertFalse(result)
                self.assertEqual(rt.walks, [])
                self.assertEqual(calls[-1], "transport 无界枢纽")
                self.assertEqual([c for c in calls if c.startswith("transport")],
                                 ["transport 星梦群屿·主岛", "transport 无界枢纽"])  # the scan's, then the hub
                self.assertTrue(any(f"选到的是 {chosen} 号路线" in line and "没有走" in line for line in rt.logs),
                                rt.logs)

    def test_no_route_chosen_walks_nothing(self):
        result, rt, calls, rings = route_run([RUNG4, RUNG4], chosen=None)
        self.assertFalse(result)
        self.assertEqual(rt.walks, [])
        self.assertNotIn("transport 无界枢纽", calls)

    def test_three_souls_is_already_collected_nothing_pressed_nothing_walked(self):
        result, rt, calls, rings = route_run([SOULS3])
        self.assertTrue(result, rt.logs)
        self.assertEqual(calls, ["open", "card", "leave"])  # no teleport
        self.assertEqual((rings, rt.walks), ([], []))
        self.assertIn("今天的星光结晶已经收完（星之魄 3/3），没有摇铃，也没有走路线。", rt.logs)
        # 3/3 once the day's first press rang: no further press, no walk, no teleport after it
        result, rt, calls, rings = route_run([Card("not_rung"), SOULS3])
        self.assertTrue(result, rt.logs)
        self.assertEqual((rings, rt.walks), ([("无界枢纽", False)], []))
        self.assertEqual(calls[-3:], ["open starsea", "card", "leave"])

    def test_an_attempt_recorded_today_is_never_pressed_again(self):
        # Review round 1, finding 2: a second run (restart) the same game day with the card still not rung.
        record = crystal_route.BellRecord(tempfile.mkdtemp(), ACCOUNT)
        _result, _rt, _calls, rings = route_run([Card("not_rung"), Card("not_rung")], record=record)
        self.assertEqual(rings, [("无界枢纽", False)])
        result, rt, calls, rings = route_run([Card("not_rung")], record=record)
        self.assertFalse(result)
        self.assertEqual((rings, rt.walks), ([], []))
        self.assertEqual(calls, ["open", "card"])
        self.assertIn(crystal_route.MANUAL, rt.logs[-1])
        self.assertEqual(rt.diagnostic.call_args.kwargs["image"], "card frame")

    def test_another_accounts_attempt_does_not_block_this_one(self):
        root = tempfile.mkdtemp()
        crystal_route.BellRecord(root, "fedcba9876543210").mark(DAY, "pressed")
        record = crystal_route.BellRecord(root, ACCOUNT)
        _result, _rt, _calls, rings = route_run([Card("not_rung"), RUNG4, RUNG4, RUNG9], record=record)
        self.assertEqual(rings[0], ("无界枢纽", False))

    def test_an_unreadable_card_stops_before_any_teleport_or_bell(self):
        result, rt, calls, rings = route_run([Stop("读不出地图卡片", ["frame"])])
        self.assertFalse(result)
        self.assertEqual((rings, rt.walks), ([], []))
        self.assertEqual(calls, ["open", "card"])
        rt.diagnostic.assert_called_once()

    def test_still_not_rung_after_the_bell_stops_without_a_second_press(self):
        result, rt, calls, rings = route_run([Card("not_rung"), Card("not_rung")])
        self.assertFalse(result)
        self.assertEqual(rings, [("无界枢纽", False)])
        self.assertNotIn("transport 星梦群屿·主岛", calls)
        self.assertEqual(rt.walks, [])
        self.assertEqual(rt.diagnostic.call_args.kwargs["image"], "card frame")

    def test_a_stop_in_the_choice_closes_the_map_only_when_it_shows_and_never_after_a_user_stop(self):
        stop = Stop("读不出地图卡片", ["frame"])
        # the start's capture (the open world), then the map page after the stop: left by its back arrow
        result, rt, calls, rings = route_run([stop], states=("hud", "map"))
        self.assertFalse(result)
        self.assertEqual((calls, rt.captured), (["open", "card", "leave unknown_ok"], ["hud", "map"]))
        for state in ("hud", "menu", "panel", "other"):  # any other screen: looked at, nothing tapped
            with self.subTest(state=state):
                result, rt, calls, rings = route_run([Stop("读不出地图卡片", ["frame"])], states=("hud", state))
                self.assertEqual((calls, rt.captured), (["open", "card"], ["hud", state]))
        # a user stop published when the card was read: nothing captured or tapped after it
        result, rt, calls, rings = route_run([Stop("读不出地图卡片", ["frame"])], states=("hud", "map"),
                                             user_stop=lambda calls_: "card" in calls_)
        self.assertFalse(result)
        self.assertEqual((calls, rt.captured), (["open", "card"], ["hud"]))
        # no route chosen (the scan left the map itself): looked at once more, nothing tapped on the open world
        result, rt, calls, rings = route_run([RUNG4, RUNG4], chosen=None)
        self.assertEqual(rt.captured, ["hud", "hud"])
        self.assertNotIn("leave unknown_ok", calls)

    def test_close_map_taps_the_back_arrow_only_on_the_map_page(self):
        rt = SimpleNamespace(stopped=False, logs=[])
        rt.log = lambda text, detail=False: rt.logs.append(text)
        for state, stopped, expected in (("map", False, ["leave unknown_ok"]), ("hud", False, []),
                                         ("menu", False, []), ("map", True, [])):
            with self.subTest(state=state, stopped=stopped):
                run = crystal_route.Run(rt, reader=READER, world=FakeWorld(), io=HudIo())
                run.map = FakeMap([], states=[state])
                with patch("android.device.android_user_stop", return_value=stopped):
                    run.close_map()
                self.assertEqual(run.map.calls, expected)
                self.assertEqual(run.map.captured, [] if stopped else [state])  # a user stop: not even a capture
        run = crystal_route.Run(rt, reader=READER, world=FakeWorld(), io=HudIo())
        run.map = FakeMap([], states=["map"], leave=Stop("返回箭头没有点到", ["exit"]))
        with patch("android.device.android_user_stop", return_value=False):
            run.close_map()  # the stop being reported stays the one that counts
        self.assertIn("停下以后关地图没有成功：返回箭头没有点到", rt.logs[-1])

    def test_a_route_the_walker_refuses_is_not_teleported_to_or_walked(self):
        # (The old «refused before the account» order cannot hold: the route is known only after the scan.)
        for chosen, options in ((3, None), (2, None), (2, {"route": "2"})):
            with self.subTest(chosen=chosen, options=options):
                result, rt, calls, rings = route_run([RUNG4, RUNG4, RUNG9], chosen=chosen, options=options,
                                                     refusal="第 12 个点的漂浮跳太长")
                self.assertFalse(result)
                self.assertEqual(rt.walks, [])
                self.assertEqual(calls[-1], "leave")  # the choice's last step: no teleport to the start or the hub
                self.assertIn("第 12 个点的漂浮跳太长", rt.logs[-1])

    def test_after_a_walk_that_stopped_on_another_screen_nothing_more_is_sent(self):
        result, rt, calls, _rings = route_run([RUNG4, RUNG4], outcome="screen")
        self.assertFalse(result)
        self.assertEqual(rt.walks[0][2], len(calls))  # nothing after the walk
        self.assertIn("没有读到路线前后的星光结晶数量，收集情况没有看到。", rt.logs)

    def test_after_a_transient_stop_not_resumed_the_card_is_read_and_the_character_sent_to_the_hub(self):
        result, rt, calls, _rings = route_run([RUNG4, RUNG4, RUNG9], outcome="screen", transient="pickup")
        self.assertFalse(result)  # the walk did not arrive
        at = rt.walks[0][2]
        self.assertEqual(calls[at:], ["open starsea", "region", "card", "leave", "transport 无界枢纽"])
        self.assertIn("星光结晶：路线前 4/30，路线后 9/30（本趟 +5）。星之魄 1/3。", rt.logs)

    def test_success_needs_the_count_the_final_hud_the_hub_and_no_stop(self):
        # Review round 1, finding 9 (the leaves: the scan's after the card, its own after the markers, the route's).
        result, rt, _calls, _rings = route_run([RUNG4, RUNG4, Stop("读不出", ["final"])])
        self.assertFalse(result)
        self.assertEqual(rt.diagnostic.call_args.kwargs["image"], "final")
        result, rt, _calls, _rings = route_run([RUNG4, RUNG4, Card("unknown")])
        self.assertFalse(result)
        self.assertEqual(rt.diagnostic.call_args.kwargs["image"], "card frame")
        result, _rt, calls, _rings = route_run([RUNG4, RUNG4, RUNG9], leave=[True, True, False])
        self.assertFalse(result)
        self.assertNotIn("transport 无界枢纽", calls)
        result, rt, _calls, _rings = route_run([RUNG4, RUNG4, RUNG9], leave=[True, True, Stop("没有回到大世界", ["exit"])])
        self.assertFalse(result)
        self.assertEqual(rt.diagnostic.call_args.kwargs["image"], "exit")
        result, _rt, _calls, _rings = route_run([RUNG4, RUNG4, RUNG9], user_stop=True)
        self.assertFalse(result)
        result, rt, calls, _rings = route_run([RUNG4, RUNG4, RUNG9], outcome="blocked")
        self.assertFalse(result)  # counts read, but the walk did not arrive
        self.assertEqual(calls[-1], "transport 无界枢纽")
        result, rt, calls, _rings = route_run([RUNG4, RUNG4, RUNG9], failing=("无界枢纽",))
        self.assertFalse(result)  # the hub not reached
        self.assertNotIn("已传送回无界枢纽。", rt.logs)

    def test_a_stop_published_during_the_walk_reports_nothing(self):
        # Review round 2, finding 11: published while the walk ran (rt.stopped still False): no result reported.
        result, rt, calls, _rings = route_run([RUNG4, RUNG4, RUNG9], stop_after_walk=True)
        self.assertFalse(result)
        self.assertFalse(any("路线前" in line or "收集情况" in line for line in rt.logs), rt.logs)
        self.assertEqual(rt.walks[0][2], len(calls))

    def test_the_walk_result_is_not_logged_after_a_stop_published_during_its_write(self):
        rt = SimpleNamespace(stopped=False, logs=[])
        rt.log = lambda text, detail=False: rt.logs.append(text)
        published = []

        class Io:
            def __init__(self, rt_, folder):
                pass

            def record(self, kind, record, frame):
                if kind == "result":
                    published.append(True)  # the stop lands while the result is being written
        walker = Mock()
        walker.return_value.walk.return_value = SimpleNamespace(outcome="arrived", ok=True, message="已到达目标位置。",
                                                                position=(1, 2), attempted=3, confirmed=3,
                                                                floated=(), transient=None)
        run = crystal_route.Run(rt, reader=READER, world=FakeWorld(), io=HudIo())
        route = SimpleNamespace(id="xinghai_crystal_3", map_id="starsea", start_radius=9, timeout=900, points=())
        with patch("android.walk_probe.DiagnosticIo", Io), patch("android.move.Walker", walker), \
                patch("android.move.route_goals", return_value=[]), reports(rt), \
                patch("android.device.android_user_stop", side_effect=lambda *a, **k: bool(published)):
            run.walk(route, (1, 2))
        self.assertEqual(rt.logs, [])
        self.assertEqual(walker.call_args.kwargs["map_id"], "starsea")  # the name-only rule knows the map (finding 6)

    def test_the_walk_goes_through_the_bounded_resume_with_the_route_s_goals(self):
        from android import route_resume
        rt = SimpleNamespace(stopped=False, logs=[])
        rt.log = lambda text, detail=False: rt.logs.append(text)
        records = []

        class Io:
            def __init__(self, rt_, folder):
                pass

            def record(self, kind, record, frame):
                records.append((kind, record))
        result = SimpleNamespace(outcome="arrived", ok=True, message="已到达目标位置。", position=(1, 2), attempted=3,
                                 confirmed=3, transient=None)
        walked = route_resume.RouteWalk(result, [{"reason": "拾取提示", "point": 7}])
        run = crystal_route.Run(rt, reader=READER, world=FakeWorld(), io=HudIo())
        route = crystal_route.load_crystal_route(2)
        with patch("android.walk_probe.DiagnosticIo", Io), \
                patch("android.route_resume.walk", return_value=walked) as walk, reports(rt), \
                patch("android.device.android_user_stop", return_value=False):
            self.assertIs(run.walk(route, (HUB["x"], HUB["y"])), walked)
        args, kwargs = walk.call_args
        self.assertEqual(args[2], move.route_goals(route))
        self.assertEqual((args[3], args[4]), ((HUB["x"], HUB["y"]), route.timeout))
        self.assertEqual((kwargs["start_radius"], kwargs["map_id"]), (route.start_radius, "starsea"))
        self.assertEqual(records[-1][1]["resumes"], walked.resumes)
        self.assertTrue(rt.logs[-1].startswith("2 号路线：已到达目标位置。"), rt.logs)
        self.assertIn("途中自动接着走了 1 次：拾取提示（第 7 个点）。", rt.logs[-1])

    def test_a_stop_published_during_the_message_write_displays_nothing(self):
        # Route review round 3, finding 10: the stop lands inside the message file write of 「本趟 +5」 (and of the
        # walk's arrival): nothing is displayed. Without a stop it is written (no display text, marked as a report)
        # and then displayed.
        published = []
        rt = SimpleNamespace(stopped=False, logs=[])
        rt.log = lambda text, detail=False: rt.logs.append(text)
        run = crystal_route.Run(rt, reader=READER, world=FakeWorld(), io=HudIo())
        with reports(rt, during_write=lambda: published.append(True)), \
                patch("android.device.android_user_stop", side_effect=lambda *a, **k: bool(published)):
            run.report(4, 9)
        self.assertEqual(rt.logs, [])
        with reports(rt), patch("android.device.android_user_stop", return_value=False), \
                patch("android.registration.write_message") as write:
            self.assertTrue(teleport.announce(rt, "星光结晶：路线前 4/30，路线后 9/30（本趟 +5）。"))
        write.assert_called_once_with("星光结晶：路线前 4/30，路线后 9/30（本趟 +5）。", None,
                                      report="星光结晶：路线前 4/30，路线后 9/30（本趟 +5）。")
        self.assertEqual(rt.logs, ["星光结晶：路线前 4/30，路线后 9/30（本趟 +5）。"])

    def test_the_card_and_the_press_belong_to_one_day(self):
        import datetime as dt
        near_reset = dt.datetime(2026, 11, 26, 20, 5, tzinfo=dt.timezone.utc)  # 04:05 UTC+8
        result, rt, calls, rings = route_run([Card("not_rung")], clock=[near_reset])
        self.assertFalse(result)
        self.assertEqual((rings, calls), ([], ["open", "card"]))
        self.assertIn("太近", rt.logs[-1])
        next_day = dt.datetime(2026, 11, 26, 21, 0, tzinfo=dt.timezone.utc)  # the card read before 04:00, then 05:00
        result, rt, calls, rings = route_run([Card("not_rung"), RUNG4], clock=[SAFE_NOON, SAFE_NOON, next_day])
        self.assertFalse(result)
        self.assertEqual(rings, [("无界枢纽", False)])
        self.assertIn("过了每日 4 点重置", rt.logs[-1])
        self.assertEqual(rt.walks, [])

    def test_dev_route_3_skips_the_bell_and_the_scan(self):
        result, rt, calls, rings = route_run([RUNG4, RUNG9], options={"route": "3"})
        self.assertTrue(result, rt.logs)
        self.assertEqual((rings, rt.chooses), ([], []))  # no bell, no Scan.choose (so no markers)
        self.assertNotIn("clean_hud", calls)
        (route, hint, at), = rt.walks
        self.assertEqual((route.id, hint), ("xinghai_crystal_3", (MAIN["x"], MAIN["y"])))
        # the card read for the count, the map left, the route's start (a teleport: the scan did not put it there)
        self.assertEqual(calls[:at], ["open", "card", "leave", "transport 星梦群屿·主岛"])
        self.assertEqual(calls[at:], ["open starsea", "region", "card", "leave", "transport 无界枢纽"])
        # the start on the map page is refused (Scan.refuse_on_map); the route's start and the hub each looked at
        # first for a character already there (Run.already_at)
        self.assertEqual(rt.captured, ["hud", "hud", "hud"])
        self.assertIn("星光结晶：路线前 4/30，路线后 9/30（本趟 +5）。星之魄 1/3。", rt.logs)

    def test_dev_route_2_starts_at_the_hub(self):
        result, rt, calls, rings = route_run([RUNG4, RUNG9], options={"route": " 2 "})
        self.assertTrue(result, rt.logs)
        self.assertEqual((rings, rt.chooses), ([], []))
        (route, hint, at), = rt.walks
        self.assertEqual((route.id, hint), ("xinghai_crystal_2", (HUB["x"], HUB["y"])))
        self.assertEqual(calls[:at], ["open", "card", "leave", "transport 无界枢纽"])

    def test_an_unconfirmed_end_is_decided_by_the_card(self):
        # the orchestrator 12-10 08:4x: the walk's end not confirmed is no stop; the card read after it decides
        from android import move
        result, rt, calls, rings = route_run([RUNG4, SOULS3], options={"route": "3"}, outcome=move.END_UNCONFIRMED)
        self.assertTrue(result, rt.logs)
        self.assertIn("终点位置未确认：卡片上星之魄 3/3，算作完成。", rt.logs)
        self.assertEqual(calls[-1], "transport 无界枢纽")
        self.assertEqual(len(rt.walks), 1)
        result, rt, calls, rings = route_run([RUNG4, RUNG9], options={"route": "3"}, outcome=move.END_UNCONFIRMED)
        self.assertFalse(result)
        self.assertIn("终点位置未确认：按上面卡片的数量报告，没有重走。", rt.logs)
        self.assertIn("星光结晶：路线前 4/30，路线后 9/30（本趟 +5）。星之魄 1/3。", rt.logs)
        self.assertEqual((len(rt.walks), calls[-1]), (1, "transport 无界枢纽"))
        result, rt, calls, rings = route_run([RUNG4, SOULS3], options={"route": "3"}, outcome="lost")
        self.assertFalse(result)  # any other stop stays what it is, whatever the card says
        self.assertFalse(any("终点位置未确认" in line for line in rt.logs))

    def test_at_point_needs_a_trusted_fix_without_a_ridge_reading_near_the_point(self):
        rt = SimpleNamespace(stopped=False, logs=[], log=lambda text, detail=False: None)
        cases = ((True, dict(reliable=True, ridge=None, x=HUB["x"] + 10, y=HUB["y"] - 10), True),
                 (False, dict(reliable=True, ridge=None, x=HUB["x"], y=HUB["y"]), False),  # no minimap
                 (True, dict(reliable=False, ridge=None, x=HUB["x"], y=HUB["y"]), False),
                 (True, dict(reliable=True, ridge=(1.0, 2.0), x=HUB["x"], y=HUB["y"]), False),
                 (True, dict(reliable=True, ridge=None, x=HUB["x"] + crystal_route.AT_POINT_U + 1, y=HUB["y"]), False))
        for present, fix, expected in cases:
            with self.subTest(present=present, fix=fix):
                reader = SimpleNamespace(present=lambda frame, p=present: p,
                                         fix=lambda frame, point, radius, f=fix: SimpleNamespace(**f))
                run = crystal_route.Run(rt, reader=reader, world=FakeWorld(), io=HudIo(),
                                        record=crystal_route.BellRecord(tempfile.mkdtemp(), ACCOUNT),
                                        accounts=Accounts())
                self.assertIs(run.at_point(SimpleNamespace(frame="hud frame"), HUB), expected)

    def test_a_character_already_at_a_teleports_point_is_not_teleported(self):
        # 12-10 07:41: standing at the hub, the character's arrow covered the hub's pillar icon on the map and the
        # teleport stopped on "icon not as expected" (the orchestrator 12-10 07:5x: skip it when a fix puts it there)
        result, rt, calls, rings = route_run([RUNG4, RUNG9], options={"route": "2"}, away=False)
        self.assertTrue(result, rt.logs)
        (route, hint, at), = rt.walks
        self.assertEqual((route.id, hint), ("xinghai_crystal_2", (HUB["x"], HUB["y"])))
        self.assertEqual(calls[:at], ["open", "card", "leave"])  # no teleport to the route's start
        self.assertIn("角色已经在无界枢纽，没有传送。", rt.logs)
        self.assertEqual(calls[at:][-1], "transport 无界枢纽")  # the walk ended elsewhere: back by teleport
        self.assertIn("已传送回无界枢纽。", rt.logs)
        result, rt, calls, rings = route_run([RUNG4, RUNG9], options={"route": "3"}, walk_ends_at_hub=True)
        self.assertTrue(result, rt.logs)
        (route, hint, at), = rt.walks
        self.assertEqual(calls[at:], ["open starsea", "region", "card", "leave"])  # no teleport back
        self.assertIn("角色已经在无界枢纽，没有再传送。", rt.logs)
        self.assertNotIn("已传送回无界枢纽。", rt.logs)
        for states in (["hud", "map"], ["hud", "transition"]):  # the open world must show for the skip
            with self.subTest(states=states):
                result, rt, calls, rings = route_run([RUNG4, RUNG9], options={"route": "2"}, away=False, states=states)
                (route, hint, at), = rt.walks
                self.assertEqual(calls[:at], ["open", "card", "leave", "transport 无界枢纽"])

    def test_dev_route_on_the_map_page_or_with_an_unreadable_card_does_nothing_more(self):
        for options in ({"route": "3"}, None):  # the product's choice refuses the same way
            with self.subTest(options=options):
                result, rt, calls, rings = route_run([RUNG4], options=options, states=("map", "map"))
                self.assertFalse(result)
                # refused at the start, before close_map can apply: no card, no bell, no walk, nothing tapped (as
                # the refusal's text says)
                self.assertEqual((calls, rings, rt.walks), ([], [], []))
                self.assertIn("开始时画面是地图页面", rt.logs[-1])
        result, rt, calls, rings = route_run([Stop("读不出地图卡片", ["frame"])], options={"route": "3"})
        self.assertFalse(result)
        self.assertEqual((calls, rt.walks), (["open", "card"], []))

    def test_wrong_options_are_refused_before_anything(self):
        # (The old «off Android nothing runs» half is structural now: this package runs only in the Android agent,
        # and nikki.android.crystal_route needs the runner's switch first, EntryTests.)
        for options in ({"route": 6}, {"route": "4"}, {"route": "x"}, {"route": ""}, {"route": "7"},
                        {"route": "3", "scan": "card"}, {"route": "3", "walk": "3:5"}, {"x": "1"}):
            with self.subTest(options=options):
                rt = SimpleNamespace(stopped=False, logs=[])
                rt.log = lambda text, detail=False, rt=rt: rt.logs.append(text)
                with patch.object(crystal_route, "Run") as run, patch("android.crystal_scan.run") as scan, \
                        patch("android.crystal_walk.run") as walk:
                    self.assertFalse(crystal_route.run(rt, {"kind": "android_crystal_route", **options}))
                run.assert_not_called()
                scan.assert_not_called()
                walk.assert_not_called()
                self.assertEqual(len(rt.logs), 1)  # the refusal only: no notice either
                self.assertNotIn(crystal_route.NOTICE, rt.logs)
        rt = SimpleNamespace(stopped=False, logs=[])
        rt.log = lambda text, detail=False: rt.logs.append(text)
        with patch.object(crystal_route, "Run") as run:
            crystal_route.run(rt, {"kind": "android_crystal_route", "route": "x"})
        self.assertEqual(rt.logs, ["route 只能是 1、2、3、5，没有执行。"])

    def test_the_notices_come_first_in_order(self):
        for words in ("预览", "星之魄已经 3/3", "无界枢纽", "星梦群屿·主岛", "只走 2 号和 3 号路线", "不走",
                      "同一个游戏日最多 3 次", "传送回无界枢纽"):
            self.assertIn(words, crystal_route.NOTICE)
        self.assertNotIn("固定走 3 号路线", crystal_route.NOTICE)
        self.assertIn(str(crystal_route.EXTRA_PER_DAY), crystal_route.NOTICE)
        for words in ("每次运行最多接着走 5 次", "另算，每次运行最多 8 次", "什么都不点", "UID", "遮住", "logs/android/on_error/", "不要用「导出日志」"):
            self.assertIn(words, crystal_route.STOP_NOTE)
        for words in ("阻止再按一次", "手动打开星海地图", "手动摇一次铃", "不会有任何损失"):
            self.assertIn(words, crystal_route.BELL_NOTE)
        self.assertEqual(crystal_route.WALKED_ROUTES, (2, 3))
        _result, rt, _calls, _rings = route_run([RUNG4, RUNG4, RUNG9])
        self.assertEqual(rt.logs[:3], [crystal_route.NOTICE, crystal_route.STOP_NOTE, crystal_route.BELL_NOTE])
        _result, rt, _calls, _rings = route_run([RUNG4, RUNG9], options={"route": "3"})
        self.assertEqual(rt.logs[:3], [crystal_route.NOTICE, crystal_route.STOP_NOTE, crystal_route.BELL_NOTE])

    def test_the_crystal_count_and_the_route_loader(self):
        self.assertEqual(crystal_route.crystal_count(RUNG9), 9)
        for card in (None, Card("not_rung"), Card("unknown"), Card("rung", 0, ((3, 1),))):
            self.assertIsNone(crystal_route.crystal_count(card))
        self.assertEqual(crystal_route.ROUTE.format(number=3), "xinghai_crystal_3")
        for number in crystal_route.WALKED_ROUTES:
            route = crystal_route.load_crystal_route(number)  # the walker's float plan accepts the walked routes
            self.assertEqual((route.id, route.map_id), (f"xinghai_crystal_{number}", "starsea"))
        from navigation.models import NavigationError
        with patch("android.move.float_plan", return_value="漂浮跳太长"), self.assertRaises(NavigationError):
            crystal_route.load_crystal_route(3)
        with self.assertRaises(NavigationError):
            crystal_route.load_crystal_route(99)


DAY = __import__("datetime").date(2026, 11, 26)  # the game day of SAFE_NOON


class BellTests(unittest.TestCase):
    """Run.ring: one press, on HUD frames the walker accepts at the hub with the bell where it belongs, recorded first
    and kept unless the device input count shows nothing went down (review round 2, findings 1 and 2)."""

    def ring(self, kinds=(), regions=None, *, at_hub=True, bell_box=(593, 590, 47, 47), outcomes=(True,),
             record=None, clock=None, day=DAY, prompts=None, name_only=None, valid=None, fragments=None,
             confirm=None, extra=False):
        from android.target import UnsupportedInput
        from android import gesture
        rt = SimpleNamespace(stopped=False, logs=[], pause=Mock(return_value=True), TOUCH_KEY_ATTEMPTS=3,
                             _frame_still_valid=Mock(side_effect=valid or (lambda frame: True)))
        rt.log = lambda text, detail=False: rt.logs.append(text)
        rt.android_bar_glyph = object()  # the start burst's glyph reference: inert on frames without pixels
        rt._recognizer_on = lambda frame: (lambda node, override=None: hit(list(bell_box))
                                           if node == teleport.HUD_BELL and bell_box else MISS)
        reader = Mock()
        reader.present.return_value = True
        reader.fix.return_value = SimpleNamespace(x=HUB["x"] + (0 if at_hub else 30), y=HUB["y"], reliable=True)
        record = record or crystal_route.BellRecord(tempfile.mkdtemp(), ACCOUNT)
        io = HudIo(kinds=kinds, regions=regions, prompts=prompts, name_only=name_only, fragments=fragments)
        accounts = Accounts(confirm=confirm)
        run = crystal_route.Run(rt, reader=reader, world=FakeWorld(), io=io, record=record, accounts=accounts)
        run.binding = account.Binding(ACCOUNT, SimpleNamespace(index=-2))  # told at the start of run(), skipped here
        self.accounts = accounts
        calls, states, outcomes = [], [], list(outcomes)
        # stop_request: android.device.android_user_stop reads it (the old one answered False in a test process,
        # off the Android backend, without reading the state); account_marks_of/account_epoch: account.Binding.valid
        # reads them when the runtime calls the binding frame not current (these frames carry no marks: not current
        # either)
        device = SimpleNamespace(inputs=0, stop_request=lambda: None, client_stopped=False, marks_of=lambda frame: None, epoch=0,
                                 account_marks_of=lambda frame: None, account_epoch=0)
        times = iter(clock) if clock is not None else None

        def extra_state():  # the last further press of the day, as recorded (lead 36: the crystals task's)
            entries = record.load()["extra"].get(crystal_route.record_key(day)) or []
            return entries[-1]["state"] if entries else None

        self.deadlines = []
        self.run = run

        def press(rt_, frame, point, seconds, not_after=None):
            self.deadlines.append((not_after, frame.index))
            calls.append((point, seconds, frame.index))
            states.append(extra_state() if extra else (record.attempt(day) or {}).get("state"))  # at hand-over
            outcome = outcomes.pop(0)
            if outcome in ("expired", "unsupported", "stopped before down"):  # all refused before contact-down
                if outcome == "expired":
                    raise gesture.DecisionExpired("aged out")
                if outcome == "unsupported":
                    raise UnsupportedInput("superseded")
                return False
            device.inputs += 1  # past every refusal: the first contact goes down
            if outcome == "cleanup failed":  # the lift was confirmed, then releasing the reservation failed
                raise UnsupportedInput("touch marker could not be removed")
            if outcome == "raise":
                raise RuntimeError("unconfirmed")
            return outcome  # True (confirmed) or False (cut short by a stop after contact-down)
        with patch.object(gesture, "bell_step", side_effect=press), patch("android.device.device_input", return_value=device), \
                patch.object(crystal_route, "now_utc", side_effect=lambda: next(times) if times else SAFE_NOON), \
                patch("time.monotonic", side_effect=itertools.count(0, .1).__next__):
            try:
                result, error = run.ring(HUB, day, extra=extra), None
            except (Stop, pages.GuardRefusal, UnsupportedInput, RuntimeError, crystal_route.RecordError) as caught:
                result, error = None, caught
        if extra:
            return result, calls, error, states, extra_state()
        return result, calls, error, states, (record.attempt(day) or {}).get("state")

    # -- the crystals task's further presses (orchestrator 2026-12-07 14:3x) --

    def test_a_further_press_is_counted_apart_from_the_days_first(self):
        record = crystal_route.BellRecord(tempfile.mkdtemp(), ACCOUNT)
        record.mark(DAY, "pressed")  # the day's first press: a further one is not refused for it
        result, calls, error, states, final = self.ring(record=record, extra=True)
        self.assertEqual((result, error, len(calls)), (True, None, 1))
        self.assertEqual((states, final), (["pressing"], "pressed"))
        self.assertEqual(record.extras(DAY), 1)
        self.assertEqual(record.attempt(DAY)["state"], "pressed")  # the first press's entry untouched
        self.assertIsNotNone(self.run.bell_lift)
        # without the day's first press recorded (rung by hand): the same further press
        result, calls, error, states, final = self.ring(extra=True)
        self.assertEqual((result, final), (True, "pressed"))
        # the day's first press path still refuses a recorded day, whatever the further presses
        _result, calls, error, _states, _final = self.ring(record=record)
        self.assertIsInstance(error, Stop)
        self.assertEqual(calls, [])

    def test_further_presses_stop_at_the_days_limit(self):
        record = crystal_route.BellRecord(tempfile.mkdtemp(), ACCOUNT)
        for _ in range(crystal_route.EXTRA_PER_DAY):
            record.add_extra(DAY)
            record.mark_extra(DAY, "pressed")
        _result, calls, error, _states, _final = self.ring(record=record, extra=True)
        self.assertIsInstance(error, Stop)
        self.assertIn("每个游戏日最多 3 次", str(error))
        self.assertEqual((calls, record.extras(DAY)), ([], crystal_route.EXTRA_PER_DAY))
        with self.assertRaises(crystal_route.RecordError):  # the record refuses the reservation itself too
            record.add_extra(DAY)
        self.assertEqual(record.extras(DAY), crystal_route.EXTRA_PER_DAY)  # nothing written by the refusal

    def test_a_further_press_is_taken_back_only_when_it_provably_did_not_go_out(self):
        result, calls, _error, states, final = self.ring(outcomes=("expired", True), extra=True)
        self.assertEqual((result, len(calls), states, final), (True, 2, ["pressing", "pressing"], "pressed"))
        self.assertEqual(self.run.record.extras(DAY), 1)  # the expired one taken back, the second kept
        result, _calls, error, _states, final = self.ring(outcomes=("stopped before down",), extra=True)
        self.assertEqual((result, error, final, self.run.record.extras(DAY)), (False, None, None, 0))
        for outcome, expected in ((False, "interrupted"), ("raise", "pressing"), ("cleanup failed", "pressing")):
            with self.subTest(outcome=outcome):
                _result, _calls, _error, _states, final = self.ring(outcomes=(outcome,), extra=True)
                self.assertEqual((final, self.run.record.extras(DAY)), (expected, 1))

    def test_one_press_on_the_confirmed_bell_recorded_first(self):
        result, calls, error, states, final = self.ring()
        self.assertIsNone(error)
        self.assertTrue(result)
        self.assertEqual(calls, [([616, 613], 4.0, 1)])  # the confirming (second, latest) frame
        self.assertEqual((states, final), (["pressing"], "pressed"))

    def test_the_bell_itself_must_be_exposed_for_its_press(self):
        # the 2026-12-07 rule: the bell's own template (walk_hud.BELL) is required for a bell press only
        with patch.object(walk_hud, "missing", lambda frame, bell=False, **k: ("bell",) if bell else ()):
            _result, calls, error, _states, final = self.ring()
        self.assertIsInstance(error, Stop)
        self.assertIn("铃铛按钮没有完整露出", str(error))
        self.assertEqual((calls, final), ([], None))

    def test_a_transition_on_a_frame_of_the_pair_waits_then_stops(self):
        result, calls, error, _states, _final = self.ring(kinds=["hud", move.TRANSITION, "hud", "hud"])
        self.assertEqual((result, error, len(calls)), (True, None, 1))
        _result, calls, error, _states, _final = self.ring(kinds=["hud"] + [move.TRANSITION, "hud"] * 40)
        self.assertIsInstance(error, Stop)
        self.assertIn("没有完整露出", str(error))
        self.assertEqual(calls, [])

    def test_a_transition_is_waited_through_and_restarts_the_pair(self):
        # (narration, which these frames were before 2026-12-07, is world text now: the waited kind is a transition)
        result, calls, _error, _states, _final = self.ring(kinds=[move.TRANSITION, move.TRANSITION])
        self.assertTrue(result)
        self.assertEqual(len(calls), 1)
        # Review round 2, finding 13: a transition on the confirming frame: decided again once it clears.
        result, calls, _error, _states, _final = self.ring(kinds=["hud", move.TRANSITION, "hud", "hud"])
        self.assertTrue(result)
        self.assertEqual(calls[0][2], 3)  # the confirming frame of the second pair (frames 2 and 3)

    def test_only_a_definitely_unsent_press_is_cleared(self):
        result, calls, _error, states, final = self.ring(outcomes=("expired", True))
        self.assertTrue(result)
        self.assertEqual((len(calls), states, final), (2, ["pressing", "pressing"], "pressed"))
        _result, calls, error, _states, final = self.ring(outcomes=("unsupported",))
        self.assertIsNotNone(error)
        self.assertEqual((len(calls), final), (1, None))
        result, _calls, error, _states, final = self.ring(outcomes=("stopped before down",))
        self.assertEqual((result, error, final), (False, None, None))  # no "interrupted" record for nothing sent

    def test_a_press_that_went_down_stays_recorded_whatever_it_raised(self):
        _result, _calls, _error, _states, final = self.ring(outcomes=(False,))
        self.assertEqual(final, "interrupted")
        _result, _calls, error, _states, final = self.ring(outcomes=("raise",))
        self.assertIsInstance(error, RuntimeError)
        self.assertEqual(final, "pressing")
        _result, _calls, error, _states, final = self.ring(outcomes=("cleanup failed",))
        self.assertIsNotNone(error)
        self.assertEqual(final, "pressing")  # the device took the press: a restart must not press again

    def test_a_recorded_attempt_blocks_the_press(self):
        record = crystal_route.BellRecord(tempfile.mkdtemp(), ACCOUNT)
        record.mark(DAY, "interrupted")
        _result, calls, error, _states, _final = self.ring(record=record)
        self.assertIsInstance(error, Stop)
        self.assertEqual(calls, [])

    def test_no_press_near_the_reset_or_on_another_day(self):
        import datetime as dt
        utc = dt.timezone.utc
        for when, words in ((dt.datetime(2026, 11, 26, 19, 55, tzinfo=utc), "太近"),   # 03:55 UTC+8 next day
                            (dt.datetime(2026, 11, 26, 20, 5, tzinfo=utc), "太近"),    # 04:05
                            (dt.datetime(2026, 11, 26, 21, 0, tzinfo=utc), "已经过了")):  # 05:00, the next day
            with self.subTest(when=when):
                _result, calls, error, _states, final = self.ring(clock=[when] * 5)
                self.assertIsInstance(error, Stop)
                self.assertIn(words, str(error))
                self.assertEqual((calls, final), ([], None))
        # the day turning between the check before the pair and the one after it
        _result, calls, error, _states, final = self.ring(
            clock=[SAFE_NOON, dt.datetime(2026, 11, 26, 20, 0, tzinfo=utc)])
        self.assertIsInstance(error, Stop)
        self.assertEqual((calls, final), ([], None))

    def test_the_press_must_go_down_before_the_exclusion_window(self):
        # Route review round 3, finding 6: checked at 03:49:59.900 UTC+8, the press's not_after is capped at the
        # window's start (0.1 s later), so 300 ms in the record and dispatch path refuse it before contact-down
        # (gesture.perform); decided again, the window has begun: stop, nothing pressed, no record.
        import datetime as dt
        utc = dt.timezone.utc
        almost = dt.datetime(2026, 11, 26, 19, 49, 59, 900000, tzinfo=utc)
        inside = dt.datetime(2026, 11, 26, 19, 50, 0, 200000, tzinfo=utc)
        _result, calls, error, _states, final = self.ring(clock=[almost, almost, inside], outcomes=("expired",),
                                                          day=dt.date(2026, 11, 26))
        self.assertIsInstance(error, Stop)
        self.assertIn("太近", str(error))
        self.assertEqual((len(calls), final), (1, None))
        not_after, _index = self.deadlines[0]
        self.assertLess(not_after, 1.2)  # far below the frame's own expiry (its capture + MAX_DECISION_AGE_S)

    def test_the_window_is_inclusive_at_full_precision(self):
        import datetime as dt
        from account_state import GAME_TIMEZONE as local
        for when, inside in ((dt.datetime(2026, 11, 27, 3, 50, 0, 700000, tzinfo=local), True),
                             (dt.datetime(2026, 11, 27, 3, 50, tzinfo=local), True),
                             (dt.datetime(2026, 11, 27, 4, 10, tzinfo=local), True),
                             (dt.datetime(2026, 11, 27, 3, 49, 59, 999999, tzinfo=local), False),
                             (dt.datetime(2026, 11, 27, 4, 10, 0, 1, tzinfo=local), False)):
            with self.subTest(when=when):
                self.assertEqual(crystal_route.reset_window(when)[0], inside)
        _inside, start = crystal_route.reset_window(dt.datetime(2026, 11, 27, 3, 49, 59, 900000, tzinfo=local))
        self.assertEqual(start, dt.datetime(2026, 11, 27, 3, 50, tzinfo=local))
        _inside, start = crystal_route.reset_window(dt.datetime(2026, 11, 27, 12, 0, tzinfo=local))
        self.assertEqual(start, dt.datetime(2026, 11, 28, 3, 50, tzinfo=local))

    def test_either_frame_with_a_void_focus_mark_restarts_the_pair(self):
        # Route review round 3, finding 7: the deciding frame's focus mark expired, the confirming one current:
        # the pair starts again; the press is decided on the next pair.
        result, calls, error, _states, final = self.ring(valid=lambda frame: frame.index != 0)
        self.assertIsNone(error)
        self.assertTrue(result)
        self.assertEqual([index for _point, _seconds, index in calls], [3])
        self.assertEqual(final, "pressed")

    def test_text_by_the_bell_blocks_the_press(self):
        # Route review round 3, finding 2: any text the noise filters dropped near the bell (a gesture contact).
        near = (((560, 560, 580, 580), "好"),)
        for fragments in ([near, ()], [(), near]):
            with self.subTest(fragments=fragments):
                _result, calls, error, _states, final = self.ring(fragments=fragments)
                self.assertIsInstance(error, Stop)
                self.assertEqual((calls, final), ([], None))
        # far away, the bell's own reading (Q) and a dropped piece of the 心誓 bar: pressed
        for fragments in ((((100, 100, 120, 120), "丶"),), (((598, 595, 628, 630), "Q"),),
                          (((598, 672, 630, 686), "3"),)):
            with self.subTest(allowed=fragments):
                result, calls, _error, _states, _final = self.ring(fragments=[fragments] * 2)
                self.assertTrue(result)

    def test_future_dated_records_are_refused_and_the_reserved_day_is_never_pruned(self):
        # Route review round 3, finding 8.
        import datetime as dt
        record = crystal_route.BellRecord(tempfile.mkdtemp(), ACCOUNT)
        today = dt.date(2026, 11, 26)
        record.path.parent.mkdir(parents=True)
        later = {str(today + dt.timedelta(days=n)): {"state": "pressed", "at": "x"} for n in range(1, 15)}
        record.path.write_text(json.dumps({"schema_version": 1, "account": ACCOUNT, "attempts": later}),
                               encoding="utf-8")
        for call in (lambda: record.attempt(today), lambda: record.mark(today, "pressing")):
            with self.assertRaises(crystal_route.RecordError) as caught:
                call()
            self.assertIn("比今天还晚", str(caught.exception))
        self.assertEqual(json.loads(record.path.read_text(encoding="utf-8"))["attempts"], later)  # untouched
        earlier = {str(today - dt.timedelta(days=n)): {"state": "pressed", "at": "x"} for n in range(1, 31)}
        record.path.write_text(json.dumps({"schema_version": 1, "account": ACCOUNT, "attempts": earlier}),
                               encoding="utf-8")
        record.mark(today, "pressing")
        kept = json.loads(record.path.read_text(encoding="utf-8"))["attempts"]
        self.assertEqual(len(kept), crystal_route.RECORD_KEEP)
        self.assertEqual(record.attempt(today)["state"], "pressing")
        record.mark(today, "pressed")
        self.assertEqual(record.attempt(today)["state"], "pressed")

    def test_a_prompt_near_the_bell_blocks_the_press_one_elsewhere_does_not(self):
        # Phase B: hud_prompt (movement allowed, never tapped) is fine for the bell unless the prompt lies within
        # 40 px + the bell's radius on either frame; the route never taps a prompt.
        column, near = ((737, 320, 1040, 366),), ((560, 540, 600, 580),)
        result, calls, error, _states, _final = self.ring(kinds=["hud_prompt", "hud_prompt"],
                                                           prompts=[column, column])
        self.assertEqual((result, error, len(calls)), (True, None, 1))
        for prompts in ([near, near], [near]):  # on the deciding frame (a prompt only ever shows in its column)
            with self.subTest(prompts=prompts):
                _result, calls, error, _states, final = self.ring(kinds=["hud_prompt", "hud_prompt"], prompts=prompts)
                self.assertIsInstance(error, Stop)
                self.assertEqual((calls, final), ([], None))

    def test_the_further_presses_record_is_checked_like_the_first(self):
        import datetime as dt
        record = crystal_route.BellRecord(tempfile.mkdtemp(), ACCOUNT)
        record.path.parent.mkdir(parents=True)
        today = dt.date(2026, 11, 26)
        later = {str(today + dt.timedelta(days=1)): [{"state": "pressed", "at": "x"}]}
        record.path.write_text(json.dumps({"schema_version": 1, "account": ACCOUNT, "attempts": {}, "extra": later}),
                               encoding="utf-8")
        for call in (lambda: record.attempt(today), lambda: record.extras(today), lambda: record.add_extra(today),
                     lambda: record.mark(today, "pressing")):
            with self.assertRaises(crystal_route.RecordError) as caught:
                call()
            self.assertIn("比今天还晚", str(caught.exception))
        for broken in ({"x": {"state": "pressed"}}, {"x": [{"state": "rung"}]}, {"x": ["pressed"]}, []):
            with self.subTest(broken=broken):
                record.path.write_text(json.dumps({"schema_version": 1, "account": ACCOUNT, "attempts": {},
                                                   "extra": broken}), encoding="utf-8")
                with self.assertRaises(crystal_route.RecordError):
                    record.extras(today)
        record.path.write_text(json.dumps({"schema_version": 1, "account": ACCOUNT, "attempts": {}}), encoding="utf-8")
        self.assertEqual(record.extras(today), 0)  # a record from before the count: no further presses
        self.assertEqual(record.add_extra(today), 1)
        self.assertEqual(record.add_extra(today), 2)
        record.mark_extra(today, "interrupted")
        record.clear_extra(today)  # only the last one
        self.assertEqual(record.load()["extra"][str(today)], [{"state": "pressing",
                                                               "at": record.load()["extra"][str(today)][0]["at"]}])
        record.clear_extra(today)
        self.assertNotIn(str(today), record.load()["extra"])
        with self.assertRaises(crystal_route.RecordError):
            record.mark_extra(today, "pressed")  # nothing to settle

    def test_the_record_key_is_made_in_one_place(self):
        # Every read and write of a day's attempt in an account's record goes through record_key.
        record = crystal_route.BellRecord(tempfile.mkdtemp(), ACCOUNT)
        with patch.object(crystal_route, "record_key", side_effect=lambda day: f"account-1/{day}"):
            record.mark(DAY, "pressed")
            self.assertEqual(record.attempt(DAY)["state"], "pressed")
            self.assertEqual(list(record.load()["attempts"]), [f"account-1/{DAY}"])
            record.clear(DAY)
            self.assertIsNone(record.attempt(DAY))

    def test_without_a_told_account_ring_never_presses(self):
        rt = SimpleNamespace(stopped=False, TOUCH_KEY_ATTEMPTS=3, _frame_still_valid=Mock(return_value=True))
        run = crystal_route.Run(rt, reader=READER, world=FakeWorld(), io=HudIo(),
                                record=crystal_route.BellRecord(tempfile.mkdtemp(), ACCOUNT), accounts=Accounts())
        from android import gesture
        with patch.object(gesture, "bell_step") as press, \
                patch.object(crystal_route, "now_utc", return_value=SAFE_NOON):
            with self.assertRaises(crystal_route.RecordError):  # no binding at all
                run.record.attempt(DAY)
            run.binding = account.Binding("fedcba9876543210", CONFIRM_FRAME)  # not the record's account
            with self.assertRaises(crystal_route.RecordError):
                run.ring(HUB, DAY)
        press.assert_not_called()

    def test_the_account_is_confirmed_on_a_fresh_hud_before_each_reservation(self):
        # Account review round 1, finding 2: the key from the start is confirmed again right before its record
        # decides; another account, an unreadable UID or a focus change since the confirmation never presses.
        result, calls, error, states, final = self.ring()
        self.assertEqual((result, len(calls), self.accounts.confirms), (True, 1, 1))

        def other(rt_, binding):
            raise account.Unidentified("现在登录的不是开始时认出的那个游戏账号", ["fresh hud"])
        result, calls, error, states, final = self.ring(confirm=other)
        self.assertIsInstance(error, Stop)
        self.assertIn("现在登录的不是开始时认出的那个游戏账号", str(error))
        self.assertEqual((calls, final), ([], None))
        result, calls, error, states, final = self.ring(confirm=lambda rt_, binding: None)  # stopped
        self.assertEqual((result, calls, final), (False, [], None))
        # a focus change after the confirmation (its frame no longer current): confirmed again, then pressed
        stale = SimpleNamespace(index=-3)
        frames = iter([stale, CONFIRM_FRAME])
        result, calls, error, states, final = self.ring(
            confirm=lambda rt_, binding: account.Binding(binding.key, next(frames)),
            valid=lambda frame: frame is not stale)
        self.assertEqual((result, len(calls), self.accounts.confirms), (True, 1, 2))

    def test_a_broken_record_blocks_the_press(self):
        record = crystal_route.BellRecord(tempfile.mkdtemp(), ACCOUNT)
        record.path.parent.mkdir(parents=True)
        record.path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(crystal_route.RecordError):
            self.ring(record=record)

    def test_refusals(self):
        # Review round 2, finding 7: the walker's rules on both frames (a misread before a clean frame, a prompt, a
        # quest directive in the tracker, a changed tracker or a distance appearing on the confirming frame), at the
        # hub, the bell in place.
        for case in ({"kinds": ["misread"]}, {"kinds": ["other"]}, {"kinds": ["hud", "other"]},
                     {"kinds": ["hud", "misread"]}, {"regions": [("前往目标",)]},
                     {"regions": [("登上鸣鸣列车",), ("别的任务",)]}, {"regions": [("登上鸣鸣列车",), ("登上鸣鸣列车", "#")]},
                     {"at_hub": False}, {"bell_box": None}, {"bell_box": (640, 590, 47, 47)},
                     # route review round 2, findings 6 and 7: an instruction or the talk prompt in the tracker, and
                     # the name-only evidence gone on the confirming frame
                     {"regions": [("交谈",)]}, {"regions": [("与大喵交谈",)]},
                     {"regions": [("登上鸣鸣列车",), ("登上鸣鸣列车",)], "name_only": [True, False]}):
            with self.subTest(case=case):
                _result, calls, error, _states, final = self.ring(**case)
                self.assertIsInstance(error, Stop)
                self.assertEqual((calls, final), ([], None))


class EntryTests(unittest.TestCase):
    ENTRY = "MaaNikki_AndroidCrystalRoute"

    def test_the_agent_allows_it_only_when_the_runner_names_it(self):
        # The old admission (host.android.task_allowed) is android.dev_actions.dev_entries.
        from android import dev_actions as android
        self.assertIn(self.ENTRY, android.DEV_ENTRIES)
        env = {k: v for k, v in os.environ.items() if k != android.DEV_ENTRIES_ENV}
        with patch.dict(os.environ, env, clear=True):
            self.assertNotIn(self.ENTRY, android.dev_entries())
        with patch.dict(os.environ, {**env, android.DEV_ENTRIES_ENV: self.ENTRY}, clear=True):
            self.assertIn(self.ENTRY, android.dev_entries())
            self.assertNotIn("MaaNikki_AndroidWalkProbe", android.dev_entries())

    def test_no_interface_task_list_or_package_offers_it(self):
        # (The old task list and the Windows package file list are gone: the overlay is the list, and no Windows
        # package carries an Android task yet, docs/android-on-upstream-design.md 4.3 item 6.)
        for path in ("interface.json", "build/android/interface-overlay.json"):
            self.assertNotIn(self.ENTRY, (ROOT / path).read_text(encoding="utf-8"), path)

    def test_the_runner_runs_it_without_options(self):
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import runner
        self.assertEqual(runner.dev_override(self.ENTRY, {}),
                         [{self.ENTRY: {"custom_action_param": {"kind": "android_crystal_route"}}}])
        with self.assertRaises(runner.RunnerError):
            runner.dev_override(self.ENTRY, {"route": "5"})
        self.assertIn(self.ENTRY, runner.RUNNER_DEV_ENTRIES)
        with self.assertRaises(runner.RunnerError):
            runner.task_override(runner.android_interface(), self.ENTRY, {})

    def test_the_runner_shows_only_display_text(self):
        # Review round 2, finding 12: rows without display text (a failure scene quoting OCR) are not printed.
        import datetime as dt
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import runner
        since = dt.datetime.now().astimezone()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "logs" / "android" / "messages"  # android.messages (step P2)
            folder.mkdir(parents=True)
            stamp = (since + dt.timedelta(seconds=1)).isoformat()
            rows_ = [{"timestamp": stamp, "message": "失败现场：读到「SENTINEL」", "display": None},
                     {"timestamp": stamp, "message": "detail", "display": None},
                     {"timestamp": stamp, "message": "星海结晶路线：本次未完成。", "display": "星海结晶路线：本次未完成。"},
                     # route review round 3, finding 13: a result written before its display (the walk probe's
                     # terminal report, teleport.announce) carries its report text and is printed
                     # android.registration.write_message keeps the report in the message, after [[REPORT]]
                     {"timestamp": stamp, "message": "[[REPORT]]走路探针：已到达目标位置。", "display": None}]
            (folder / "x.log").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows_), encoding="utf-8")
            self.assertEqual(runner.agent_messages(Path(tmp), since),
                             ["星海结晶路线：本次未完成。", "走路探针：已到达目标位置。"])

    def test_the_message_log_keeps_a_report_only_when_given(self):
        # Upstream's record has no report field: android.registration.write_message keeps it in the text.
        from android import registration
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"MAANIKKI_DATA_DIR": tmp}):
            self.assertTrue(registration.write_message("a", None))
            self.assertTrue(registration.write_message("b", None, report="b"))
            self.assertTrue(registration.write_message("c", "c"))
            entries = [json.loads(line) for path in (Path(tmp) / "logs/android/messages").glob("*.log")
                       for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(e["message"], e["display"]) for e in entries],
                         [("a", None), ("[[REPORT]]b", None), ("c", "c")])
        self.assertTrue(all("report" not in e for e in entries))

    def test_the_action_runs_it_only_for_its_entry_and_kind_and_only_when_enabled(self):
        from android import dev_actions
        runtime = SimpleNamespace(stopped=False, log=Mock(), main=Mock())
        param = json.dumps({"kind": "android_crystal_route"})

        def run(entry, raw, enabled=self.ENTRY):
            argv = SimpleNamespace(custom_action_param=raw, task_detail=SimpleNamespace(entry=entry))
            with patch("android.runtime.AndroidRuntime", return_value=runtime), \
                    patch.dict(os.environ, {dev_actions.DEV_ENTRIES_ENV: enabled}), \
                    patch.object(crystal_route, "run", return_value=True) as route:
                return dev_actions.CrystalRouteAction.run.__wrapped__(None, None, argv), route
        result, route = run(self.ENTRY, param)
        self.assertTrue(result)
        route.assert_called_once_with(runtime, {"kind": "android_crystal_route"})
        for entry, raw, enabled in ((self.ENTRY, json.dumps({"kind": "main"}), self.ENTRY),
                                    ("MaaNikki_Android_Mailbox", param, self.ENTRY), (self.ENTRY, param, ""),
                                    (self.ENTRY, param, "MaaNikki_AndroidWalkProbe"),
                                    ("MaaNikki_AndroidWalkProbe", param, "MaaNikki_AndroidWalkProbe")):
            with self.subTest(entry=entry, raw=raw, enabled=enabled):
                result, route = run(entry, raw, enabled)
                self.assertFalse(result)
                route.assert_not_called()
        runtime.main.assert_not_called()

    def test_the_nodes_and_templates(self):
        if not (ROOT / "resource_android").is_dir():
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        nodes = json.loads((ROOT / "resource_android/pipeline/android_teleport.json").read_text(encoding="utf-8"))
        self.assertEqual(set(nodes), set(teleport.NODES))
        for node in nodes.values():
            for template in ([node["template"]] if isinstance(node.get("template"), str) else node.get("template", [])):
                self.assertTrue((ROOT / "resource_android/image" / template).is_file(), template)
        entry = json.loads((ROOT / "resource_android/pipeline/android_crystal_route.json").read_text(encoding="utf-8"))
        self.assertEqual(entry[self.ENTRY]["custom_action_param"], {"kind": "android_crystal_route"})
        import re
        for text in ("立即前往", "前往", "追踪", "导航", "未解锁", "购买"):
            self.assertTrue(re.search(nodes[teleport.MAP_WORDS]["expected"], text), text)
        for text in ("传送", "详情", "星海", "地图切换", "星梦群屿·主岛", "无界枢纽", "今日尚未进行召唤摇铃"):
            self.assertFalse(re.search(nodes[teleport.MAP_WORDS]["expected"], text), text)

    def test_the_route_and_its_points(self):
        from navigation.models import load_route
        route = load_route(ROOT / "resource", crystal_route.ROUTE.format(number=3))
        self.assertEqual((route.map_id, route.start_radius), ("starsea", 9.0))
        self.assertEqual(route.document["teleport"]["name"], MAIN["name"])
        from android.move import route_goals
        goals = route_goals(route)
        self.assertEqual([i for i, g in enumerate(goals) if g.jump], [13, 22, 25, 33, 37])
        self.assertEqual([(i, g.action, g.params) for i, g in enumerate(goals) if g.action],
                         [(38, "wait", {"seconds": 0.9})])
        with patch("android.paths.RESOURCE_ROOT", ROOT):
            self.assertEqual(crystal_route.checkpoint("无界枢纽")["x"], HUB["x"])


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
    fresh interpreter, as in test_android_daily.py)."""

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
