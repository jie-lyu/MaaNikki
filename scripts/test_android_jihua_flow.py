"""android.jihua's step on a scripted device (rows as numbers from the survey of 2026-12-11 17:34-17:49 and its
frames r1/, lv/, go/; no frames, no device)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from android import claim_records, gesture, jihua, pages, realm, reward_layer, screen_rows  # noqa: E402

PROMPT_ROW = ("打开素材激化台", [790, 330, 183, 29], [])
HUD_ROWS = [("商城", [636, 61, 38, 24], []), ("任务", [1061, 64, 40, 19], [])]
LOAD_0 = [("旅者", [36, 603, 46, 26], []), ("0%", [1192, 625, 40, 30], [])]  # lv/b1
LOAD_100 = [("大喵", [45, 597, 81, 25], []), ("100%", [1182, 625, 60, 30], [])]  # r1/r1


def frame(kind, rows=(), title=None):
    return SimpleNamespace(kind=kind, title=title, rows=list(rows))


HUD, PROMPT = frame("hud", HUD_ROWS), frame("hud", HUD_ROWS + [PROMPT_ROW])
LOADING, LOADED = frame("unknown", LOAD_0), frame("unknown", LOAD_100)
WORLD_BEFORE = frame("unknown", HUD_ROWS)  # go/ after: the world drawn before the load, read as unknown
NPC = frame("hud", HUD_ROWS + [("对话", [850, 340, 60, 29], [])])


class Device:
    """Scripted frames: each screen_now takes the next (the last repeats); every push is logged with its frame. The
    clock (time.monotonic while patched) is the device's own: each frame advances it by FRAME_S, so every wait in
    the code under test is counted in frames, never in the host's real time (a Windows runner importing android.move
    on the first prompt read used up a real 50 ms deadline before the second frame, 2026-12-11)."""

    FRAME_S = .01

    def __init__(self, frames, after_push=None):
        self.frames, self.after_push, self.pushes, self.taps = list(frames), after_push or {}, [], []
        self.stopped, self.TOUCH_KEY_ATTEMPTS, self.logs, self.now = False, 3, [], 0.0

    def clock(self):
        return self.now

    def screen_now(self, _rt):
        self.now += self.FRAME_S
        f = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        return SimpleNamespace(kind=f.kind, title=f.title), f, f

    def push(self, _rt, f, angle, magnitude, seconds, *_a, not_after, **_k):
        self.pushes.append((f, angle, seconds))
        self.frames = list(self.after_push.get(len(self.pushes), self.frames))
        return True

    # rt
    def pause(self, _s):
        return True

    def _frame_still_valid(self, _f):
        return True

    def log(self, text):
        self.logs.append(text)

    def diagnostic(self, *_a, **_k):
        return {}


def patched(device):
    stack = [mock.patch("time.monotonic", device.clock),
             mock.patch.object(pages, "screen_now", device.screen_now),
             mock.patch.object(screen_rows, "frame_rows", lambda r: r.rows),
             mock.patch.object(pages, "nothing_recognised", lambda s, r: False),
             mock.patch.object(pages, "fading", lambda s, r: False),
             mock.patch.object(gesture, "joystick_step", device.push),
             mock.patch("android.device.decision_deadline", lambda f, s: 1e18),
             mock.patch.object(realm, "OPEN_WAIT", .05), mock.patch.object(realm, "SETTLE_GAP", 0),
             mock.patch.object(jihua, "LOADING_SHOW_WAIT", .05), mock.patch.object(jihua, "PUSH_WATCH", .02),
             mock.patch.object(jihua, "ENTER_WAIT", .2), mock.patch.object(jihua, "LEAVE_WAIT", .2)]
    return stack


class Run:
    def __init__(self, device):
        self.stack = patched(device)

    def __enter__(self):
        for p in self.stack:
            p.start()

    def __exit__(self, *_exc):
        for p in reversed(self.stack):
            p.stop()


class Predicates(unittest.TestCase):
    def test_loading_by_the_percentage_at_its_place(self):
        for f in (LOADING, LOADED):
            self.assertTrue(jihua.loading(f, f.rows))
        self.assertFalse(jihua.loading(HUD, HUD.rows + [("100%", [1182, 625, 60, 30], [])]))  # the HUD is never loading
        self.assertFalse(jihua.loading(WORLD_BEFORE, WORLD_BEFORE.rows + [("100%", [600, 300, 60, 30], [])]))

    def test_realm_view_is_the_hud_not_loading(self):
        self.assertTrue(jihua.realm_view(HUD, HUD.rows))
        self.assertFalse(jihua.realm_view(LOADING, LOADING.rows))
        self.assertFalse(jihua.realm_view(WORLD_BEFORE, WORLD_BEFORE.rows))

    def test_pick_button_pine_cone_first_then_daisy_never_another(self):
        cells = {"纽扣松果": [340, 110, 50, 60], "小绵菊": [90, 250, 50, 60]}
        with mock.patch.object(jihua, "icon_cell", lambda image, name: (0.9, cells.get(name))), \
                mock.patch.object(jihua, "owned", lambda rows, cell: rows[tuple(cell)]):
            self.assertEqual(jihua.pick(None, {(340, 110, 50, 60): 193, (90, 250, 50, 60): 311})[0], "纽扣松果")
            self.assertEqual(jihua.pick(None, {(340, 110, 50, 60): 0, (90, 250, 50, 60): 311})[0], "小绵菊")
            self.assertIsNone(jihua.pick(None, {(340, 110, 50, 60): 0, (90, 250, 50, 60): 0}))
            unread = jihua.pick(None, {(340, 110, 50, 60): None, (90, 250, 50, 60): 311})
            self.assertEqual(unread, ("纽扣松果", None, None))  # not absent, not 0: no fallback
        self.assertEqual(jihua.MATERIALS, ("纽扣松果", "小绵菊"))


class WayIn(unittest.TestCase):
    def test_loading_seen_then_two_hud_frames(self):
        d = Device([WORLD_BEFORE, HUD, LOADING, LOADED, HUD, HUD])
        with Run(d):
            self.assertIsNotNone(jihua.through_loading(d, "进"))

    def test_the_hud_without_a_loading_screen_is_never_the_realm(self):
        d = Device([HUD, HUD, HUD])
        with Run(d), self.assertRaises(jihua.Stop):
            jihua.through_loading(d, "进")

    def test_another_page_while_loading_stops(self):
        d = Device([LOADING, frame("page", [], "奇想日历")])
        with Run(d), self.assertRaises(jihua.Stop):
            jihua.through_loading(d, "进")


class Prompt(unittest.TestCase):
    def test_the_prompt_on_two_frames_without_a_push(self):
        d = Device([PROMPT, PROMPT])
        with Run(d):
            self.assertEqual(jihua.find_prompt(d), PROMPT_ROW[1])
        self.assertEqual(d.pushes, [])

    def test_pushes_forward_half_a_second_each_on_a_fresh_empty_frame(self):
        d = Device([HUD, HUD, HUD], after_push={1: [HUD, HUD, HUD], 2: [PROMPT, PROMPT]})
        with Run(d):
            self.assertEqual(jihua.find_prompt(d), PROMPT_ROW[1])
        self.assertEqual([(a, s) for _f, a, s in d.pushes], [(270, .5), (270, .5)])

    def test_at_most_five_pushes_then_stop(self):
        d = Device([HUD])
        with Run(d), self.assertRaises(jihua.Stop):
            jihua.find_prompt(d)
        self.assertEqual(len(d.pushes), jihua.FORWARD_MAX)

    def test_another_text_in_the_prompt_bar_stops_without_a_push(self):
        d = Device([NPC])
        with Run(d), self.assertRaises(jihua.Stop):
            jihua.find_prompt(d)
        self.assertEqual(d.pushes, [])

    def test_no_push_on_a_frame_that_shows_a_prompt(self):
        d = Device([HUD, HUD, PROMPT, PROMPT])
        with Run(d):
            self.assertEqual(jihua.find_prompt(d), PROMPT_ROW[1])
        self.assertEqual(d.pushes, [])  # the push's own fresh frame showed the prompt: nothing sent


class WayOut(unittest.TestCase):
    def test_one_back_push_then_loading_then_proof(self):
        d = Device([HUD, HUD, HUD], after_push={1: [LOADING, LOADED, HUD, HUD]})
        with Run(d), mock.patch.object(jihua, "prove_open_world", lambda rt: True):
            self.assertTrue(jihua.leave_realm(d))
        self.assertEqual([(a, s) for _f, a, s in d.pushes], [(90, 1.5)])

    def test_never_a_push_onto_a_loading_screen(self):
        # after the first push the realm shows twice, then the load starts on the push's own fresh frame
        d = Device([HUD, HUD, HUD], after_push={1: [HUD, HUD, HUD, LOADING, LOADING, HUD, HUD]})
        with Run(d), mock.patch.object(jihua, "PUSH_WATCH", 0), \
                mock.patch.object(jihua, "prove_open_world", lambda rt: True):
            self.assertTrue(jihua.leave_realm(d))
        self.assertTrue(all(jihua.realm_view(f, f.rows) for f, _a, _s in d.pushes))
        self.assertLessEqual(len(d.pushes), jihua.BACK_MAX)

    def test_still_in_the_realm_after_two_pushes_stops(self):
        d = Device([HUD])
        with Run(d), self.assertRaises(jihua.Stop):
            jihua.leave_realm(d)
        self.assertEqual(len(d.pushes), jihua.BACK_MAX)

    def test_a_loading_screen_before_any_push_stops(self):
        d = Device([LOADING])
        with Run(d), mock.patch.object(jihua, "through_loading", lambda *a, **k: object()), \
                mock.patch.object(jihua, "prove_open_world", lambda rt: True), self.assertRaises(jihua.Stop):
            jihua.leave_realm(d)
        self.assertEqual(d.pushes, [])

    def test_the_open_world_not_proven_is_not_left(self):
        d = Device([HUD, HUD, HUD], after_push={1: [LOADING, HUD, HUD]})
        with Run(d), mock.patch.object(jihua, "prove_open_world", lambda rt: False):
            self.assertFalse(jihua.leave_realm(d))


class Binding:
    def valid(self, _rt):
        return True


class Step(unittest.TestCase):
    def setUp(self):
        self.marked = []
        record = mock.MagicMock()
        record.done_today.return_value = False
        record.mark.side_effect = self.marked.append
        self.record = record
        self.stack = [mock.patch.object(jihua, "JihuaRecord", lambda root, binding: record),
                      mock.patch.object(jihua, "data_root", lambda: None),
                      mock.patch.object(realm, "near_reset", lambda moment: False),
                      mock.patch.object(realm, "end_run", lambda rt: self.ended.append(1))]
        self.ended = []
        for p in self.stack:
            p.start()

    def tearDown(self):
        for p in reversed(self.stack):
            p.stop()

    def rt(self):
        return SimpleNamespace(stopped=False, log=lambda text: None, diagnostic=lambda *a, **k: {})

    def test_todays_record_refuses_with_nothing_opened(self):
        self.record.done_today.return_value = True
        with mock.patch.object(jihua, "open_page", side_effect=AssertionError):
            self.assertTrue(jihua.run(self.rt(), Binding()))

    def test_low_energy_is_not_done_before_the_realm(self):
        with mock.patch.object(jihua, "open_page", lambda rt: ("low", (9, 350))), \
                mock.patch.object(jihua, "tap_go", side_effect=AssertionError), \
                self.assertRaises(claim_records.StepNotDone):
            jihua.run(self.rt(), Binding())
        self.assertEqual(self.marked, [])

    def inside(self, outcome, walked=True):
        calls = []
        with mock.patch.object(jihua, "open_page", lambda rt: ("open", (164, 350))), \
                mock.patch.object(jihua, "tap_go", lambda rt: True), \
                mock.patch.object(jihua, "through_loading", lambda rt, what: object()), \
                mock.patch.object(jihua, "inside", outcome), \
                mock.patch.object(pages, "screen_now", lambda rt: (None, None, None)), \
                mock.patch.object(jihua, "walk_out", lambda rt, station: calls.append(station) or walked):
            try:
                return jihua.run(self.rt(), Binding()), calls
            except Exception as error:  # noqa: BLE001
                return error, calls

    def test_not_done_in_the_realm_walks_out_then_is_not_done(self):
        def outcome(rt, record, binding, before):
            raise jihua.NotDone("框里的名字不对")
        result, calls = self.inside(outcome)
        self.assertIsInstance(result, claim_records.StepNotDone)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.ended, [])
        self.assertEqual(self.marked, [])

    def test_a_way_out_not_proven_ends_the_run(self):
        def outcome(rt, record, binding, before):
            raise jihua.NotDone("x")
        result, _calls = self.inside(outcome, walked=False)
        self.assertFalse(result)
        self.assertEqual(self.ended, [1])

    def test_a_stop_in_the_realm_ends_the_run_and_never_walks_out(self):
        def outcome(rt, record, binding, before):
            raise jihua.Stop("提示不对")
        result, calls = self.inside(outcome)
        self.assertIsInstance(result, jihua.Stop)
        self.assertEqual(calls, [])
        self.assertEqual(self.ended, [1])

    def test_an_unsent_go_tap_is_not_done(self):
        error = realm.Stop("x")
        with mock.patch.object(jihua, "open_page", lambda rt: ("open", (164, 350))), \
                mock.patch.object(jihua, "tap_go", side_effect=error), \
                mock.patch.object(jihua, "sent_inputs", lambda: 3), \
                self.assertRaises(claim_records.StepNotDone):
            jihua.run(self.rt(), Binding())
        self.assertEqual(self.ended, [])


class Slot(unittest.TestCase):
    """inside() after the box: the slot read, the dev stop, and no final confirmation in this version."""

    def go(self, staged, stop=""):
        marked = []
        record = SimpleNamespace(mark=marked.append)
        rt = SimpleNamespace(stopped=False, log=lambda t: None, diagnostic=lambda *a, **k: {})
        good = jihua.Box("纽扣松果", 1, 100, 10, True)
        with mock.patch.object(jihua, "find_prompt", lambda rt: [790, 330, 183, 29]), \
                mock.patch.object(jihua, "open_station", lambda rt, box: object()), \
                mock.patch.object(jihua, "choose_product", lambda rt: True), \
                mock.patch.object(jihua, "choose_material", lambda rt: ("纽扣松果", 193, good, "f", CELL)), \
                mock.patch.object(jihua, "confirm_box", lambda rt, name, binding: True), \
                mock.patch.object(jihua, "slot_read", lambda rt: ((staged, (168, 350)), "slot")), \
                mock.patch.object(jihua, "dev_stop", lambda: stop), \
                mock.patch.object(jihua, "commit", lambda *a: self.committed.append(a[3:7]) or True), \
                mock.patch.object(realm, "near_reset", lambda m: False):
            try:
                result = jihua.inside(rt, record, Binding(), (164, 350))
            except jihua.Stop as error:
                return marked, str(error)
        return marked, result

    def setUp(self):
        self.committed = []

    def test_the_dev_stop_writes_the_record_on_the_filled_slot(self):
        marked, _text = self.go(10, "slot")
        self.assertEqual(marked, [jihua.KEY])

    def test_a_staged_cost_other_than_10_stops_without_the_record(self):
        marked, _text = self.go(30, "slot")
        self.assertEqual(marked, [])

    def test_without_the_dev_stop_the_commit_follows_with_what_was_read(self):
        marked, result = self.go(10)
        self.assertTrue(result)
        self.assertEqual(marked, [])  # commit() writes it, right before its tap
        self.assertEqual(self.committed, [("纽扣松果", CELL, 193, (168, 350))])

    def test_a_box_not_fitting_is_closed_and_not_done(self):
        rt = SimpleNamespace(stopped=False, log=lambda t: None, diagnostic=lambda *a, **k: {})
        closed = []
        for bad in (jihua.Box("星荧草", 1, 300, 30, True), jihua.Box("纽扣松果", 2, 200, 20, True),
                    jihua.Box("纽扣松果", 1, 100, 10, False)):
            with mock.patch.object(jihua, "find_prompt", lambda rt: [790, 330, 183, 29]), \
                    mock.patch.object(jihua, "open_station", lambda rt, box: object()), \
                    mock.patch.object(jihua, "choose_product", lambda rt: True), \
                    mock.patch.object(jihua, "choose_material", lambda rt, bad=bad: ("纽扣松果", 193, bad, "f", CELL)), \
                    mock.patch.object(jihua, "close_box", lambda rt: closed.append(1) or True), \
                    mock.patch.object(jihua, "confirm_box", side_effect=AssertionError), \
                    self.assertRaises(jihua.NotDone):
                jihua.inside(rt, SimpleNamespace(mark=None), Binding(), (164, 350))
        self.assertEqual(len(closed), 3)


class BoxBinding(unittest.TestCase):
    """Risk 728 (lead 128, review claim 29): inside() checks the account told at the start before the box's 「确认」;
    a focus change voids the first deciding frame and the binding with it, and tap_on_layer decides again on the next
    frames. The box's accept wants the binding still held on each tap frame: nothing sent."""

    def go(self, focus_change):
        box = frame("unknown", [("选择材料", [582, 173, 111, 34], [])])
        device, binding = Device([box]), SimpleNamespace(held=True)
        binding.valid = lambda _rt: binding.held
        clicks, asked = [], []

        def still_valid(f):  # the first frame asked about is voided by the focus change, the binding too
            asked.append(f)
            if focus_change and len(asked) == 1:
                binding.held = False
                return False
            return True
        device._frame_still_valid = still_valid
        device.action = lambda name, **fields: clicks.append(list(fields["target"])) or True
        good = jihua.Box("纽扣松果", 1, 100, 10, True)
        with Run(device), mock.patch.object(jihua, "find_prompt", lambda rt: [790, 330, 183, 29]), \
                mock.patch.object(jihua, "open_station", lambda rt, box: object()), \
                mock.patch.object(jihua, "choose_product", lambda rt: True), \
                mock.patch.object(jihua, "choose_material", lambda rt: ("纽扣松果", 193, good, "f", CELL)), \
                mock.patch.object(jihua, "box_numbers_fit", lambda box, name: True), \
                mock.patch.object(jihua, "energy_icon", lambda image: True), \
                mock.patch.object(pages, "_forbidden_near", lambda recognize, box: None), \
                mock.patch.object(pages, "decision_deadline", lambda f, s: 1e18), \
                mock.patch.object(jihua, "slot_read", lambda rt: None), \
                mock.patch.object(realm, "near_reset", lambda m: False):
            try:
                jihua.inside(device, SimpleNamespace(mark=None), binding, (164, 350))
            except pages.PageMismatch:
                pass
        return clicks

    def test_a_focus_change_before_the_box_confirm_sends_nothing(self):
        self.assertEqual(self.go(True), [])
        self.assertEqual(self.go(False), [[777, 526]])  # control: no focus change, the box's 确认 tapped once


# The filled slot of 2026-12-11 18:06 (after the box's 确认 with 纽扣松果), as numbers.
SLOT = [("素材激化", [74, 16, 94, 29], []), ("168/350", [1124, 22, 93, 23], []), ("168/350+", [1124, 22, 110, 23], []),
        ("预计获得", [753, 106, 96, 30], []), ("闪亮泡泡", [970, 154, 98, 30], []), ("1/193", [364, 172, 56, 26], []),
        ("120", [120, 173, 46, 25], []), ("311", [122, 311, 44, 26], []), ("100", [995, 331, 52, 29], []),
        ("消耗材料", [793, 416, 96, 30], []), ("消耗：10", [964, 573, 105, 25], []), ("激化材料", [952, 608, 130, 38], [])]
CELL = [313, 91, 105, 105]


def slot(**change):
    rows = [list(row) for row in SLOT]
    for old, new in change.items():
        for row in rows:
            if row[0] == old.replace("_", "/"):
                row[0] = new
    return [tuple(row) for row in rows]


class FinalReady(unittest.TestCase):
    def test_the_filled_slot_as_read(self):
        self.assertTrue(jihua.final_ready(SLOT, CELL, 193))

    def test_another_owned_count_or_quantity(self):
        self.assertFalse(jihua.final_ready(SLOT, CELL, 192))
        self.assertFalse(jihua.final_ready(slot(**{"1_193": "2/193"}), CELL, 193))

    def test_the_count_in_another_cell(self):
        self.assertFalse(jihua.final_ready(SLOT, [60, 230, 105, 105], 193))
        self.assertFalse(jihua.final_ready(SLOT, [60, 91, 105, 105], 193))  # the same row, another column

    def test_two_materials_put_in(self):
        self.assertFalse(jihua.final_ready(SLOT + [("1/311", [122, 311, 44, 26], [])], CELL, 193))

    def test_another_cost_gain_or_button(self):
        self.assertFalse(jihua.final_ready(slot(**{"消耗：10": "消耗：30"}), CELL, 193))
        self.assertFalse(jihua.final_ready(slot(**{"100": "300"}), CELL, 193))
        self.assertFalse(jihua.final_ready(slot(激化材料="最终确认"), CELL, 193))
        moved = [r if r[0] != "激化材料" else ("激化材料", [952, 520, 130, 38], []) for r in SLOT]
        self.assertFalse(jihua.final_ready(moved, CELL, 193))

    def test_the_energy_not_read_or_too_low(self):
        self.assertFalse(jihua.final_ready([r for r in SLOT if "/350" not in r[0]], CELL, 193))
        self.assertFalse(jihua.final_ready(slot(**{"168_350": "9/350", "168_350+": "9/350+"}), CELL, 193))

    def test_a_box_open_over_it(self):
        self.assertFalse(jihua.final_ready(SLOT + [("选择材料", [582, 173, 111, 34], [])], CELL, 193))


ANIMATION = frame("unknown", [("跳过全部", [1135, 27, 114, 35], [])])  # after1/
LAYER = frame("unknown", [("恭喜获得", [569, 162, 138, 44], []), ("100", [583, 393, 31, 16], []),
                          ("点击空白区域继续", [567, 638, 143, 22], [])])  # after2/
STATION_AFTER = frame("unknown", [r for r in SLOT if r[0] not in ("1/193", "消耗：10", "100")] +
                      [("192", [375, 174, 43, 24], []), ("消耗：0", [969, 574, 95, 25], [])])  # final/ after, 158 aside


class AfterFinal(unittest.TestCase):
    def watch(self, frames):
        d = Device(frames)
        layer = mock.patch("android.mailbox.is_claim_layer", lambda s, f: f is LAYER)
        with Run(d), layer, mock.patch.object(reward_layer, "layer_evidence", lambda f: f is LAYER), \
                mock.patch.object(jihua, "AFTER_WAIT", .05):
            return jihua.watch_final(d)

    def test_the_animation_is_waited_through_never_tapped(self):
        self.assertTrue(jihua.animation(ANIMATION, ANIMATION.rows))
        self.assertTrue(jihua.animation(frame("unknown"), []))
        self.assertFalse(jihua.animation(frame("unknown", [("跳过全部", [600, 300, 114, 35], [])]),
                                         [("跳过全部", [600, 300, 114, 35], [])]))
        self.assertFalse(jihua.animation(LAYER, LAYER.rows))
        self.assertTrue(self.watch([STATION_AFTER, ANIMATION, ANIMATION, LAYER]))

    def test_another_screen_after_the_commit_stops(self):
        with self.assertRaisesRegex(jihua.Stop, "认不出"):
            self.watch([ANIMATION, frame("unknown", [("确认", [740, 505, 74, 43], [])])])

    def test_no_layer_in_time_stops(self):
        with self.assertRaises(jihua.Stop):
            self.watch([ANIMATION])

    def after(self, energy, left):
        rows = [r for r in STATION_AFTER.rows if "/350" not in r[0] and r[0] != "192"] + [
            (f"{energy}/350+", [1124, 22, 110, 23], []), (str(left), [375, 174, 43, 24], [])]
        d = Device([frame("unknown", rows)])
        with Run(d), mock.patch.object(realm, "close_layer", lambda rt, b: True):
            return jihua.after_final(d, Binding(), "纽扣松果", CELL, 193, 168)

    def test_energy_and_count_exactly_one_portion_lower(self):
        self.assertEqual(self.after(158, 192), (158, 192))

    def test_other_numbers_stop(self):
        for energy, left in ((148, 192), (158, 191), (168, 193)):
            with self.assertRaises(jihua.Stop):
                self.after(energy, left)


class Commit(unittest.TestCase):
    def go(self, energy=(168, 350), tap=True, unsent=False):
        marked, cleared = [], []
        record = SimpleNamespace(mark=marked.append, clear=cleared.append)
        rt = SimpleNamespace(stopped=False, log=lambda t: None)
        counts = iter([5, 5] if unsent else [5, 6])

        def tapped(*_a):
            if marked != [jihua.KEY]:
                raise AssertionError("the record must be written before the tap")
            if tap is True:
                return True
            raise tap
        with mock.patch.object(jihua, "tap_final", tapped), \
                mock.patch.object(jihua, "sent_inputs", lambda: next(counts)), \
                mock.patch.object(realm, "near_reset", lambda m: False), \
                mock.patch.object(jihua, "watch_final", lambda rt: True), \
                mock.patch.object(jihua, "after_final", lambda *a: (158, 192)), \
                mock.patch.object(jihua, "walk_out", lambda rt, station: True):
            try:
                return jihua.commit(rt, record, Binding(), "纽扣松果", CELL, 193, energy, "f"), marked, cleared
            except Exception as error:  # noqa: BLE001
                return error, marked, cleared

    def test_the_record_before_the_one_tap_then_the_way_out(self):
        result, marked, cleared = self.go()
        self.assertTrue(result)
        self.assertEqual((marked, cleared), ([jihua.KEY], []))

    def test_energy_unread_or_low_sends_nothing_and_writes_nothing(self):
        for energy in (None, (9, 350)):
            result, marked, _cleared = self.go(energy)
            self.assertIsInstance(result, jihua.Stop)
            self.assertEqual(marked, [])

    def test_a_refused_tap_proven_unsent_takes_the_record_back(self):
        result, marked, cleared = self.go(tap=pages.LayerMismatch("x", None, None, None), unsent=True)
        self.assertIsInstance(result, pages.LayerMismatch)
        self.assertEqual(cleared, [jihua.KEY])

    def test_a_tap_that_may_have_gone_out_keeps_the_record(self):
        result, marked, cleared = self.go(tap=pages.LayerMismatch("x", None, None, None))
        self.assertIsInstance(result, pages.LayerMismatch)
        self.assertEqual(cleared, [])


if __name__ == "__main__":
    unittest.main()
