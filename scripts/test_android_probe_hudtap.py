"""Offline tests of the Android probe (scripts/android/probe.py): the guarded HUD tap (two frames, the touch marker, lift
check, deadlines, SIGTERM) and the guarded commands' command line (purpose, marker, device lock, runner lock).
python/python.exe -B scripts/test_android_probe_hudtap.py

No device, adb or game: the controller is a fake that records what the probe would send. Split from
test_android_probe.py (refactor lead 125); the fakes, the probe loaded by path and the guarded-tap mixin
these files share are in android_test_support/probe_fakes.py.
"""
from __future__ import annotations

import sys
import contextlib
import io
import json
import re
import signal
import time
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

if str(Path(__file__).resolve().parent) not in sys.path:  # android_test_support beside this file, also under -I
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from android_test_support.probe_fakes import (BOOT, DUCK, EARLIER, FREE, LIFTED, OWN_TAP, READINGS,  # noqa: E402
                                              SECRET, SHOP_POINT, FakeFrame, FakeRecognizer,
                                              GuardedTapCase, probe, touch_dump, TouchController)


HELD_AFTER = EARLIER + (("DOWN", 2000),)  # this tap's DOWN, no UP yet


class HudTapTests(GuardedTapCase, unittest.TestCase):
    """hudtap: the HUD control's two frames, the touch marker, the lift check and its recovery, deadlines, SIGTERM, bgcheck."""

    def hudtap(self, frames, readings=READINGS, action="shop", **controller):
        return self.run_tap(["hudtap", action], probe.HudTap(action), frames, readings, **controller)

    # -- hudtap

    def test_hudtap_refuses_when_the_deciding_frame_is_not_the_hud(self):
        unknown = FakeFrame(self.actions.Screen("unknown", reason="认不出当前画面"))
        status = self.hudtap([unknown, self.hud()])
        self.assertEqual(status, probe.STATUS_REFUSED)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.recognizer.judged, 1)  # no confirming frame either
        self.assertEqual((self.record["refused_at"], self.record["screens"]), ("decide", ["unknown"]))
        self.assertTrue((self.out / self.record["frames"]["decide"]).is_file())  # the refusing frame is kept
        self.assertTrue(json.loads(self.log_text().splitlines()[-1])["refused"])
        self.assertIn("not the HUD", self.stderr)

    def test_hudtap_refuses_when_the_control_is_exposed_on_the_deciding_frame_only(self):
        for action, refused in (("shop", self.hud(exposed=(None, "「商城」的图标被压暗了"))),
                                ("menu", self.hud(duck="鸭子图标被压暗了"))):
            with self.subTest(action=action):
                self.out = self.root / action
                status = self.hudtap([self.hud(), refused], action=action)
                self.assertEqual(status, probe.STATUS_REFUSED)
                self.assertEqual(self.clicks(), [])
                self.assertEqual((self.record["refused_at"], self.record["screens"]), ("confirm", ["hud", "hud"]))
                self.assertEqual(set(self.record["frames"]), {"decide", "confirm"})
                self.assertIn("not exposed", self.record["outcome"])

    def test_hudtap_refuses_a_forbidden_word_on_the_confirming_frame(self):
        status = self.hudtap([self.hud(), self.hud(word=f"¥6 {SECRET}")])
        self.assertEqual(status, probe.STATUS_REFUSED)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.record["guard"], [None, "¥"])  # the word's label, not the line it was read in
        self.assertEqual(self.record["refused_at"], "confirm")
        self.assert_no_ocr_text("¥6")

    def test_hudtap_refuses_unless_every_reading_shows_nothing_held_and_no_new_input(self):
        cases = {"held before deciding": ([touch_dump(held=True)], "before_decide", 0),
                 "unreadable before deciding": (["no reading"], "before_decide", 0),
                 "no boot id": ([touch_dump(boot="not a boot id")], "before_decide", 0),
                 "held before confirming": ([FREE, touch_dump(held=True)], "before_confirm", 1),
                 "input while deciding": ([FREE, LIFTED], "before_confirm", 1),
                 "held before the tap": ([FREE, FREE, touch_dump(held=True)], "before_tap", 2),
                 "input while confirming": ([FREE, FREE, LIFTED], "before_tap", 2),
                 "another boot": ([FREE, FREE, touch_dump(boot=BOOT.replace("0f", "1f"))], "before_tap", 2)}
        for name, (readings, stage, frames) in cases.items():
            with self.subTest(name):
                self.out = self.root / name
                status = self.hudtap([self.hud(), self.hud()], readings=readings)
                self.assertEqual(status, probe.STATUS_REFUSED)
                self.assertEqual(self.clicks(), [])
                self.assertEqual(self.record["refused_at"], stage)
                self.assertEqual(self.recognizer.judged, frames)  # no capture after a reading that refused
                if not frames:
                    self.assertIn("frames_note", self.record)

    def test_an_unconfirmed_lift_gets_an_explicit_up_then_the_marker(self):
        for name, after in (("no new UP", FREE), ("contact held", touch_dump(held=True, events=HELD_AFTER))):
            with self.subTest(name):
                self.out = self.root / name
                self.marker.unlink(missing_ok=True)
                status = self.hudtap([self.hud(), self.hud()], readings=[FREE, FREE, FREE, after])
                self.assertEqual(status, probe.STATUS_UNCONFIRMED)
                self.assertEqual(self.clicks(), [("click", *SHOP_POINT, 0), ("up", 0)])  # the explicit UP
                self.assertEqual(self.controller.reads, 3 + 2 * probe.RELEASE_READS)  # read again after it
                self.assertEqual((self.record["touch"]["released_after"], self.record["touch"]["explicit_up"]),
                                 (False, True))
                self.assertNotIn("after", self.record["frames"])  # no capture while a contact may be down
                self.assertNotIn(("screencap",), self.controller.events)
                self.assertIn("touch marker written", self.record["outcome"])
                marker = json.loads(self.marker.read_text(encoding="utf-8"))
                self.assertEqual(marker["serial"], "127.0.0.1:5555")
                self.assertEqual(set(marker), {"serial", "time", "reason"})

    def test_an_explicit_up_that_the_device_confirms_resolves_the_tap(self):
        held = touch_dump(held=True, events=HELD_AFTER)
        readings = [FREE, FREE, FREE] + [held] * probe.RELEASE_READS + [touch_dump(events=HELD_AFTER + (("UP", 2100),))]
        status = self.hudtap([self.hud(), self.hud()], readings=readings)
        self.assertEqual(status, 0, self.stderr)
        self.assertEqual(self.clicks(), [("click", *SHOP_POINT, 0), ("up", 0)])
        self.assertTrue(self.record["touch"]["explicit_up"] and self.record["touch"]["released_after"])
        self.assertFalse(self.marker.exists())

    def test_hudtap_failed_tap_is_still_released(self):
        status = self.hudtap([self.hud(), self.hud()], fail={"click"})
        self.assertEqual(status, probe.STATUS_UNCONFIRMED)
        self.assertEqual(self.clicks(), [("click", *SHOP_POINT, 0), ("up", 0)])
        self.assertIn("the tap failed", self.record["outcome"])

    def test_an_interrupted_tap_is_released_and_its_lift_read_from_the_device(self):
        with self.assertRaises(KeyboardInterrupt):
            self.hudtap([self.hud(), self.hud()], interrupt={"click"})
        self.assertEqual(self.clicks(), [("click", *SHOP_POINT, 0), ("up", 0)])
        self.assertEqual(self.controller.reads, 4)  # the device was read in the cleanup path
        self.assertIn("interrupted after sending: lift confirmed", self.record["outcome"])

    def test_an_unwritable_input_log_sends_nothing(self):
        device = probe.Device(TouchController(READINGS), probe.InputLog(self.root / "missing" / "log.jsonl", "t"))
        with mock.patch.object(device.log, "write", side_effect=OSError("disk full")), self.assertRaises(OSError):
            device.tap(1, 2)
        self.assertEqual(device.controller.events, [])  # neither the click nor an unlogged UP
        self.assertEqual(device.held, set())

    def test_hudtap_success_taps_the_confirmed_point_and_records_no_ocr_text(self):
        status = self.hudtap([self.hud(), self.hud()], action="menu")
        self.assertEqual(status, 0, self.stderr)
        point = [DUCK[0] + (DUCK[2] - 1) // 2, DUCK[1] + (DUCK[3] - 1) // 2]  # touch_point of the duck's box
        self.assertEqual(self.clicks(), [("click", *point, 0)])
        record = self.record
        self.assertEqual((record["command"], record["args"], record["purpose"]),
                         ("hudtap", {"action": "menu"}, "survey test"))
        self.assertEqual((record["screens"], record["guard"], record["target"], record["point"]),
                         (["hud", "hud"], [None, None], point, point))
        self.assertEqual(record["touch"], {"before_decide": "none", "before_confirm": "none", "before_tap": "none",
                                           "after": "none", "released_after": True, "same_boot": True,
                                           "explicit_up": False, "release_failed": [], "interrupted": False})
        self.assertEqual(set(record["frames"]), {"decide", "confirm", "after"})
        for name in record["frames"].values():
            self.assertTrue((self.out / name).is_file())
        self.assertNotIn("1050", json.dumps(record))  # no raw event times either
        log = [json.loads(line) for line in self.log_text().splitlines()]
        self.assertEqual([(r["command"], r.get("phase")) for r in log],
                         [("tap", "sending"), ("tap", "done"), ("hudtap", None)])
        self.assertTrue(all(r["purpose"] == "survey test" for r in log))
        self.assertTrue(log[-1]["ok"])
        self.assert_no_ocr_text()

    def test_a_late_confirming_capture_cannot_extend_the_deadline(self):
        class Late(FakeRecognizer):
            def on_one_frame(self, function):
                if self.judged == 1:
                    time.sleep(.3)  # the confirming capture is delivered late (the deadline runs from its request)
                return super().on_one_frame(function)
        with mock.patch.object(probe, "CONFIRM_DEADLINE_S", .2):
            status = self.run_tap(["hudtap", "shop"], probe.HudTap("shop"), [self.hud(), self.hud()], READINGS,
                                  recognizer=Late)
        self.assertEqual((status, self.record["refused_at"]), (probe.STATUS_REFUSED, "deadline"))
        self.assertEqual(self.clicks(), [])
        # past the 200 ms deadline (not ">= 300": Windows' monotonic clock ticks every ~15.6 ms, so the 300 ms sleep
        # can read as a little less)
        self.assertGreater(self.record["confirm_to_send_ms"], 200)
        self.assertFalse(self.marker.exists())  # nothing was sent: the marker reserved for the tap is gone

    def test_the_marker_is_on_disk_from_before_the_tap_until_the_lift_is_confirmed(self):
        self.assertEqual(self.hudtap([self.hud(), self.hud()]), 0, self.stderr)
        self.assertEqual(self.controller.marker_at_click, [True])
        self.assertFalse(self.marker.exists())
        # a marker already there (another process, or a crash): nothing is sent
        self.marker.write_text("{}", encoding="utf-8")
        self.out = self.root / "held marker"
        status = self.hudtap([self.hud(), self.hud()])
        self.assertEqual((status, self.record["refused_at"]), (probe.STATUS_REFUSED, "tap"))
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.marker.read_text(encoding="utf-8"), "{}")

    def test_an_interruption_during_the_lift_check_still_recovers_and_keeps_the_marker(self):
        held = touch_dump(held=True, events=HELD_AFTER)

        def interrupt():
            raise KeyboardInterrupt
        lifted = touch_dump(events=HELD_AFTER + (("UP", 2100),))
        for name, rest in (("still held", held), ("lifted after the UP", lifted)):
            with self.subTest(name):
                self.out = self.root / name
                self.marker.unlink(missing_ok=True)
                with self.assertRaises(KeyboardInterrupt):
                    self.hudtap([self.hud(), self.hud()], readings=[FREE, FREE, FREE, held, interrupt, rest])
                self.assertEqual(self.clicks(), [("click", *SHOP_POINT, 0), ("up", 0)])  # the explicit UP still sent
                self.assertTrue(self.record["touch"]["interrupted"])
                self.assertEqual(self.marker.exists(), name == "still held")
                self.assertEqual(self.record["touch"]["released_after"], name != "still held")
                self.assertTrue(self.record["outcome"].startswith("interrupted after sending"))

    def test_sigterm_during_the_recovery_is_deferred_until_it_is_done(self):
        held = touch_dump(held=True, events=HELD_AFTER)

        def terminate():
            signal.raise_signal(signal.SIGTERM)  # as `timeout` sends it, in the middle of the release poll
            return held
        with probe.terminate_as_interrupt(), self.assertRaises(probe.Terminated):
            self.hudtap([self.hud(), self.hud()], readings=[FREE, FREE, FREE, terminate, held])
        self.assertEqual(self.clicks(), [("click", *SHOP_POINT, 0), ("up", 0)])
        self.assertEqual(self.controller.reads, 3 + 2 * probe.RELEASE_READS)  # every read of the recovery ran
        self.assertTrue(self.marker.exists())
        self.assertTrue(self.record["touch"]["interrupted"])

    def test_sigterm_is_an_interrupt_while_the_probe_runs(self):
        before = signal.getsignal(signal.SIGTERM)
        with self.assertRaises(KeyboardInterrupt), probe.terminate_as_interrupt():
            signal.raise_signal(signal.SIGTERM)
            time.sleep(1)  # not reached
        self.assertIs(signal.getsignal(signal.SIGTERM), before)
        self.assertTrue(issubclass(probe.Terminated, KeyboardInterrupt))

    def test_reco_never_prints_a_uid_shaped_number(self):
        result = {"node": "MaaNikki_Android_DigWords", "hit": False, "detail": {"all": [{"text": "UID123456789"},
                                                                                         {"text": "１２３４５６７８９"}]}}
        out = io.StringIO()
        with mock.patch.object(probe, "frame_controller"), mock.patch.object(probe, "Recognizer") as recognizer, \
                contextlib.redirect_stdout(out):
            recognizer.return_value.run_many.return_value = [result]
            args = probe.build_parser().parse_args(["reco", "MaaNikki_Android_DigWords", "--frame", "f.png"])
            self.assertEqual(args.func(args), 0)
        self.assertNotIn("123456789", out.getvalue())
        self.assertNotIn("１２３４５６７８９", out.getvalue())
        self.assertIn("UID#", out.getvalue())
        self.assertEqual(probe.uid_masked("1234567 (4/4) 12345678"), "1234567 (4/4) #")

    def test_a_missing_after_frame_is_a_failure(self):
        with mock.patch.object(probe, "save_frame", side_effect=lambda out, name, frame:
                               None if name.endswith("after") else f"{name}.png"):
            status = self.hudtap([self.hud(), self.hud()])
        self.assertEqual(status, probe.STATUS_NO_AFTER_FRAME)
        self.assertIn("after frame missing", self.record["outcome"])

    def test_a_deciding_frame_that_cannot_be_saved_refuses(self):
        with mock.patch.object(probe, "save_frame", return_value=None):
            status = self.hudtap([self.hud(), self.hud()])
        self.assertEqual((status, self.record["refused_at"]), (probe.STATUS_REFUSED, "decide"))
        self.assertEqual(self.clicks(), [])

    def test_nothing_is_sent_past_the_confirmation_deadline(self):
        with mock.patch.object(probe, "CONFIRM_DEADLINE_S", -1):  # any wait is past it
            status = self.hudtap([self.hud(), self.hud()])
        self.assertEqual(status, probe.STATUS_REFUSED)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.record["refused_at"], "deadline")
        log = [json.loads(line) for line in self.log_text().splitlines()]
        self.assertEqual([r.get("phase") for r in log if r["command"] == "tap"], ["sending", "cancelled"])
        self.out = self.root / "in time"
        self.assertEqual(self.hudtap([self.hud(), self.hud()]), 0, self.stderr)
        self.assertLessEqual(self.record["confirm_to_send_ms"], probe.CONFIRM_DEADLINE_S * 1000)

    def test_the_deadline_is_checked_after_the_final_focus_query(self):
        with mock.patch.object(probe, "CONFIRM_DEADLINE_S", .1):
            status = self.hudtap([self.hud(), self.hud()], slow_focus=(.25, 3))  # only Device.tap's own focus query
        self.assertEqual((status, self.record["refused_at"]), (probe.STATUS_REFUSED, "deadline"))
        self.assertEqual(self.clicks(), [])
        self.assertGreaterEqual(self.record["confirm_to_send_ms"], 250)

    def test_bgcheck_sample_opens_and_closes_the_calendar_through_the_guarded_path(self):
        hud = {"hud": True, "quit_dialog": False, "calendar_icon": [940, 47]}
        frames = [self.hud(), self.hud(), self.page(title="奇想日历"), self.page(title="奇想日历")]
        controller = TouchController([FREE, FREE, FREE, FREE, LIFTED,  # the sample's reading, the open
                                      LIFTED, LIFTED, LIFTED, touch_dump(events=OWN_TAP + (("DOWN", 3000), ("UP", 3050)))])
        device = probe.Device(controller, probe.InputLog(self.log_path, "bgcheck test"))
        self.controller, recognizer = controller, FakeRecognizer(frames)
        with mock.patch.object(probe, "hud_state", side_effect=[hud, hud]), \
                mock.patch.object(probe, "mac_window_state", return_value={}), \
                mock.patch.object(probe.time, "sleep"), contextlib.redirect_stdout(io.StringIO()):
            sample = probe.background_sample(device, recognizer, self.out)
        self.assertEqual(self.clicks(), [("click", *SHOP_POINT, 0), ("click", 37 + 19, 22 + 19, 0)])
        self.assertTrue(sample["tap_ok"] and sample["back_ok"] and sample["calendar_opened"], sample)
        self.assertNotIn("stop", sample)
        records = [json.loads(line) for line in (self.out / probe.ATTEMPTS_FILE).read_text("utf-8").splitlines()]
        self.assertEqual([(r["command"], r["purpose"]) for r in records],
                         [("hudtap", "bgcheck test"), ("pagetap", "bgcheck test")])
        self.assertEqual(records[1]["args"], {"title": probe.CALENDAR_TITLE, "back": True})


class GuardCommandTests(GuardedTapCase, unittest.TestCase):
    """The guarded commands' command line: purpose, marker, device lock, non-ASCII folders, the runner lock."""

    def test_survey_recognitions_read_the_generic_ocr_node_with_their_roi_and_expected(self):
        self.assertEqual(probe.SURVEY_OCR_BASE, self.actions.EXPOSED_TEXT)
        self.assertEqual(set(probe.SURVEY_OCR), {probe.DIG_HARVEST_ALL, probe.DIG_GATHER_CONFIRM, probe.DIG_AGAIN,
                                                 probe.DIG_CHOICE_TEXT})
        for name, entry in probe.SURVEY_OCR.items():
            with self.subTest(name):
                self.assertEqual(set(entry), {"roi", "expected"})
                calls = []
                probe.survey_recognize(lambda node, override=None: calls.append((node, override)), name)
                self.assertEqual(calls, [(probe.SURVEY_OCR_BASE, entry)])
        harvest_all = re.compile(probe.SURVEY_OCR[probe.DIG_HARVEST_ALL]["expected"])
        for text, hit in (("一键收获", True), ("键收获", True), ("确认收获", False), ("一键收获！", False)):
            self.assertEqual(bool(harvest_all.search(text)), hit, text)
        self.assertTrue(re.search(probe.SURVEY_OCR[probe.DIG_GATHER_CONFIRM]["expected"], "确认收获"))
        self.assertFalse(re.search(probe.SURVEY_OCR[probe.DIG_GATHER_CONFIRM]["expected"], "一键收获"))
        self.assertTrue(re.search(probe.SURVEY_OCR[probe.DIG_AGAIN]["expected"], "再次挖掘"))
        self.assertFalse(re.search(probe.SURVEY_OCR[probe.DIG_AGAIN]["expected"], "挖掘"))
        calls = []
        probe.survey_recognize(lambda node, override=None: calls.append((node, override)), "MaaNikki_Android_MenuDig")
        self.assertEqual(calls, [("MaaNikki_Android_MenuDig", None)])

    def test_reco_loads_the_android_layer(self):
        with mock.patch.object(probe, "frame_controller") as controller, \
                mock.patch.object(probe, "Recognizer") as recognizer, contextlib.redirect_stdout(io.StringIO()):
            recognizer.return_value.run_many.return_value = []
            args = probe.build_parser().parse_args(["reco", "MaaNikki_Android_DigQueueHeader", "--frame", "f.png"])
            self.assertEqual(args.func(args), 0)
        recognizer.assert_called_once_with(controller.return_value, android_layer=True)
        recognizer.return_value.run_many.assert_called_once_with(["MaaNikki_Android_DigQueueHeader"], any_roi=False)

    def test_layertap_points_and_modes_checked_before_connecting(self):
        for point in ([100, 700], [250, 650], [1000, 300], [1190, 330], [1200, 30], [1280, 10], [-1, 300], [600, 720],
                      [640, 350], [604, 705], [600, 709], [700, 705], [800, 600]):  # only the tasks' dismissal points
            with self.subTest(point=point), self.assertRaises(probe.ProbeError):
                probe.LayerTap("reward", point)
        for mode, point in (("dig-confirm", [600, 705]), ("claim", None)):
            with self.subTest(mode=mode), self.assertRaises(probe.ProbeError):
                probe.LayerTap(mode, point)
        parse = probe.build_parser().parse_args
        for argv in (["layertap", "--purpose", "p", "--out", "d"],
                     ["layertap", "--dig-confirm", "--reward", "--purpose", "p", "--out", "d"],
                     ["layertap", "--reward", "--point", "1,2,3", "--purpose", "p", "--out", "d"],
                     ["layertap", "--reward", "--point", "a,b", "--purpose", "p", "--out", "d"]):
            with self.subTest(argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                parse(argv)
        for argv in (["layertap", "--reward", "--point", "100,700"], ["layertap", "--dig-confirm", "--point", "600,705"],
                     ["layertap", "--reward", "--point", "1200,40"], ["layertap", "--reward", "--point", "640,350"]):
            with self.subTest(argv), mock.patch.object(probe, "_runner_module") as runner, \
                    mock.patch.object(probe, "connect") as connect, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(probe.main(argv + ["--purpose", "survey", "--out", str(self.out)]), 2)
            connect.assert_not_called()
            runner.return_value.take_device_lock.assert_not_called()
        args = parse(["layertap", "--reward", "--purpose", "p", "--out", "d"])
        self.assertEqual((args.func, args.point, args.after_ms), (probe.cmd_layertap, None, 600))
        help_text = re.sub(r"\s", "", probe.build_parser()._subparsers._group_actions[0].choices["layertap"].format_help())
        for word in ("--dig-confirm", "--reward", "--point", "确认收获", "恭喜获得"):
            self.assertIn(word, help_text)

    # -- command line, lock and marker

    def test_command_line(self):
        parse = probe.build_parser().parse_args
        args = parse(["hudtap", "calendar", "--purpose", "p", "--out", "d"])
        self.assertEqual((args.func, args.action, args.after_ms), (probe.cmd_hudtap, "calendar", 600))
        for argv in (["hudtap", "map", "--purpose", "p", "--out", "d"],  # the minimap is not covered
                     ["pagetap", "--title", "t", "--purpose", "p", "--out", "d"],
                     ["pagetap", "--title", "t", "--back", "--text", "x", "--purpose", "p", "--out", "d"],
                     ["pagetap", "--title", "t", "--text", "x", "--roi", "1,2,3", "--purpose", "p", "--out", "d"],
                     ["pagetap", "--title", "t", "--text", "x", "--roi", "0,0,123456789,1", "--purpose", "p",
                      "--out", "d"],
                     ["pagetap", "--title", "t", "--text", "x", "--roi", "1200,0,100,10", "--purpose", "p", "--out", "d"],
                     ["hudtap", "menu", "--purpose", "p"]):
            with self.subTest(argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                parse(argv)
        for argv in (["--raw", "hudtap", "menu", "--purpose", "p", "--out", "d"],
                     ["hudtap", "menu", "--purpose", "p", "--out", "d", "--after-ms", "-1"],
                     ["pagetap", "--title", "t", "--back", "--roi", "1,2,3,4", "--purpose", "p", "--out", "d"],
                     ["pagetap", "--title", "页面12345678", "--back", "--purpose", "p", "--out", "d"],
                     ["pagetap", "--title", " ", "--back", "--purpose", "p", "--out", "d"],
                     ["pagetap", "--title", "奇迹之旅", "--text", "123456789", "--purpose", "p", "--out", "d"],
                     ["pagetap", "--title", "奇迹之旅", "--text", "领取", "--purpose", "p", "--out", "d"]):
            with self.subTest(argv), mock.patch.object(probe, "_runner_module") as runner, \
                    mock.patch.object(probe, "connect") as connect, self.assertRaises(probe.ProbeError):
                args = parse(argv)
                args.func(args)
            connect.assert_not_called()
            runner.return_value.take_device_lock.assert_not_called()

    def test_a_purpose_holding_eight_digits_is_refused_for_every_input_command(self):
        for argv in (["tap", "1", "2"], ["key", "4"], ["hudtap", "menu", "--out", "d"],
                     ["bgcheck", "--out", "b.jsonl"]):
            with self.subTest(argv), mock.patch.object(probe, "connect") as connect, \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(probe.main(argv + ["--purpose", "survey 12345678"]), 2)
            connect.assert_not_called()

    def test_the_touch_marker_blocks_every_input_command_until_cleared_on_a_free_reading(self):
        self.marker.write_text("{}", encoding="utf-8")
        target = probe._android().target
        with mock.patch.object(probe, "connect", side_effect=probe.ProbeError("connected")) as connect, \
                mock.patch("probe_taps.adb_touch_reading") as reading, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(probe.main(["tap", "1", "2", "--purpose", "p"]), 2)
            connect.assert_not_called()  # no flag: refused before connecting
            reading.return_value = target.touch_snapshot(touch_dump(held=True))
            self.assertEqual(probe.main(["--clear-touch-marker", "tap", "1", "2", "--purpose", "p"]), 2)
            connect.assert_not_called()
            self.assertTrue(self.marker.exists())  # still held: the marker stays
            reading.return_value = target.touch_snapshot(FREE)
            probe.main(["--clear-touch-marker", "tap", "1", "2", "--purpose", "p"])
            self.assertFalse(self.marker.exists())
            connect.assert_called_once()  # the command then runs
        self.marker.write_text("{}", encoding="utf-8")
        with mock.patch.object(probe, "connect", side_effect=probe.ProbeError("connected")) as connect, \
                contextlib.redirect_stderr(io.StringIO()):
            probe.main(["shell", "focus"])  # a read-only command (no --purpose) is not blocked
        connect.assert_called_once()

    def test_guarded_commands_hold_the_device_lock_and_read_the_device_before_connecting(self):
        order = []
        error = type("RunnerError", (Exception,), {})
        lock = mock.Mock(close=lambda: order.append("unlock"))
        runner = mock.Mock(take_device_lock=lambda serial: (order.append(("lock", serial)), lock)[1], RunnerError=error)
        recognizer = mock.Mock(release=lambda: order.append("release"))
        args = probe.build_parser().parse_args(["--serial", "s", "hudtap", "menu", "--purpose", "p", "--out", "d"])
        with mock.patch.object(probe, "_runner_module", return_value=runner), \
                mock.patch("probe_taps.adb_touch_reading",
                           side_effect=lambda a: order.append("read") or probe._android().target.touch_snapshot(FREE)), \
                mock.patch.object(probe, "connect", side_effect=lambda a: order.append("connect") or mock.Mock()), \
                mock.patch.object(probe, "Recognizer", return_value=recognizer) as make, \
                mock.patch.object(probe, "guarded_tap", side_effect=lambda *a: order.append("tap") or 0):
            self.assertEqual(probe.cmd_hudtap(args), 0)
        self.assertEqual(order, [("lock", "s"), "read", "connect", "tap", "release", "unlock"])
        self.assertTrue(make.call_args.kwargs["android_layer"])
        with mock.patch.object(probe, "_runner_module", return_value=runner), \
                mock.patch("probe_taps.adb_touch_reading",
                           return_value=probe._android().target.touch_snapshot(touch_dump(held=True))), \
                mock.patch.object(probe, "connect") as connect, self.assertRaises(probe.ProbeError):
            probe.cmd_hudtap(args)
        connect.assert_not_called()  # a held contact: no connection, so no sizing screenshot
        busy = mock.Mock(take_device_lock=mock.Mock(side_effect=error("busy")), RunnerError=error)
        with mock.patch.object(probe, "_runner_module", return_value=busy), \
                mock.patch.object(probe, "connect") as connect, self.assertRaises(probe.ProbeError):
            probe.cmd_hudtap(args)
        connect.assert_not_called()

    def test_frames_are_saved_under_a_non_ascii_folder_also_where_cv2_imwrite_cannot_open_it(self):
        # Windows CI (P4): OpenCV's imwrite opens the path with the narrow-character API and fails on a non-ASCII one
        # (it returns False), so every guarded tap whose --out held Chinese was refused at its deciding frame ("the
        # frame could not be saved"). Simulated here: imwrite refuses such paths; probe.save_frame still writes.
        real = cv2.imwrite
        frame = np.full((4, 6, 3), 7, np.uint8)
        folder = self.root / "设置 其他"
        folder.mkdir()
        with mock.patch.object(cv2, "imwrite", side_effect=lambda path, *a, **k: str(path).isascii() and real(
                path, *a, **k)):
            self.assertEqual(probe.save_frame(folder, "decide", frame), "decide.png")
        saved = cv2.imdecode(np.frombuffer((folder / "decide.png").read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        self.assertTrue(np.array_equal(saved, frame))  # lossless PNG
        self.assertIsNone(probe.save_frame(folder, "none", None))

    def test_the_runner_lock_is_the_one_the_client_takes(self):
        # The host-unique Android device lock (android.device.take_device_lock, DEVICE_LOCK_PATH; step P2), whatever
        # the serial: the old per-serial lock file name is gone (docs/android-on-upstream-design.md 3.2).
        runner = probe._runner_module()
        probe._android()  # agent/ on sys.path
        from android import device
        handle = object()
        with mock.patch.object(device, "take_device_lock", return_value=handle) as take:
            self.assertIs(runner.take_device_lock("127.0.0.1:5555"), handle)
            self.assertIs(runner.take_device_lock("emulator-5554"), handle)
        self.assertEqual([c.args for c in take.call_args_list], [(), ()])
        self.assertEqual(device.DEVICE_LOCK_PATH.as_posix(), "/tmp/maanikki-android.lock")
        self.assertFalse(hasattr(runner, "device_lock_path"))

    def test_the_touch_marker_refuses_by_itself_while_the_device_reads_free(self):
        # The marker of an unconfirmed lift refuses an input command without --clear-touch-marker whatever the device
        # would read now (a free reading here): its own reason, nothing read through adb, no connection, it stays.
        self.marker.write_text("{}", encoding="utf-8")
        free = probe._android().target.touch_snapshot(FREE)
        stderr = io.StringIO()
        with mock.patch.object(probe, "connect", side_effect=probe.ProbeError("connected")) as connect, \
                mock.patch.object(probe, "device_lock") as lock, \
                mock.patch("probe_taps.adb_touch_reading", return_value=free) as reading, \
                contextlib.redirect_stderr(stderr):
            self.assertEqual(probe.main(["tap", "1", "2", "--purpose", "p"]), 2)
        self.assertIn("an earlier probe tap's lift was never confirmed", stderr.getvalue())
        reading.assert_not_called()
        connect.assert_not_called()
        lock.assert_not_called()
        self.assertTrue(self.marker.exists())

    def test_the_parser_refuses_a_guarded_command_without_a_purpose(self):
        # --purpose is required by the parser for every guarded command: the command line is rejected (exit status 2,
        # naming --purpose) before the marker check, the device lock or any connection.
        for argv in (["hudtap", "shop", "--out", "d"], ["pagetap", "--title", "奇迹之旅", "--back", "--out", "d"],
                     ["layertap", "--dig-confirm", "--out", "d"], ["bgcheck", "--out", "d.jsonl"]):
            stderr = io.StringIO()
            with self.subTest(argv[0]), mock.patch.object(probe, "connect") as connect, \
                    mock.patch.object(probe, "device_lock") as lock, \
                    mock.patch.object(probe, "check_touch_marker") as marker, contextlib.redirect_stderr(stderr):
                with self.assertRaises(SystemExit) as stop:
                    probe.main(argv)
                self.assertEqual(stop.exception.code, 2)
                self.assertIn("--purpose", stderr.getvalue())
                connect.assert_not_called()
                lock.assert_not_called()
                marker.assert_not_called()


if __name__ == "__main__":
    unittest.main()
