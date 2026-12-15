"""Android movement backend (android.move) offline: the dev-only walk entry and the screen classes through the real MaaFramework nodes.
python/python.exe -B scripts/test_android_move_dev.py.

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

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))  # android_test_support (the embedded Python has no script dir)
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

from android import move  # noqa: E402
from android_test_support.move_hud import (  # noqa: E402,F401  (setUpModule: the module fixture)
    setUpModule)


class DevEntryTests(unittest.TestCase):
    """The dev-only walk entry: run by the runner only, through the agent's Runtime, never offered to a user."""

    ENTRY = "MaaNikki_AndroidWalkProbe"

    def test_the_agent_allows_the_entry_only_when_the_runner_names_it(self):
        # The old wrapper's admission (host.android.task_allowed) is android.dev_actions.dev_entries now; the old task
        # list is the overlay, which never names it (test_no_interface_task_list_or_package_offers_it).
        from unittest.mock import patch
        from android import dev_actions as android
        self.assertIn(self.ENTRY, android.DEV_ENTRIES)
        env = {k: v for k, v in os.environ.items() if k != android.DEV_ENTRIES_ENV}
        with patch.dict(os.environ, env, clear=True):
            self.assertNotIn(self.ENTRY, android.dev_entries())
        for value, allowed in ((self.ENTRY, True), (f"MaaNikki_Other, {self.ENTRY}", True),
                               ("MaaNikki_Other", False), ("", False)):
            with self.subTest(value=value), patch.dict(os.environ, {**env, android.DEV_ENTRIES_ENV: value}, clear=True):
                self.assertEqual(self.ENTRY in android.dev_entries(), allowed)
                self.assertNotIn("MaaNikki_Other", android.dev_entries())  # only names of the fixed set count

    def test_no_interface_task_list_or_package_offers_it(self):
        # (The old task list and the Windows package file list are gone: the overlay is the list, and no Windows
        # package carries an Android task yet, docs/android-on-upstream-design.md 4.3 item 6.)
        for path in ("interface.json", "build/android/interface-overlay.json"):
            self.assertNotIn(self.ENTRY, (ROOT / path).read_text(encoding="utf-8"), path)

    def test_the_runner_turns_options_into_the_parameters_and_enables_only_that_agent(self):
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import runner
        override = runner.dev_override(self.ENTRY, {"hint": "9880.5,10010.6", "target": "9884.5,10016.5",
                                                    "timeout": "45", "leash": "12"})
        self.assertEqual(override, [{self.ENTRY: {"custom_action_param": {
            "kind": "android_walk_probe", "map": "miraland", "hint": [9880.5, 10010.6], "target": [9884.5, 10016.5],
            "timeout": 45.0, "leash": 12.0}}}])
        for bad in ({"target": "1,2"}, {"hint": "1,2", "target": "3"}, {"hint": "1,2", "target": "3,4", "x": "1"},
                    {"hint": "1,2", "target": "3,4", "timeout": "soon"}):
            with self.subTest(options=bad), self.assertRaises(runner.RunnerError):
                runner.dev_override(self.ENTRY, bad)
        with self.assertRaises(runner.RunnerError):  # not an interface task: the ordinary path refuses it
            runner.task_override(runner.android_interface(), self.ENTRY, {})
        tasks, _options = runner.interface_options(runner.android_interface())
        self.assertNotIn(self.ENTRY, [task.get("entry") for task in tasks])
        controller = {"name": "nikki_android"}
        from unittest.mock import patch
        with patch.dict(os.environ, {runner.DEV_ENTRIES_ENV: self.ENTRY}):
            self.assertNotIn(runner.DEV_ENTRIES_ENV, runner.agent_environment(controller, Path("/tmp/d")))
            self.assertEqual(runner.agent_environment(controller, Path("/tmp/d"), self.ENTRY)[runner.DEV_ENTRIES_ENV],
                             self.ENTRY)
        from android import dev_actions
        self.assertEqual(runner.DEV_ENTRIES_ENV, dev_actions.DEV_ENTRIES_ENV)

    def test_the_action_runs_it_only_for_its_entry_and_kind_and_only_when_enabled(self):
        # nikki.android.walk_probe: the old nikki.gameplay binding (entry and kind) and the old admission (the
        # runner's switch); the old third condition (an Android target) always holds in the Android agent.
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from android import dev_actions, walk_probe
        runtime = SimpleNamespace(stopped=False, log=Mock(), main=Mock())
        param = json.dumps({"kind": "android_walk_probe", "hint": [1, 2], "target": [3, 4]})

        def run(entry, raw, enabled=self.ENTRY):
            argv = SimpleNamespace(custom_action_param=raw, task_detail=SimpleNamespace(entry=entry))
            with patch("android.runtime.AndroidRuntime", return_value=runtime), \
                    patch.dict(os.environ, {dev_actions.DEV_ENTRIES_ENV: enabled}), \
                    patch.object(walk_probe, "run", return_value=True) as walk:
                return dev_actions.WalkProbeAction.run.__wrapped__(None, None, argv), walk
        result, walk = run(self.ENTRY, param)
        self.assertTrue(result)
        walk.assert_called_once()
        self.assertIs(walk.call_args.args[0], runtime)
        self.assertEqual(walk.call_args.args[1]["target"], [3, 4])
        for entry, raw, enabled in ((self.ENTRY, json.dumps({"kind": "main"}), self.ENTRY),
                                    ("MaaNikki_Android_Mailbox", param, self.ENTRY),
                                    ("MaaNikki_AndroidCrystalRoute", param, "MaaNikki_AndroidCrystalRoute"),
                                    (self.ENTRY, param, ""), (self.ENTRY, param, "MaaNikki_AndroidCrystalRoute")):
            with self.subTest(entry=entry, raw=raw, enabled=enabled):
                result, walk = run(entry, raw, enabled)
                self.assertFalse(result)
                walk.assert_not_called()
        runtime.main.assert_not_called()

    def test_the_parameters_are_checked_before_anything_runs(self):
        from android.walk_probe import Params
        good = {"map": "miraland", "hint": [9880.5, 10010.6], "target": [9884.5, 10016.5]}
        self.assertEqual((Params(good).timeout, Params(good).leash, Params(good).radius), (60.0, 12.0, 1.8))
        self.assertIsNone(Params(good).jump)
        self.assertEqual(Params({**good, "jump": "single"}).jump, "single")
        for change in ({"map": ""}, {"hint": [1]}, {"target": [1, float("nan")]}, {"timeout": 500},
                       {"leash": 50}, {"radius": 9}, {"target": [9900, 10010.6]}, {"jump": "float"}, {"jump": True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                Params({**good, **change})

    def test_the_float_parameters(self):
        from android.walk_probe import Params
        good = {"map": "starsea", "hint": [835.0, 1018.0], "target": [841.0, 1018.0]}
        self.assertIsNone(Params(good).float)
        self.assertEqual((Params({**good, "float": 2}).float, Params({**good, "float": 3}).float), (2, 3))
        self.assertEqual((Params(good).float_at, Params(good).observe), (0.35, 6.0))
        self.assertEqual(Params({**good, "float_at": 1.1}).float_at, 1.1)  # a run-up before the first press
        self.assertEqual((Params({**good, "float": 3}).reach, Params({**good, "float": 3, "reach": 1.8}).reach), (1.0, 1.8))
        for change in ({"reach": 1.5}, {"float": 3, "reach": 0.9}, {"float": 3, "reach": 1.9}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                Params({**good, **change})
        self.assertIsNone(Params({**good, "float": 3}).hold)
        self.assertEqual(Params({**good, "float": 3, "hold": 4.5}).hold, 4.5)  # up to the float's own cap
        for change in ({"float": 1}, {"float": 4}, {"float": "2"}, {"float": True}, {"float": 2.0},
                       {"float": 2, "jump": "single"}, {"float": 2, "float_at": 0.01}, {"float": 2, "float_at": 1.25},
                       {"float": 2, "observe": 11}, {"float": 2, "observe": 0.5}, {"hold": 3.0},
                       {"float": 3, "hold": 0.5}, {"float": 3, "hold": 4.6}, {"float": 3, "hold": "3"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                Params({**good, **change})

    def test_the_route_style_float_and_the_magnitude_parameters(self):
        from android.walk_probe import Params
        good = {"map": "starsea", "hint": [835.0, 1018.0], "target": [846.0, 1018.0]}
        self.assertIsNone(Params(good).via)
        self.assertEqual(Params({**good, "via": [836.0, 1018.0]}).via, (836.0, 1018.0))
        self.assertEqual(Params(good).magnitude, 1.0)
        self.assertEqual(Params({**good, "float": 3, "magnitude": 0.3}).magnitude, 0.3)
        for change in ({"via": [836.0, 1018.0], "float": 3}, {"via": [836.0, 1018.0], "jump": "single"},
                       {"via": [860.0, 1018.0]}, {"via": [1]}, {"magnitude": 0.5}, {"float": 3, "magnitude": 0.1},
                       {"float": 3, "magnitude": 1.2}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                Params({**good, **change})

    def test_the_route_style_float_walks_to_via_then_floats_to_the_target(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from android import walk_probe
        seen = {}

        class Recorder:
            def __init__(self, io, reader, **options):
                seen.update(options)
                self.deadline = None

            def walk(self, goals, hint, timeout):
                seen["goals"] = goals
                return move.WalkResult("refused", "x")
        rt = SimpleNamespace(stopped=False, log=lambda *a, **k: None)
        with tempfile.TemporaryDirectory() as folder, \
                patch("android.paths.android_output_dir", return_value=Path(folder)), \
                patch("android.move.Walker", Recorder), patch("android.minimap.MinimapReader", lambda map_id: None), \
                patch("android.registration.write_message"), patch.object(walk_probe, "_show"), \
                patch.object(walk_probe.DiagnosticIo, "stopped", lambda self: False):
            walk_probe.run(rt, {"map": "starsea", "hint": [835.0, 1018.0], "via": [836.0, 1018.0],
                                "target": [845.0, 1018.0], "radius": 1.2})
        self.assertEqual((seen["allow_float"], seen["allow_jump"]), (True, True))
        self.assertEqual([(g.x, g.y, g.jump, g.jump_mode) for g in seen["goals"]],
                         [(836.0, 1018.0, False, ""), (845.0, 1018.0, True, "float")])

    def test_the_runtime_float_is_three_presses_at_full_deflection(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from android import gesture
        io = move.RuntimeIo(SimpleNamespace())
        with patch.object(gesture, "float_step", return_value=True) as sent:
            self.assertTrue(io.float_step("frame", 200.0, 2.1, not_after=5.0))
        self.assertEqual(sent.call_args.args[1:7], ("frame", 200.0, 1.0, 2.1, 3, gesture.FLOAT_AT_S))
        self.assertEqual(sent.call_args.kwargs, {"not_after": 5.0, "reach": move.JOYSTICK_REACH})
        with patch.object(gesture, "float_step", return_value=True) as sent:  # a half push: at the ring, as measured
            self.assertTrue(io.float_step("frame", 270.0, 2.0, not_after=5.0, magnitude=0.4))
        self.assertEqual(sent.call_args.args[1:7], ("frame", 270.0, 0.4, 2.0, 3, gesture.FLOAT_AT_S))
        self.assertEqual(sent.call_args.kwargs, {"not_after": 5.0, "reach": 1.0})

    def float_io(self, folder, presses=2, float_at=0.35, sends=(True,), prompts=(), fragments=(), hold=None):
        import numpy as np
        from types import SimpleNamespace
        from android import walk_probe
        frame = np.zeros((720, 1280, 3), np.uint8)
        rt = SimpleNamespace(_fresh_device_frame=lambda: np.zeros((720, 1280, 3), np.uint8), stopped=False)
        io = walk_probe.FloatIo(rt, Path(folder), presses, float_at, 0.05, hold)
        io.last = move.Observation(frame, "hud", 0.0, prompts=tuple(prompts), fragments=tuple(fragments))
        io.stopped = lambda: False
        return io, frame

    def test_the_float_mode_sends_one_float_then_frames_only(self):
        from unittest.mock import patch
        from android import gesture
        with tempfile.TemporaryDirectory() as folder:
            io, frame = self.float_io(folder, presses=3, float_at=0.2)
            with patch.object(gesture, "float_step", return_value=True) as sent, \
                    patch.object(gesture, "LAST_TIMINGS", [{"step": 0, "kind": "down"}]):
                with self.assertRaises(move.Halt) as caught:
                    io.step(frame, 214.0, 1.3, None, not_after=99.0)
            self.assertEqual(caught.exception.result.outcome, "float_sent")
            sent.assert_called_once()
            self.assertEqual(sent.call_args.args[1:7], (frame, 214.0, 1.0, 1.3, 3, 0.2))
            self.assertEqual(sent.call_args.kwargs, {"not_after": 99.0, "reach": 1.0})
            lines = [json.loads(line) for line in (Path(folder) / "walk.jsonl").read_text(encoding="utf-8").splitlines()]
            kinds = [line["kind"] for line in lines]
            self.assertEqual(kinds[:2], ["float", "float_result"])
            self.assertEqual(lines[1]["timings"], [{"step": 0, "kind": "down"}])
            self.assertTrue(set(kinds[2:]) == {"air"} and len(kinds) > 2)
            with self.assertRaises(move.Halt) as again:  # never a second gesture
                io.step(frame, 214.0, 1.3, None, not_after=99.0)
        # the dev reach never goes beyond the product's end for the direction (lead 40: not below the ring)
        for angle, used in ((270.0, 1.8), (90.0, 1.0), (135.0, 1.4)):
            with tempfile.TemporaryDirectory() as folder, self.subTest(angle=angle):
                io, frame = self.float_io(folder, presses=3, float_at=0.2)
                io.reach = 1.8
                with patch.object(gesture, "float_step", return_value=True) as sent:
                    with self.assertRaises(move.Halt):
                        io.step(frame, angle, 1.3, None, not_after=99.0)
                self.assertEqual(sent.call_args.kwargs["reach"], used)
                first = json.loads((Path(folder) / "walk.jsonl").read_text(encoding="utf-8").splitlines()[0])
                self.assertEqual((first["reach"], first["reach_asked"]), (used, 1.8))
            self.assertEqual(again.exception.result.outcome, "refused")

    def test_the_float_mode_with_a_hold_sends_that_hold(self):
        from unittest.mock import patch
        from android import gesture
        with tempfile.TemporaryDirectory() as folder:
            io, frame = self.float_io(folder, presses=3, hold=3.0)
            with patch.object(gesture, "float_step", return_value=True) as sent, self.assertRaises(move.Halt):
                io.step(frame, 214.0, 1.3, None, not_after=99.0)
            self.assertEqual(sent.call_args.args[1:7], (frame, 214.0, 1.0, 3.0, 3, 0.35))
        with tempfile.TemporaryDirectory() as folder:  # a half push (the next flat-ground session)
            io, frame = self.float_io(folder, presses=3, hold=2.0)
            io.magnitude = 0.5
            with patch.object(gesture, "float_step", return_value=True) as sent, self.assertRaises(move.Halt):
                io.step(frame, 214.0, 1.3, None, not_after=99.0)
            self.assertEqual(sent.call_args.args[1:7], (frame, 214.0, 0.5, 2.0, 3, 0.35))

    def test_the_float_mode_with_a_cancel_press(self):
        # walking lead 41 (12-07 23:1x): the cancel press at a given time, the hold following from it
        from unittest.mock import patch
        from android import gesture, walk_probe
        with tempfile.TemporaryDirectory() as folder:
            io, frame = self.float_io(folder, presses=3)
            io.cancel = 1.4
            with patch.object(gesture, "float_step", return_value=True) as sent, self.assertRaises(move.Halt):
                io.step(frame, 270.0, 1.3, None, not_after=99.0)
            self.assertAlmostEqual(sent.call_args.args[4], 1.4 + gesture.JUMP_TAP_S + gesture.CANCEL_LIFT_S)
            self.assertEqual(sent.call_args.kwargs["cancel_at_s"], 1.4)
            first = json.loads((Path(folder) / "walk.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(first["cancel"], 1.4)
        with tempfile.TemporaryDirectory() as folder:  # before the third press is up: refused, nothing sent
            io, frame = self.float_io(folder, presses=3)
            io.cancel = 1.3
            with patch.object(gesture, "float_step", side_effect=AssertionError("never sent")), \
                    self.assertRaises(move.Halt) as caught:
                io.step(frame, 270.0, 1.3, None, not_after=99.0)
            self.assertEqual(caught.exception.result.outcome, "refused")
        base = {"map": "starsea", "hint": [835.0, 1018.0], "target": [838.0, 1018.0]}
        self.assertEqual(walk_probe.Params({**base, "float": 3, "cancel": 1.8}).cancel, 1.8)
        for bad in ({"cancel": 1.8}, {"float": 3, "cancel": 1.8, "hold": 2.0}, {"float": 3, "cancel": 0.5},
                    {"float": 3, "cancel": 4.4}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                walk_probe.Params({**base, **bad})

    def camera_io(self, folder, degrees=60, fragments=(), headings=(10.0, 70.0)):
        import numpy as np
        from types import SimpleNamespace
        from android import walk_probe
        frame = np.zeros((720, 1280, 3), np.uint8)
        rt = SimpleNamespace(_fresh_device_frame=lambda: np.zeros((720, 1280, 3), np.uint8), stopped=False)
        readings = list(headings)
        reader = SimpleNamespace(fix=lambda f, hint, radius: SimpleNamespace(
            x=835.0, y=1018.0, reliable=True, heading=readings.pop(0) if len(readings) > 1 else readings[0]))
        io = walk_probe.CameraIo(rt, Path(folder), degrees, 0.05, reader, (835.0, 1018.0))
        io.last = move.Observation(frame, "hud", 0.0, fragments=tuple(fragments))
        io.stopped = lambda: False
        return io, frame

    def test_the_camera_mode_sends_one_drag_then_reads_the_cone(self):
        from unittest.mock import patch
        from android import gesture
        with tempfile.TemporaryDirectory() as folder:
            io, frame = self.camera_io(folder, degrees=60)
            with patch.object(gesture, "camera_drag", return_value=True) as sent, self.assertRaises(move.Halt) as caught:
                io.step(frame, 214.0, 1.3, None, not_after=99.0)
            self.assertEqual(caught.exception.result.outcome, "camera_sent")
            sent.assert_called_once()
            begin, end, px = move.camera_plan(60)
            self.assertEqual(sent.call_args.args[1:5], (frame, begin, end, move.CAMERA_DRAG_S))
            self.assertEqual(sent.call_args.kwargs, {"not_after": 99.0, "end_hold_s": move.CAMERA_HOLD_S})
            lines = [json.loads(line) for line in (Path(folder) / "walk.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([line["kind"] for line in lines[:3]], ["camera", "camera_result", "cone"])
            self.assertEqual((lines[0]["px"], lines[2]["heading"], lines[2]["after_lift"]), (px, 10.0, None))
            self.assertTrue(all(line["kind"] == "cone" and line["heading"] == 70.0 for line in lines[3:]) and lines[3:])
            with self.assertRaises(move.Halt) as again:  # never a second gesture
                io.step(frame, 214.0, 1.3, None, not_after=99.0)
            self.assertEqual(again.exception.result.outcome, "refused")

    def test_the_camera_mode_refuses_text_on_its_path_and_bad_options(self):
        from unittest.mock import patch
        from android import gesture, walk_probe
        with tempfile.TemporaryDirectory() as folder:
            io, frame = self.camera_io(folder, fragments=[((600, 220, 640, 240), "x")])
            with patch.object(gesture, "camera_drag", side_effect=AssertionError("never sent")), \
                    self.assertRaises(move.Halt) as caught:
                io.step(frame, 214.0, 1.3, None, not_after=99.0)
            self.assertEqual(caught.exception.result.outcome, "screen")
        base = {"map": "starsea", "hint": [835.0, 1018.0], "target": [838.0, 1018.0]}
        self.assertEqual(walk_probe.Params({**base, "camera": -90}).camera, -90)
        for bad in ({"camera": 2}, {"camera": 200}, {"camera": "90"}, {"camera": 90, "float": 3},
                    {"camera": 90, "via": [836.0, 1018.0]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                walk_probe.Params({**base, **bad})

    def test_the_runtime_camera_drag_holds_still_before_the_lift(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from android import gesture
        io = move.RuntimeIo(SimpleNamespace())
        with patch.object(gesture, "camera_drag", return_value=True) as sent:
            self.assertTrue(io.camera_drag("frame", (520, 230), (800, 230), 0.4, end_hold_s=0.3, not_after=5.0))
        self.assertEqual(sent.call_args.args[1:5], ("frame", (520, 230), (800, 230), 0.4))
        self.assertEqual(sent.call_args.kwargs, {"not_after": 5.0, "end_hold_s": 0.3})

    def test_the_float_mode_refuses_before_sending(self):
        from unittest.mock import patch
        from android import gesture
        cases = {
            "another frame": dict(frame_changed=True),
            "a prompt by the jump button": dict(prompts=((930, 500, 1000, 560),)),
            "a fragment on the jump button": dict(fragments=(((930, 527, 1000, 547), "点击继续"),)),
            "too short for two presses": dict(seconds=0.9),
            "too short for three": dict(presses=3, seconds=1.3),
            "a single hop asked": dict(jump_at=0.35),
        }
        for name, case in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                io, frame = self.float_io(folder, presses=case.get("presses", 2), prompts=case.get("prompts", ()),
                                          fragments=case.get("fragments", ()))
                with patch.object(gesture, "float_step") as sent, self.assertRaises(move.Halt) as caught:
                    io.step(object() if case.get("frame_changed") else frame, 214.0, case.get("seconds", 1.3),
                            case.get("jump_at"), not_after=99.0)
                sent.assert_not_called()
                self.assertIn(caught.exception.result.outcome, ("refused", "screen"))

    def test_the_float_mode_on_a_mistimed_press_or_a_stop(self):
        from unittest.mock import patch
        from android import gesture
        with tempfile.TemporaryDirectory() as folder:
            io, frame = self.float_io(folder)
            with patch.object(gesture, "float_step", side_effect=gesture.GestureMistimed("x")), \
                    self.assertRaises(move.Halt) as caught:
                io.step(frame, 214.0, 1.3, None, not_after=99.0)
            self.assertEqual(caught.exception.result.outcome, "float_sent")
            self.assertIn("没按准", caught.exception.result.message)
        with tempfile.TemporaryDirectory() as folder:
            io, frame = self.float_io(folder)
            with patch.object(gesture, "float_step", return_value=False), self.assertRaises(move.Halt) as caught:
                io.step(frame, 214.0, 1.3, None, not_after=99.0)
            self.assertEqual(caught.exception.result.outcome, "stopped")
            self.assertFalse(list(Path(folder).glob("air-*.png")))  # no frames after a stop

    def test_without_the_runners_switch_it_refuses_before_anything_else(self):
        # The old «off Android» refusal is structural now (this package runs only in the Android agent); the switch
        # is what refuses here, before the map is loaded or anything is captured.
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from android import dev_actions
        rt = SimpleNamespace(log=Mock(), stopped=False, capture=Mock(side_effect=AssertionError("no capture")))
        argv = SimpleNamespace(custom_action_param=json.dumps({"kind": "android_walk_probe", "map": "miraland",
                                                               "hint": [1, 2], "target": [3, 4]}),
                               task_detail=SimpleNamespace(entry=self.ENTRY))
        env = {k: v for k, v in os.environ.items() if k != dev_actions.DEV_ENTRIES_ENV}
        with patch.dict(os.environ, env, clear=True), patch("android.runtime.AndroidRuntime", return_value=rt), \
                patch("android.minimap.MinimapReader", side_effect=AssertionError("no map load")):
            self.assertFalse(dev_actions.WalkProbeAction.run.__wrapped__(None, None, argv))
        rt.log.assert_called_once()
        self.assertIn("安卓模拟器暂不开放这个任务", rt.log.call_args.args[0])

    def test_a_stop_before_the_final_report_reports_nothing_and_returns_false(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from android import walk_probe
        arrived = move.WalkResult("arrived", "已到达目标位置。", (3, 4), [{"confirmed": True}])
        rt = SimpleNamespace(log=Mock(), stopped=False)
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MAANIKKI_DATA_DIR": folder}), \
                patch("android.minimap.MinimapReader"), \
                patch.object(move.Walker, "walk", return_value=arrived), \
                patch("android.device.android_user_stop", return_value=True):  # stop.request seen at the final checks
            self.assertFalse(walk_probe.run(rt, {"map": "miraland", "hint": [1, 2], "target": [3, 4]}))
            rt.log.assert_not_called()
            line = json.loads(next(Path(folder).rglob("walk.jsonl")).read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual((line["kind"], line["outcome"], line["attempted"], line["confirmed"]),
                             ("result", "stopped", 1, 1))

    def test_a_stop_published_during_the_result_write_reports_nothing(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from android import walk_probe
        arrived = move.WalkResult("arrived", "已到达目标位置。", (3, 4), [{"confirmed": True}])
        rt = SimpleNamespace(log=Mock(), stopped=False)
        stop = {"now": False}
        original = walk_probe.DiagnosticIo.record

        def record(io, kind, data, frame):
            path = original(io, kind, data, frame)
            if kind == "result":
                stop["now"] = True  # stop.request published inside the write, the tasker still running
            return path
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MAANIKKI_DATA_DIR": folder}), \
                patch("android.minimap.MinimapReader"), \
                patch.object(move.Walker, "walk", return_value=arrived), \
                patch.object(walk_probe.DiagnosticIo, "record", record), \
                patch("android.device.android_user_stop", side_effect=lambda *a, **k: stop["now"]):
            self.assertFalse(walk_probe.run(rt, {"map": "miraland", "hint": [1, 2], "target": [3, 4]}))
        rt.log.assert_not_called()

    def test_the_jump_option_makes_the_target_a_single_hop_point(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from android import walk_probe
        seen = {}

        def fake_walk(walker, goals, *args, **kwargs):
            seen.update(allow=walker.allow_jump, goals=goals)
            return move.WalkResult("arrived", "已到达目标位置。", (3, 4), [])
        for option, allow, goal in ((None, False, (False, "")), ("single", True, (True, "single"))):
            rt = SimpleNamespace(log=Mock(), stopped=False, context=SimpleNamespace(run_task=Mock()))
            options = {"map": "miraland", "hint": [1, 2], "target": [3, 4], **({"jump": option} if option else {})}
            with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MAANIKKI_DATA_DIR": folder}), \
                    patch("android.minimap.MinimapReader"), patch.object(move.Walker, "walk", fake_walk), \
                    patch("android.device.android_user_stop", return_value=False), \
                    patch("android.registration.write_message", return_value=True):
                walk_probe.run(rt, options)
            with self.subTest(option=option):
                self.assertEqual(seen["allow"], allow)
                self.assertEqual([(g.jump, g.jump_mode) for g in seen["goals"]], [goal])

    def _probe_run(self, *, record_hook=None, log_hook=None, deadline_in=None, stop=lambda: False, write_ok=True):
        """walk_probe.run with an arrived walk; returns (result, rt, the walk.jsonl lines)."""
        import time as real_time
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from android import walk_probe
        arrived = move.WalkResult("arrived", "已到达目标位置。", (3, 4), [{"confirmed": True}])

        def fake_walk(walker, *args, **kwargs):
            walker.deadline = None if deadline_in is None else real_time.monotonic() + deadline_in
            return arrived
        rt = SimpleNamespace(log=Mock(side_effect=log_hook), stopped=False,
                             context=SimpleNamespace(run_task=Mock()))
        original = walk_probe.DiagnosticIo.record

        def record(io, kind, data, frame):
            path = original(io, kind, data, frame)
            if record_hook and kind == "result":
                record_hook()
            return path
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MAANIKKI_DATA_DIR": folder}), \
                patch("android.minimap.MinimapReader"), \
                patch.object(move.Walker, "walk", fake_walk), patch.object(walk_probe.DiagnosticIo, "record", record), \
                patch("android.device.android_user_stop", side_effect=lambda *a, **k: stop()), \
                patch("android.registration.write_message", side_effect=lambda *a, **k: (log_hook and log_hook(), write_ok)[1]) \
                as written:
            result = walk_probe.run(rt, {"map": "miraland", "hint": [1, 2], "target": [3, 4]})
            rt.written = written
            record, = Path(folder).rglob("walk.jsonl")
            # under logs/android/, never the debug/ tree the desktop collector uploads (intended difference 4)
            self.assertEqual(record.relative_to(folder).parts[:3], ("logs", "android", "android_walk"))
            lines = [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]
        return result, rt, lines

    def test_6_a_stop_inside_the_message_file_write_shows_nothing(self):
        flag = {"stop": False}
        result, rt, lines = self._probe_run(log_hook=lambda *a, **k: flag.update(stop=True), stop=lambda: flag["stop"])
        self.assertFalse(result)
        rt.context.run_task.assert_not_called()  # the arrival was never displayed
        self.assertEqual((lines[-1]["outcome"], lines[-1]["corrects"]), ("stopped", "arrived"))

    def test_6_a_deadline_passed_inside_the_result_write_is_no_arrival_anywhere(self):
        import time as real_time

        def slow():
            end = real_time.monotonic() + 0.1
            while real_time.monotonic() < end:
                pass
        result, rt, lines = self._probe_run(record_hook=slow, deadline_in=0.05)
        self.assertFalse(result)
        self.assertEqual((lines[-1]["outcome"], lines[-1]["corrects"]), ("timeout", "arrived"))
        rt.context.run_task.assert_called_once()
        self.assertNotIn("已到达", str(rt.context.run_task.call_args))  # the timeout text is shown instead
        self.assertIn("超时", str(rt.context.run_task.call_args))

    def test_6_an_arrival_with_both_rechecks_passing_is_shown_once(self):
        result, rt, lines = self._probe_run(deadline_in=60)
        self.assertTrue(result)
        self.assertEqual(lines[-1]["outcome"], "arrived")
        rt.context.run_task.assert_called_once()
        rt.log.assert_not_called()  # the file copy went straight to the message file: no Runtime.log fallback
        self.assertIsNone(rt.written.call_args.args[1])  # written as a file-only message
        # route review round 3, finding 13: marked as a report, so the dev runner prints it (fixed text, no OCR)
        self.assertEqual(rt.written.call_args.kwargs["report"], rt.written.call_args.args[0])

    def test_6_a_failed_message_file_append_with_a_stop_shows_nothing(self):
        flag = {"stop": False}
        result, rt, lines = self._probe_run(log_hook=lambda: flag.update(stop=True), stop=lambda: flag["stop"],
                                            write_ok=False)
        self.assertFalse(result)
        rt.context.run_task.assert_not_called()
        self.assertEqual(lines[-1]["outcome"], "stopped")

    def test_6_expiry_inside_the_post_write_stop_query_is_no_arrival(self):
        import time as real_time
        calls = {"n": 0}

        def slow_stop_query():  # the stop query asked after the result write outlasts the deadline
            calls["n"] += 1
            if calls["n"] == 2:
                end = real_time.monotonic() + 0.1
                while real_time.monotonic() < end:
                    pass
            return False
        result, rt, lines = self._probe_run(deadline_in=0.05, stop=slow_stop_query)
        self.assertFalse(result)
        self.assertEqual(lines[-1]["outcome"], "timeout")
        self.assertNotIn("已到达", str(rt.context.run_task.call_args))

    def test_bad_runner_options_are_reported_in_chinese(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import runner
        for bad in ({"target": "1,2"}, {"hint": "1,2", "target": "3"}, {"hint": "1,2", "target": "3,4", "x": "1"},
                    {"hint": "1,2", "target": "3,4", "timeout": "soon"}, {"hint": "nan,2", "target": "3,4"}):
            with self.subTest(options=bad), self.assertRaises(runner.RunnerError) as caught:
                runner.dev_override(self.ENTRY, bad)
            self.assertTrue(any("一" <= ch <= "鿿" for ch in str(caught.exception)), str(caught.exception))

    def test_each_step_and_its_frame_go_to_the_walk_folder_with_both_uids_masked(self):
        import numpy as np
        import cv2
        from android.walk_probe import DiagnosticIo
        with tempfile.TemporaryDirectory() as folder:
            io = DiagnosticIo(object(), Path(folder) / "walk")
            frame = np.full((720, 1280, 3), 200, np.uint8)
            name = io.record("step", {"step": 0, "fix": {"x": 1.0}, "angle": 75.7, "seconds": 1.5}, frame)
            io.record("moved", {"step": 0, "moved": 4.2}, None)
            saved = cv2.imread(str(Path(folder) / "walk" / name))
            self.assertEqual(int(saved[710, 10].max()), 0)  # the UID corner is blacked out
            self.assertEqual(int(saved[312, 1000].max()), 0)  # and the menu's (android.session.masked_frame)
            self.assertEqual(int(saved[360, 640].min()), 200)
            lines = [json.loads(line) for line in (Path(folder) / "walk/walk.jsonl").read_text(encoding="utf-8")
                     .splitlines()]
            self.assertEqual([(line["kind"], line["frame"]) for line in lines], [("step", name), ("moved", None)])
            self.assertEqual(lines[0]["angle"], 75.7)


FRAMEWORK_CHECK = r"""
import json, sys
from pathlib import Path
import cv2
import numpy as np
from maa.controller import CustomController
from maa.custom_action import CustomAction
from maa.resource import Resource
from maa.tasker import Tasker

repo = Path(sys.argv[1])
sys.path.insert(0, str(repo / "agent"))
from android import actions, move

fixtures = repo / "scripts/fixtures/android"
crop = lambda name: cv2.imread(str(fixtures / name))
duck = cv2.imread(str(repo / "resource_android/image/android/menu_duck.png"))
row, settings = crop("hud_label_row.png"), crop("page_title.png")
wind, bell = crop("move_narration_wind.jpg"), crop("move_narration_bell.jpg")
strip = crop("move_prompt_column.jpg")  # (740, 310)-(1040, 380) of the 11 saved prompt frames, stacked
x0, y0, x1, y1 = 740, 310, 1040, 380

def hud():
    frame = np.full((720, 1280, 3), 90, np.uint8)
    frame[18:72, 30:84], frame[50:100, 600:1280] = duck, row
    return frame

frames = {"hud": hud(), "blank": np.full((720, 1280, 3), 90, np.uint8)}
for name, image, x, y in (("wind", wind, 240, 495), ("bell", bell, 240, 495)):
    frames[name] = hud()
    frames[name][y:y + image.shape[0], x:x + image.shape[1]] = image
for i in range(strip.shape[0] // (y1 - y0)):
    frames[f"prompt {i}"] = hud()
    frames[f"prompt {i}"][y0:y1, x0:x1] = strip[i * (y1 - y0):(i + 1) * (y1 - y0)]
frames["wind and prompt"] = frames["wind"].copy()
frames["wind and prompt"][y0:y1, x0:x1] = strip[:y1 - y0]
frames["prompt without its icon"] = frames["prompt 0"].copy()
frames["prompt without its icon"][330:365, 755:792] = 90  # the label alone: not the seen shape
frames["starsea tracker"] = hud()
# the crop's border replicated, so the detector sees no crop edge (on flat grey it boxed the row from x 101; on the
# device frames 125-141)
frames["starsea tracker"][190:322, 40:330] = cv2.copyMakeBorder(crop("move_tracker_starsea.jpg"), 30, 30, 60, 60,
                                                                cv2.BORDER_REPLICATE)
frames["hud 3.0"] = np.full((720, 1280, 3), 90, np.uint8)  # 12-05 crops: top strip (2ND badge), quest bar, 心誓 bar
frames["hud 3.0"][0:95] = crop("hud_top_strip_2nd.png")
frames["hud 3.0"][215:310, 100:400] = crop("move_tracker_bar_30.png")
frames["hud 3.0"][650:705, 500:760] = crop("move_hearts_30.png")
frames["hud 3.0 without the distance"] = frames["hud 3.0"].copy()
frames["hud 3.0 without the distance"][272:302, 120:230] = 90
frames["page"] = np.full((720, 1280, 3), 90, np.uint8)
frames["page"][10:10 + settings.shape[0], 0:settings.shape[1]] = settings
current, results = {}, {}

class Frame(CustomController):
    def connect(self): return True
    def request_uuid(self): return "android-move-test"
    def screencap(self): return current["frame"]
    def refuse(self, *args): return False
    start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = refuse
    click_key = input_text = key_down = key_up = refuse

class Judge(CustomAction):
    def run(self, context, argv):
        image = context.tasker.controller.post_screencap().wait().get()
        def recognize(node, override=None):
            return context.run_recognition(node, image, {node: override} if override else None)
        verdict = move.classify_text(actions.read_screen(recognize), recognize, image)
        results[current["name"]] = [verdict.kind, verdict.reason]
        results[current["name"] + "/tracker"] = [list(verdict.regions), verdict.name_only]
        results[current["name"] + "/distance"] = verdict.quest_distance
        results[current["name"] + "/prompts"] = [list(extent) for extent in verdict.prompts]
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
class FrameworkTests(unittest.TestCase):
    """The screen classes through the real nodes and full-frame OCR (both layers), on frames composed from device
    crops: the HUD label row and duck; the subtitle band of the two saved narration frames over the HUD (「暖暖」 /
    「起风了——大喵小心，别被吹跑啦。」, m2-goto1; 「大喵」 / 「暖暖，星之铃似乎在闪烁呢！摇动它试试吧？」, phase0); the
    interaction-prompt column of every saved frame with a prompt (move_prompt_column.jpg, top to bottom: m2-rl10
    t00-b-hud, t00-b, t01-a, t04-b-hud, t04-b, t05-a, m2-rl10b t14-b-hud, t14-b (拾取), m4-jump4 t00-b-hud, t00-b,
    phase-e-walk2's stop frame; 查看 on the others)."""

    def test_the_hud_the_narration_band_and_other_screens(self):
        if not (ROOT / "resource_android").is_dir():
            self.assertFalse((ROOT / ".git").exists(), "resource_android/ is missing from the checkout")
            return
        env = {**os.environ, "MAAFW_BINARY_PATH": str(ROOT / "maafw")}
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import framework_state  # noqa: E402
        result = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", "-c",
                                 FRAMEWORK_CHECK + framework_state.CHILD, str(ROOT)],
                                capture_output=True, text=True, encoding="utf-8", timeout=300, env=env,
                                cwd=tempfile.gettempdir())
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        outcome = json.loads(result.stdout.strip().splitlines()[-1])
        state = framework_state.describe(result.stderr)
        self.assertEqual(outcome["hud"], ["hud", ""], state)
        self.assertEqual(outcome["starsea tracker"], ["hud", ""])  # 星海: the quest name alone, real OCR
        self.assertEqual(outcome["starsea tracker/tracker"], [["登上鸣鸣列车"], True])
        self.assertEqual(outcome["hud/tracker"], [[], False])
        # game 3.0 (12-05 crops): the 2ND badge and the 心誓 number are the HUD, the wrapped bar one name 8943 m away
        self.assertEqual(outcome["hud 3.0"], ["hud", ""], state)
        self.assertEqual(outcome["hud 3.0/tracker"], [["前往银岸沙滩了解大喵的神秘计划", "#"], False])
        self.assertEqual(outcome["hud 3.0/distance"], 8943)
        self.assertIsNone(outcome["hud 3.0 without the distance/distance"])
        # without its distance line: two rows of the wrapped shape with name-only evidence (wrapped_name); joined
        # and its 「前往」 granted only under the run's own linkage (first_frame_rule, Game30LinkTests)
        self.assertEqual(outcome["hud 3.0 without the distance/tracker"], [["前往银岸沙滩了解大喵的神秘", "计划"], True])
        self.assertEqual(outcome["wind"], ["narration", ""])
        self.assertEqual(outcome["bell"], ["narration", ""])
        for i in range(11):  # every real prompt: movement allowed, nothing tapped
            with self.subTest(prompt=i):
                self.assertEqual(outcome[f"prompt {i}"], ["hud_prompt", ""])
                (extent,) = outcome[f"prompt {i}/prompts"]
                self.assertTrue(move.controls_clear(extent, jump=True, bell=move.RuntimeIo.BELL_POINT))
        self.assertEqual(outcome["wind and prompt"][0], "other")  # narration with anything else: stop
        self.assertEqual(outcome["prompt without its icon"][0], "other")
        self.assertEqual(outcome["hud/prompts"], [])
        self.assertEqual(outcome["blank"][0], "other")
        self.assertEqual(outcome["page"][0], "other")
        self.assertTrue(outcome["page"][1].startswith("另一个页面"))

    def test_the_screen_text_node_reads_the_whole_frame(self):
        nodes = json.loads((ROOT / "resource_android/pipeline/android_move.json").read_text(encoding="utf-8"))
        self.assertEqual(list(nodes), [move.SCREEN_TEXT])
        node = nodes[move.SCREEN_TEXT]
        self.assertEqual((node["recognition"], node["action"], node["roi"]), ("OCR", "DoNothing", [0, 0, 1280, 720]))
        self.assertLessEqual(node["threshold"], min(move.TEXT_SCORE, move.ASCII_SCORE))  # Python applies the floors


if __name__ == "__main__":
    unittest.main()
