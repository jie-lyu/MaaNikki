"""Android movement backend (android.move) offline: game 3.0's HUD (the 2ND badge, the 心誓 bar, the wrapped quest bar, the world label, pickup notices) and its walks, with the same-run linkage.
python/python.exe -B scripts/test_android_move_game30.py.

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
from android.move import Goal, Observation  # noqa: E402
from android_test_support.walk import FakeReader, Frame, World, walker  # noqa: E402 (the simulator)
from android_test_support.move_hud import (  # noqa: E402,F401  (setUpModule: the module fixture)
    setUpModule, LABEL_ROW, Ocr, Row, STARSEA_NAME, WIND, _tracker_frame, tracker_verdict)


NO_PIXELS = object()  # a glyph reference stand-in for walks over the fake frames (bar_glyph needs real pixels)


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


if __name__ == "__main__":
    unittest.main()
