"""Android movement backend (android.move) offline: the readers on crops of saved device frames: the name-only tracker, the minimap reader (m2-goto2, the beach ridge), the interaction-prompt column, the fresh heading.
python/python.exe -B scripts/test_android_move_frames.py.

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
import re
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
from android.move import Goal, Observation, Walker  # noqa: E402
from android_test_support.walk import Clock, FakeIo, FakeReader, Frame, World, walker  # noqa: E402 (the simulator)
from android_test_support.move_hud import (  # noqa: E402,F401  (setUpModule: the module fixture)
    setUpModule, BELL, FIXTURES, HUD_TEXT, NO_MOVE, Ocr, Row, STARSEA_NAME, TRACKER, WIND, _tracker_frame,
    tracker_verdict)


PROMPT_CROP = (740, 310, 1040, 380)  # where each move_prompt_column.jpg crop was cut from its 1280x720 frame


def _frame(name):
    import cv2
    import numpy as np
    crop = cv2.imread(str(FIXTURES / name))
    frame = np.zeros((720, 1280, 3), np.uint8)
    frame[11:211, 60:260] = crop  # where it was cut from (minimap pivot (159.6, 110.8))
    return frame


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
        source = "".join((ROOT / "agent/android" / f).read_text(encoding="utf-8") for f in ("move.py", "walk_text.py", "walk_contacts.py", "walk_position.py", "walk_model.py"))
        # the one swipe: the camera drag before a float (decision 1, 12-07 22:4x), through the io and its gesture only
        self.assertEqual(len(re.findall(r"\.camera_drag\(", source)), 2)
        self.assertIn("done = self.io.camera_drag(obs.frame, begin, end, CAMERA_DRAG_S", source)
        self.assertIn("return bool(gesture.camera_drag(self.rt, frame, begin, end, seconds", source)
        source = re.sub(r"\.camera_drag\(", ".", source)
        self.assertNotRegex(source, r"\.(action|click|tap|swipe|camera_drag|post_click)\(")
        self.assertFalse({"tap", "click", "action", "swipe"} & set(dir(move.RuntimeIo)))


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


if __name__ == "__main__":
    unittest.main()
