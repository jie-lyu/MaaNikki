"""Risk 566 (lead 144, 2026-12-15): the map-opening minimap tap next to an NPC (agent/android/map_tap.py).

A: bar_ledger keeps classify's own reason on a frame classify already refused. B: one structurally recognised
「对话」 prompt, and C: the chevron found only on the opened mask, pass for the map-opening tap alone
(map_tap.map_tap_view in Teleport.clean_hud with bar=False); the walker's rules (a step, the bell) and the map flow's
waits see the same verdict as before. The values are the 12-15 18:58 live frame's (the saved stop frames cannot be
replayed for the prompt: their menu-UID mask [900,290,280,45] covers the gold line's right half); the prompt column is
cut from lead 140's frame at the same spot (scripts/fixtures/android/move_talk_prompt.png, 300x70 at (740, 310)).
"""
from __future__ import annotations

import ast
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))  # android_test_support (the embedded Python has no script dir)

from android import map_tap, move, walk_hud  # noqa: E402
from android_test_support.move_hud import (  # noqa: E402,F401  (setUpModule: the module fixture)
    setUpModule, LABEL_ROW, Ocr, Row)

FIXTURE = ROOT / "scripts/fixtures/android/move_talk_prompt.png"
# the 12-15 18:58 frame's rows that matter: the tracked quest at 133 m, the 心誓 bar, the NPC's prompt
TRACKER_133 = (("前去街边的摊位看看", [110, 235, 170, 25]), ("133米", [120, 262, 50, 20]))
HEARTS = (("心誓5×1", [520, 668, 200, 22]),)
TALK = ("对话", [790, 329, 60, 31])
SPOT = (*LABEL_ROW, *TRACKER_133, *HEARTS)


def frame(prompt=True):
    import cv2
    import numpy as np
    image = np.full((720, 1280, 3), 90, np.uint8)
    if prompt:
        image[310:380, 740:1040] = cv2.imread(str(FIXTURE))
    return image


class Reader:
    @staticmethod
    def present(_frame):
        return True


def classify(rows, image, *, plain=False, opened=True, missing=(), screen_kind="hud"):
    from android.actions import Screen

    def recognize(node, override=None):
        assert node == move.SCREEN_TEXT
        return Ocr([Row(*row) for row in rows])

    def at_pivot(_frame, center=None, *, opened=False):
        return opened_reading if opened else plain
    opened_reading = opened
    with patch.object(walk_hud, "missing", return_value=missing), \
            patch("android.minimap.chevron_at_pivot", side_effect=at_pivot):
        verdict = move.classify(Screen(screen_kind, {"duck": [30, 18, 54, 54]} if screen_kind == "hud" else {},
                                       reason="" if screen_kind == "hud" else "x"), recognize, image)
    return verdict, move.observation_of(image, 0.0, verdict)


def ledger(obs):
    return move.bar_ledger(types.SimpleNamespace(android_quest_bar=None), obs)


def tap(obs):  # what Teleport.clean_hud with bar=False decides on
    return move.map_input_rule(map_tap.map_tap_view(obs), Reader)[0]


def walker(obs):  # a walking step's and the bell's start rule (Teleport.clean_hud with bar=True, the walker)
    return move.first_frame_rule(obs, Reader, "miraland")[0]


class SpotTests(unittest.TestCase):
    def test_the_1858_frame_refuses_as_before_for_everything_but_the_map_tap(self):
        verdict, obs = classify((*SPOT, TALK), frame())
        self.assertEqual((verdict.kind, verdict.reason), ("other", move.ACTION_REASON))
        self.assertEqual(len(verdict.map_tap), 1)
        self.assertTrue(735 <= verdict.map_tap[0][0] and verdict.map_tap[0][2] <= 1030, verdict.map_tap)
        obs = ledger(obs)
        self.assertEqual((obs.kind, obs.reason), ("other", move.ACTION_REASON))  # A: classify's reason kept
        self.assertEqual(tap(obs), "ok")
        self.assertEqual(map_tap.map_tap_view(obs).prompts, verdict.map_tap)  # prompt_clear sees the prompt
        self.assertEqual(walker(obs), "stop")
        self.assertEqual(move.map_input_rule(obs, Reader)[0], "stop")  # the map flow's waits: no view

    def test_the_plain_chevron_reading_also_passes_b(self):
        verdict, obs = classify((*SPOT, TALK), frame(), plain=True)
        self.assertEqual((verdict.kind, len(verdict.map_tap)), ("other", 1))
        self.assertEqual(tap(ledger(obs)), "ok")
        self.assertEqual(walker(ledger(obs)), "stop")

    def test_c_alone_the_opened_chevron_without_a_prompt(self):
        verdict, obs = classify(SPOT, frame(prompt=False))
        self.assertEqual((verdict.kind, verdict.reason, verdict.map_tap), (move.TRANSITION, map_tap.CHEVRON_HIDDEN, ()))
        self.assertEqual(tap(ledger(obs)), "ok")
        self.assertEqual(map_tap.map_tap_view(ledger(obs)).kind, "hud")
        self.assertEqual(walker(ledger(obs)), "wait")  # the walker and the bell keep the plain reading
        self.assertEqual(move.map_input_rule(ledger(obs), Reader)[0], "wait")

    def test_a_ledger_keeps_its_own_text_on_a_frame_it_judges(self):
        from dataclasses import replace
        _verdict, obs = classify(SPOT, frame(prompt=False), plain=True)
        self.assertEqual(obs.kind, "hud")
        # the bar as the 18:58 frame read it (its structure fitted: name, distance row; quest_bar)
        obs = replace(obs, regions=("前去街边的摊位看看", move.TRACKER_DISTANCE), quest_distance=133)
        refused = replace(obs, kind="other", reason=move.ACTION_REASON)
        self.assertEqual((ledger(refused).kind, ledger(refused).reason), ("other", move.ACTION_REASON))
        self.assertEqual((ledger(obs).kind, ledger(obs).reason), ("other", "画面（追踪任务的距离不到 200 米）"))
        self.assertEqual(tap(ledger(obs)), "ok")  # the bar's distance never gated the map tap (12-07)


class RefusalTests(unittest.TestCase):
    def assert_refused(self, rows, image, **kw):
        verdict, obs = classify(rows, image, **kw)
        if any(row[0] == "对话" for row in rows) and kw.get("screen_kind", "hud") == "hud":  # the same verdict as before
            self.assertEqual((verdict.kind, verdict.reason), ("other", move.ACTION_REASON))
        self.assertIsNone(verdict.map_tap, (verdict.kind, verdict.reason))
        self.assertNotEqual(tap(ledger(obs)), "ok")
        self.assertNotEqual(walker(ledger(obs)), "ok")

    def test_neither_chevron_reading(self):
        self.assert_refused((*SPOT, TALK), frame(), opened=False)
        self.assert_refused(SPOT, frame(prompt=False), opened=False)

    def test_the_opened_reading_without_the_other_elements(self):
        for missing in (("duck",), ("jump",), ("frame",)):
            with self.subTest(missing=missing):
                self.assert_refused((*SPOT, TALK), frame(), missing=missing)
                self.assert_refused(SPOT, frame(prompt=False), missing=missing)

    def test_two_prompts_another_word_or_another_text(self):
        for extra in ((TALK,), (("确认", [600, 500, 60, 30]),), (("点击继续", [560, 650, 120, 24]),),
                      (("对话", [880, 340, 60, 31]),)):
            with self.subTest(extra=extra):
                self.assert_refused((*SPOT, TALK, *extra), frame())
        for word in ("开始对话", "对话1", "交谈对话"):
            with self.subTest(word=word):
                self.assert_refused((*SPOT, (word, [790, 329, 100, 31])), frame())

    def test_talk_outside_the_column_or_without_the_shape(self):
        for row in (("对话", [600, 500, 60, 31]), ("对话", [400, 640, 60, 31]), ("对话", [790, 200, 60, 31])):
            with self.subTest(row=row):
                self.assert_refused((*SPOT, row), frame())
        self.assert_refused((*SPOT, TALK), frame(prompt=False))  # the word where the prompt is, no icon or line

    def test_a_dialogue_or_any_other_screen(self):
        verdict, obs = classify((*SPOT, TALK), frame(), screen_kind="unknown")
        self.assertEqual((verdict.kind, verdict.map_tap), ("other", None))
        self.assertNotEqual(tap(obs), "ok")

    def test_a_prompt_near_the_minimap(self):
        _verdict, obs = classify((*SPOT, TALK), frame())
        from dataclasses import replace
        for extent in ((150, 100, 210, 131), (500, 300, 560, 331)):
            with self.subTest(extent=extent):
                near = replace(obs, map_tap=(extent,))
                self.assertEqual(map_tap.map_tap_view(near).kind, "other")
        self.assertEqual(map_tap.map_tap_view(replace(obs, map_tap=(obs.map_tap[0], obs.map_tap[0]))).kind, "other")


class PieceTests(unittest.TestCase):
    COLUMN = [("对话", [790, 329, 60, 31])]
    INSIDE = (790, 329, 850, 360)

    def test_talk_alone(self):
        self.assertTrue(map_tap.talk_alone([(self.INSIDE, "对话")], self.COLUMN))
        for hits, column in (([(self.INSIDE, "对话吧")], self.COLUMN), ([(self.INSIDE, "确认")], self.COLUMN),
                             ([((600, 500, 660, 531), "对话")], self.COLUMN), ([((730, 329, 790, 360), "对话")], self.COLUMN),
                             ([(self.INSIDE, "对话")], [("对话吧", [790, 329, 60, 31])]),
                             ([(self.INSIDE, "对话"), (self.INSIDE, "对话")], self.COLUMN), ([(self.INSIDE, "对话")], [])):
            with self.subTest(hits=hits, column=column):
                self.assertFalse(map_tap.talk_alone(hits, column))

    def test_the_view_only_for_the_two_kept_cases(self):
        from dataclasses import replace
        _verdict, obs = classify(SPOT, frame(prompt=False))
        self.assertEqual(map_tap.map_tap_view(obs).kind, "hud")
        for reason in (f"{move.HUD_HIDDEN}（duck）", move.HUD_HIDDEN, "x"):
            with self.subTest(reason=reason):
                self.assertEqual(map_tap.map_tap_view(replace(obs, reason=reason)).kind, move.TRANSITION)
        self.assertEqual(map_tap.map_tap_view(replace(obs, kind="other", reason="x", map_tap=((748, 324, 996, 360),))).kind,
                         "other")


class PathTests(unittest.TestCase):
    """map_tap_view is applied in one place, Teleport.clean_hud's bar=False branch (the map-opening tap); the opened
    chevron is read in classify only for Verdict.map_tap and by the account gate."""

    def test_one_call_site(self):
        calls = []
        for path in sorted((ROOT / "agent/android").glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "map_tap_view":
                    calls.append(path.name)
        self.assertEqual(calls, ["teleport.py"])
        source = (ROOT / "agent/android/teleport.py").read_text(encoding="utf-8")
        self.assertIn("obs = obs if bar else map_tap_view(obs)", source)
        self.assertEqual(source.count("self.clean_hud("), 2)  # hud_pair (bar=True) and minimap_pair
        self.assertEqual(source.count("minimap_disc(), map_unknown_ok=map_id is None, bar=False)"), 1)

    def test_opened_readers(self):
        users = []
        for path in sorted((ROOT / "agent/android").glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == \
                        "chevron_at_pivot" and any(k.arg == "opened" for k in node.keywords):
                    users.append(path.name)
        self.assertEqual(users, ["account.py", "move.py"])


if __name__ == "__main__":
    unittest.main()
