"""The walk's screen rule since 2026-12-07 (the maintainer: "采用"): the HUD templates (android.walk_hud), move.classify
(the new rule, the old one in its shadow), the quest bar's glyph (move.bar_glyph, settle_start) and the account's
stored glyph (android.far_bar). Synthetic frames only: the HUD is drawn from the template PNGs themselves (no saved
frame, nothing of either UID area), the chevron as a cyan disc at the minimap pivot, the quest name as drawn
strokes. No device, no recognizer."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from android import account, far_bar, move, walk_hud  # noqa: E402
from android.actions import Screen  # noqa: E402
from android.minimap import CENTER  # noqa: E402

KEY = account.account_key("123456789")
NOW = datetime(2026, 12, 7, 1, 30, tzinfo=timezone.utc)


def hud_frame(seed=0, background=110):
    """A 1280x720 frame: noise around ``background``, every element's template pixels in place, the chevron."""
    rng = np.random.default_rng(seed)
    frame = rng.integers(background - 30, background + 30, (720, 1280, 3)).astype(np.uint8)
    for name in walk_hud.ELEMENTS:
        template, mask, _tint = walk_hud.load(name)
        x0, y0, x1, y1 = walk_hud.window(name)
        patch_ = frame[y0:y1, x0:x1]
        patch_[mask] = template[mask].astype(np.uint8)
    cv2.circle(frame, (round(CENTER[0]), round(CENTER[1])), 6, (255, 255, 0), -1)
    return frame


def veil(frame, box, colour, alpha):
    x0, y0, x1, y1 = box
    out = frame.astype(np.float32)
    out[y0:y1, x0:x1] = out[y0:y1, x0:x1] * (1 - alpha) + np.array(colour, np.float32) * alpha
    return out.clip(0, 255).astype(np.uint8)


FULL = (0, 0, 1280, 720)


class Row:
    def __init__(self, text, box, score=0.99):
        self.text, self.box, self.score = text, box, score


class Ocr:
    def __init__(self, rows):
        self.hit, self.box = bool(rows), (rows[0].box if rows else None)
        self.filtered_results, self.best_result = rows, (rows[0] if rows else None)


LABEL_ROW = (("商城", [638, 62, 38, 22]), ("共鸣", [708, 62, 38, 22]),
             ("奇迹之旅活动大厅奇想日历无限之心", [761, 62, 284, 22]), ("任务", [1059, 62, 38, 22]),
             ("设计图", [1125, 62, 54, 22]), ("换装", [1203, 62, 38, 22]))
HUD_TEXT = (*LABEL_ROW, ("登上鸣鸣列车", [130, 231, 120, 25]), ("1049米", [128, 257, 60, 20]),
            ("心誓5×1", [520, 668, 200, 22]), ("UID 123456789", [0, 700, 90, 18]))


def judge(frame, *rows, screen=None):
    def recognize(node, override=None):
        assert node == move.SCREEN_TEXT
        return Ocr([Row(*row) for row in rows])
    return move.classify(screen or Screen("hud", {"duck": [30, 18, 54, 54]}), recognize, frame)


class TemplateTests(unittest.TestCase):
    def test_every_template_is_there_masked_and_far_from_both_uid_areas(self):
        for name in walk_hud.ELEMENTS:
            with self.subTest(name=name):
                loaded = walk_hud.load(name)
                self.assertIsNotNone(loaded)
                self.assertGreater(int(loaded[1].sum()), 50)
                self.assertTrue(walk_hud.outside_uid_areas(walk_hud.window(name)))
        self.assertIsNotNone(walk_hud.load("duck")[2])  # a tinted element has its tint subset

    def test_the_drawn_hud_passes_and_each_synthetic_layer_refuses(self):
        frame = hud_frame()
        self.assertEqual(walk_hud.missing(frame), ())
        self.assertEqual(walk_hud.missing(frame, bell=True), ())
        layers = {"dim10": lambda f: (f * 0.90).astype(np.uint8), "dim17": lambda f: (f * 0.83).astype(np.uint8),
                  "dim30": lambda f: (f * 0.70).astype(np.uint8), "white15": lambda f: veil(f, FULL, (255,) * 3, .15),
                  "white25": lambda f: veil(f, FULL, (255,) * 3, .25),
                  "white35": lambda f: veil(f, FULL, (255,) * 3, .35),
                  "dark30": lambda f: veil(f, FULL, (0, 0, 0), .30),
                  "blue_vignette20": lambda f: veil(f, FULL, (120, 60, 20), .20)}
        for name, layer in layers.items():
            with self.subTest(layer=name):
                self.assertNotEqual(walk_hud.missing(layer(frame)), ())
        for name in (*walk_hud.REQUIRED, walk_hud.BELL):  # an opaque panel over each required element alone
            x0, y0, x1, y1 = walk_hud.window(name)
            with self.subTest(panel=name):
                covered = veil(frame, (x0 - 4, y0 - 4, x1 + 4, y1 + 4), (60, 60, 60), 1.0)
                self.assertIn(name, walk_hud.missing(covered, bell=True))

    def test_the_animated_second_minimap_button_is_not_required(self):
        # lead 34, 2026-12-07: mapbtn_b glows and sways on some frames (the maintainer's 10:45 run); the other two
        # buttons right of the minimap stay required, so a panel over the minimap-side column still refuses
        self.assertEqual(walk_hud.OPTIONAL, (walk_hud.BELL, "mapbtn_b"))
        self.assertNotIn("mapbtn_b", walk_hud.REQUIRED)
        self.assertEqual(set(walk_hud.REQUIRED) | set(walk_hud.OPTIONAL), set(walk_hud.ELEMENTS))
        self.assertIn("mapbtn_a", walk_hud.REQUIRED)
        self.assertIn("mapbtn_c", walk_hud.REQUIRED)
        frame = hud_frame()
        x0, y0, x1, y1 = walk_hud.window("mapbtn_b")
        swayed = frame.copy()
        swayed[y0:y1, x0:x1] = np.roll(frame[y0:y1, x0:x1], 7, axis=1)  # the icon moved beyond SEARCH_PX
        self.assertGreater(walk_hud.score(swayed, "mapbtn_b")[0], walk_hud.THRESHOLD)
        self.assertEqual(walk_hud.missing(swayed), ())
        column = veil(frame, (250, 13, 382, 143), (60, 60, 60), 1.0)  # a panel over the three buttons
        self.assertTrue({"mapbtn_a", "mapbtn_c"} <= set(walk_hud.missing(column)))
        self.assertIn("mapbtn_b", walk_hud.scores(frame))  # still scored by default, for diagnostics (r1 finding 7)
        self.assertNotIn(walk_hud.BELL, walk_hud.scores(frame))

    def test_a_white_veil_over_a_tinted_button_is_caught_by_its_tint(self):
        frame = veil(hud_frame(), walk_hud.window("mapbtn_a"), (255, 255, 255), 0.2)
        value, tint = walk_hud.score(frame, "mapbtn_a")
        self.assertLessEqual(value, walk_hud.THRESHOLD)  # the whole mask alone would pass
        self.assertGreater(tint, walk_hud.TINT_THRESHOLD)
        self.assertIn("mapbtn_a", walk_hud.missing(frame))

    def test_a_shift_within_the_search_passes_and_beyond_it_refuses(self):
        frame = hud_frame()
        self.assertEqual(walk_hud.missing(np.roll(frame, 2, axis=1)), ())
        self.assertNotEqual(walk_hud.missing(np.roll(frame, 6, axis=1)), ())

    def test_no_frame_or_another_size_refuses(self):
        self.assertEqual(len(walk_hud.missing(None)), len(walk_hud.REQUIRED))
        self.assertEqual(len(walk_hud.missing(np.zeros((360, 640, 3), np.uint8))), len(walk_hud.REQUIRED))

    def test_a_missing_template_fails_its_element(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(walk_hud.missing(hud_frame(), folder=folder), walk_hud.REQUIRED)


class JumpDropTests(unittest.TestCase):
    """The jump key drawn up to JUMP_DROP_PX lower passes (risk 530: the lower-right cluster 6-7 px lower after the
    game put the character back on the shore from the water, 12-10 11:56-12:08); only downwards, only the jump key."""

    @staticmethod
    def moved(name, dx, dy, glyph=None):
        frame = hud_frame()
        rng = np.random.default_rng(7)
        x0, y0, x1, y1 = walk_hud.window(name)
        frame[y0 - 12:y1 + 12, x0 - 12:x1 + 12] = rng.integers(80, 140, (y1 - y0 + 24, x1 - x0 + 24, 3))
        template, mask, _tint = walk_hud.load(name)
        if glyph is not None:
            template, mask = glyph(template), glyph(mask)
        patch_ = frame[y0 + dy:y1 + dy, x0 + dx:x1 + dx]
        patch_[mask] = template[mask].astype(np.uint8)
        return frame

    def test_the_constants_and_the_window_clear_of_both_uid_areas(self):
        self.assertEqual((walk_hud.JUMP_DROP_PX, walk_hud.SEARCH_PX), (7, 2))
        self.assertEqual(walk_hud.SEARCH, {"jump": (-2, 2, -2, 9)})
        x0, y0, x1, y1 = walk_hud.window("jump")
        self.assertTrue(walk_hud.outside_uid_areas((x0 - 2, y0 - 2, x1 + 2, y1 + 9)))

    def test_the_jump_key_lower_by_up_to_the_drop_passes(self):
        for dy in (0, 5, 7, 9):
            with self.subTest(dy=dy):
                self.assertEqual(walk_hud.missing(self.moved("jump", 0, dy)), ())
        self.assertEqual(walk_hud.missing(self.moved("jump", 2, 7)), ())

    def test_beyond_the_drop_higher_or_sideways_refuses(self):
        for dx, dy in ((0, 11), (0, -4), (4, 0), (4, 7), (-4, 7)):
            with self.subTest(dx=dx, dy=dy):
                self.assertEqual(walk_hud.missing(self.moved("jump", dx, dy)), ("jump",))

    def test_only_the_jump_key_has_the_drop(self):
        self.assertEqual(walk_hud.missing(self.moved("duck", 0, 7)), ("duck",))
        self.assertEqual(walk_hud.missing(self.moved("sc_852", 0, 7)), ("sc_852",))

    def test_another_glyph_lower_still_refuses(self):
        # the in-air icon is another figure: the key's glyph mirrored stands in for it here (the real frames: the
        # offline pass of risk 530, none of today's in-air frames passes)
        mirrored = lambda array: array[:, ::-1].copy()
        self.assertEqual(walk_hud.missing(self.moved("jump", 0, 7, glyph=mirrored)), ("jump",))


class ClassifyTests(unittest.TestCase):
    def test_the_hud_and_its_own_text_move_and_the_old_rule_agrees(self):
        verdict = judge(hud_frame(), *HUD_TEXT)
        self.assertEqual((verdict.kind, verdict.reason), ("hud", ""))
        self.assertEqual(verdict.shadow, {"kind": "hud", "reason": "", "accept": True, "text_class": False})
        self.assertEqual(verdict.regions, ("登上鸣鸣列车", move.TRACKER_DISTANCE))
        self.assertEqual(verdict.world, ())

    def test_world_text_is_logged_and_ignored_while_the_old_rule_refused(self):
        for rows in ((("点亮", [585, 271, 31, 16]),), (("暖暖", [609, 506, 59, 31]),
                                                     ("起风了——大喵小心，别被吹跑啦。", [446, 557, 374, 30])),
                     (("无界枢纽", [580, 141, 120, 28]),), (("某个标签", [700, 200, 80, 20]),)):
            with self.subTest(rows=rows):
                verdict = judge(hud_frame(), *HUD_TEXT, *rows)
                self.assertEqual(verdict.kind, "hud")
                self.assertEqual([row[0] for row in verdict.world], [text for text, _box in rows])
                self.assertEqual(verdict.shadow["accept"], rows[0][0] == "点亮")  # its old exception

    def test_misread_hud_text_no_longer_decides(self):
        rows = [row for row in HUD_TEXT if row[0] != "心誓5×1"] + [("心誓春春", [520, 668, 200, 22])]
        verdict = judge(hud_frame(), *rows)
        self.assertEqual(verdict.kind, "hud")
        self.assertEqual(verdict.shadow["kind"], "misread")

    def test_a_tap_glyph_beyond_the_hud_is_structural(self):
        verdict = judge(hud_frame(), *HUD_TEXT, ("▼", [900, 420, 20, 20]))
        self.assertEqual((verdict.kind, verdict.reason, verdict.text), ("other", move.GLYPH_REASON, None))

    def test_action_words_anywhere_but_the_tracker_are_structural(self):
        for rows in ((("点击屏幕继续", [500, 600, 200, 24], 0.5),), (("确", [600, 400, 20, 24]), ("认", [622, 400, 20, 24])),
                     (("领取", [1100, 300, 40, 24]),), (("选择", [700, 690, 40, 24]),)):
            with self.subTest(rows=rows):
                verdict = judge(hud_frame(), *HUD_TEXT, *rows)
                self.assertEqual((verdict.kind, verdict.reason, verdict.text), ("other", move.ACTION_REASON, None))
        # a quest name with such a word is judged by the quest bar's rules, not here
        rows = [row for row in HUD_TEXT if row[0] != "登上鸣鸣列车"] + [("与梅琳对话", [130, 231, 110, 25])]
        self.assertEqual(judge(hud_frame(), *rows).kind, "hud")

    def test_the_hud_not_exposed_is_a_transition(self):
        frame = hud_frame()
        cases = {"no frame": None, "dimmed": (frame * 0.83).astype(np.uint8),
                 "jump covered": veil(frame, (930, 480, 1010, 590), (60, 60, 60), 1.0)}
        no_chevron = frame.copy()
        cv2.circle(no_chevron, (round(CENTER[0]), round(CENTER[1])), 7, (110, 110, 110), -1)
        cases["no chevron"] = no_chevron
        for name, image in cases.items():
            with self.subTest(case=name):
                verdict = judge(image, *HUD_TEXT)
                self.assertEqual(verdict.kind, move.TRANSITION)
                self.assertTrue(verdict.reason.startswith(move.HUD_HIDDEN))
                self.assertNotIn(verdict.kind, move.MOVE_KINDS)

    def test_text_by_the_joystick_is_a_transition_for_the_walker_only(self):
        # Codex p7-float-u4-r1 finding 6: classify leaves the frame a HUD (the map flow's taps and the bell pairs
        # check their own contact); the walker's view (joystick_wait) makes it a transition
        def walker_view(verdict):
            return move.joystick_wait(move.observation_of(hud_frame(), 0.0, verdict))
        verdict = judge(hud_frame(), *HUD_TEXT, ("星光结晶×1", [66, 508, 99, 22]))
        self.assertEqual(verdict.kind, "hud")
        # (a pickup notice alone: its own reason and wait, risk 507)
        self.assertEqual((walker_view(verdict).kind, walker_view(verdict).reason), (move.TRANSITION, move.PICKUP_TEXT))
        verdict = judge(hud_frame(), *HUD_TEXT, ("口", [200, 560, 14, 14], 0.3))  # any score
        self.assertEqual((walker_view(verdict).kind, walker_view(verdict).reason), (move.TRANSITION, move.JOYSTICK_TEXT))
        verdict = judge(hud_frame(), *HUD_TEXT)
        self.assertEqual((verdict.kind, walker_view(verdict).kind), ("hud", "hud"))  # the UID row is the HUD's own
        # the minimap tap is not held up by the pickup notice by the joystick (its own clearance only)
        from android import teleport
        verdict = judge(hud_frame(), *HUD_TEXT, ("星光结晶×1", [66, 508, 99, 22]))
        self.assertTrue(teleport.prompt_clear(move.observation_of(hud_frame(), 0.0, verdict), *teleport.minimap_disc()))

    def test_world_text_by_the_jump_key_or_the_bell_refuses_those_contacts(self):
        verdict = judge(hud_frame(), *HUD_TEXT, ("标签", [900, 600, 40, 20]))
        self.assertEqual(verdict.kind, "hud")
        self.assertTrue(move.contacts_clear(verdict))
        self.assertFalse(move.contacts_clear(verdict, jump=True))
        verdict = judge(hud_frame(), *HUD_TEXT, ("标签", [600, 560, 40, 20]))
        self.assertFalse(move.contacts_clear(verdict, bell=move.RuntimeIo.BELL_POINT))
        # the jump key's own reading stays allowed (HUD_ICONS), as before
        verdict = judge(hud_frame(), *HUD_TEXT, ("2A1", [940, 500, 30, 20], 0.5))
        self.assertTrue(move.contacts_clear(verdict, jump=True))

    def test_other_screens_stop_and_the_shadow_agrees(self):
        verdict = judge(hud_frame(), screen=Screen("duplicate_login", reason="重复登录"))
        self.assertEqual((verdict.kind, verdict.shadow["accept"]), ("other", False))
        self.assertEqual(judge(hud_frame(), screen=Screen("page", {}, title="设置")).kind, "other")

        def fails(node, override=None):
            return None
        self.assertEqual(move.classify(Screen("hud", {}), fails, hud_frame()).kind, "other")


class MapTapClearanceTests(unittest.TestCase):
    def test_world_text_by_the_minimap_blocks_its_tap_elsewhere_not(self):
        from android import teleport
        with patch("android.paths.RESOURCE_ROOT", ROOT):
            disc = teleport.minimap_disc()
        near = judge(hud_frame(), *HUD_TEXT, ("某个标签", [int(disc[0][0]) + 20, int(disc[0][1]) + 30, 60, 20]))
        far = judge(hud_frame(), *HUD_TEXT, ("某个标签", [700, 200, 80, 20]))
        self.assertEqual((near.kind, far.kind), ("hud", "hud"))
        self.assertFalse(teleport.prompt_clear(near, *disc))
        self.assertTrue(teleport.prompt_clear(far, *disc))


class ShadowTests(unittest.TestCase):
    def test_disagreements_are_saved_at_most_thirty_per_run(self):
        saved = []
        rt = SimpleNamespace(diagnostic=lambda stage, reason, image=None, details=None: saved.append(details),
                             log=lambda *a, **k: None)
        agree = judge(hud_frame(), *HUD_TEXT)
        move.note_shadow(rt, None, agree, "test")
        self.assertEqual(saved, [])
        differ = judge(hud_frame(), *HUD_TEXT, ("某个标签", [700, 200, 80, 20]))
        for _ in range(move.SHADOW_SAVES + 5):
            move.note_shadow(rt, None, differ, "test")
        self.assertEqual(len(saved), move.SHADOW_SAVES)
        self.assertEqual(saved[0]["new"]["kind"], "hud")
        self.assertFalse(saved[0]["old"]["accept"])


def bar_frame(name_seed, dx=0, background=90, frame=None, backing=None):
    """A frame with a quest name drawn as white strokes at the bar's place (shifted by ``dx``); ``backing``: the
    translucent dark band the game draws behind the tracker's text rows (max channel ~110-130 between the strokes even
    on bright ground, 12-07 frames by the 星忆晶树; the ground above and below the rows stays bright), a grey level."""
    frame = hud_frame() if frame is None else frame.copy()
    frame[220:300, 100:380] = background
    rng = np.random.default_rng(name_seed)
    x = 135 + dx
    strokes = []
    for _char in range(6):  # six "characters" of random strokes
        for _stroke in range(4):
            a = (x + int(rng.integers(0, 14)), 232 + int(rng.integers(0, 16)))
            b = (x + int(rng.integers(0, 14)), 232 + int(rng.integers(0, 16)))
            strokes.append((a, b))
        x += 18
    if backing is not None:
        frame[229:251, 131 + dx:x + 2] = backing
    for a, b in strokes:
        cv2.line(frame, a, b, (250, 250, 250), 2)
    return frame


def bar_obs(frame, name="寻找唱诗蓝龙", box=(130, 228, 115, 25), kind="hud", distance=None, raw=None):
    rows = [(name, list(box))] + ([(move.TRACKER_DISTANCE, [128, 256, 60, 20])] if distance else [])
    regions = tuple(entry for entry, _box in rows)
    raw = tuple(raw if raw is not None else [(name, list(box))])
    return move.Observation(frame, kind, 0.0, regions=regions, tracker_rows=tuple(rows), raw=raw,
                            name_only=distance is None, quest_distance=distance)


class GlyphTests(unittest.TestCase):
    def test_a_reference_from_exact_reads_matches_the_name_shifted_and_not_another(self):
        frames = [bar_frame(1) for _ in range(3)]
        ref = move.glyph_reference([bar_obs(f) for f in frames[:2]], "寻找唱诗蓝龙")
        self.assertIsNotNone(ref)
        self.assertLessEqual(move.glyph_score(frames[2], ref)[0], move.GLYPH_MAX)
        self.assertEqual(move.glyph_score(bar_frame(1, dx=-13), ref)[1], -13)  # the hub's shift
        self.assertGreater(move.glyph_score(bar_frame(2), ref)[0], move.GLYPH_MAX)  # another name
        self.assertGreater(move.glyph_score(hud_frame(), ref)[0], move.GLYPH_MAX)  # no bar
        white = bar_frame(1)
        white[200:300, 90:400] = 235  # a uniform white panel over the bar: bright where the glyph was, no glyph
        self.assertFalse(move.glyph_match(white, ref)[0])
        self.assertTrue(move.glyph_match(frames[2], ref)[0])
        self.assertIsNone(move.glyph_reference([bar_obs(frames[0])], "寻找唱诗蓝龙"))  # one frame is not enough
        self.assertIsNone(move.glyph_reference([bar_obs(f, name="别的") for f in frames[:2]], "寻找唱诗蓝龙"))

    def test_the_reference_is_the_strokes_only_so_a_change_of_ground_keeps_the_name(self):
        # 12-07 12:36 (lead 34's session b3): a reference built standing still on the hub's bright, static ground took
        # that ground in and the same name scored 55-59 on the blue ground two steps on (risk 430)
        hub = (215, 200, 225)  # bright purple ground (BGR), static: every pixel of it bright and stable
        tree = (235, 175, 120)  # bright blue ground
        dark = move.glyph_reference([bar_obs(bar_frame(1))] * 2, "寻找唱诗蓝龙")
        bright = move.glyph_reference([bar_obs(bar_frame(1, background=hub, backing=120))] * 2, "寻找唱诗蓝龙")
        self.assertIsNotNone(bright)
        # nothing of the ground away from the letters (pockets enclosed by crossing random strokes may stay)
        x0, y0 = bright.origin
        h, w = bright.mask.shape
        letters = np.all(bar_frame(1) >= 250, axis=2)[y0:y0 + h, x0:x0 + w].astype(np.uint8)
        near = cv2.dilate(letters, np.ones((11, 11), np.uint8)).astype(bool)
        self.assertFalse(bright.mask[~near].any())
        self.assertGreater(int((~near).sum()), 1000)  # plenty of ground in the window to take in
        self.assertLessEqual(int(bright.mask.sum()), 1.5 * int(dark.mask.sum()))
        for ground, backing in ((tree, 135), (90, 60), (hub, 120)):
            self.assertTrue(move.glyph_match(bar_frame(1, background=ground, backing=backing), bright)[0], ground)
            self.assertFalse(move.glyph_match(bar_frame(2, background=ground, backing=backing), bright)[0], ground)  # another name
            self.assertTrue(move.glyph_match(bar_frame(1, background=ground, backing=backing), dark)[0], ground)
        white = bar_frame(1, background=hub, backing=120)
        white[200:300, 90:400] = 235  # the uniform white panel: refused by the contrast requirement, as before
        self.assertFalse(move.glyph_match(white, bright)[0])
        # ground alone (no strokes): no reference at all
        plain = bar_frame(1, background=hub, backing=120)
        plain[220:300, 100:380] = hub
        self.assertIsNone(move.glyph_reference([bar_obs(plain)] * 2, "寻找唱诗蓝龙"))

    def test_glyph_strokes_keeps_thin_bright_lines_and_drops_wide_bright_ground(self):
        image = np.full((40, 80, 3), 90, np.uint8)
        image[:, 40:] = 230  # wide bright ground
        cv2.line(image, (5, 20), (30, 20), (250, 250, 250), 2)  # a stroke on dark ground
        cv2.line(image, (50, 5), (50, 35), (250, 250, 250), 2)  # a stroke on bright ground: 20 above it, not a stroke
        strokes = move.glyph_strokes(image)
        self.assertTrue(strokes[20, 5:30].all())
        self.assertFalse(strokes[:, 40:].any())
        self.assertFalse(strokes[:, :4].any())

    def test_bar_glyph_reads_the_name_by_pixels_and_a_mismatch_changes_it(self):
        rt = SimpleNamespace(android_bar_glyph=move.glyph_reference([bar_obs(bar_frame(1))] * 2, "寻找唱诗蓝龙"))
        short = bar_obs(bar_frame(1), name="找唱诗蓝龙")  # OCR lost a character: the pixels read the name
        read = move.bar_glyph(rt, short)
        self.assertEqual(read.regions, ("寻找唱诗蓝龙",))
        self.assertTrue(read.name_only)
        self.assertEqual(read.glyph["read"], ["找唱诗蓝龙"])
        other = move.bar_glyph(rt, bar_obs(bar_frame(2)))
        self.assertEqual((other.regions, other.name_only), ((move.GLYPH_MISMATCH,), False))
        shape = move.Shape("寻找唱诗蓝龙", (), True)
        reader = SimpleNamespace(present=lambda frame: True)
        self.assertEqual(move.later_frame_rule(read, reader, shape), ("ok", ""))
        self.assertEqual(move.later_frame_rule(other, reader, shape), ("stop", move.TRACKER_CHANGED))
        # a distance row appearing, or a row under the name, on a name-only bar: not name-only any more
        with_distance = move.bar_glyph(rt, bar_obs(bar_frame(1), distance=8000))
        self.assertEqual(move.later_frame_rule(with_distance, reader, shape)[1], move.TRACKER_CHANGED)
        under = move.bar_glyph(rt, bar_obs(bar_frame(1), raw=[("寻找唱诗蓝龙", [130, 228, 115, 25]),
                                                              ("x", [140, 258, 20, 18])]))
        self.assertFalse(under.name_only)
        # another counted row in the tracker, away from the name: the bar changed
        extra = bar_obs(bar_frame(1))
        extra = replace(extra, tracker_rows=extra.tracker_rows + (("点击继续", [130, 275, 100, 22]),),
                        regions=extra.regions + ("点击继续",))
        self.assertEqual(move.later_frame_rule(move.bar_glyph(rt, extra), reader, shape), ("stop", move.TRACKER_CHANGED))
        # pages and frames without pixels are left alone
        self.assertEqual(move.bar_glyph(rt, bar_obs(None)).regions, ("寻找唱诗蓝龙",))
        self.assertEqual(move.bar_glyph(rt, bar_obs(bar_frame(2), kind="other")).regions, ("寻找唱诗蓝龙",))

    def test_a_glyph_mismatch_is_never_a_name_to_start_on_and_goes_to_the_frame_rules(self):
        # Codex p7-float-u4-r1 finding 3: a far bar whose name pixels do not match the run's reference
        rt = SimpleNamespace(android_bar_glyph=move.glyph_reference([bar_obs(bar_frame(1))] * 2, "寻找唱诗蓝龙"))
        other = move.bar_glyph(rt, bar_obs(bar_frame(2), distance=8000))
        self.assertEqual(other.regions, (move.GLYPH_MISMATCH, move.TRACKER_DISTANCE))
        reader = SimpleNamespace(present=lambda frame: True)
        self.assertEqual(move.first_frame_rule(other, reader, "starsea")[:2], ("wait", move.GLYPH_START_MISMATCH))
        # with the far bar kept by the ledger: the mismatch is not turned into an immediate stop (later_frame_rule's
        # TRACKER_CHANGED with its re-captures decides), but a distance violation on it still is
        ledger = SimpleNamespace(android_quest_bar=("寻找唱诗蓝龙", 8000))
        self.assertEqual(move.bar_ledger(ledger, other).kind, "hud")
        self.assertEqual(ledger.android_quest_bar, ("寻找唱诗蓝龙", 8000))
        for metres in (150, 8020):
            with self.subTest(metres=metres):
                self.assertEqual(move.bar_ledger(ledger, replace(other, quest_distance=metres)).kind, "other")
        shape = move.Shape("寻找唱诗蓝龙", (), False, 8000)
        self.assertEqual(move.later_frame_rule(other, reader, shape, 8000), ("stop", move.TRACKER_CHANGED))

    def test_a_wrapped_far_bar_keeps_its_joined_name_after_the_glyph_match(self):
        # Codex p7-float-u4-r1 finding 4: two name rows and a distance row; read_rows joins a recognised bar's name
        lines = (("寻找唱诗", [130, 228, 70, 25]), ("蓝龙计划", [130, 254, 70, 25]))
        frame = bar_frame(1)

        def wrapped(distance):
            rows = list(lines) + ([(move.TRACKER_DISTANCE, [128, 282, 60, 20])] if distance else [])
            return move.Observation(frame, "hud", 0.0, regions=("寻找唱诗蓝龙计划",) + (
                (move.TRACKER_DISTANCE,) if distance else ()), tracker_rows=tuple(rows), raw=tuple(lines),
                quest_distance=distance)
        ref = move.glyph_reference([wrapped(8940)] * 2, "寻找唱诗蓝龙计划")
        self.assertEqual(ref.lines, ("寻找唱诗", "蓝龙计划"))
        rt = SimpleNamespace(android_bar_glyph=ref)
        read = move.bar_glyph(rt, wrapped(8940))
        self.assertEqual(read.regions, ("寻找唱诗蓝龙计划", move.TRACKER_DISTANCE))
        reader = SimpleNamespace(present=lambda frame: True)
        verdict, _reason, shape = move.first_frame_rule(read, reader, "starsea")
        self.assertEqual((verdict, shape.name), ("ok", "寻找唱诗蓝龙计划"))
        self.assertEqual(move.later_frame_rule(read, reader, shape, 8940), ("ok", ""))
        # a name-only bar keeps its rows (joined only under the linkage: Shape.lines)
        self.assertEqual(move.bar_glyph(rt, wrapped(None)).regions, ("寻找唱诗", "蓝龙计划"))

    def test_exact_reads_of_a_name_only_bar_must_be_the_expected_name(self):
        # Codex p7-float-u4-r1 finding 2: the record names 寻找唱诗蓝龙; three agreeing reads of another name-only
        # bar that the rule's general branch passes build no reference
        def generic(obs):
            names = [entry for entry in obs.regions if entry != move.TRACKER_DISTANCE]
            return "ok", "", move.Shape(names[0], (), True)
        rt = SimpleNamespace(log=lambda *a, **k: None, android_account_key=None)
        burst = [(o, generic(o)) for o in [bar_obs(bar_frame(2), name="登上鸣鸣列车")] * 3]
        with patch("android.far_bar.stored_glyph", return_value=None):
            _obs, judged = move.settle_start(rt, burst, generic, "寻找唱诗蓝龙")
        self.assertEqual(judged, ("stop", move.START_NOT_EXACT, None))
        self.assertIsNone(getattr(rt, "android_bar_glyph", None))
        with patch("android.far_bar.note_glyph", return_value=False):
            _obs, judged = move.settle_start(rt, burst, generic, None)  # no record or linkage: as before
        self.assertEqual(judged[0], "ok")
        # a far bar read with its distance stands on the 200 m rule, whatever the record names
        rt = SimpleNamespace(log=lambda *a, **k: None)
        far = [(o, ("ok", "", move.Shape("登上鸣鸣列车", (), False, 8000)))
               for o in [bar_obs(bar_frame(2), name="登上鸣鸣列车", distance=8000)] * 3]
        with patch("android.far_bar.note_glyph", return_value=False):
            _obs, judged = move.settle_start(rt, far, lambda o: far[0][1], "寻找唱诗蓝龙")
        self.assertEqual(judged[0], "ok")
        self.assertEqual(move.expected_name(("甲", 9000), ("乙", 9000)), "甲")
        self.assertEqual(move.expected_name(None, ("乙", 9000)), "乙")
        self.assertIsNone(move.expected_name())

    def rule(self, obs):
        names = [entry for entry in obs.regions if entry != move.TRACKER_DISTANCE]
        return ("ok", "", move.Shape(names[0], (), True)) if names == ["寻找唱诗蓝龙"] else \
            ("stop", "开始时任务栏的位置有多余的文字", None)

    def test_the_start_settles_on_two_exact_reads_of_three(self):
        rt = SimpleNamespace(log=lambda *a, **k: None)
        burst = [(o, self.rule(o)) for o in (bar_obs(bar_frame(1)), bar_obs(bar_frame(1)),
                                            bar_obs(bar_frame(1), name="找唱诗蓝龙"))]
        obs, judged = move.settle_start(rt, burst, self.rule)
        self.assertEqual(judged[0], "ok")
        self.assertEqual(obs.regions, ("寻找唱诗蓝龙",))  # the last frame read by pixels
        self.assertEqual(rt.android_bar_glyph.source, "run")

    def test_a_ledger_refusal_for_another_name_is_an_unconfirmed_start_read(self):
        # Codex p7-nameonly-l34-r1 finding 2: the map flow kept the far bar 「寻找唱诗蓝龙」; on 星海 one OCR miss of
        # it in the walk's start burst is an unconfirmed read, not a stop; two reads of the kept name settle it
        rt = SimpleNamespace(log=lambda *a, **k: None, android_quest_bar=("寻找唱诗蓝龙", 9075))
        miss = move.bar_ledger(rt, bar_obs(bar_frame(1), name="找唱诗蓝龙"))
        self.assertEqual((miss.kind, miss.bar_refused, miss.reason), ("other", "hud", move.LEDGER_NAME_CHANGED))
        seen, judged = move.start_read(rt, miss)
        self.assertEqual((seen.kind, seen.bar_refused, judged), ("hud", None, ("wait", move.LEDGER_NAME_CHANGED, None)))
        self.assertEqual(move.start_expected(rt, "starsea"), "寻找唱诗蓝龙")
        for order in ((0, 1, 0), (0, 0, 1)):
            frames = [bar_obs(bar_frame(1)), seen]
            burst = [(frames[i], self.rule(frames[i]) if i == 0 else judged) for i in order]
            rt.android_bar_glyph = None
            obs, verdict = move.settle_start(rt, burst, self.rule, "寻找唱诗蓝龙")
            with self.subTest(order=order):
                self.assertEqual(verdict[0], "ok")
                self.assertEqual((obs.kind, obs.regions), ("hud", ("寻找唱诗蓝龙",)))  # the last frame by pixels
        # only one read of the kept name: no reference, nothing sent
        rt.android_bar_glyph = None
        burst = [(bar_obs(bar_frame(1)), self.rule(bar_obs(bar_frame(1)))), (seen, judged), (seen, judged)]
        with patch("android.far_bar.stored_glyph", return_value=None):
            self.assertEqual(move.settle_start(rt, burst, self.rule, "寻找唱诗蓝龙")[1],
                             ("stop", move.START_NOT_EXACT, None))
        self.assertIsNone(rt.android_bar_glyph)
        # another quest's pixels on the deciding frame: no match, never a start on it
        rt.android_bar_glyph = None
        other = move.start_read(rt, move.bar_ledger(rt, bar_obs(bar_frame(2), name="别的任务名字")))
        burst = [(bar_obs(bar_frame(1)), self.rule(bar_obs(bar_frame(1))))] * 2 + [other]
        self.assertNotEqual(move.settle_start(rt, burst, self.rule, "寻找唱诗蓝龙")[1][0], "ok")

    def test_only_a_name_change_refusal_of_the_ledger_is_unconfirmed(self):
        rt = SimpleNamespace(log=lambda *a, **k: None, android_quest_bar=("寻找唱诗蓝龙", 9075))
        near = move.bar_ledger(rt, bar_obs(bar_frame(1), distance=150))
        self.assertEqual(near.kind, "other")
        self.assertIsNone(move.start_read(rt, near)[1])  # a distance refusal stays a stop
        ref = move.glyph_reference([bar_obs(bar_frame(1))] * 2, "寻找唱诗蓝龙")
        miss = move.bar_ledger(rt, bar_obs(bar_frame(1), name="找唱诗蓝龙"))
        self.assertIsNotNone(move.start_read(rt, miss)[1])
        self.assertIsNone(move.start_read(rt, replace(miss, bar_refused="other"))[1])  # a stop screen's kind
        self.assertIsNone(move.start_read(rt, replace(miss, reason="画面（别的理由）"))[1])  # another refusal
        self.assertIsNone(move.start_read(SimpleNamespace(android_quest_bar=rt.android_quest_bar,
                                                          android_bar_glyph=ref), miss)[1])  # after the start
        self.assertIsNone(move.start_read(SimpleNamespace(), miss)[1])  # no kept bar
        # the fix check (r2): a distance under 200 m or a jump on the misread frame, or a second row beside the
        # name, stays a stop; a far distance within the ledger's step is an unconfirmed read
        for metres, unconfirmed in ((150, False), (9075 + 20, False), (9075 + 10, True)):
            refused = move.bar_ledger(rt, bar_obs(bar_frame(1), name="找唱诗蓝龙", distance=metres))
            with self.subTest(metres=metres):
                self.assertEqual(refused.reason, move.LEDGER_NAME_CHANGED)
                self.assertEqual(move.start_read(rt, refused)[1] is not None, unconfirmed)
        rows = (("寻找唱诗蓝龙", [130, 228, 115, 25]), ("点击继续", [130, 256, 80, 22]))
        two = move.Observation(bar_frame(1), "hud", 0.0, regions=tuple(r[0] for r in rows), tracker_rows=rows,
                               raw=rows, name_only=False)
        two = move.bar_ledger(rt, two)
        self.assertEqual(two.reason, move.LEDGER_NAME_CHANGED)
        self.assertIsNone(move.start_read(rt, two)[1])
        self.assertIsNone(move.start_expected(SimpleNamespace(), "starsea"))
        self.assertEqual(move.start_expected(SimpleNamespace(), "miraland", linked=("乙", 9000)), "乙")

    def test_the_deciding_unconfirmed_frame_answers_to_the_ledger_after_its_pixels(self):
        # a misread name with a far distance within the ledger's step: by its pixels it is the kept name, and the
        # ledger then keeps its reading (a 150 m misread never gets here: start_read leaves it a stop)
        rt = SimpleNamespace(log=lambda *a, **k: None, android_quest_bar=("寻找唱诗蓝龙", 9075))
        self.assertIsNone(move.start_read(rt, move.bar_ledger(rt, bar_obs(bar_frame(1), name="找唱诗蓝龙",
                                                                          distance=150)))[1])
        miss = move.bar_ledger(rt, bar_obs(bar_frame(1), name="找唱诗蓝龙", distance=9080))
        seen, judged = move.start_read(rt, miss)
        self.assertIsNotNone(judged)
        burst = [(bar_obs(bar_frame(1)), self.rule(bar_obs(bar_frame(1))))] * 2 + [(seen, judged)]
        with patch("android.far_bar.note_bar"):
            obs, verdict = move.settle_start(rt, burst, self.rule, "寻找唱诗蓝龙")
        self.assertEqual((obs.kind, obs.regions[0], verdict[0]), ("hud", "寻找唱诗蓝龙", "ok"))
        self.assertEqual(rt.android_quest_bar, ("寻找唱诗蓝龙", 9080))

    def test_one_exact_read_needs_the_stored_glyph_else_nothing_is_sent(self):
        burst = [(o, self.rule(o)) for o in (bar_obs(bar_frame(1)), bar_obs(bar_frame(1), name="找唱诗蓝龙"),
                                            bar_obs(bar_frame(1), name="唱诗蓝龙"))]
        rt = SimpleNamespace(log=lambda *a, **k: None)
        with patch("android.far_bar.stored_glyph", return_value=None):
            obs, judged = move.settle_start(rt, burst, self.rule)
        self.assertEqual(judged[0], "stop")
        self.assertIsNone(getattr(rt, "android_bar_glyph", None))
        stored = move.glyph_reference([bar_obs(bar_frame(1))] * 2, "寻找唱诗蓝龙", source="record")
        with patch("android.far_bar.stored_glyph", return_value=stored):
            obs, judged = move.settle_start(rt, burst, self.rule)
        self.assertEqual((judged[0], rt.android_bar_glyph.source), ("ok", "record"))
        other = [(o, self.rule(o)) for o in (bar_obs(bar_frame(2), name="找唱诗蓝龙"),) * 3]
        rt = SimpleNamespace(log=lambda *a, **k: None)
        with patch("android.far_bar.stored_glyph", return_value=stored):
            self.assertEqual(move.settle_start(rt, other, self.rule)[1][0], "stop")  # pixels of another name
        self.assertIsNone(getattr(rt, "android_bar_glyph", None))


class StoredGlyphTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        for target, value in (("android.paths.DATA_ROOT", Path(self.folder.name)), ("android.paths.RESOURCE_ROOT", ROOT)):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.rt = SimpleNamespace(android_account_key=KEY)
        self.ref = move.glyph_reference([bar_obs(bar_frame(1))] * 2, "寻找唱诗蓝龙")

    def record(self, name="寻找唱诗蓝龙", at=NOW):
        from file_io import write_json
        path = account.record_path(Path(self.folder.name), KEY, far_bar.RECORD_NAME)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, {"schema_version": 1, "scope": "android_game_account", "account": KEY, "name": name,
                          "metres": 9075, "map": "miraland", "at": at.isoformat(timespec="seconds")})

    def test_written_only_beside_a_record_of_the_same_name_and_read_back(self):
        self.assertFalse(far_bar.note_glyph(self.rt, self.ref, NOW))  # no record
        self.record(name="别的任务")
        self.assertFalse(far_bar.note_glyph(self.rt, self.ref, NOW))
        self.record()
        self.assertFalse(far_bar.note_glyph(self.rt, replace(self.ref, source="record"), NOW))
        self.assertTrue(far_bar.note_glyph(self.rt, self.ref, NOW))
        stored = far_bar.stored_glyph(self.rt, NOW + timedelta(hours=1))
        self.assertEqual((stored.name, stored.source), ("寻找唱诗蓝龙", "record"))
        self.assertLessEqual(move.glyph_score(bar_frame(1), stored)[0], move.GLYPH_MAX)

    def test_a_glyph_stored_before_the_strokes_only_mask_is_never_used(self):
        import json
        self.record()
        self.assertTrue(far_bar.note_glyph(self.rt, self.ref, NOW))
        path = account.record_path(Path(self.folder.name), KEY, far_bar.RECORD_NAME).parent / far_bar.GLYPH_NAME
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], 2)
        self.assertIsNotNone(far_bar.stored_glyph(self.rt, NOW))
        data["schema_version"] = 1  # written before 12-07 lead 35: its mask may hold the ground behind the name
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertIsNone(far_bar.stored_glyph(self.rt, NOW))

    def test_voided_and_expired_with_the_record(self):
        self.record()
        far_bar.note_glyph(self.rt, self.ref, NOW)
        self.record(name="别的任务")  # the record now names another quest
        self.assertIsNone(far_bar.stored_glyph(self.rt, NOW))
        later = NOW + timedelta(days=far_bar.EXPIRY_DAYS, hours=1)
        self.record(at=later - timedelta(hours=1))  # the record refreshed since; the glyph itself is too old
        self.assertIsNotNone(far_bar.recorded(self.rt, later))
        self.assertIsNone(far_bar.stored_glyph(self.rt, later))
        self.assertIsNone(far_bar.stored_glyph(SimpleNamespace(android_account_key="f" * len(KEY)),
                                               NOW))


if __name__ == "__main__":
    unittest.main()
