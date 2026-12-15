"""The dev-only MaaNikki_AndroidPhotoShot (agent/android/photo_shot.py, risk 735's device test series) and its runner
option (scripts/android/runner_dev.py), offline: python scripts/test_android_photo_shot.py (moved out of
test_android_runner.py, which reached its size budget). No device; the count files live in a temporary stand-in for
the checkout's .build/.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "scripts" / "android"))
# android.dev_actions imports maa: its binaries from the checkout's ./maafw, as every in-process entry test loads them
# (test_android_move_dev, test_android_core); without it Windows looked in site-packages/maa/bin (12-15 CI).
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

from android_test_support.data_root import use_temporary_data_root  # noqa: E402
use_temporary_data_root()
import runner  # noqa: E402


# The count file's POSIX-only parts (risk 735 review round 3, finding 3): O_NOFOLLOW (without it the entry refuses,
# tested everywhere) and symlinks (privileged on Windows).
POSIX_COUNT = getattr(os, "O_NOFOLLOW", None) is not None and os.name != "nt"


class PhotoShotEntryTests(unittest.TestCase):
    """Risk 735's device test series: the dev-only MaaNikki_AndroidPhotoShot (agent/android/photo_shot.py), one guarded
    shutter press a run, through the runner only, bounded by its *.photo-shot-count file inside .build/ (a temporary
    stand-in for the checkout's: both sides' BUILD_ROOT patched, nothing of the real .build/ looked at)."""

    ENTRY = "MaaNikki_AndroidPhotoShot"

    def setUp(self):
        import tempfile
        from android import photo, photo_shot
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name).resolve()
        self.build = self.top / ".build"
        self.build.mkdir()
        self.count = self.build / "series.photo-shot-count"
        self.photo, self.photo_shot = photo, photo_shot
        import runner_dev
        for patcher in (patch.object(photo_shot, "BUILD_ROOT", self.build), patch.object(runner_dev, "BUILD_ROOT",
                                                                                         self.build)):
            patcher.start()  # never the checkout's own .build/
            self.addCleanup(patcher.stop)

    def rt(self):
        return type("Rt", (), {"stopped": False, "logs": None, "key": Mock(side_effect=AssertionError("sent")),
                               "action": Mock(side_effect=AssertionError("sent")), "diagnostic": Mock()})()

    def shoot(self, rt, options=None, *, press=True):
        rt.logs = []
        rt.log = lambda text, **_kwargs: rt.logs.append(text)
        options = {"kind": self.photo_shot.KIND, "count_file": str(self.count)} if options is None else options
        with patch.object(self.photo, "open_camera", return_value=("camera", "frame", None)) as opened, \
                patch.object(self.photo, "press", return_value=press) as pressed, \
                patch.object(self.photo, "after_press", return_value=True) as after, \
                patch.object(self.photo, "PhotoRecord", side_effect=AssertionError("the photo record")):
            outcome = self.photo_shot.run(rt, options)
        return outcome, opened, pressed, after

    @unittest.skipUnless(POSIX_COUNT, "needs O_NOFOLLOW (elsewhere the entry refuses)")
    def test_one_shot_counts_before_the_camera_icon_and_uses_the_products_functions(self):
        rt, seen = self.rt(), []
        read = lambda *_args: seen.append(self.count.read_text()) or ("camera", "frame", None)  # noqa: E731
        with patch.object(self.photo, "open_camera", side_effect=read) as opened, \
                patch.object(self.photo, "press", side_effect=lambda *a: seen.append(self.count.read_text()) or True) \
                as pressed, patch.object(self.photo, "after_press", return_value=True) as after:
            rt.log = lambda text, **_kwargs: None
            self.assertTrue(self.photo_shot.run(rt, {"kind": self.photo_shot.KIND, "count_file": str(self.count)}))
        self.assertEqual(seen, ["1\n", "1\n"])  # no file: 0; count+1 written before the camera icon's tap
        opened.assert_called_once_with(rt)
        shot = pressed.call_args.args[1]
        self.assertIsInstance(shot, self.photo.Shot)
        self.assertEqual((shot.record, shot.binding, shot.written), (None, None, None))  # no record, no binding
        self.assertEqual(pressed.call_args.args[2:], (self.photo_shot.claim_records.sent_inputs,))  # no take-back
        self.assertIs(after.call_args.args[1], shot)
        self.assertEqual(sorted(path.name for path in self.top.rglob("*")), [".build", self.count.name])  # no temp left

    def test_the_shared_press_is_the_tasks_own_tap(self):
        """photo.press for the dev entry: the same tap_on_page call as take's (shot.accept, no retry, exact titles,
        the band), and the window opened after it."""
        from android import device, pages
        state = device.DeviceInputState(None)
        with patch.object(device, "device_input", return_value=state), \
                patch.object(pages, "tap_on_page", return_value=True) as tapped:
            shot = self.photo.Shot()
            self.assertTrue(self.photo.press(Mock(), shot, lambda: 1))
        self.assertEqual(tapped.call_args.args[1:], (self.photo.TITLES, self.photo.SHUTTER))
        self.assertEqual(tapped.call_args.kwargs, {"accept": shot.accept, "retry": False, "exact": True, "delay": 1.0,
                                                   "band": (self.photo.PRESS_GAP_S, shot.still_valid),
                                                   "quiet": self.photo.QUIET_AFTER_SHUTTER_S})
        self.assertGreater(state.quiet_left(), self.photo.QUIET_AFTER_SHUTTER_S - 1)

    def bad_count_files(self):
        """(case, count_file) pairs both sides refuse (review round 1, finding 3), with the links and the data
        directory they need set up: the data directory is self.build/"data" (DeviceInputState.root and the runner's
        data_root)."""
        outside = self.top / "elsewhere"
        outside.mkdir(exist_ok=True)
        if POSIX_COUNT:  # the link cases only where links can be made unprivileged
            (self.build / "linked").unlink(missing_ok=True)
            (self.build / "linked").symlink_to(outside, target_is_directory=True)
            (self.build / "link.photo-shot-count").unlink(missing_ok=True)
            (self.build / "link.photo-shot-count").symlink_to(outside / "target.photo-shot-count")
        for directory in (("android", "runner-data"), ("data",), ("config", "android", "accounts")):
            self.build.joinpath(*directory).mkdir(parents=True, exist_ok=True)  # only the namespace refuses them
        suffix = self.photo_shot.SUFFIX
        return (("outside .build", str(self.top / f"x{suffix}")), ("/tmp", f"/tmp/x{suffix}"),
                ("the .build itself", str(self.build)), ("up and out", str(self.build / ".." / f"x{suffix}")),
                ("another name", str(self.build / "photo-shots.txt")), ("the suffix alone", str(self.build / suffix)),
                ("relative", f"x{suffix}"), ("runner data", str(self.build / "android" / "runner-data" / f"x{suffix}")),
                ("this run's data", str(self.build / "data" / f"x{suffix}")),
                ("accounts", str(self.build / "config" / "android" / "accounts" / f"x{suffix}"))) + ((
                ("a linked directory", str(self.build / "linked" / f"x{suffix}")),
                ("a linked file", str(self.build / "link.photo-shot-count"))) if POSIX_COUNT else ())

    def test_refusals_send_nothing_and_leave_the_count(self):
        from android import device
        state = device.DeviceInputState(self.build / "data")
        cases = (("at the bound", "8\n", None), ("past the bound", "9", None), ("not a number", "x", None),
                 ("over 16 bytes", " " * 16 + "1", None), ("four digits", "0001", None), ("a sign", "+3", None),
                 ("a point", "1.0", None), ("a wide digit", "\uff13", None), ("two numbers", "1 2", None),
                 ("empty", "", None),
                 ("missing", None, {"kind": self.photo_shot.KIND}),
                 ("extra option", None, {"kind": self.photo_shot.KIND, "count_file": str(self.count), "x": "1"}))
        cases += tuple((name, None, {"kind": self.photo_shot.KIND, "count_file": value})
                       for name, value in self.bad_count_files())
        for name, text, options in cases:
            with self.subTest(case=name):
                if text is None:
                    self.count.unlink(missing_ok=True)
                else:
                    self.count.write_text(text, encoding="utf-8")
                rt = self.rt()
                with patch.object(device, "device_input", return_value=state):
                    outcome, opened, pressed, _after = self.shoot(rt, options)
                self.assertFalse(outcome)
                opened.assert_not_called()
                pressed.assert_not_called()
                self.assertEqual(self.count.read_text(encoding="utf-8") if self.count.exists() else None, text)
                self.assertEqual(list((self.top / "elsewhere").iterdir()), [])  # nothing through a link
                self.assertEqual(sorted(p.name for p in self.top.iterdir()), [".build", "elsewhere"])
                self.assertTrue(rt.logs and "什么都没有发送" in rt.logs[-1], rt.logs)

    def test_without_o_nofollow_nothing_is_sent(self):
        """Windows has no O_NOFOLLOW: the entry refuses before it reads or writes the count (fail closed)."""
        self.count.write_text("3", encoding="utf-8")
        with patch.object(self.photo_shot, "NOFOLLOW", None):
            rt = self.rt()
            outcome, opened, pressed, _after = self.shoot(rt)
            self.assertIsNone(self.photo_shot.read_count(self.count))
        self.assertFalse(outcome)
        opened.assert_not_called()
        pressed.assert_not_called()
        self.assertEqual(self.count.read_text(encoding="utf-8"), "3")
        self.assertIn("O_NOFOLLOW", rt.logs[-1])
        self.assertIn("什么都没有发送", rt.logs[-1])

    @unittest.skipUnless(POSIX_COUNT, "needs O_NOFOLLOW")
    def test_a_plain_count_with_whitespace_around_it_is_read(self):
        for text, count in (("7", 7), (" 7 \n", 7), ("\t12\r\n", 12), (" " * 13 + "100", 100)):
            with self.subTest(text=text):
                self.count.write_text(text, encoding="utf-8", newline="")
                self.assertEqual(self.photo_shot.read_count(self.count), count)
        self.count.write_bytes(b" " * 14 + b"1\n\n")  # 17 bytes
        self.assertIsNone(self.photo_shot.read_count(self.count))

    @unittest.skipUnless(POSIX_COUNT, "symlinks and O_NOFOLLOW")
    def test_the_count_is_read_without_following_a_link_and_written_under_an_unpredictable_name(self):
        """read_count opens with O_NOFOLLOW (a link at the path reads as unreadable, even past count_path);
        write_count goes through tempfile.mkstemp in the same directory, so a planted link at a predictable
        temporary name is never written through."""
        import tempfile
        victim = self.top / "victim"
        victim.write_text("7", encoding="utf-8")
        link = self.build / "l.photo-shot-count"
        link.symlink_to(victim)
        self.assertIsNone(self.photo_shot.read_count(link))
        for planted in (self.count.with_name(self.count.name + ".tmp"), self.count.with_suffix(".tmp")):
            planted.symlink_to(victim)
        with patch.object(tempfile, "mkstemp", wraps=tempfile.mkstemp) as made:
            self.assertTrue(self.photo_shot.write_count(self.count, 5))
        self.assertEqual(made.call_args.kwargs["dir"], self.count.parent)
        self.assertEqual(victim.read_text(encoding="utf-8"), "7")
        self.assertEqual(self.photo_shot.read_count(self.count), 5)
        self.assertFalse(self.count.is_symlink())
        self.assertEqual(len(list(self.build.iterdir())), 4)  # the count, the three links: no temporary file left

    @unittest.skipUnless(POSIX_COUNT, "needs O_NOFOLLOW (elsewhere the entry refuses)")
    def test_a_stop_logs_and_saves_only_after_the_window(self):
        """photo_shot.run's own stop handling waits an open window out (photo.hold_quiet, the real one) before its
        diagnostic or log (rt.log may post a pipeline node; review round 1, finding 5)."""
        from android import device
        state, seen = device.DeviceInputState(None), []

        def press(*_args):
            state.begin_quiet(0.2)  # tap_on_page opened it right before a Click that was then refused
            raise self.photo.Stop("x", ["frame"])
        rt = self.rt()
        rt.log = lambda text, **_kwargs: seen.append(state.quiet_left())
        rt.diagnostic = lambda *_args, **_kwargs: seen.append(state.quiet_left())
        with patch.object(device, "device_input", return_value=state), \
                patch.object(self.photo, "open_camera", return_value=("camera", "frame", None)), \
                patch.object(self.photo, "press", side_effect=press):
            self.assertFalse(self.photo_shot.run(rt, {"kind": self.photo_shot.KIND, "count_file": str(self.count)}))
        self.assertEqual(len(seen), 3)  # the count line, the stop's frame, the stop line
        self.assertEqual(seen[1:], [0.0, 0.0])

    @unittest.skipUnless(POSIX_COUNT, "needs O_NOFOLLOW (elsewhere the entry refuses)")
    def test_a_count_that_cannot_be_written_sends_nothing(self):
        self.count.write_text("3", encoding="utf-8")
        with patch.object(self.photo_shot, "write_count", return_value=False):
            outcome, opened, pressed, _after = self.shoot(self.rt())
        self.assertFalse(outcome)
        opened.assert_not_called()
        pressed.assert_not_called()
        self.assertEqual(self.count.read_text(encoding="utf-8"), "3")
        self.assertTrue(self.photo_shot.write_count(self.count, 4))
        self.assertEqual(self.photo_shot.read_count(self.count), 4)

    def test_the_action_runs_only_when_the_runner_names_it(self):
        """nikki.android.photo_shot: in DEV_ENTRIES; without MAANIKKI_ANDROID_DEV_ENTRIES naming it (or with
        another entry or kind) it refuses before its flow: no key, no tap, no count written."""
        from types import SimpleNamespace
        from android import dev_actions
        self.assertIn(self.ENTRY, dev_actions.DEV_ENTRIES)
        rt = self.rt()
        rt.log = Mock()
        param = json.dumps({"kind": "android_photo_shot", "count_file": str(self.count)})

        def run(entry, raw, enabled):
            argv = SimpleNamespace(custom_action_param=raw, task_detail=SimpleNamespace(entry=entry))
            env = {k: v for k, v in os.environ.items() if k != dev_actions.DEV_ENTRIES_ENV}
            if enabled is not None:
                env[dev_actions.DEV_ENTRIES_ENV] = enabled
            with patch("android.runtime.AndroidRuntime", return_value=rt), patch.dict(os.environ, env, clear=True), \
                    patch.object(self.photo_shot, "run", return_value=True) as flow:
                return dev_actions.PhotoShotAction.run.__wrapped__(None, None, argv), flow
        result, flow = run(self.ENTRY, param, self.ENTRY)
        self.assertTrue(result)
        self.assertIs(flow.call_args.args[0], rt)
        for entry, raw, enabled in ((self.ENTRY, param, None), (self.ENTRY, param, ""),
                                    (self.ENTRY, param, "MaaNikki_AndroidCrystalRoute"),
                                    (self.ENTRY, json.dumps({"kind": "android_walk_probe"}), self.ENTRY),
                                    ("MaaNikki_Android_Zhaoxi", param, self.ENTRY)):
            with self.subTest(entry=entry, raw=raw, enabled=enabled):
                result, flow = run(entry, raw, enabled)
                self.assertFalse(result)
                flow.assert_not_called()
        rt.key.assert_not_called()
        rt.action.assert_not_called()
        self.assertFalse(self.count.exists())

    def test_no_interface_overlay_preset_or_client_list_offers_it(self):
        interface = runner.android_interface()  # as the runner (and the dev home) load it
        overlay = (ROOT / "build/android/interface-overlay.json").read_text(encoding="utf-8")
        presets = json.dumps(interface.get("preset", []), ensure_ascii=False)
        for name, text in (("interface", json.dumps(interface, ensure_ascii=False)), ("overlay", overlay),
                           ("presets", presets), ("interface.json", (ROOT / "interface.json").read_text("utf-8")),
                           ("client", (ROOT / "client/src-tauri/src/commands/android_run.rs").read_text("utf-8"))):
            with self.subTest(source=name):
                self.assertNotIn(self.ENTRY, text)
                self.assertNotIn("photo_shot", text)
        self.assertNotIn(self.ENTRY, runner.PUBLIC_ENTRIES)
        node = json.loads((ROOT / "resource_android/pipeline/android_photo_shot.json").read_text(encoding="utf-8"))
        self.assertEqual(node[self.ENTRY]["custom_action"], "nikki.android.photo_shot")

    def test_the_runner_takes_count_file_only_inside_build(self):
        """runner_dev.photo_shot_param refuses what the agent refuses (the same cases), and its namespace constants
        are the agent's; the runner's default data directory is the one it bars."""
        import runner_dev
        inside = self.build / "android" / "series.photo-shot-count"  # a path only: nothing is opened
        override = runner.dev_override(runner.PHOTO_SHOT, {"count_file": str(inside)}, self.build / "data")
        self.assertEqual(override, [{self.ENTRY: {"custom_action_param": {
            "kind": "android_photo_shot", "count_file": str(inside)}}}])
        self.assertIn(runner.PHOTO_SHOT, runner.RUNNER_DEV_ENTRIES)
        bad = [{}, {"count_file": ""}, {"count_file": str(inside), "other": "1"}]
        bad += [{"count_file": value} for _name, value in self.bad_count_files()]
        for options in bad:
            with self.subTest(options=options), self.assertRaises(runner.RunnerError):
                runner.dev_override(runner.PHOTO_SHOT, options, self.build / "data")
        self.assertEqual(runner.DEFAULT_DATA, runner_dev.ROOT / ".build" / Path(*runner_dev.RUNNER_DATA))
        self.assertEqual((runner_dev.PHOTO_SHOT_SUFFIX, runner_dev.ACCOUNTS),
                         (self.photo_shot.SUFFIX, self.photo_shot.ACCOUNTS))
        self.assertEqual(runner_dev.ROOT, Path(self.photo_shot.__file__).resolve().parents[2])
        controller = {"name": "nikki_android"}
        self.assertEqual(runner.agent_environment(controller, Path("/tmp/d"), self.ENTRY)[runner.DEV_ENTRIES_ENV],
                         self.ENTRY)


if __name__ == "__main__":
    unittest.main()
