"""The fast frame channel (agent/android/fast_frames.py, speed track) without a device:
python/python.exe -B scripts/test_android_fast_frames.py.

- RGB565 expansion and the three buffer orientations, on synthetic frames;
- a fake DroidCast server (a local HTTP server) and a fake adb: start (pinned SHA256 locally and on the device,
  leftovers of a killed run removed, the forward on a port adb chose), calibration against a controller frame
  (geometry: same size, landmarks at the same pixels), the referee and the freeze check, a request timeout, the server
  gone (one restart, then off for the run, every step logged), a missing or wrong APK (off), close() with its
  read-back;
- AndroidRuntime with a fake source: only look_frame() takes fast frames (capture() and frame() never do); a fast
  frame replaces only the screencap (focus and touch reads kept), its clock is the request's dispatch, a declined grab
  falls back to the controller and hands it to reference(); a tap, a gesture and a text input refuse a fast frame as
  their source.
- the runner's dev switches (--fast-frames, --shell-pipe) reach the agent's environment only when given, never
  inherited; the look bench refuses bad parameters before anything.
Synthetic frames only; prints ASCII only.
"""
from __future__ import annotations

import hashlib
import http.server
import os
from pathlib import Path
import sys
import tempfile
import threading
import time as real_time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))

import numpy as np  # noqa: E402

from android import fast_frames as ff  # noqa: E402

W, H = 1280, 720


def synthetic_frame(seed=0) -> np.ndarray:
    """A landscape BGR frame with distinct landmarks (a white HUD box bottom-left, a red one top-right) on a
    gradient; every value already representable in RGB565 after expansion is not required."""
    y, x = np.mgrid[0:H, 0:W]
    frame = np.stack([(x * 255 // W), (y * 255 // H), ((x + y + seed * 37) % 256)], axis=2).astype(np.uint8)
    frame[650:700, 20:200] = (255, 255, 255)
    frame[20:60, 1100:1260] = (0, 0, 255)
    return frame


def encode565(frame: np.ndarray) -> np.ndarray:
    b, g, r = (frame[..., i].astype(np.uint16) for i in range(3))
    return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)


def portrait_body(frame: np.ndarray) -> bytes:
    """What this emulator's server returns for a W x H request: the landscape frame turned counter-clockwise (a
    portrait W-row buffer), so turning it clockwise gives the frame back."""
    return np.ascontiguousarray(np.rot90(encode565(frame), k=1)).astype("<u2").tobytes()


class Server:
    """A fake DroidCast_raw: serves ``body()`` for /screenshot, or stalls/fails on request."""

    def __init__(self):
        self.frame = synthetic_frame()
        self.stall = 0.0
        self.status = 200
        self.requests = 0
        self.short = False
        self.gone = False
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):  # noqa: N802
                outer.requests += 1
                if outer.gone:  # the server process is gone: the connection drops without an answer
                    self.close_connection = True
                    return
                if outer.stall:
                    real_time.sleep(outer.stall)
                query = dict(part.split("=") for part in self.path.split("?", 1)[1].split("&"))
                w, h = int(query["width"]), int(query["height"])
                if (w, h) == (W, H):
                    body = portrait_body(outer.frame)
                else:
                    body = bytes(w * h * 2)
                if outer.short:
                    body = body[:-2]
                self.send_response(outer.status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.handle_error = lambda request, address: None  # a client that hung up (Windows: WinError 10053)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.gone = True
        self.httpd.shutdown()
        self.httpd.server_close()


class FakeProcess:
    def __init__(self, pid):
        import io
        self.stdout = io.BytesIO(f"FFPID={pid}\n>>> DroidCast Started\n".encode())
        self.returncode = None

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = -15

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9


class FakeAdb:
    """The device as adb sees it: processes, forwards and files, changed by the commands the channel sends."""
    serial = "127.0.0.1:5555"

    def __init__(self, server, apk_hash=ff.APK_SHA256):
        self.server, self.apk_hash = server, apk_hash
        self.commands = []
        self.processes = {}  # pid -> args
        self.forwards = {}  # local -> remote
        self.files = set()
        self.next_pid = 4000
        self.spawned = 0

    def run(self, *args, timeout=None):
        self.commands.append(args)
        if args[0] == "push":
            self.files.add(args[2])
            return 0, "1 file pushed"
        if args[0] == "forward" and args[1] == "tcp:0":
            local = f"tcp:{self.server.port}"
            self.forwards[local] = args[2]
            return 0, f"{self.server.port}\n"
        if args[0] == "forward" and args[1] == "--list":
            return 0, "".join(f"{self.serial} {k} {v}\n" for k, v in self.forwards.items())
        if args[0] == "forward" and args[1] == "--remove":
            self.forwards.pop(args[2], None)
            return 0, ""
        command = args[1]
        if command.startswith("sha256sum"):
            return 0, f"{self.apk_hash}  {ff.REMOTE_APK}\n"
        if command == "ps -A -o PID,ARGS":
            return 0, "  PID ARGS\n" + "".join(f"{pid} {a}\n" for pid, a in self.processes.items())
        if command.startswith("kill "):
            self.processes.pop(int(command.split()[1]), None)
            return 0, ""
        if command.startswith("rm -f "):
            self.files.discard(command.split()[2])
            return 0, ""
        if command.startswith("ls "):
            here = command.split()[1] in self.files
            return 0, (command.split()[1] + "\n__rc=0\n") if here else "No such file or directory\n__rc=1\n"
        return 1, "unknown"

    def spawn(self, command):
        self.spawned += 1
        self.next_pid += 1
        self.processes[self.next_pid] = f"app_process / {ff.MARKER}"
        self.last_spawn = command
        return FakeProcess(self.next_pid)


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class ChannelTestCase(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.addCleanup(self.server.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.apk = Path(self.tmp.name) / ff.APK_NAME
        self.apk.write_bytes(b"pinned apk stand-in")
        pin = hashlib.sha256(self.apk.read_bytes()).hexdigest()
        patcher = patch.object(ff, "APK_SHA256", pin)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.adb = FakeAdb(self.server, apk_hash=pin)
        self.logs = []
        self.clock = Clock()
        self.channel = ff.FastFrames(self.adb, self.apk, log=self.logs.append, clock=self.clock)
        self.addCleanup(self.channel._close_conn)

    def started_and_calibrated(self):
        self.assertTrue(self.channel.prepare())
        self.assertIsNone(self.channel.grab())  # not calibrated yet: the controller captures
        self.channel.reference(self.server.frame.copy())
        self.assertEqual(self.channel.orientation, "cw")


class ConversionTests(unittest.TestCase):
    def test_expansion_is_bit_replicated(self):
        pixels = np.array([[0xFFFF, 0x0000, 0xF800, 0x07E0, 0x001F]], dtype=np.uint16)
        bgr = ff.rgb565_to_bgr(pixels)
        self.assertEqual(bgr[0].tolist(), [[255, 255, 255], [0, 0, 0], [0, 0, 255], [0, 255, 0], [255, 0, 0]])

    def test_orientations(self):
        frame = synthetic_frame()
        body = portrait_body(frame)
        turned = ff.orient(body, W, H, "cw")
        self.assertEqual(turned.shape, (H, W, 3))
        self.assertLess(ff.mean_difference(turned, frame), 4.0)  # RGB565 quantisation only
        self.assertGreater(ff.mean_difference(ff.orient(body, W, H, "ccw"), frame), 20)
        self.assertGreater(ff.mean_difference(ff.orient(body, W, H, "landscape"), frame), 20)
        landscape = encode565(frame).astype("<u2").tobytes()
        self.assertLess(ff.mean_difference(ff.orient(landscape, W, H, "landscape"), frame), 4.0)


class LifecycleTests(ChannelTestCase):
    def test_start_pushes_checks_and_forwards_on_a_chosen_port(self):
        self.adb.processes[3999] = f"app_process / {ff.MARKER}"  # a killed earlier run's server
        self.adb.forwards["tcp:1234"] = f"tcp:{ff.DEVICE_PORT}"  # ... and its forward
        self.adb.processes[3000] = "app_process / ink.mol.droidcast_raw.Main"  # someone else's: not ours
        self.assertTrue(self.channel.prepare())
        self.assertNotIn(3999, self.adb.processes)
        self.assertNotIn("tcp:1234", self.adb.forwards)
        self.assertIn(3000, self.adb.processes)
        self.assertIn(("push", str(self.apk), ff.REMOTE_APK), self.adb.commands)
        self.assertIn(("shell", f"sha256sum {ff.REMOTE_APK}"), self.adb.commands)
        self.assertIn(("forward", "tcp:0", f"tcp:{ff.DEVICE_PORT}"), self.adb.commands)
        self.assertIn(f"CLASSPATH={ff.REMOTE_APK}", self.adb.last_spawn)
        self.assertIn(ff.MARKER, self.adb.last_spawn)
        self.assertNotIn("install", " ".join(" ".join(c) for c in self.adb.commands))
        self.assertEqual(self.channel.device_pid, self.adb.next_pid)

    def test_geometry_matches_the_controller_frame(self):
        self.started_and_calibrated()
        frame = self.channel.grab()
        reference = self.server.frame
        self.assertEqual(frame.shape, reference.shape)
        self.assertEqual(frame.dtype, np.uint8)
        self.assertEqual(frame[675, 100].tolist(), [255, 255, 255])  # the bottom-left landmark at the same pixels
        self.assertEqual(frame[40, 1180].tolist(), [0, 0, 255])  # the top-right one
        self.assertLess(np.abs(frame.astype(int) - reference.astype(int)).max(), 9)  # quantisation: < 8 per channel
        self.assertIn("cw", self.channel.stats["calibration"].__repr__())

    def test_inconclusive_calibration_is_retried_then_a_failure(self):
        self.assertTrue(self.channel.prepare())
        other = np.full((H, W, 3), 128, np.uint8)
        for _ in range(ff.CALIBRATIONS - 1):
            self.channel.reference(other)
            self.assertTrue(self.channel.running)
        self.channel.reference(other)
        self.assertFalse(self.channel.running)
        self.assertTrue(any("方向不能确定" in line for line in self.logs))

    def test_referee_every_period_and_on_freeze(self):
        self.started_and_calibrated()
        self.assertIsNotNone(self.channel.grab())
        self.clock.now += ff.REFEREE_SECONDS
        self.assertIsNone(self.channel.grab())  # the periodic referee: the controller captures
        self.channel.reference(self.server.frame.copy())
        self.assertEqual(self.channel.stats["referees"], 1)
        self.assertIsNotNone(self.channel.grab())
        # The server keeps returning the same bytes (the fake's frame never changes): after FREEZE_SECONDS a referee.
        self.clock.now += ff.FREEZE_SECONDS + 0.1
        self.assertIsNotNone(self.channel.grab())  # this one marks the freeze
        self.assertIsNone(self.channel.grab())
        moved = synthetic_frame(seed=3)
        moved[:, :640] = 0  # the controller sees a different screen: the fast frames are stale
        self.channel.reference(moved)
        self.assertTrue(self.channel.running)  # one mismatch is retried
        self.assertIsNone(self.channel.grab())
        self.channel.reference(moved)
        self.assertFalse(self.channel.running)  # two in a row: a failure
        self.assertTrue(any("不一致" in line for line in self.logs))

    def test_static_screen_refereed_and_kept(self):
        self.started_and_calibrated()
        self.channel.grab()
        self.clock.now += ff.FREEZE_SECONDS + 0.1
        self.channel.grab()
        self.assertIsNone(self.channel.grab())
        self.channel.reference(self.server.frame.copy())  # the controller agrees: a static screen
        self.assertTrue(self.channel.running)
        self.assertIsNotNone(self.channel.grab())

    def test_timeout_then_one_restart_then_off(self):
        self.started_and_calibrated()
        with patch.object(ff, "REQUEST_TIMEOUT", 0.2):
            self.channel._close_conn()
            self.server.stall = 0.5
            self.assertIsNone(self.channel.grab())
        self.server.stall = 0.0
        self.assertFalse(self.channel.running)
        self.assertTrue(any("取帧失败" in line and "重启" in line for line in self.logs))
        first_pid = self.channel.device_pid
        self.assertTrue(self.channel.prepare())  # the one restart: the old server killed, a new one launched
        self.assertNotIn(first_pid, self.adb.processes)
        self.assertEqual(self.adb.spawned, 2)
        self.assertIn(("shell", f"kill {first_pid}"), self.adb.commands)
        self.assertIsNone(self.channel.grab())  # calibrated again first
        self.channel.reference(self.server.frame.copy())
        self.assertIsNotNone(self.channel.grab())
        self.server.status = 500  # the server fails again: off for the run
        self.assertIsNone(self.channel.grab())
        self.assertIsNotNone(self.channel.disabled)
        self.assertFalse(self.channel.prepare())
        self.assertEqual(self.adb.spawned, 2)
        self.assertTrue(any("本次运行关闭" in line for line in self.logs))
        self.assertEqual(self.adb.processes, {})  # stopped by that prepare()
        self.assertEqual(self.adb.forwards, {})

    def test_server_gone(self):
        self.started_and_calibrated()
        self.server.stop()
        self.server.stop = lambda: None
        self.assertIsNone(self.channel.grab())
        self.assertFalse(self.channel.running)
        self.assertEqual(self.channel.stats["failed"], 1)

    def test_wrong_size_is_a_failure(self):
        self.started_and_calibrated()
        self.server.short = True
        self.assertIsNone(self.channel.grab())
        self.assertTrue(any("字节" in line for line in self.logs))

    def test_missing_or_wrong_apk_turns_it_off_without_touching_the_device(self):
        missing = ff.FastFrames(FakeAdb(self.server), Path(self.tmp.name) / "none.apk", log=self.logs.append)
        self.assertFalse(missing.prepare())
        self.assertIn("没有 APK", missing.disabled)
        self.assertEqual(missing.adb.commands, [])
        self.assertEqual(missing.adb.spawned, 0)
        with patch.object(ff, "APK_SHA256", "0" * 64):
            wrong = ff.FastFrames(FakeAdb(self.server), self.apk, log=self.logs.append)
            self.assertFalse(wrong.prepare())
        self.assertIn("SHA256", wrong.disabled)
        self.assertEqual(wrong.adb.spawned, 0)
        self.assertEqual(sum("本次运行关闭" in line for line in self.logs), 2)

    def test_device_copy_with_a_wrong_hash_is_not_run(self):
        self.adb.apk_hash = "f" * 64
        self.assertFalse(self.channel.prepare())  # one retry is allowed: the copy may have been cut short
        self.assertFalse(self.channel.prepare())
        self.assertEqual(self.adb.spawned, 0)
        self.assertIsNotNone(self.channel.disabled)

    def test_close_removes_everything_and_reads_it_back(self):
        self.started_and_calibrated()
        self.assertEqual(self.channel.close(), {"process": True, "forward": True, "file": True})
        self.assertEqual(self.adb.processes, {})
        self.assertEqual(self.adb.forwards, {})
        self.assertEqual(self.adb.files, set())
        self.assertTrue(any("已清理" in line for line in self.logs))

    def test_close_reports_what_is_left(self):
        self.started_and_calibrated()
        self.adb.run = Mock(wraps=self.adb.run)
        original = FakeAdb.run

        def stubborn(*args, timeout=None):
            if args[0] == "shell" and args[1].startswith(("kill", "rm -f")):
                return 1, "denied"
            return original(self.adb, *args, timeout=timeout)
        self.adb.run = stubborn
        self.assertEqual(self.channel.close(), {"process": False, "forward": True, "file": False})

    def test_switch_off_by_default(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(ff.FAST_FRAMES_ENV, None)
            self.assertIsNone(ff.source_for(SimpleNamespace(info={"type": "adb", "adb_path": "adb",
                                                                  "adb_serial": "x"})))
        with patch.dict(os.environ, {ff.FAST_FRAMES_ENV: "1"}):
            self.assertEqual(ff.apk_path_from_environment(), ff.DEFAULT_APK)
            self.assertIsNone(ff.source_for(SimpleNamespace(info={"type": "win32"})))
            with patch.dict(ff._SOURCES, clear=True):
                source = ff.source_for(SimpleNamespace(info={"type": "adb", "adb_path": "adb", "adb_serial": "x"}))
                self.assertIsInstance(source, ff.FastFrames)
                self.assertIs(source, ff.source_for(SimpleNamespace(info={"type": "adb", "adb_path": "adb",
                                                                          "adb_serial": "x"})))
                self.assertEqual(source.close(), {"process": True, "forward": True, "file": True})  # never started


from android_test_support.data_root import use_temporary_data_root  # noqa: E402
use_temporary_data_root()  # explicit since stage 1 (importing test_android_backend used to do it)
from android_test_support.backend import FreshAndroidState, INFO  # noqa: E402


class RuntimeCaptureTests(FreshAndroidState):
    """AndroidRuntime._capture with a fake source: only the screencap is replaced."""

    def capture_twice(self, source, look=True, check=None, touch=None):
        from android.device import device_input
        from android.runtime import AndroidRuntime
        from android.session import _SESSIONS, android_session
        controller_frame = np.zeros((H, W, 3), np.uint8)
        screencaps, self.post_locked = [], []

        def screencap():
            screencaps.append(real_time.monotonic())
            self.post_locked.append(device_input()._dispatch_lock.locked())  # risk 735: submitted under the reservation
            return SimpleNamespace(wait=lambda: None, succeeded=True, get=lambda: controller_frame)
        controller = SimpleNamespace(info=INFO, post_screencap=screencap)
        tasker = SimpleNamespace(stopping=False, controller=controller, post_stop=Mock())
        context = SimpleNamespace(tasker=tasker, run_task=Mock())
        foreground = Mock(return_value=True)
        gate = SimpleNamespace(foreground=foreground, check=Mock(), stopped=lambda: False, release=Mock(),
                               target=SimpleNamespace(exists=lambda: True, minimized=lambda: False))
        touch = touch or Mock(return_value=SimpleNamespace(state="none", boot_id=None, latest=1))
        frames = []
        _SESSIONS.clear()
        try:
            with patch("android.fast_frames.source_for", return_value=source), android_session(context, 4) as s:
                s.adapter = gate
                rt = AndroidRuntime(context)
                rt._device_target = SimpleNamespace(touch_snapshot=touch)
                for _ in range(2):
                    frames.append(rt.look_frame() if look else rt.capture())
                    rt.invalidate_frame()
                clocks = [device_input().clock_of(frame) for frame in frames]
                if check is not None:
                    check(rt, frames)
        finally:
            _SESSIONS.clear()
        return controller_frame, frames, clocks, screencaps, foreground, touch

    def test_fast_frame_replaces_only_the_screencap(self):
        fast_frame = np.full((H, W, 3), 7, np.uint8)
        calls = []

        class Source:
            def prepare(self, log=None):
                calls.append("prepare")
                return True

            def grab(self):
                calls.append(("grab", real_time.monotonic()))
                return None if len([c for c in calls if c[0] == "grab"]) == 1 else fast_frame

            def reference(self, frame):
                calls.append(("reference", frame))

        controller_frame, frames, clocks, screencaps, foreground, touch = self.capture_twice(Source())
        self.assertIs(frames[0], controller_frame)  # grab declined: the controller captured
        self.assertIs(frames[1], fast_frame)
        self.assertEqual(len(screencaps), 1)
        references = [c for c in calls if c[0] == "reference"]
        self.assertEqual(len(references), 1)
        self.assertIs(references[0][1], controller_frame)
        grab_time = [c[1] for c in calls if c[0] == "grab"][1]
        self.assertLessEqual(clocks[1].dispatched, grab_time)  # the frame's age starts before its request
        self.assertGreaterEqual(clocks[1].dispatched, clocks[0].dispatched)  # one tick on a coarse clock
        self.assertGreaterEqual(clocks[0].dispatched, [c[1] for c in calls if c[0] == "grab"][0])  # re-sampled
        # Every capture kept its touch reading and its focus reads.
        self.assertEqual(touch.call_count, 2)
        self.assertGreaterEqual(foreground.call_count, 4)

    def test_capture_never_takes_a_fast_frame(self):
        source = Mock()
        controller_frame, frames, clocks, screencaps, *_ = self.capture_twice(source, look=False)
        self.assertEqual(len(screencaps), 2)
        source.prepare.assert_not_called()
        source.grab.assert_not_called()

    def test_inputs_refuse_a_fast_source_frame(self):
        from android import fast_frames
        from android.target import UnsupportedInput
        fast_frame = np.full((H, W, 3), 7, np.uint8)
        source = SimpleNamespace(prepare=lambda log=None: True, reference=lambda frame: None,
                                 grab=lambda: fast_frame)
        outcomes = {}

        def check(rt, frames):
            self.assertTrue(fast_frames.is_fast(frames[0]))
            for name, call in (("action", lambda: rt.action("Click", target=(100, 100), _not_after=1e12,
                                                             source_frame=frames[0])),
                               ("gesture", lambda: rt.gesture(object(), source_frame=frames[0], not_after=1e12)),
                               ("text", lambda: rt.input_text("abc", source_frame=frames[0], not_after=1e12))):
                try:
                    call()
                    outcomes[name] = "sent"
                except UnsupportedInput as error:
                    outcomes[name] = str(error)
        self.capture_twice(source, check=check)
        self.assertEqual(set(outcomes), {"action", "gesture", "text"})
        for name, text in outcomes.items():
            self.assertIn("快速截图", text, name)
        self.assertFalse(fast_frames.is_fast(np.zeros((2, 2, 3), np.uint8)))
        self.assertFalse(fast_frames.is_fast(None))

    def test_off_switch_never_touches_a_source(self):
        controller_frame, frames, clocks, screencaps, *_ = self.capture_twice(None)
        self.assertEqual(len(screencaps), 2)
        self.assertIs(frames[1], controller_frame)

    @staticmethod
    def counting_source(grabs, fast_frame):
        """A fast source recording each grab's time: the first grab declines (the controller captures), later ones
        return ``fast_frame``."""
        return SimpleNamespace(prepare=lambda log=None: True, reference=lambda frame: None,
                               grab=lambda: grabs.append(real_time.monotonic()) or (None if len(grabs) == 1 else fast_frame))

    def test_no_capture_is_dispatched_inside_the_shutters_quiet_window(self):
        """Risk 735, at the frame source: captures requested inside the quiet window (DeviceInputState.begin_quiet)
        dispatch neither a controller screencap nor a fast grab before it ends, then capture as before; each frame's
        clock starts after the window and the latest dispatch is noted (last_dispatch, the shutter's band)."""
        fast_frame = np.full((H, W, 3), 7, np.uint8)
        for look in (False, True):
            with self.subTest(look=look):
                grabs = []
                self.state.begin_quiet(0.4)
                end = self.state.quiet_until
                _c, frames, clocks, screencaps, *_ = self.capture_twice(self.counting_source(grabs, fast_frame), look)
                dispatches = screencaps + grabs
                self.assertEqual(len(screencaps), 2 if not look else 1)
                self.assertEqual(len(grabs), 0 if not look else 2)
                self.assertEqual(sum(1 for moment in dispatches if moment < end), 0)  # none inside the window
                self.assertTrue(all(frame is not None for frame in frames))
                self.assertTrue(all(clock.dispatched >= end for clock in clocks))
                if not look:  # (a fake fast source's grab is no _fetch: it notes nothing)
                    self.assertGreaterEqual(self.state.last_dispatch, clocks[-1].dispatched)  # sampled under the lock
                self.assertEqual(self.post_locked, [True] * len(screencaps))  # each post inside its reservation

    def test_a_window_opened_just_before_the_dispatch_sends_nothing_until_it_ends(self):
        """The re-check under the input lock: a window that opens after the loop's own wait (here during the touch
        reading, the last read before the dispatch) stops both paths; the capture leaves the lock, waits it out at
        the loop's top and captures after it."""
        fast_frame = np.full((H, W, 3), 7, np.uint8)
        for look in (False, True):
            with self.subTest(look=look):
                grabs, opened = [], []
                snapshot = SimpleNamespace(state="none", boot_id=None, latest=1)

                def touch(timeout_s=None):
                    if not opened:
                        self.state.begin_quiet(0.3)
                        opened.append(self.state.quiet_until)
                    return snapshot
                _c, frames, clocks, screencaps, *_ = self.capture_twice(
                    self.counting_source(grabs, fast_frame), look, touch=Mock(side_effect=touch))
                self.assertTrue(opened)
                self.assertEqual(sum(1 for moment in screencaps + grabs if moment < opened[0]), 0)
                self.assertTrue(all(frame is not None for frame in frames))

    def test_a_stop_inside_the_window_captures_nothing(self):
        from android.runtime import AndroidRuntime
        self.state.begin_quiet(5)
        controller = SimpleNamespace(info=INFO, post_screencap=Mock(side_effect=AssertionError("captured")))
        rt = AndroidRuntime(SimpleNamespace(tasker=SimpleNamespace(stopping=False, controller=controller)))
        rt.check_focus = Mock(return_value=False)
        stops = iter([False, False, True])  # _capture's first check, the loop's, then the window's wait
        with patch.object(AndroidRuntime, "stopped", property(lambda _self: next(stops, True))):
            started = real_time.monotonic()
            self.assertIsNone(rt.capture())
        self.assertLess(real_time.monotonic() - started, 1.0)
        controller.post_screencap.assert_not_called()


class QuietWindowStateTests(unittest.TestCase):
    """android.device.QuietDispatch (risk 735): the quiet window, the band and each request's reservation under one
    plain dispatch lock, on the host's monotonic clock."""

    @staticmethod
    def admitted(state):
        with state.dispatching() as admitted:
            return admitted

    def test_the_window_keeps_the_later_deadline_and_refuses_dispatches_inside_it(self):
        """On a fake host clock (a platform's clock granularity cannot make two readings equal or not: Windows CI
        12-15 read the same millisecond twice), the instants exact: the window refuses up to its end, admits from
        it, and an admitted request is noted at its own instant."""
        from android import device
        state, clock = device.DeviceInputState(None), [1000.0]
        with patch.object(device.time, "monotonic", side_effect=lambda: clock[0]):
            self.assertEqual(state.quiet_left(), 0.0)
            self.assertTrue(self.admitted(state))
            self.assertEqual(state.last_dispatch, 1000.0)
            state.begin_quiet(5)
            clock[0] = 1001.0
            state.begin_quiet(1)  # never shortened
            self.assertEqual((state.quiet_until, state.quiet_left()), (1005.0, 4.0))
            self.assertFalse(self.admitted(state))
            self.assertEqual(state.last_dispatch, 1000.0)  # a refused dispatch is not noted
            clock[0] = 1004.999
            self.assertFalse(self.admitted(state))  # refused up to the window's end
            clock[0] = 1005.0
            self.assertTrue(self.admitted(state))  # admitted from its end on
            self.assertEqual(state.last_dispatch, 1005.0)
            state.begin_quiet(5)
            state.quiet_until = 0.0
            clock[0] = 1006.0
            self.assertTrue(self.admitted(state))
            self.assertEqual(state.last_dispatch, 1006.0)

    def test_waits_sleep_out_the_window_and_the_gap(self):
        from android.device import DeviceInputState
        state = DeviceInputState(None)
        state.begin_quiet(0.25)
        started = real_time.monotonic()
        self.assertTrue(state.wait_quiet(lambda: False))
        self.assertGreaterEqual(real_time.monotonic(), state.quiet_until)
        state.begin_quiet(5)
        self.assertFalse(state.wait_quiet(lambda: True))  # a stop ends the wait at once
        self.assertLess(real_time.monotonic() - started, 1.0)
        state.last_dispatch, state.quiet_until = real_time.monotonic(), 0.0
        self.assertTrue(state.keep_gap(0.3, quiet=2))
        self.assertGreaterEqual(real_time.monotonic() - state.last_dispatch, 0.3)
        self.assertGreater(state.quiet_left(), 1.5)  # opened by the band's end
        before = real_time.monotonic()
        self.assertFalse(state.keep_gap(0))  # no band: no wait
        self.assertLess(real_time.monotonic() - before, 0.05)

    def hold_elsewhere(self, locks):
        """Each of ``locks`` held by its own thread until the returned release() is called."""
        import threading
        held, release = threading.Barrier(len(locks) + 1), threading.Event()

        def hold(lock):
            with lock:
                held.wait()
                release.wait(5)
        holders = [threading.Thread(target=hold, args=(lock,)) for lock in locks]
        for thread in holders:
            thread.start()
        held.wait()
        return lambda: (release.set(), [thread.join(5) for thread in holders])

    def test_one_plain_dispatch_lock_taken_inside_every_other(self):
        """Review round 2/3: with the input lock held by one thread and a fast channel's lock by another (a capture
        holds the first around the second; _fetch reserves under the second), the reservation, begin_quiet,
        quiet_left and keep_gap complete in a third: they take only the dispatch lock, a plain (never re-entered) one."""
        import threading
        from android.device import DeviceInputState
        state, done = DeviceInputState(None), []
        channel = ff.FastFrames(SimpleNamespace(serial="x"), Path("x.apk"))  # a real channel's own lock
        release = self.hold_elsewhere([state.lock, channel.lock])

        def gate():
            done.append(self.admitted(state))
            state.begin_quiet(0.05)
            done.extend([self.admitted(state), state.quiet_left() > 0, state.keep_gap(0)])
        worker = threading.Thread(target=gate)
        worker.start()
        worker.join(2)
        alive = worker.is_alive()
        release()
        self.assertFalse(alive)
        self.assertEqual(done, [True, False, True, False])
        self.assertIsInstance(state._dispatch_lock, type(threading.Lock()))
        self.assertFalse(hasattr(state, "_quiet_lock"))  # one mechanism

    def test_no_window_opens_between_an_admission_and_its_submission(self):
        """A submission that blocks inside its reservation (a slow post): begin_quiet from another thread waits until
        it returns; dispatches after it are refused."""
        import threading
        from android.device import DeviceInputState
        state, submitted, finish, opened = DeviceInputState(None), threading.Event(), threading.Event(), []

        def capture():
            with state.dispatching() as admitted:
                submitted.set()
                finish.wait(5)  # the submission still in progress
                opened.append(("submitted", admitted, state.quiet_left()))
        worker = threading.Thread(target=capture)
        worker.start()
        submitted.wait(5)
        opener = threading.Thread(target=lambda: (state.begin_quiet(5), opened.append(("opened",))))
        opener.start()
        opener.join(0.3)
        self.assertTrue(opener.is_alive())  # waiting for the submission
        finish.set()
        worker.join(5)
        opener.join(5)
        self.assertEqual(opened, [("submitted", True, 0.0), ("opened",)])
        self.assertFalse(self.admitted(state))

    def test_no_capture_slips_between_the_gap_check_and_the_window(self):
        """A real submission (dispatching, from another thread) in progress when keep_gap reaches the lock with its gap
        long past: keep_gap waits for it, finds the gap counted again from the submission's end, sleeps it, and only
        then opens the window, in the same locked step; any request after that is refused."""
        import threading
        from android.device import DeviceInputState
        state, result, submitting, ended = DeviceInputState(None), [], threading.Event(), []
        state.last_dispatch = real_time.monotonic() - 5  # the gap long past

        def submission():
            with state.dispatching() as admitted:
                submitting.set()
                real_time.sleep(0.3)  # the post or GET being submitted
                ended.append((admitted, real_time.monotonic()))
        worker = threading.Thread(target=submission)
        worker.start()
        submitting.wait(5)
        gap = threading.Thread(target=lambda: result.append(state.keep_gap(0.3, quiet=5)))
        gap.start()
        worker.join(5)
        gap.join(5)
        self.assertEqual(result, [True])  # it slept the gap again
        self.assertTrue(ended[0][0])
        self.assertGreaterEqual(state.quiet_until - 5, ended[0][1] + 0.3)  # the window opened only after it
        self.assertFalse(self.admitted(state))

    def test_the_band_counts_from_the_end_of_a_slow_submission(self):
        """Review round 3, finding 1: a submission admitted at t=0 and done at t=0.6: keep_gap(0.8) lets the press go
        no sooner than 0.8 s after it ended (not after its admission), also when it ended by an exception."""
        from android.device import DeviceInputState
        for raises in (False, True):
            with self.subTest(raises=raises):
                state = DeviceInputState(None)
                try:
                    with state.dispatching() as admitted:
                        self.assertTrue(admitted)
                        real_time.sleep(0.6)
                        ended = real_time.monotonic()
                        if raises:
                            raise OSError("the GET failed")
                except OSError:
                    pass
                self.assertGreaterEqual(state.last_dispatch, ended)
                state.keep_gap(0.8)
                self.assertGreaterEqual(real_time.monotonic(), ended + 0.8)

    def test_closed_admission_ends_at_its_bound_or_when_reopened(self):
        """close_pending: nothing admitted, _capture's wait (pending=True) waits, hold_quiet does not; the bound
        ends it on its own; open_after_click ends it and opens the window in one step."""
        from android.device import DeviceInputState
        state = DeviceInputState(None)
        self.assertEqual(DeviceInputState.PENDING_BOUND_S, 60)
        state.close_pending(0.3)
        self.assertFalse(self.admitted(state))
        started = real_time.monotonic()
        self.assertTrue(state.hold_quiet())
        self.assertLess(real_time.monotonic() - started, 0.1)  # the timed window only
        self.assertTrue(state.wait_quiet(lambda: False, pending=True))
        self.assertGreaterEqual(real_time.monotonic() - started, 0.25)  # the bound ran out
        self.assertTrue(self.admitted(state))
        state.close_pending()
        state.open_after_click(2)
        self.assertEqual(state.pending_left(), 0.0)
        self.assertGreater(state.quiet_left(), 1.5)
        self.assertFalse(self.admitted(state))


class QuietFastChannelTests(ChannelTestCase):
    """Risk 735 (review round 1, finding 2a): every fast-frame HTTP request passes FastFrames._fetch's gate,
    QuietDispatch.dispatching, its GET submitted inside the reservation (refused in a window, else last_dispatch):
    a capture's grab(), reference(), a start's first answers and their retries, android.steer's own grab() calls."""

    def setUp(self):
        super().setUp()
        from android import device
        self.state = device.DeviceInputState(None)
        patcher = patch.object(device, "_DEVICE_INPUT", self.state)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_every_request_is_gated_and_noted_and_a_refusal_is_no_failure(self):
        self.started_and_calibrated()
        request, locked = self.channel._conn.request, []
        self.channel._conn.request = lambda *a, **k: locked.append(self.state._dispatch_lock.locked()) or request(*a, **k)
        self.state.last_dispatch, before = float("-inf"), real_time.monotonic()  # not "greater than the last note":
        self.assertIsNotNone(self.channel.grab())  # a coarse clock (Windows) reads the same instant again
        self.assertGreaterEqual(self.state.last_dispatch, before)  # the grab's request noted as the latest dispatch
        self.assertEqual(locked, [True])  # the GET submitted inside its reservation
        self.assertFalse(self.state._dispatch_lock.locked())  # and released before the answer is read
        requests, stats = self.server.requests, dict(self.channel.stats)
        self.state.begin_quiet(30)
        self.assertIsNone(self.channel.grab())
        self.channel.referee_due = True
        self.channel.reference(self.server.frame.copy())
        self.assertEqual(self.server.requests, requests)  # nothing reached the server
        self.assertTrue(self.channel.running)
        self.assertIsNone(self.channel.disabled)
        self.assertEqual(self.channel.stats["failed"], stats["failed"])
        self.state.quiet_until = 0.0
        self.channel.reference(self.server.frame.copy())
        self.assertIsNotNone(self.channel.grab())
        self.assertGreater(self.server.requests, requests)

    def test_a_start_inside_a_window_sends_nothing(self):
        self.state.begin_quiet(30)
        self.assertFalse(self.channel.prepare())
        self.assertEqual((self.adb.commands, self.server.requests, self.channel.stats["starts"]), ([], 0, 0))
        self.state.quiet_until = 0.0
        self.assertTrue(self.channel.prepare())

    def test_a_window_opening_during_a_start_or_between_its_retries_undoes_it(self):
        """The window opens right after the forward (before the first answer is fetched), or after a first answer
        failed (the retry): no further request goes out, the server is stopped again, nothing counted as a failure
        (no restart spent, nothing disabled, nothing logged); the next prepare() after the window starts it."""
        for when in ("forward", "retry"):
            with self.subTest(when=when):
                if when == "retry":
                    self.setUp()  # a fresh channel, device and window
                run, restarts = self.adb.run, self.channel.restarts_left

                def opening_run(*args, timeout=None):
                    answer = run(*args, timeout=timeout)
                    if when == "forward" and args[:2] == ("forward", "tcp:0"):
                        self.state.begin_quiet(30)
                    return answer

                def opening_sleep(_seconds):
                    self.server.status = 200
                    self.state.begin_quiet(30)
                self.adb.run, self.server.status = opening_run, 200 if when == "forward" else 500
                with patch.object(ff.time, "sleep", side_effect=opening_sleep):
                    self.assertFalse(self.channel.prepare())
                self.assertEqual(self.server.requests, 0 if when == "forward" else 1)
                self.assertFalse(self.channel.running)
                self.assertIsNone(self.channel.disabled)
                self.assertEqual(self.channel.restarts_left, restarts)
                self.assertEqual(self.logs, [])
                self.assertEqual([pid for pid, args in self.adb.processes.items() if ff.MARKER in args], [])
                self.adb.run, self.state.quiet_until = run, 0.0
                self.assertTrue(self.channel.prepare())

    def test_a_window_opened_while_a_request_waits_for_the_gate_refuses_it(self):
        """The reservation is atomic: a grab() that reaches the gate while the quiet state's leaf lock is held (here
        by the test, writing the window as begin_quiet does under it) waits; the window then refuses it. The input
        lock held meanwhile by another thread does not hold the request up (review round 2, finding 2)."""
        import threading
        self.started_and_calibrated()
        requests, results = self.server.requests, []
        with self.state._dispatch_lock:
            worker = threading.Thread(target=lambda: results.append(self.channel.grab()))
            worker.start()
            worker.join(0.3)
            self.assertTrue(worker.is_alive())  # waiting at the gate
            self.state.quiet_until = real_time.monotonic() + 30  # begin_quiet's write
        worker.join(5)
        self.assertEqual(results, [None])
        self.assertEqual(self.server.requests, requests)
        self.state.quiet_until, taken = 0.0, threading.Event()
        holder = threading.Thread(target=lambda: self.state.lock.acquire() and (taken.set(), real_time.sleep(1),
                                                                               self.state.lock.release()))
        holder.start()
        taken.wait(5)
        started = real_time.monotonic()
        self.assertIsNotNone(self.channel.grab())  # served while another thread holds the input lock
        self.assertLess(real_time.monotonic() - started, 0.8)
        holder.join(5)


class SwitchTests(unittest.TestCase):
    def test_runner_switches_only_when_given(self):
        sys.path.insert(0, str(ROOT / "scripts" / "android"))
        import runner
        controller = {"name": "nikki_android", "type": "Adb"}
        inherited = {runner.FAST_FRAMES_ENV: "1", runner.SHELL_PIPE_ENV: "1"}
        with patch.dict(os.environ, inherited):
            env = runner.agent_environment(controller, Path("/tmp/d"))
            self.assertNotIn(runner.FAST_FRAMES_ENV, env)
            self.assertNotIn(runner.SHELL_PIPE_ENV, env)
            env = runner.agent_environment(controller, Path("/tmp/d"), fast_frames="1", shell_pipe=True)
        self.assertEqual((env[runner.FAST_FRAMES_ENV], env[runner.SHELL_PIPE_ENV]), ("1", "1"))
        self.assertEqual(runner.FAST_FRAMES_ENV, ff.FAST_FRAMES_ENV)
        from android import shell_pipe
        self.assertEqual(runner.SHELL_PIPE_ENV, shell_pipe.SHELL_PIPE_ENV)
        args = runner.build_parser().parse_args(["run", "X", "--purpose", "p"])
        self.assertEqual((args.fast_frames, args.shell_pipe), (None, False))
        args = runner.build_parser().parse_args(["run", "X", "--purpose", "p", "--fast-frames", "--shell-pipe"])
        self.assertEqual((args.fast_frames, args.shell_pipe), ("1", True))

    def test_look_bench_refuses_bad_parameters(self):
        from android import look_bench
        logs = []
        rt = SimpleNamespace(log=logs.append, capture=Mock(), look_frame=Mock(), stopped=False)
        for options in ({"look_bench": 0}, {"look_bench": 500}, {"look_bench": 5, "look_pairs": 5},
                        {"look_bench": 5, "look_path": "tap"}, {"look_bench": "x"}):
            self.assertFalse(look_bench.run(rt, options))
        rt.capture.assert_not_called()
        rt.look_frame.assert_not_called()
        self.assertEqual(len(logs), 5)


if __name__ == "__main__":
    unittest.main()
