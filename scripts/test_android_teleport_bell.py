"""Android big-map teleport and the 星海 crystal route entry offline (agent/android/teleport.py, crystal_route.py): the
crystal route's bells and its entry (the task, the dev entry).
python/python.exe -B scripts/test_android_teleport_bell.py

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

import itertools
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))  # Windows CI's maa package has no bin of its own
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android import account, crystal_route, move, pages, teleport, walk_hud  # noqa: E402
from android.teleport import Stop  # noqa: E402
from android_test_support.teleport import FakeWorld, HUB, HudIo, MAIN, MISS, READER, hit  # noqa: E402
from android_test_support.teleport_fixtures import (  # noqa: E402,F401  (setUpModule: the module fixture)
    setUpModule, ACCOUNT, Accounts, CONFIRM_FRAME, DAY, SAFE_NOON)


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


if __name__ == "__main__":
    unittest.main()
