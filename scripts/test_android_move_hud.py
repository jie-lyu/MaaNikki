"""Android movement backend (android.move) offline: the HUD text classification (classify_text, review rounds 2-4, the account's UID slot and line, the pickup stack rows).
python/python.exe -B scripts/test_android_move_hud.py.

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
from android.move import Goal, Observation, Walker  # noqa: E402
from android_test_support.walk import Clock, FakeIo, FakeReader, World, walker  # noqa: E402 (the simulator)
from android_test_support.move_hud import (  # noqa: E402,F401  (setUpModule: the module fixture)
    setUpModule, BELL, HUD_TEXT, HUD_WITHOUT_UID, LABEL_ROW, NO_MOVE, Ocr, Row, TRACKER, WIND, hud_with)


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
        with patch("tool_recognizer.Recognizer", return_value=recognizer), \
                patch("tool_recognizer.frame_controller", return_value=SimpleNamespace(show=lambda image: None)), \
                patch("tool_recognizer.read_frame", return_value=object()), patch("tool_recognizer.destroy_native"), \
                patch("android.minimap.MinimapReader", return_value=reader), contextlib.redirect_stdout(out):
            self.assertEqual(probe.main(["fix", "--map", "miraland", "--hint", "1", "2", "--frame", "f.png"]), 0)
        printed = out.getvalue()
        self.assertIn('"tracker"', printed)
        self.assertFalse(any("一" <= ch <= "鿿" for ch in printed), printed)  # no OCR-derived text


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

    def test_mutations(self):  # structural (android_test_support.mutation): a missing target is an error
        from android_test_support.mutation import Mutation, load
        mutations = {
            "the exemption removed": (Mutation("fragments_clear", "uid_line_piece(extent, text)"),
                                      "test_the_recorded_group_with_a_uid_piece_is_the_huds_own"),
            "wholly inside -> any overlap": (
                Mutation("uid_line_piece", "_within(extent, UID_LINE_BOX)",
                         "(extent[0] < UID_LINE_BOX[2] and extent[1] < UID_LINE_BOX[3])"),
                "test_a_group_only_partly_in_the_line_still_stops"),
            "non-empty": (Mutation("uid_line_piece", "if not text:\n    return False"),
                          "test_anything_else_in_the_line_still_stops"),
            "ASCII only": (Mutation("uid_line_piece", 'not all("!" <= ch <= "~" or ch == "：" for ch in text)', "False"),
                           "test_anything_else_in_the_line_still_stops"),
            "the stray limit": (
                Mutation("uid_line_piece", "strays <= UID_LINE_STRAYS", "strays <= UID_LINE_STRAYS + 1"),
                "test_two_strays_stop"),
            "the line's characters": (Mutation("", 'UID_LINE_CHARS = "UID:："', 'UID_LINE_CHARS = "UID:：ms"'),
                                      "test_anything_else_in_the_line_still_stops"),
        }
        global move
        original, contacts = move, sys.modules["android.walk_contacts"]
        try:
            for name, (mutation, method) in mutations.items():
                load("walk_contacts", "android.walk_contacts", mutation)  # in its place: move's mutant imports it
                move = load("move", "move_mutant_550")
                result = unittest.TestResult()
                RiskUidLineTests(method).run(result)
                self.assertFalse(result.wasSuccessful(), f"{name}: {method} passed without the check")
        finally:
            move, sys.modules["android.walk_contacts"] = original, contacts
            sys.modules.pop("move_mutant_550", None)


if __name__ == "__main__":
    unittest.main()
