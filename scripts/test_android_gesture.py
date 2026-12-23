"""Android multi-contact gestures (android.gesture, AndroidRuntime.gesture) with a scripted controller:
python/python.exe -B scripts/test_android_gesture.py.

Runs on any OS: no emulator, adb or MaaFramework controller. Time runs on a fake clock, so a 1.5 s gesture takes no
real time. Ported from the old stack's scripts/test_android_gesture.py (step P2); its desktop checks (the gesture API
refused on the Windows and native-Mac backends) are gone with those backends' branches.

The scripted controller runs posted jobs in order, as MaaFramework's does, and its device model sees a call's event
only once that job completed: a new injected UP (ACTION_UP) appears only when the last held contact is lifted, so a
gesture is confirmed by its own final lift and never by an earlier one.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
os.environ.setdefault("MAAFW_BINARY_PATH", str(ROOT / "maafw"))
# Whatever an Android test writes under the data root (logs/android/, logs/performance/) goes to a temporary
# directory, never into the checkout or the developer's own data directory.
os.environ["MAANIKKI_DATA_DIR"] = __import__("tempfile").mkdtemp(prefix="maanikki-android-tests-")

import numpy as np  # noqa: E402

import android  # noqa: E402
from android import device  # noqa: E402
from android import gesture as g  # noqa: E402
from android.runtime import FramePredatesInput  # noqa: E402
from android.target import TouchSnapshot, UnsupportedInput  # noqa: E402

ADB_CONTROLLER = {"name": "nikki_android", "type": "Adb", "display_short_side": 720}
BOOT_ID = "992f1bef-d353-4a1b-b401-b9867f884164"
SETTLED = TouchSnapshot("none", 900, 900, BOOT_ID)  # the reading kept with the decision's frame: nothing held
NEVER = float("inf")
LATER = 1e12  # a finite deadline far ahead (every input carries one), on both the real and the fake clock
OVERRAN = "unconfirmed: overran its time cap"


@contextmanager
def android_run():
    env = {k: v for k, v in os.environ.items() if k not in ("PI_CONTROLLER", "MAANIKKI_MACOS_EXTRA_TASKS")}
    env["PI_CONTROLLER"] = json.dumps(ADB_CONTROLLER)
    with patch.dict(os.environ, env, clear=True), patch("android.runtime.active_session", return_value=None):
        yield


def injected_owner_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(close=lambda: None)


def stop_requested(state):
    state.stop_request().parent.mkdir(parents=True, exist_ok=True)
    state.stop_request().write_text("stop")


# The first controller call after the joystick's down and its ramp (the jump tap's down, a float's first press, or
# the final up of a plain step).
J = g.RAMP_MOVES + 1


class Clock:
    """Fake time for android.gesture: sleep advances it; ``at`` runs a hook once the clock reaches a time."""

    def __init__(self):
        self.now, self.hooks = 0.0, []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        for hook in list(self.hooks):
            if self.now >= hook[0] - 1e-9:
                self.hooks.remove(hook)
                hook[1]()

    def at(self, when, action):
        self.hooks.append((when, action))


class Status:
    """maa.define.Status as the gesture code reads it."""

    def __init__(self, name):
        self.name = name

    done = property(lambda self: self.name in ("succeeded", "failed"))
    succeeded = property(lambda self: self.name == "succeeded")
    failed = property(lambda self: self.name == "failed")
    pending = property(lambda self: self.name == "pending")
    running = property(lambda self: self.name == "running")


class Job:
    """A controller job on the fake clock. ``status`` is a round trip to the controller (ScriptedController.status:
    IPC latency, stalls, errors); job id 0 is MaaFramework's invalid id (a rejected post). A gesture never waits on
    a job blocking, so ``wait`` fails the test."""

    def __init__(self, controller, job_id, start=0.0, done_at=0.0, ok=True):
        self.controller, self.job_id, self.start, self.done_at, self.ok = controller, job_id, start, done_at, ok
        self.cleared = self.stopped_running = False

    @property
    def status(self):
        return self.controller.status(self)

    @property
    def done(self):
        return self.status.done

    @property
    def succeeded(self):
        return self.status.succeeded

    def wait(self):
        raise AssertionError("a gesture must not block on a controller job")


class ScriptedController:
    """MaaFramework's controller as far as the gesture relies on it (v5.16.1 ControllerAgent and AsyncRunner).

    Jobs run one at a time in the order posted: job i starts when posted or when the previous one is done and takes
    ``delay[i]`` (NEVER: wedged); ``block[i]`` blocks inside call i itself (the clock runs, hooks fire);
    ``raise_at[i]`` raises from call i; ``fail(kind, args)`` makes a job report failure; ``reject(kind, args)``
    returns the invalid id 0 (never queued). A status read takes ``status_latency`` (IPC), plus ``status_stall``
    once, and raises when ``status_raise(job)``. ``post_stop`` (Tasker::post_stop) drops every job that has not
    started (status invalid, never delivered); the running one completes (its status reads invalid meanwhile), and
    while it runs a new post is rejected (id 0). The device sees a job's event ``lag`` after the job completed
    (MaaTouch still has to handle it), in order; ``drop(kind, args)`` hides it (MaaTouch gone)."""

    def __init__(self, clock, state):
        self.clock, self.state, self.calls, self.jobs, self.screencaps, self.events = clock, state, [], [], [], []
        self.raise_at, self.block, self.delay, self.tap_delays = {}, {}, {}, []
        self.fail = self.drop = self.reject = lambda kind, args: False
        self.status_raise = lambda job: False
        self.status_latency, self.status_stall, self.lag = 0.001, 0.0, 0.01
        self.busy_until, self.next_id, self.need_to_stop = 0.0, 1, False
        self.lock = threading.Lock()

    def _job(self, kind, args):
        index = len(self.calls)
        log = self.state.root / "logs" / "android-input.jsonl"
        last = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])["outcome"] if log.exists() else None
        self.calls.append((round(self.clock.now, 3), kind, args, self.state.marker().is_file(), last))
        self.events.append(("post", kind, args[-1], self.clock.now))
        if index in self.block:
            self.clock.sleep(self.block.pop(index))
        if index in self.raise_at:
            raise self.raise_at.pop(index)
        if self.need_to_stop:
            if self.clock.now < self.busy_until:
                return Job(self, 0)  # ControllerAgent::check_stop: "stopping, ignore new post"
            self.need_to_stop = False
        if self.reject(kind, args):
            return Job(self, 0)
        start = max(self.clock.now, self.busy_until)
        done_at = self.busy_until = start + self.delay.pop(index, 0.0)
        job = Job(self, self.next_id, start, done_at, not self.fail(kind, args))
        self.next_id += 1
        with self.lock:
            self.jobs.append((kind, args, job, self.drop(kind, args), done_at + self.lag))
        return job

    def status(self, job):
        self.events.append(("status", job.job_id, self.clock.now))
        stall, self.status_stall = self.status_stall, 0.0
        self.clock.sleep(self.status_latency + stall)
        if self.status_raise(job):
            raise RuntimeError("status RPC failed")
        now = self.clock.now
        if job.job_id == 0 or job.cleared:
            return Status("invalid")
        if now < job.start:
            return Status("pending")
        if now < job.done_at:
            return Status("invalid" if job.stopped_running else "running")
        return Status("succeeded" if job.ok else "failed")

    def post_stop(self):
        now, self.need_to_stop, running = self.clock.now, True, []
        for _kind, _args, job, _dropped, _deliver in self.jobs:
            if job.start > now:
                job.cleared = True
            elif job.done_at > now:
                job.stopped_running = True
                running.append(job.done_at)
        self.busy_until = max(running, default=now)

    def post_touch_down(self, x, y, contact, pressure):
        return self._job("down", (x, y, contact))

    def post_touch_move(self, x, y, contact, pressure):
        return self._job("move", (x, y, contact))

    def post_touch_up(self, contact):
        return self._job("up", (contact,))

    def tap(self, *_args, **_kwargs):
        """run_action_direct for a tap or swipe: one contact down and up, delivered after ``tap_delays.pop(0)``."""
        deliver = self.clock.now + (self.tap_delays.pop(0) if self.tap_delays else 0.0)
        with self.lock:
            for kind, args in (("down", (640, 360, 0)), ("up", (0,))):
                self.jobs.append((kind, args, Job(self, -1, self.clock.now, self.clock.now), False, deliver))
        return SimpleNamespace(success=True)

    def held(self):
        return self.device()[0]

    def device(self):
        """(contacts held, latest event time, latest injected ACTION_UP time) from the events delivered so far."""
        held, latest, action_up = set(), 900, 900
        with self.lock:
            jobs = list(self.jobs)
        for position, (kind, args, job, dropped, deliver_at) in enumerate(jobs):
            if job.cleared:
                continue
            if deliver_at > self.clock.now + 1e-9:
                break  # MaaTouch handles them in order
            if dropped or not job.ok:
                continue
            when, contact = 1000 + 10 * position, args[-1]
            if kind == "down" and contact not in held:
                held.add(contact)
            elif kind == "move" and contact in held:
                pass
            elif kind == "up" and contact in held:
                held.discard(contact)
                if not held:
                    action_up = when  # ACTION_UP: the last contact left; with another still down, POINTER_UP
            else:
                continue
            latest = when
        return held, latest, action_up

    def snapshot(self):
        held, latest, action_up = self.device()
        return TouchSnapshot("injected" if held else "none", latest, action_up, BOOT_ID)

    def post_screencap(self):
        self.screencaps.append((len(self.calls), set(self.held()), self.state.marker().is_file()))
        image = np.zeros((720, 1280, 3), np.uint8)
        return SimpleNamespace(wait=lambda: None, succeeded=True, get=lambda: image)

    def touches(self):
        return [(kind, args) for _t, kind, args, _m, _l in self.calls]


class GestureTestCase(unittest.TestCase):
    """Fresh process-wide Android input state per test, and a Runtime wired to a scripted controller and device."""

    def setUp(self):
        import android.runtime  # noqa: F401  (patched by name below)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data_root = Path(tmp.name)
        try:
            import fcntl  # noqa: F401
        except ImportError:  # Windows CI: ownership is injected; the real lock is tested on macOS
            owner = patch.object(device, "take_owner_lock", side_effect=injected_owner_lock)
            owner.start()
            self.addCleanup(owner.stop)
        self.state = state = device.DeviceInputState(self.data_root)
        self.addCleanup(lambda: state._owner.close() if state._owner is not None else None)
        patcher = patch.object(device, "_DEVICE_INPUT", state)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.clock = Clock()
        clock = patch.object(g, "time", self.clock)
        clock.start()
        self.addCleanup(clock.stop)
        sleep = patch("android.runtime.wall_time.sleep")  # between a tap's lift reads
        sleep.start()
        self.addCleanup(sleep.stop)
        self.controller = ScriptedController(self.clock, self.state)
        self.reads, self.read_timeouts, self.read_latency = [], [], 0.02
        self.frame = np.zeros((720, 1280, 3), np.uint8)
        self.state.mark(self.frame, 0, SETTLED)  # the decision's frame, captured with device focus confirmed

    def runtime(self, readings=None):
        from android.runtime import AndroidRuntime as Runtime
        rt = Runtime.__new__(Runtime)
        rt.context = SimpleNamespace(run_action=Mock(), run_action_direct=Mock(side_effect=self.controller.tap),
                                     tasker=SimpleNamespace(stopping=False,
                                                            post_stop=Mock(side_effect=self.controller.post_stop)))
        rt.check_focus, rt.ensure_frame, rt.invalidate_frame = Mock(), Mock(return_value=True), Mock()
        rt._evidence = SimpleNamespace(observe=Mock(), remember_frame=Mock())
        rt.navigation_halted, rt._focus_generation = False, 0
        rt._active_inputs = Mock(return_value=None)
        rt.pause = Mock(return_value=True)
        rt.controller = self.controller
        snapshots = iter(readings) if readings is not None else None

        def touch_snapshot(timeout_s=None):
            self.reads.append(len(self.controller.calls))  # how many touch calls had been made by this read
            self.read_timeouts.append(timeout_s)
            if timeout_s is not None:  # a gesture's confirmation: a shell read on the gesture clock, capped
                self.clock.sleep(min(self.read_latency, timeout_s))
            return next(snapshots) if snapshots is not None else self.controller.snapshot()
        rt._device_target = SimpleNamespace(foreground=Mock(return_value=True), exists=Mock(return_value=True),
                                            serial="127.0.0.1:5555", touch_snapshot=Mock(side_effect=touch_snapshot))
        # Runtime._capture on the Android backend
        rt._device_focus_ready = Mock(return_value=True)
        rt.observation_generation = Mock(return_value=0)
        rt.validate_frame = Mock()
        return rt

    def fresh_frame(self):
        """A frame captured now (focus confirmed, the latest capture), with the device's reading taken right before
        it."""
        frame = np.zeros((720, 1280, 3), np.uint8)
        self.state.mark(frame, 0, self.controller.snapshot())
        return frame

    def log(self):
        path = self.data_root / "logs" / "android-input.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def outcomes(self):
        return [(entry["action"], entry["outcome"]) for entry in self.log()]

    def assert_nothing_sent(self, calls=0, outcomes=()):
        self.assertEqual(len(self.controller.calls), calls)
        self.assertFalse(self.state.marker().exists())
        self.assertFalse(self.state.halted)
        self.assertEqual(self.outcomes(), list(outcomes))

    def assert_halted_with_marker(self, outcome):
        self.assertTrue(self.state.halted)
        self.assertTrue(self.state.marker().exists())  # left for the runner to read the device
        self.assertEqual(self.outcomes()[-1], ("Gesture", outcome))


class CapTests(GestureTestCase):
    def test_a_gesture_over_its_cap_is_refused_before_anything_is_reserved_or_sent(self):
        rt = self.runtime()
        over = [g.joystick(270, 1, 1.51), g.joystick(270, 1, 1.6, jump_at_s=1.0),
                g.Gesture("joystick", (g.Step(0, "down", 0, (212, 572)), g.Step(1.6, "up", 0))),
                g.bell_press((616, 612), 4.51),
                # the bell's exception is one contact pressed in place: a moving script under its name is refused
                g.Gesture(g.BELL_PRESS, (g.Step(0, "down", 0, (616, 612)), g.Step(.5, "move", 0, (620, 612)),
                                         g.Step(2, "up", 0)))]
        for gesture in over:
            with self.subTest(gesture=gesture.log_fields()), android_run(), self.assertRaises(UnsupportedInput):
                rt.gesture(gesture, source_frame=self.frame, not_after=LATER)
        with self.assertRaises(UnsupportedInput):
            g.joystick(270, 1, 1.0, jump_at_s=0.95)  # the jump tap must end before the joystick lifts
        self.assert_nothing_sent()
        rt._evidence.observe.assert_not_called()

    def test_malformed_scripts_are_refused(self):
        down, up = g.Step(0, "down", 0, (212, 572)), g.Step(1, "up", 0)
        for steps in ((down,), (down, g.Step(1, "up", 1)), (down, g.Step(.5, "down", 0, (1, 1)), up),
                      (down, g.Step(.5, "down", 2, (1, 1)), g.Step(.6, "up", 2), up),
                      (down, g.Step(.5, "down", True, (1, 1)), g.Step(.6, "up", True), up),
                      (g.Step(0, "down", 0, (1280, 10)), up), (g.Step(0, "down", 0, (10.0, 10)), up),
                      (g.Step(.1, "down", 0, (1, 1)), up), (down, g.Step(.5, "move", 0, (1, 1)), g.Step(.4, "up", 0)),
                      (down, g.Step(float("nan"), "up", 0)), (down, g.Step(0, "up", 0)),
                      (down, g.Step(.5, "down", 1, (1, 1)), up),  # contact 1 never lifted
                      (down, g.Step(1, "tap", 0, (1, 1)), up)):
            with self.subTest(steps=steps), self.assertRaises(UnsupportedInput):
                g.check_gesture(g.Gesture("joystick", steps))
        for bad in (dict(magnitude=0), dict(magnitude=1.2), dict(duration_s=0.04), dict(angle_deg=float("inf"))):
            with self.subTest(bad=bad), self.assertRaises(UnsupportedInput):
                g.joystick(**{"angle_deg": 0, "magnitude": 1, "duration_s": 1, **bad})

    def test_only_the_joystick_hold_with_one_enclosed_jump_and_the_bell_press_are_accepted(self):
        # Review finding 2: one reservation held two independent taps, and the first tap's lift confirmed both.
        rt = self.runtime()
        d0, u0 = g.Step(0, "down", 0, (212, 572)), g.Step(1.0, "up", 0)

        def d1(at):
            return g.Step(at, "down", 1, (965, 537))

        def u1(at):
            return g.Step(at, "up", 1)
        refused = {
            "two sequential taps": ("joystick", (d0, g.Step(.2, "up", 0), d1(.5), u1(.6))),
            "contact 1 outlives contact 0": ("joystick", (d0, d1(.3), g.Step(.5, "up", 0), u1(.8))),
            "contact 1 lifted with contact 0": ("joystick", (d0, d1(.3), u1(1.0), u0)),
            "contact 1 down with contact 0": ("joystick", (d0, d1(0), u1(.5), u0)),
            "contact 1 first": ("joystick", (d1(0), g.Step(.1, "down", 0, (212, 572)), u1(.5), u0)),
            "two jumps": ("joystick", (d0, d1(.2), u1(.3), d1(.5), u1(.6), u0)),
            "contact 1 moves": ("joystick", (d0, d1(.2), g.Step(.3, "move", 1, (970, 537)), u1(.4), u0)),
            "contact 0 pressed twice": ("joystick", (d0, g.Step(.3, "up", 0), g.Step(.4, "down", 0, (212, 572)), u0)),
            "bell on contact 1": (g.BELL_PRESS, (g.Step(0, "down", 1, (616, 612)), g.Step(2, "up", 1))),
            "unknown shape": ("swipe", (d0, g.Step(.3, "move", 0, (300, 572)), u0)),
        }
        for name, (kind, steps) in refused.items():
            with self.subTest(name=name), android_run(), self.assertRaises(UnsupportedInput):
                rt.gesture(g.Gesture(kind, steps), source_frame=self.frame, not_after=LATER)
        self.assert_nothing_sent()  # refused before the reservation, the intent log or any call
        g.check_gesture(g.joystick(270, 1, 1.0, jump_at_s=.5))
        g.check_gesture(g.joystick(270, 1, 1.0))
        g.check_gesture(g.bell_press((616, 612), 4))

    def test_the_caps_themselves_are_allowed(self):
        rt = self.runtime()
        with android_run():
            self.assertTrue(rt.gesture(g.joystick(270, 1, 1.5), source_frame=self.frame, not_after=LATER))
            self.assertTrue(rt.gesture(g.bell_press((616, 612), 4.5), source_frame=self.fresh_frame(), not_after=LATER))
        times = [t for t, kind, args, _m, _l in self.controller.calls if args[-1] == 0 and kind != "move"]
        self.assertEqual([round(up - down, 3) for down, up in zip(times[::2], times[1::2])], [1.5, 4.5])
        self.assertEqual((g.GESTURE_MAX_S, g.BELL_PRESS_MAX_S), (1.5, 4.5))
        self.assertEqual(self.outcomes(), [("Gesture", "sending"), ("Gesture", "confirmed")] * 2)


@patch.object(g, "REASSERT", False)  # these address the calls by index (J): the plain hold
class JoystickTests(GestureTestCase):
    def test_the_joystick_script_follows_the_layout(self):
        rt = self.runtime()
        with android_run():
            self.assertTrue(g.joystick_step(rt, self.frame, 270, 1, 0.6, jump_at_s=0.3, not_after=LATER))
        timed = [(t, kind, args) for t, kind, args, _m, _l in self.controller.calls]
        self.assertEqual(timed[0], (0.0, "down", (212, 572, 0)))
        self.assertEqual([args[1] for _t, kind, args in timed if kind == "move"],
                         [563, 554, 545, 536, 526, 517, 508, 499])  # pushed up to the ring (radius 73)
        self.assertEqual(timed[J:], [(0.3, "down", (965, 537, 1)), (0.38, "up", (1,)), (0.6, "up", (0,))])
        self.assertEqual(g.joystick(0, .5, 1).steps[-2].point, (248, 572))
        custom = g.joystick(180, 1, 1, layout=g.Layout(joystick=(300, 500), ring=50, jump=(900, 500)))
        self.assertEqual((custom.steps[0].point, custom.steps[-2].point), ((300, 500), (250, 500)))
        self.assertEqual(g.DEFAULT_LAYOUT, g.Layout((212, 572), 73, (965, 537)))

    def test_the_ramp_is_s_eight_even_moves_15_ms_apart_inside_the_hold(self):
        # the orchestrator's decision of 12-07 18:4x (walking lead 38's cells): S, 8 moves 15 ms apart to full
        # deflection, for walking and floating; the ramp's time comes out of the hold, so the caps stay as they are
        self.assertEqual((g.RAMP_MOVES, g.RAMP_STEP_S), (8, 0.015))
        for gesture in (g.joystick(0, 1, 1.0), g.joystick(0, 1, 1.0, jump_at_s=.35), g.float_joystick(0, 1, 3.0, 3)):
            moves = [s for s in gesture.steps if s.kind == "move"]
            with self.subTest(gesture=gesture.name):
                self.assertEqual([round(s.at, 3) for s in moves], [.015 * k for k in range(1, 9)])
                self.assertEqual([s.point for s in moves], [(212 + round(73 * k / 8), 572) for k in range(1, 9)])
                self.assertEqual(gesture.steps[0], g.Step(0.0, "down", 0, (212, 572)))
                self.assertEqual([s.kind for s in gesture.steps[:9]], ["down"] + ["move"] * 8)
        # first contact to last lift is the duration asked for: the step's cap and the float's are what they were
        self.assertEqual(g.joystick(0, 1, 1.5).duration, 1.5)
        g.check_gesture(g.joystick(0, 1, g.GESTURE_MAX_S))
        g.check_gesture(g.float_joystick(0, 1, g.FLOAT_MAX_S, 3))
        with self.assertRaises(UnsupportedInput):
            g.check_gesture(g.joystick(0, 1, g.GESTURE_MAX_S + .01))
        with self.assertRaises(UnsupportedInput):
            g.check_gesture(g.float_joystick(0, 1, g.FLOAT_MAX_S + .01, 3))
        from android import move
        self.assertEqual(move.MAX_STEP_S, 1.3)  # the longest step's whole gesture, ramp included
        self.assertEqual(g.joystick(0, 1, move.MAX_STEP_S).duration, move.MAX_STEP_S)
        self.assertEqual(g.joystick(0, 1, move.MIN_STEP_S).steps[-1].at, move.MIN_STEP_S)
        self.assertLessEqual(move.FLOAT_MAX_HOLD_S + move.HOLD_MARGIN_S, g.FLOAT_MAX_S)
        # the float's first press and the single hop come after the ramp
        self.assertGreaterEqual(g.FLOAT_AT_S, g.RAMP_MOVES * g.RAMP_STEP_S)
        self.assertGreaterEqual(move.JUMP_AT_S, g.RAMP_MOVES * g.RAMP_STEP_S)
        with self.assertRaisesRegex(UnsupportedInput, "推完摇杆之后"):
            g.float_joystick(0, 1, 1.5, 3, start_at_s=.11)
        g.check_gesture(g.float_joystick(0, 1, 1.5, 3, start_at_s=.12))

    def test_the_dev_over_travel_ends_the_ramp_beyond_the_ring(self):
        # experiment O (walking lead 39): the same S ramp to reach x the radius; product callers keep reach 1
        over = g.joystick(270, 1, 1.0, reach=1.8)
        moves = [s for s in over.steps if s.kind == "move"]
        self.assertEqual(moves[-1].point, (212, 572 - round(1.8 * 73)))
        self.assertEqual([s.point[1] for s in moves], [round(572 - 1.8 * 73 * k / 8) for k in range(1, 9)])
        self.assertEqual([round(s.at, 3) for s in moves], [.015 * k for k in range(1, 9)])
        self.assertEqual(g.joystick(270, 1, 1.0).steps, g.joystick(270, 1, 1.0, reach=1.0).steps)
        flight = g.float_joystick(270, 1, 2.0, 3, reach=1.8)
        self.assertEqual([s for s in flight.steps if s.kind == "move"], moves)
        g.check_gesture(flight)
        for reach in (0.9, 2.1, float("nan")):
            with self.subTest(reach=reach), self.assertRaises(UnsupportedInput):
                g.joystick(270, 1, 1.0, reach=reach)
        g.check_gesture(g.joystick(90, 1, 1.0, reach=2.0))  # 146 px down from y 572: y 718, still on the frame
        with self.assertRaises(UnsupportedInput):  # a point off the frame is refused as ever
            g.check_gesture(g.joystick(90, 1, 1.0, g.Layout(joystick=(212, 650)), reach=2.0))

    def test_camera_drag_is_a_contact_0_gesture_capped_and_needs_a_frame(self):
        # walking lead 41 (device 12-07 23:47): the drag goes through Runtime.gesture, as the joystick does
        rt = self.runtime()
        rt.action = Mock(side_effect=AssertionError("never the swipe path"))
        with android_run():
            self.assertTrue(g.camera_drag(rt, self.frame, (640, 300), (840, 300), 0.4, not_after=LATER))
        touches = self.controller.touches()
        self.assertEqual(touches[0][0], "down")
        self.assertEqual(touches[-1], ("up", (0,)))
        self.assertTrue(all(kind == "move" for kind, _a in touches[1:-1]) and len(touches) == g.CAMERA_MOVES + 2)
        self.assertEqual(self.outcomes(), [("Gesture", "sending"), ("Gesture", "confirmed")])
        for frame, duration in ((self.frame, 1.6), (None, 0.4)):  # review finding 6: no source frame
            with self.subTest(frame=frame is not None, duration=duration), android_run(), \
                    self.assertRaises(UnsupportedInput):
                g.camera_drag(rt, frame, (640, 300), (840, 300), duration, not_after=LATER)
        swipe = g.camera_swipe((640, 300), (840, 300), 0.4, 0.3)
        g.check_gesture(swipe)
        self.assertEqual((swipe.steps[0].point, swipe.steps[-2].point, swipe.steps[-1].at), ((640, 300), (840, 300), 0.7))
        bad = g.Gesture(g.CAMERA, swipe.steps[:2] + (g.Step(0.1, "down", 1, (900, 500)), g.Step(0.2, "up", 1))
                        + swipe.steps[2:])
        with self.assertRaises(UnsupportedInput):  # contact 1 never joins a camera drag
            g.check_gesture(bad)

    def test_camera_drag_end_hold_within_the_cap(self):
        rt = self.runtime()
        with android_run():
            self.assertTrue(g.camera_drag(rt, self.frame, (420, 230), (900, 230), 0.4, not_after=LATER, end_hold_s=0.3))
        times = [t for t, kind, _a, _m, _l in self.controller.calls]
        self.assertAlmostEqual(times[-1] - times[-2], 0.3, delta=0.05)  # held still at the end before the lift
        for hold in (-0.1, 1.2, float("nan")):
            with self.subTest(hold=hold), android_run(), self.assertRaises(UnsupportedInput):
                g.camera_drag(rt, self.frame, (420, 230), (900, 230), 0.4, not_after=LATER, end_hold_s=hold)

    def test_a_second_gesture_or_any_input_from_the_frame_before_a_gesture_is_refused(self):
        rt = self.runtime()
        with android_run():
            self.assertTrue(g.joystick_step(rt, self.frame, 270, 1, .5, not_after=LATER))
            calls, log = len(self.controller.calls), self.outcomes()
            for name, send in (("gesture", lambda: rt.gesture(g.bell_press((616, 612), 1), source_frame=self.frame, not_after=LATER)),
                               ("tap", lambda: rt.action("Click", target=[640, 360], source_frame=self.frame, _not_after=LATER)),
                               ("swipe", lambda: rt.action("Swipe", begin=[640, 300], end=[840, 300], duration=200,
                                                           source_frame=self.frame, _not_after=LATER))):
                with self.subTest(name=name), self.assertRaises(FramePredatesInput):  # decide again
                    send()
            self.assert_nothing_sent(calls, log)
            rt.context.run_action_direct.assert_not_called()
            # A frame captured after the gesture was confirmed authorises the next input.
            self.assertTrue(rt.action("Click", target=[640, 360], source_frame=self.fresh_frame(), _not_after=LATER))
            self.assertTrue(rt.gesture(g.bell_press((616, 612), 1), source_frame=self.fresh_frame(), not_after=LATER))
        self.assertEqual(self.outcomes()[-2:], [("Gesture", "sending"), ("Gesture", "confirmed")])

    def test_a_gesture_needs_a_frame_captured_after_the_last_tap(self):
        rt = self.runtime()
        with android_run():
            self.assertTrue(rt.action("Click", target=[640, 360], source_frame=self.frame, _not_after=LATER))
            log = self.outcomes()
            with self.assertRaises(FramePredatesInput):
                g.joystick_step(rt, self.frame, 270, 1, .5, not_after=LATER)
            self.assert_nothing_sent(0, log)
            with self.assertRaises(FramePredatesInput):  # a tap too now (one input per deciding frame)
                rt.action("Click", target=[640, 360], source_frame=self.frame, _not_after=LATER)
            self.assert_nothing_sent(0, log)

    def test_an_earlier_lift_cannot_confirm_the_next_gesture(self):
        rt = self.runtime()
        with android_run():
            self.assertTrue(g.joystick_step(rt, self.frame, 270, 1, .5, not_after=LATER))
            frame = self.fresh_frame()  # its baseline is the first gesture's own UP
            self.controller.drop = lambda kind, args: True  # the second gesture never reaches the device
            with self.assertRaises(device.InputUnconfirmed):
                g.joystick_step(rt, frame, 0, 1, .5, not_after=LATER)
        self.assert_halted_with_marker("unconfirmed: device reports no new lift")


class SteeredHoldTests(GestureTestCase):
    """AndroidRuntime.steered / gesture.perform_steered (risk 805): only gesture.py posts; the moves come from the
    drive callback; the lift on every exit, confirmed by the device."""

    def kinds(self):
        return [(kind, args) for _t, kind, args, _m, _l in self.controller.calls]

    def test_the_hold_posts_down_moves_and_one_lift_confirmed(self):
        rt = self.runtime()

        def drive(move):
            return [move((212, 540)), move((240, 520)), move((250, 510))]
        with android_run():
            sent, value = rt.steered(drive, source_frame=self.frame, not_after=LATER, fields={"gesture": "steer"})
        self.assertTrue(sent)
        self.assertEqual(value, [True, True, True])
        self.assertEqual(self.kinds(), [("down", (212, 572, 0)), ("move", (212, 540, 0)), ("move", (240, 520, 0)),
                                        ("move", (250, 510, 0)), ("up", (0,))])

    def test_an_exception_inside_the_steering_callback_lifts_the_finger(self):
        rt = self.runtime()

        def drive(move):
            move((212, 540))
            raise RuntimeError("a fault in the decision")
        with android_run():
            with self.assertRaises(device.InputUnconfirmed):  # as any exception inside a gesture: input halted
                rt.steered(drive, source_frame=self.frame, not_after=LATER, fields={"gesture": "steer"})
        self.assertEqual(self.kinds(), [("down", (212, 572, 0)), ("move", (212, 540, 0)), ("up", (0,))])
        self.assert_halted_with_marker("raised RuntimeError")

    def test_a_point_off_the_joystick_is_refused_and_ends_the_hold(self):
        rt = self.runtime()
        answers = []

        def drive(move):
            answers.extend([move((965, 537)), move((212, 540))])  # the jump button: never a steered point
            return answers
        with android_run():
            try:
                rt.steered(drive, source_frame=self.frame, not_after=LATER, fields={"gesture": "steer"})
            except Exception:  # noqa: BLE001 - a failed hold is unconfirmed: the runtime raises
                pass
        self.assertEqual(answers, [False, False])
        self.assertEqual(self.kinds(), [("down", (212, 572, 0)), ("up", (0,))])

    def hold(self, points):
        rt = self.runtime()
        answers = []

        def drive(move):
            answers.extend(move(point) for point in points)
            return answers
        with android_run():
            try:
                rt.steered(drive, source_frame=self.frame, not_after=LATER, fields={"gesture": "steer"})
            except Exception:  # noqa: BLE001 - a refused move leaves the hold unconfirmed: the runtime raises
                pass
        return answers

    def test_after_the_ring_no_move_comes_back_toward_the_down_point(self):  # risk 810
        answers = self.hold([(212, 540), (212, 499), (285, 572), (240, 520), (212, 499)])
        self.assertEqual(answers, [True, True, True, False, False])
        self.assertEqual(self.kinds(), [("down", (212, 572, 0)), ("move", (212, 540, 0)), ("move", (212, 499, 0)),
                                        ("move", (285, 572, 0)), ("up", (0,))])

    def test_the_opening_ramp_only_goes_outward(self):  # risk 810
        answers = self.hold([(212, 530), (212, 545)])
        self.assertEqual(answers, [True, False])
        self.assertEqual(self.kinds(), [("down", (212, 572, 0)), ("move", (212, 530, 0)), ("up", (0,))])

    def test_the_ring_rule_is_needed(self):  # the mutation: without the rule both tests above fail
        for name in ("test_after_the_ring_no_move_comes_back_toward_the_down_point",
                     "test_the_opening_ramp_only_goes_outward"):
            with patch.object(g, "_steer_keeps_the_ring", lambda point, ring, layout: True):
                result = unittest.TestResult()
                SteeredHoldTests(name).run(result)
            self.assertFalse(result.wasSuccessful(), name)

    def test_past_the_hold_bound_a_move_overruns(self):
        rt = self.runtime()
        answers = []

        def drive(move):
            self.clock.sleep(g.STEER_MAX_S + 0.1)
            answers.append(move((212, 540)))
            return answers
        with android_run():
            try:
                rt.steered(drive, source_frame=self.frame, not_after=LATER, fields={"gesture": "steer"})
            except Exception:  # noqa: BLE001 - an overrun is unconfirmed
                pass
        self.assertEqual(answers, [None])
        self.assertNotIn("move", [k for k, _a in self.kinds()])
        self.assertEqual(self.kinds()[-1], ("up", (0,)))

    def test_a_fast_frame_or_an_expired_frame_sends_nothing(self):
        from android.fast_frames import mark_fast
        rt = self.runtime()
        fast = mark_fast(np.zeros((720, 1280, 3), np.uint8))
        with android_run():
            with self.assertRaises(UnsupportedInput):
                rt.steered(lambda move: None, source_frame=fast, not_after=LATER, fields={})
            sent, _ = g.perform_steered(self.controller, lambda move: None, lambda: False, not_after=-1.0)
        self.assertEqual(sent, g.EXPIRED)
        self.assertEqual(self.kinds(), [])


@patch.object(g, "REASSERT", False)  # these address the calls by index (J): the plain hold
class RuleTests(GestureTestCase):
    def test_the_marker_is_held_for_the_whole_gesture_and_cleared_after_the_device_confirms(self):
        rt = self.runtime()
        with android_run():
            self.assertTrue(g.joystick_step(rt, self.frame, 90, .8, 1.0, jump_at_s=.5, not_after=LATER))
        self.assertTrue(all(marker for _t, _k, _a, marker, _l in self.controller.calls))
        self.assertFalse(self.state.marker().exists())
        self.assertFalse(self.state.halted)
        # No device read and no capture between the first down and the last up; the lift is read only after every
        # call was made.
        self.assertEqual(self.reads, [len(self.controller.calls)])
        self.assertEqual(self.controller.screencaps, [])

    def test_the_intent_is_logged_before_the_first_down_with_the_script(self):
        rt = self.runtime()
        with android_run():
            self.assertTrue(g.joystick_step(rt, self.frame, 0, 1, .5, not_after=LATER))
        self.assertEqual(self.controller.calls[0][4], "sending")
        self.assertEqual(self.outcomes(), [("Gesture", "sending"), ("Gesture", "confirmed")])
        entry = self.log()[0]
        self.assertEqual((entry["gesture"], entry["duration"]), ("joystick", 500))
        self.assertEqual(entry["steps"][0], [0, "down", 0, 212, 572])
        self.assertEqual(entry["steps"][-1], [500, "up", 0])
        rt._evidence.observe.assert_called_once()

    def test_an_exception_mid_gesture_lifts_every_contact_and_halts(self):
        cases = (
            ("second move raises", {2: RuntimeError("pipe broke")}, None, [("up", (0,))], "raised RuntimeError"),
            ("jump down raises", {J: RuntimeError("pipe broke")}, None, [("up", (1,)), ("up", (0,))],
             "raised RuntimeError"),
            ("interrupted in the hold", {}, KeyboardInterrupt, [("up", (0,))], "raised KeyboardInterrupt"))
        for name, raise_at, interrupt, lifts, outcome in cases:
            with self.subTest(name=name):
                self.setUp()
                rt = self.runtime()
                self.controller.raise_at = dict(raise_at)
                if interrupt:
                    self.clock.at(.3, lambda: (_ for _ in ()).throw(interrupt()))
                with android_run(), self.assertRaises(interrupt or device.InputUnconfirmed):
                    g.joystick_step(rt, self.frame, 270, 1, 1.0, jump_at_s=.4, not_after=LATER)
                failed_at = min(raise_at) if raise_at else len(self.controller.calls) - len(lifts)
                self.assertEqual(self.controller.touches()[failed_at + (1 if raise_at else 0):], lifts)
                self.assert_halted_with_marker(outcome)
                rt.context.tasker.post_stop.assert_called()

    def test_a_failed_call_lifts_and_halts(self):
        rt = self.runtime()
        self.controller.fail = lambda kind, args: kind == "move"
        with android_run(), self.assertRaises(device.InputUnconfirmed):
            g.joystick_step(rt, self.frame, 270, 1, 1.0, not_after=LATER)
        self.assertEqual(self.controller.touches()[-1], ("up", (0,)))
        self.assertEqual(sum(1 for kind, _a in self.controller.touches() if kind == "move"), 1)
        self.assertEqual(self.reads, [])  # nothing to confirm: the gesture itself failed
        self.assert_halted_with_marker("unconfirmed")

    def test_an_overrun_sends_only_lifts_and_is_never_confirmed(self):
        # Review finding 3: a blocked call let the jump go out past the cap, a late final UP was confirmed, and a
        # stop seen during an overlong call masked the overrun.
        cases = {
            "first move's job late": (dict(delay={1: 1.65}), g.joystick(270, 1, 1.5, jump_at_s=1.0)),
            "first move blocks": (dict(block={1: 1.65}), g.joystick(270, 1, 1.5, jump_at_s=1.0)),
            "bell's final up late": (dict(delay={1: 2.0}), g.bell_press((616, 612), 4.5)),
            "bell's final up blocks": (dict(block={1: 0.5}), g.bell_press((616, 612), 4.5)),
            "stop during a blocking move": (dict(block={1: 2.0}, stop_at=.5), g.joystick(270, 1, 1.5)),
        }
        for name, (script, gesture) in cases.items():
            with self.subTest(name=name):
                self.setUp()
                rt = self.runtime()
                self.controller.delay = dict(script.get("delay", {}))
                self.controller.block = dict(script.get("block", {}))
                if "stop_at" in script:
                    self.clock.at(script["stop_at"], lambda: stop_requested(self.state))
                with android_run(), self.assertRaises(device.InputUnconfirmed):
                    rt.gesture(gesture, source_frame=self.frame, not_after=LATER)
                touches = self.controller.touches()
                self.assertNotIn(("down", (965, 537, 1)), touches)  # no jump past the cap
                late = [kind for t, kind, _a, _m, _l in self.controller.calls
                        if kind != "up" and t > g.cap_for(gesture)]
                self.assertEqual(late, [])
                self.assertEqual(touches[-1], ("up", (0,)))
                self.assertEqual(self.reads, [])
                self.assert_halted_with_marker(OVERRAN)

    def test_an_overrun_records_its_diagnosis_and_nothing_else_changes(self):
        # risk 516 (12-10: three walking steps overran 0.3-0.7 s after their send): each step's times, the step that
        # overran and where, the load and the last screencaps' timings, in the overrun's own record only
        rt = self.runtime()
        self.controller.delay = {1: 1.65}
        with android_run(), self.assertRaises(device.InputUnconfirmed):
            rt.gesture(g.joystick(270, 1, 1.5), source_frame=self.frame, not_after=LATER)
        self.assert_halted_with_marker(OVERRAN)
        record = self.log()[-1]
        diagnosis = record["diagnosis"]
        self.assertEqual(set(diagnosis), {"timings", "overran", "load1", "captures"})
        self.assertEqual((diagnosis["overran"]["step"], diagnosis["overran"]["kind"], diagnosis["overran"]["overran"]),
                         (1, "move", "complete"))
        self.assertEqual(diagnosis["timings"][0]["kind"], "down")
        self.assertIn("posted", diagnosis["timings"][0])
        self.assertIsInstance(diagnosis["captures"], list)
        self.assertNotIn("diagnosis", self.log()[-2])  # the intent ("sending") has none
        self.setUp()
        rt = self.runtime()
        with android_run():
            self.assertTrue(rt.gesture(g.joystick(270, 1, .5), source_frame=self.frame, not_after=LATER))
        self.assertNotIn("diagnosis", self.log()[-1])  # a confirmed gesture has none

    def test_a_lift_the_device_does_not_show_halts_and_keeps_the_marker(self):
        rt = self.runtime(readings=[TouchSnapshot("injected", 1000, None)] * 100)
        with android_run(), self.assertRaises(device.InputUnconfirmed):
            g.joystick_step(rt, self.frame, 270, 1, .5, not_after=LATER)
        self.assert_halted_with_marker("unconfirmed: device reports injected")
        self.assertGreaterEqual(len(self.reads), 2)  # read until the confirmation deadline, not a fixed count

    def test_a_stop_request_during_the_hold_lifts_early_and_is_confirmed(self):
        rt = self.runtime()
        self.clock.at(.5, lambda: stop_requested(self.state))
        with android_run():
            self.assertFalse(g.joystick_step(rt, self.frame, 270, 1, 1.5, jump_at_s=1.0, not_after=LATER))
        last_t, kind, args, _m, _l = self.controller.calls[-1]
        self.assertEqual((kind, args), ("up", (0,)))
        self.assertLess(last_t, .5 + 2 * g.POLL_S)  # lifted within a poll, not at 1.5 s
        self.assertNotIn(("down", (965, 537, 1)), self.controller.touches())
        self.assertFalse(self.state.marker().exists())
        self.assertFalse(self.state.halted)  # a stop is no unconfirmed touch
        self.assertEqual(self.outcomes(), [("Gesture", "sending"), ("Gesture", "stopped early: confirmed")])

    def test_the_parent_s_exit_during_the_hold_lifts_early_like_a_stop_and_writes_nothing(self):
        # Deliberate difference 3 of P2 (risk 177): android.agent_main's parent watchdog marks the exit; the gesture's
        # local abort check sees it within a poll, lifts, and the lift is confirmed as for a stop.
        rt = self.runtime()
        self.clock.at(.5, self.state.mark_parent_exited)
        with android_run():
            self.assertFalse(g.joystick_step(rt, self.frame, 270, 1, 1.5, jump_at_s=1.0, not_after=LATER))
        last_t, kind, args, _m, _l = self.controller.calls[-1]
        self.assertEqual((kind, args), ("up", (0,)))
        self.assertLess(last_t, .5 + 2 * g.POLL_S)
        self.assertFalse(self.state.marker().exists())  # confirmed: released as after any confirmed touch
        self.assertFalse(self.state.halted)
        self.assertFalse(self.state.stop_request().exists())  # no stop request written
        self.assertEqual(self.outcomes(), [("Gesture", "sending"), ("Gesture", "stopped early: confirmed")])

    def test_a_stop_while_the_jump_is_held_lifts_contact_1_first_and_the_final_up_covers_both(self):
        # Review finding 2, cleanup path: contact 1's lift is posted before contact 0's, so the final ACTION_UP is
        # contact 0's; if contact 1 stayed down, contact 0's lift is a POINTER_UP and the device shows the contact.
        for name in ("both lifted", "contact 1's lift lost"):
            with self.subTest(name=name):
                self.setUp()
                rt = self.runtime()
                self.clock.at(.42, lambda: stop_requested(self.state))
                if name != "both lifted":
                    self.controller.drop = lambda kind, args: kind == "up" and args == (1,)
                with android_run():
                    if name == "both lifted":
                        self.assertFalse(g.joystick_step(rt, self.frame, 270, 1, 1.0, jump_at_s=.4, not_after=LATER))
                    else:
                        with self.assertRaises(device.InputUnconfirmed):
                            g.joystick_step(rt, self.frame, 270, 1, 1.0, jump_at_s=.4, not_after=LATER)
                self.assertEqual(self.controller.touches()[-3:], [("down", (965, 537, 1)), ("up", (1,)), ("up", (0,))])
                if name == "both lifted":
                    self.assertEqual(self.outcomes()[-1], ("Gesture", "stopped early: confirmed"))
                    self.assertFalse(self.state.marker().exists())
                else:
                    self.assertEqual(self.controller.held(), {1})
                    self.assert_halted_with_marker("unconfirmed: device reports injected")

    def test_a_stop_while_a_job_is_pending_posts_the_lifts_at_once_and_waits_a_bounded_time(self):
        # Review finding 4: a blocking job wait outlived the stopper's 5 s before any UP was posted.
        for name in ("down's job wedged", "down's job slow"):
            with self.subTest(name=name):
                self.setUp()
                rt = self.runtime()
                self.controller.delay = {0: NEVER if name == "down's job wedged" else 1.0}
                self.clock.at(.2, lambda: stop_requested(self.state))
                with android_run(), self.assertRaises(device.InputUnconfirmed):
                    g.joystick_step(rt, self.frame, 270, 1, 1.5, not_after=LATER)
                # The UP was posted behind the pending DOWN within a poll of the stop; nothing else was sent.
                self.assertEqual(self.controller.touches(), [("down", (212, 572, 0)), ("up", (0,))])
                self.assertLess(self.controller.calls[-1][0], .2 + 2 * g.POLL_S)
                # Gave up after CLEANUP_S at most, well inside the stopper's 5 s. The DOWN completed (or not) after
                # its own limit: an overrun, never an early stop (round 2 finding 4); the marker is kept.
                self.assertLess(self.clock.now, .2 + g.CLEANUP_S + 2 * g.POLL_S)
                self.assertEqual(self.reads, [])
                self.assert_halted_with_marker(OVERRAN)
                self.assertEqual(self.state.lifts_outstanding, name == "down's job wedged")

    def test_refused_on_stop_halt_held_contact_or_stale_frame(self):
        for name in ("stopping", "halted", "stop request", "held contact", "unreadable contact", "stale frame",
                     "no frame", "game not in front"):
            with self.subTest(name=name):
                self.setUp()
                rt = self.runtime()
                expected = None
                if name == "stopping":
                    rt.context.tasker.stopping = True
                elif name == "halted":
                    self.state.halt()
                elif name == "stop request":
                    stop_requested(self.state)
                elif name == "held contact":
                    self.state.mark(self.frame, 0, TouchSnapshot("injected", 950, None))
                    expected = device.InputUnconfirmed
                elif name == "unreadable contact":
                    self.state.mark(self.frame, 0, None)
                    expected = device.InputUnconfirmed
                elif name == "stale frame":
                    self.state.observed_loss()  # a focus loss after the frame was captured
                    expected = "ForegroundChanged"
                elif name == "no frame":
                    expected = UnsupportedInput
                else:
                    rt._device_target.foreground.return_value = False
                    expected = "ForegroundChanged"
                frame = None if name == "no frame" else self.frame
                with android_run():
                    if expected is None:
                        self.assertFalse(g.joystick_step(rt, frame, 270, 1, .5, not_after=LATER))
                    elif isinstance(expected, str):
                        with self.assertRaises(Exception) as caught:
                            g.joystick_step(rt, frame, 270, 1, .5, not_after=LATER)
                        self.assertEqual(type(caught.exception).__name__, expected)
                    else:
                        with self.assertRaises(expected):
                            g.joystick_step(rt, frame, 270, 1, .5, not_after=LATER)
                self.assertEqual(self.controller.calls, [])
                self.assertFalse(self.state.marker().exists())
                self.assertEqual(self.state.halted, name in ("halted", "held contact", "unreadable contact"))
                if name in ("stop request", "held contact", "unreadable contact", "game not in front"):
                    self.assertEqual(self.outcomes(), [("Gesture", "sending"), ("Gesture", "cancelled")])
                else:
                    self.assertEqual(self.log(), [])

    def test_a_marker_left_by_an_earlier_touch_refuses_the_gesture(self):
        rt = self.runtime()
        self.state.marker().parent.mkdir(parents=True, exist_ok=True)
        self.state.marker().write_text("{}")  # e.g. the agent died between a gesture's down and up
        with android_run(), self.assertRaises(device.InputUnconfirmed):
            g.joystick_step(rt, self.frame, 270, 1, .5, not_after=LATER)
        self.assertEqual(self.controller.calls, [])
        self.assertTrue(self.state.halted)


class CaptureTests(GestureTestCase):
    """Review finding 5: another Runtime's capture posted its screencap while a gesture's contact was down, and the
    frame was accepted. Android capture now holds the input lock from its touch reading until the frame is
    complete, and records the input count, so a frame from before a gesture authorises nothing after it."""

    def run_thread(self, target, results, key):
        def run():
            try:
                results[key] = target()
            except BaseException as error:  # noqa: BLE001 - reported by the test
                results[key] = error
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread

    def test_a_gesture_waiting_behind_a_capture_is_refused_and_decides_on_the_newer_frame(self):
        gesturing, capturing = self.runtime(), self.runtime()
        read, go, results = threading.Event(), threading.Event(), {}

        def paused_reading():  # the capture pauses right after its idle touch reading
            snapshot = self.controller.snapshot()
            read.set()
            go.wait(5)
            return snapshot
        capturing._device_target = SimpleNamespace(**{**vars(capturing._device_target),
                                                      "touch_snapshot": Mock(side_effect=paused_reading)})
        with android_run():
            capture = self.run_thread(capturing.capture, results, "frame")
            self.assertTrue(read.wait(5))
            gesture = self.run_thread(lambda: g.joystick_step(gesturing, self.frame, 270, 1, .5, not_after=LATER), results, "gesture")
            gesture.join(.3)
            self.assertTrue(gesture.is_alive())  # waiting for the input lock: nothing reserved or sent yet
            self.assertEqual(self.controller.calls, [])
            self.assertFalse(self.state.marker().exists())
            go.set()
            capture.join(5)
            gesture.join(5)
            # Round 2 finding 7: a newer capture completed while the gesture waited, so its frame is no longer the
            # latest: refused, nothing reserved or sent; it must decide again on the newer pixels.
            self.assertIsInstance(results["gesture"], UnsupportedInput)
            self.assert_nothing_sent()
            frame = results["frame"]
            self.assertIsInstance(frame, np.ndarray)
            self.assertEqual(self.controller.screencaps, [(0, set(), False)])
            self.assertTrue(g.joystick_step(gesturing, frame, 0, 1, .5, not_after=LATER))  # the newer frame is the latest

    def test_a_capture_waits_until_the_gesture_is_lifted_and_confirmed(self):
        gesturing, capturing = self.runtime(), self.runtime()
        holding, proceed, results = threading.Event(), threading.Event(), {}
        self.clock.at(.3, lambda: (holding.set(), proceed.wait(5)))  # the gesture pauses mid-hold
        with android_run():
            gesture = self.run_thread(lambda: g.joystick_step(gesturing, self.frame, 270, 1, .6, not_after=LATER), results, "gesture")
            self.assertTrue(holding.wait(5))
            self.assertEqual(self.controller.held(), {0})
            capture = self.run_thread(capturing.capture, results, "frame")
            capture.join(.3)
            self.assertTrue(capture.is_alive())
            self.assertEqual(self.controller.screencaps, [])  # not posted while contact 0 is down
            proceed.set()
            gesture.join(5)
            capture.join(5)
            self.assertIs(results["gesture"], True)
            calls = len(self.controller.calls)
            self.assertEqual(self.controller.screencaps, [(calls, set(), False)])  # after the confirmed lift
            frame = results["frame"]
            self.assertFalse(self.state.predates_input(frame))
            self.assertTrue(g.joystick_step(capturing, frame, 0, 1, .5, not_after=LATER))


@patch.object(g, "REASSERT", False)  # these address the calls by index (J): the plain hold
class ReviewRound2Tests(GestureTestCase):
    """One scenario per Codex round 2 finding (1-7), on the controller model above."""

    def test_1_a_halt_never_stops_the_tasker_while_a_lift_is_queued_behind_a_slow_down(self):
        # The model first: MaaFramework's stop drops the queued UP and refuses a new one while the DOWN runs.
        model = ScriptedController(self.clock, self.state)
        model.delay = {0: 1.7}
        model.post_touch_down(212, 572, 0, 1)
        queued = model.post_touch_up(0)
        model.post_stop()
        self.assertEqual((model.status(queued).name, model.post_touch_up(0).job_id), ("invalid", 0))
        self.clock.sleep(1.8)
        self.assertEqual(model.held(), {0})  # what the round 2 probe saw: the contact stays held
        # The gesture: DOWN takes 1.7 s, Stop at 0.2 s; cleanup posts the UP and gives up at 1.2 s.
        self.setUp()
        rt = self.runtime()
        self.controller.delay = {0: 1.7}
        self.clock.at(.2, lambda: stop_requested(self.state))
        with android_run(), self.assertRaises(device.InputUnconfirmed):
            g.joystick_step(rt, self.frame, 270, 1, 1.5, not_after=LATER)
        self.assert_halted_with_marker(OVERRAN)
        self.assertTrue(self.state.lifts_outstanding)
        rt.context.tasker.post_stop.assert_not_called()  # the queued UP survives
        self.clock.sleep(1.0)
        self.assertEqual(self.controller.held(), set())  # the DOWN completed, then its UP

    def test_2_lifts_go_out_before_any_status_read_and_the_stop_is_answered_inside_five_seconds(self):
        rt = self.runtime()
        # a slow status RPC from the hold on (during the ramp's eight moves it would make them late: an overrun)
        self.clock.at(.2, lambda: setattr(self.controller, "status_latency", 0.05))
        self.controller.delay = {J: 0.5}  # the jump DOWN is still pending at the stop
        self.clock.at(.45, lambda: stop_requested(self.state))
        with android_run(), self.assertRaises(device.InputUnconfirmed):
            g.joystick_step(rt, self.frame, 270, 1, 1.5, jump_at_s=.4, not_after=LATER)
        events = self.controller.events
        first = events.index(("post", "up", 1, events[[i for i, e in enumerate(events)
                                                      if e[:3] == ("post", "up", 1)][0]][3]))
        self.assertEqual([e[:3] for e in events[first:first + 2]], [("post", "up", 1), ("post", "up", 0)])
        reads_between = [e for e in events if e[0] == "status" and .45 < e[2] < events[first][3]]
        self.assertLessEqual(len(reads_between), 1)  # only the read in flight when the stop was published
        # Confirmation bounded by a deadline, device-read time included: the device never shows the lift and one
        # shell read would stall 5 s; the stop is still answered (marker kept) well inside the stopper's 5 s.
        self.setUp()
        rt = self.runtime()
        self.read_latency = 5.0
        self.controller.drop = lambda kind, args: kind == "up"
        self.clock.at(.5, lambda: stop_requested(self.state))
        with android_run(), self.assertRaises(device.InputUnconfirmed):
            g.joystick_step(rt, self.frame, 270, 1, 1.5, not_after=LATER)
        self.assertLess(self.clock.now, .5 + 3.0)
        self.assertTrue(all(timeout <= g.CONFIRM_S for timeout in self.read_timeouts))
        self.assert_halted_with_marker("unconfirmed: device reports injected")

    def test_3_a_rejected_lift_is_retried_and_a_status_error_skips_no_other_lift(self):
        for name in ("jump up rejected", "jump up status raises"):
            with self.subTest(name=name):
                self.setUp()
                rt = self.runtime()
                if name == "jump up rejected":
                    rejected = []

                    def reject(kind, args):  # the scripted jump UP only (MaaFramework returns id 0)
                        if kind == "up" and args == (1,) and not rejected:
                            rejected.append(True)
                            return True
                        return False
                    self.controller.reject = reject
                else:
                    first_up1 = []

                    def status_raise(job):
                        entry = next((e for e in self.controller.jobs if e[2] is job), None)
                        if entry and entry[:2] == ("up", (1,)) and (not first_up1 or first_up1[0] is job):
                            first_up1[:] = [job]
                            return True
                        return False
                    self.controller.status_raise = status_raise
                with android_run(), self.assertRaises(device.InputUnconfirmed):
                    g.joystick_step(rt, self.frame, 270, 1, 1.0, jump_at_s=.4, not_after=LATER)
                ups = [args for kind, args in self.controller.touches() if kind == "up"]
                self.assertEqual(ups, [(1,), (0,), (1,)])  # contact 0's up, then the jump's retried once
                self.clock.sleep(.1)
                self.assertEqual(self.controller.held(), set())
                self.assertTrue(self.state.halted and self.state.marker().exists())

    def test_4_a_late_jump_or_final_lift_is_an_overrun_never_a_confirmed_stop(self):
        cases = ("slow stop check before the jump", "jump down completes after the cap", "final up submitted late")
        for name in cases:
            with self.subTest(name=name):
                self.setUp()
                rt = self.runtime()
                gesture = g.joystick(270, 1, 1.5, jump_at_s=1.35)
                if name == cases[0]:
                    real, slow = self.state.stop_requested, []

                    def stop_check():  # one stop-file check takes 0.175 s, just before the jump is due
                        if self.clock.now >= 1.33 and not slow:
                            slow.append(True)
                            self.clock.now += .175
                        return real()
                    self.state.stop_requested = stop_check
                elif name == cases[1]:
                    self.controller.delay = {J: .25}  # posted at 1.35, completes at 1.60
                    self.clock.at(1.40, lambda: stop_requested(self.state))
                else:
                    gesture = g.joystick(270, 1, 1.5, jump_at_s=1.3)
                    self.controller.block = {J + 1: .296}  # the jump UP returns at 1.676: the final UP is due at 1.5
                with android_run(), self.assertRaises(device.InputUnconfirmed):
                    rt.gesture(gesture, source_frame=self.frame, not_after=LATER)
                late = [(kind, args) for t, kind, args, _m, _l in self.controller.calls
                        if kind != "up" and t > 1.5 + g.TIMER_SLACK_S]
                self.assertEqual(late, [])  # after the cap, nothing but lifts
                if name == cases[0]:
                    self.assertNotIn(("down", (965, 537, 1)), self.controller.touches())
                self.assert_halted_with_marker(OVERRAN)

    def test_5_two_taps_from_one_frame_cannot_share_a_lift(self):
        # Review round 1 of P2 (deliberate difference 5): the second tap from the same frame is refused before
        # anything is reserved or sent (the first may have opened a dialog under it); the caller decides again.
        rt = self.runtime()
        with android_run():
            self.assertTrue(rt.action("Click", target=[640, 360], source_frame=self.frame, _not_after=LATER))
            log = self.outcomes()
            with self.assertRaises(FramePredatesInput):
                rt.action("Click", target=[640, 360], source_frame=self.frame, _not_after=LATER)
        self.assertEqual(len(rt.context.run_action_direct.call_args_list), 1)
        self.assert_nothing_sent(len(self.controller.calls), log)  # no reservation left, not halted
        # A tap from a frame captured after the first one whose own UP never shows is still unconfirmed (it cannot
        # borrow the first tap's UP).
        with android_run():
            self.controller.tap_delays = [NEVER]
            with self.assertRaises(device.InputUnconfirmed):
                rt.action("Click", target=[640, 360], source_frame=self.fresh_frame(), _not_after=LATER)
        self.assertTrue(self.state.halted and self.state.marker().exists())
        self.assertEqual(self.outcomes()[-1], ("Click", "unconfirmed: device reports no new lift"))
        # Taps each on a fresh frame are each confirmed by their own UP; and a frame captured before B reached the
        # device (baseline A's UP) cannot borrow B's UP for a gesture whose events never arrive.
        self.setUp()
        rt = self.runtime()
        with android_run():
            self.assertTrue(rt.action("Click", target=[640, 360], source_frame=self.frame, _not_after=LATER))
            a_up = self.controller.device()[2]
            self.assertTrue(rt.action("Click", target=[640, 360], source_frame=self.fresh_frame(), _not_after=LATER))
            self.assertGreater(self.controller.device()[2], a_up)
            frame = np.zeros((720, 1280, 3), np.uint8)
            self.state.mark(frame, 0, TouchSnapshot("none", a_up, a_up, BOOT_ID))
            self.controller.drop = lambda kind, args: True
            with self.assertRaises(device.InputUnconfirmed):
                g.joystick_step(rt, frame, 0, 1, .5, not_after=LATER)
        self.assert_halted_with_marker("unconfirmed: device reports no new lift")

    def test_6_camera_drag_takes_the_gesture_freshness_rule_both_ways(self):
        rt = self.runtime()
        with android_run():
            self.assertTrue(g.camera_drag(rt, self.frame, (640, 300), (840, 300), .4, not_after=LATER))
            self.assertEqual(self.state.last_gesture, self.state.inputs)
            for send in (lambda: rt.action("Click", target=[640, 360], source_frame=self.frame, _not_after=LATER),
                         lambda: g.camera_drag(rt, self.frame, (640, 300), (840, 300), .4, not_after=LATER)):
                with self.assertRaises(FramePredatesInput):
                    send()
            frame = self.fresh_frame()
            self.assertTrue(rt.action("Click", target=[640, 360], source_frame=frame, _not_after=LATER))
            with self.assertRaises(FramePredatesInput):  # needs a frame captured after the last input
                g.camera_drag(rt, frame, (640, 300), (840, 300), .4, not_after=LATER)
            # Ordinary task swipes too now: no tap follows one on the same frame (one input per deciding frame).
            frame = self.fresh_frame()
            self.assertTrue(rt.action("Swipe", begin=[640, 300], end=[840, 300], duration=200, source_frame=frame,
                                      _not_after=LATER))
            with self.assertRaises(FramePredatesInput):
                rt.action("Click", target=[640, 360], source_frame=frame, _not_after=LATER)
        self.assertEqual(rt.context.run_action_direct.call_count, 2)  # the camera drag is a gesture now (lead 41)

    def test_7_a_gesture_on_a_frame_older_than_the_latest_capture_is_refused(self):
        rt = self.runtime()
        self.fresh_frame()  # another Runtime's capture completed after self.frame (same focus, same input count)
        with android_run(), self.assertRaises(UnsupportedInput):
            g.joystick_step(rt, self.frame, 270, 1, .5, not_after=LATER)
        self.assert_nothing_sent()



class QueuedLiftStopTests(GestureTestCase):
    """Review round 2 of P2, finding 1: a stop from another thread (the session's window-closed or frame-size stop)
    during a gesture's cleanup waits for the gesture's outcome under the input lock, so it never clears a queued UP."""

    def stop_from_another_thread_at(self, when, rt):
        seen = {}

        def start():
            thread = threading.Thread(target=lambda: seen.setdefault(
                "posted", device.post_stop_unless_lift_queued(rt.context.tasker)))
            thread.start()
            thread.join(0.2)
            seen["waited"] = thread.is_alive()  # blocked behind the gesture's input lock
            seen["thread"] = thread
        self.clock.at(when, start)
        return seen

    def test_a_stop_during_the_cleanup_of_a_lift_still_queued_is_suppressed(self):
        rt = self.runtime()
        self.controller.delay = {0: 1.7}  # the DOWN takes 1.7 s: the cleanup's UP stays queued behind it
        self.clock.at(.2, lambda: stop_requested(self.state))
        seen = self.stop_from_another_thread_at(1.1, rt)  # inside the cleanup's polls (it gives up at 1.2 s)
        with android_run(), self.assertRaises(device.InputUnconfirmed):
            g.joystick_step(rt, self.frame, 270, 1, 1.5, not_after=LATER)
        seen["thread"].join(5)
        self.assertTrue(seen["waited"])
        self.assertIs(seen["posted"], False)
        self.assertTrue(self.state.lifts_outstanding)
        rt.context.tasker.post_stop.assert_not_called()  # the queued UP survives
        self.clock.sleep(1.0)
        self.assertEqual(self.controller.held(), set())

    def test_a_stop_during_a_gesture_that_lifts_goes_ahead_once_it_is_confirmed(self):
        rt = self.runtime()
        seen = self.stop_from_another_thread_at(.3, rt)
        with android_run():
            self.assertTrue(g.joystick_step(rt, self.frame, 270, 1, .5, not_after=LATER))
        seen["thread"].join(5)
        self.assertTrue(seen["waited"])
        self.assertIs(seen["posted"], True)
        rt.context.tasker.post_stop.assert_called_once_with()
        self.assertEqual(self.outcomes()[-1], ("Gesture", "confirmed"))  # posted only after the confirmed lift

@patch.object(g, "REASSERT", False)  # these address the calls by index (J): the plain hold
class ReviewRound3Tests(GestureTestCase):
    """Codex round 3 findings 1, 3, 5 and 6 (2 is the client's, tested in Rust; 4 the runner's)."""

    def test_1_a_camera_drag_on_a_frame_older_than_the_latest_capture_is_refused(self):
        rt = self.runtime()
        self.fresh_frame()  # a newer capture, same focus and input count (it might show a dialog over the HUD)
        with android_run(), self.assertRaises(UnsupportedInput):
            g.camera_drag(rt, self.frame, (640, 300), (840, 300), .4, not_after=LATER)
        rt.context.run_action_direct.assert_not_called()
        self.assert_nothing_sent()

    def test_3_a_camera_drag_is_confirmed_by_the_wall_clock_deadline(self):
        rt = self.runtime()
        self.read_latency = 5.0  # the first shell read would take five seconds
        with android_run():
            self.assertTrue(g.camera_drag(rt, self.frame, (640, 300), (840, 300), .4, not_after=LATER))
        self.assertTrue(self.read_timeouts and all(t is not None and t <= g.CONFIRM_S for t in self.read_timeouts))
        # answered well inside the stopper's 5 s: the drag's own 0.4 s, then the confirmation's deadline
        self.assertLessEqual(self.clock.now, 0.4 + g.CONFIRM_S + 0.01)  # (+ the scripted posts)
        self.assertEqual(self.outcomes()[-1], ("Gesture", "confirmed"))

    def test_5_the_cap_is_never_exceeded_or_confirmed(self):
        cases = ("stop check returns true at 1.65 s", "jump down after a slow stop check", "final up post returns late")
        for name in cases:
            with self.subTest(name=name):
                self.setUp()
                rt = self.runtime()
                gesture = g.joystick(270, 1, 1.5)
                real, slow = self.state.stop_requested, []
                if name == cases[0]:
                    def stop_check():  # a slow stop-file check that finds the stop, returning at 1.65 s
                        if self.clock.now >= 1.49 and not slow:
                            slow.append(True)
                            self.clock.now = 1.65
                            return True
                        return real()
                    self.state.stop_requested = stop_check
                elif name == cases[1]:
                    gesture = g.joystick(270, 1, 1.5, jump_at_s=1.4)

                    def stop_check():  # returns (no stop) at 1.503 s, just before the jump DOWN
                        if self.clock.now >= 1.39 and not slow:
                            slow.append(True)
                            self.clock.now = 1.503
                        return real()
                    self.state.stop_requested = stop_check
                else:
                    self.controller.block = {J: .17}  # the final UP's post call returns at 1.67 s
                with android_run(), self.assertRaises(device.InputUnconfirmed):
                    rt.gesture(gesture, source_frame=self.frame, not_after=LATER)
                late = [(t, kind, args) for t, kind, args, _m, _l in self.controller.calls if kind != "up" and t > 1.5]
                self.assertEqual(late, [])  # no DOWN or MOVE past the cap, without slack
                self.assert_halted_with_marker(OVERRAN)

    def test_6_a_failed_job_seen_during_cleanup_is_never_a_clean_stop(self):
        rt = self.runtime()
        self.controller.delay = {J: .05}  # the jump DOWN is still pending at the stop ...
        self.controller.fail = lambda kind, args: kind == "down" and args[-1] == 1  # ... and then reports failure
        self.clock.at(.41, lambda: stop_requested(self.state))
        with android_run(), self.assertRaises(device.InputUnconfirmed):
            g.joystick_step(rt, self.frame, 270, 1, 1.0, jump_at_s=.4, not_after=LATER)
        self.assert_halted_with_marker("unconfirmed")
        self.assertEqual(self.reads, [])  # FAILED: not confirmed by the device as an early stop



class NotAfterTests(GestureTestCase):
    """The deciding frame's expiry (``not_after``, time.monotonic) carried to the last check before contact-down
    (movement review round 2, finding 4)."""

    def test_an_expired_decision_sends_nothing_and_halts_nothing(self):
        import time as real_time
        rt = self.runtime()
        with android_run(), self.assertRaises(g.DecisionExpired):
            g.joystick_step(rt, self.frame, 270, 1, .5, not_after=real_time.monotonic() - 1)
        self.assert_nothing_sent(outcomes=[("Gesture", "sending"), ("Gesture", "cancelled")])

    def test_a_decision_still_valid_is_sent_and_confirmed(self):
        import time as real_time
        rt = self.runtime()
        with android_run():
            self.assertTrue(g.joystick_step(rt, self.frame, 270, 1, .5, not_after=real_time.monotonic() + 60))
        self.assertEqual(self.outcomes()[-1], ("Gesture", "confirmed"))

    def test_expiry_during_the_final_focus_query_is_caught_before_contact_down(self):
        import time as real_time
        rt = self.runtime()

        def slow_focus():  # time.sleep is patched in these tests: wait on the real clock
            end = real_time.monotonic() + 0.1
            while real_time.monotonic() < end:
                pass
            return True
        rt._device_target.foreground.side_effect = slow_focus
        with android_run(), self.assertRaises(g.DecisionExpired):
            g.joystick_step(rt, self.frame, 270, 1, .5, not_after=real_time.monotonic() + 0.05)
        self.assert_nothing_sent(outcomes=[("Gesture", "sending"), ("Gesture", "cancelled")])

    def test_the_bell_step_takes_the_same_expiry(self):
        import time as real_time
        rt = self.runtime()
        with android_run(), self.assertRaises(g.DecisionExpired):
            g.bell_step(rt, self.frame, (616, 612), 4.0, not_after=real_time.monotonic() - 1)
        self.assertEqual(self.controller.calls, [])
        with android_run():
            self.assertTrue(g.bell_step(self.runtime(), self.fresh_frame(), (616, 612), 4.0,
                                        not_after=real_time.monotonic() + 60))

    def test_an_invalid_expiry_is_refused_before_anything(self):
        rt = self.runtime()
        for bad in (float("nan"), "soon", float("inf")):
            with self.subTest(bad=bad), android_run(), self.assertRaises(UnsupportedInput):
                g.joystick_step(rt, self.frame, 270, 1, .5, not_after=bad)
        self.assert_nothing_sent()

    def test_perform_checks_the_expiry_right_before_the_first_down(self):
        # Route review round 3, finding 5: perform receives not_after and checks it immediately before the first
        # post_touch_down; past it, EXPIRED with nothing posted.
        for gesture in (g.joystick(270, 1, .5, .2), g.bell_press((616, 612), 4.0)):
            with self.subTest(gesture=gesture.name):
                self.controller.calls.clear()
                self.assertEqual(g.perform(self.controller, gesture, lambda: False,
                                           not_after=self.clock.now - 0.001), g.EXPIRED)
                self.assertEqual(self.controller.calls, [])
        self.assertEqual(g.perform(self.controller, g.joystick(270, 1, .5), lambda: False,
                                   not_after=self.clock.now + 10), g.DONE)

    def test_a_stall_after_the_dispatchs_last_check_is_refused_before_contact_down(self):
        # Codex's scenario: the dispatcher's last check passes (its clock still before the expiry), then a
        # scheduling stall: by the gesture's first post the frame has aged out (the gesture's clock is past it).
        # Joystick and bell: DecisionExpired, nothing posted, nothing halted, the intent logged as cancelled.
        import time as real_time
        for name, send in (("joystick", lambda rt, frame, t: g.joystick_step(rt, frame, 270, 1, .5, not_after=t)),
                           ("bell", lambda rt, frame, t: g.bell_step(rt, frame, (616, 612), 4.0, not_after=t))):
            with self.subTest(name):
                self.controller.calls.clear()
                rt, frame = self.runtime(), self.fresh_frame()
                self.clock.now = real_time.monotonic() + 10  # the stall, on the gesture's clock
                before = list(self.outcomes())
                with android_run(), self.assertRaises(g.DecisionExpired):
                    send(rt, frame, real_time.monotonic() + 1)
                self.assertEqual(self.controller.calls, [])
                self.assertFalse(self.state.halted)
                self.assertFalse(self.state.marker().exists())
                self.assertEqual(self.outcomes()[len(before):], [("Gesture", "sending"), ("Gesture", "cancelled")])



class MovementNotAfterTests(GestureTestCase):
    """Runtime.action's Android-only _not_after on a _movement tap or swipe (android.teleport's map input; route
    review round 2, finding 3), and DeviceInputState.inputs as the "sent" signal the bell record relies on (finding
    1): it changes only once a touch is past every refusal and about to go down."""

    def test_an_expired_map_tap_or_swipe_sends_nothing_and_halts_nothing(self):
        import time as real_time
        for action, fields in (("Click", {"target": [640, 360]}),
                               ("Swipe", {"begin": [400, 300], "end": [800, 300], "duration": 500})):
            with self.subTest(action=action):
                self.setUp()
                rt = self.runtime()
                with android_run(), self.assertRaises(g.DecisionExpired):
                    rt.action(action, **fields, source_frame=self.frame, _movement=True,
                              _not_after=real_time.monotonic() - 1)
                self.assert_nothing_sent(outcomes=[(action, "sending"), (action, "cancelled")])
                self.assertEqual(self.state.inputs, 0)
                with android_run():
                    self.assertTrue(rt.action(action, **fields, source_frame=self.fresh_frame(), _movement=True,
                                              _not_after=real_time.monotonic() + 60))
                self.assertEqual(self.state.inputs, 1)

    def test_expiry_during_the_final_focus_query_is_caught_before_submission(self):
        import time as real_time
        rt = self.runtime()

        def slow_focus():
            end = real_time.monotonic() + 0.1
            while real_time.monotonic() < end:
                pass
            return True
        rt._device_target.foreground.side_effect = slow_focus
        with android_run(), self.assertRaises(g.DecisionExpired):
            rt.action("Click", target=[640, 360], source_frame=self.frame, _movement=True,
                      _not_after=real_time.monotonic() + 0.05)
        self.assert_nothing_sent(outcomes=[("Click", "sending"), ("Click", "cancelled")])

    def test_an_expired_confirmed_tap_or_swipe_sends_nothing_without_the_movement_rule(self):
        # review p1-exposed r1, finding 5: a tap or swipe confirmed on a fresh frame (the named HUD actions, the strict
        # paths in pages.py) carries actions.CONFIRM_DEADLINE_S as its _not_after, checked at the last check.
        import time as real_time
        for action, fields in (("Click", {"target": [640, 360]}),
                               ("Swipe", {"begin": [400, 300], "end": [800, 300], "duration": 500})):
            with self.subTest(action=action):
                self.setUp()
                rt = self.runtime()
                with android_run(), self.assertRaises(g.DecisionExpired):
                    rt.action(action, **fields, source_frame=self.frame, _not_after=real_time.monotonic() - 1)
                self.assert_nothing_sent(outcomes=[(action, "sending"), (action, "cancelled")])
                self.assertEqual(self.state.inputs, 0)
                with android_run():
                    self.assertTrue(rt.action(action, **fields, source_frame=self.frame,
                                              _not_after=real_time.monotonic() + 60))
                self.assertEqual(self.state.inputs, 1)

    def test_an_expiry_needs_a_finite_time(self):
        import time as real_time
        rt = self.runtime()
        for fields in ({"_not_after": float("inf")}, {"_movement": True, "_not_after": float("nan")},
                       {"_movement": True, "_not_after": "soon"}, {"_not_after": real_time.monotonic() > 0}):
            with self.subTest(fields=fields), android_run(), self.assertRaises(UnsupportedInput):
                rt.action("Click", target=[640, 360], source_frame=self.frame, **fields)
        self.assert_nothing_sent()

    def test_the_input_count_changes_only_for_a_touch_that_went_down(self):
        import time as real_time
        rt = self.runtime()
        with android_run(), self.assertRaises(g.DecisionExpired):  # refused at the last check
            g.bell_step(rt, self.frame, (616, 612), 4.0, not_after=real_time.monotonic() - 1)
        self.assertEqual(self.state.inputs, 0)
        stop_requested(self.state)  # a stop request seen before contact-down: False, nothing sent
        with android_run():
            self.assertFalse(g.bell_step(rt, self.fresh_frame(), (616, 612), 4.0, not_after=LATER))
        self.assertEqual((self.state.inputs, self.controller.calls), (0, []))
        self.state.stop_request().unlink()
        rt = self.runtime()
        with android_run():
            self.assertTrue(g.bell_step(rt, self.fresh_frame(), (616, 612), 4.0, not_after=LATER))
        self.assertEqual(self.state.inputs, 1)

@patch.object(g, "REASSERT", False)  # these address the calls by index (J): the plain hold
class FloatTests(GestureTestCase):
    """The float jump (walking unit 3, offline only): its script, its shape, its press timing and its cleanup."""
    JUMP = (965, 537, 1)

    def presses(self):
        """(down, up) times of contact 1's presses, from the calls the controller received."""
        times = [(t, kind) for t, kind, args, _m, _l in self.controller.calls if args[-1] == 1 and kind != "move"]
        return [(round(d, 3), round(u, 3)) for (d, _k), (u, _k2) in zip(times[::2], times[1::2])]

    def test_the_float_script_presses_as_upstream_inside_one_joystick_hold(self):
        two, three = g.float_joystick(270, 1, 1.5, 2), g.float_joystick(270, 1, 1.5, 3)
        c1 = [(s.at, s.kind) for s in two.steps if s.contact == 1]
        self.assertEqual(c1, [(.35, "down"), (.65, "up"), (.75, "down"), (.83, "up")])
        c1 = [(s.at, s.kind) for s in three.steps if s.contact == 1]
        self.assertEqual(c1, [(.35, "down"), (.65, "up"), (.75, "down"), (.83, "up"), (1.19, "down"), (1.27, "up")])
        self.assertEqual(two.steps[:J], g.joystick(270, 1, 1.5).steps[:J])  # the joystick's own down and ramp
        self.assertEqual((two.steps[-1].kind, two.steps[-1].contact, two.steps[-1].at), ("up", 0, 1.5))
        self.assertEqual({s.point for s in three.steps if s.kind == "down" and s.contact == 1}, {(965, 537)})
        self.assertEqual((g.FLOAT_MAX_S, g.GESTURE_MAX_S), (4.5, 1.5))  # the float's own cap (decided 12-07 13:35)
        self.assertEqual(g.cap_for(two), 4.5)
        self.assertEqual(g.cap_for(g.joystick(270, 1, 1.5)), 1.5)  # every other walking step keeps 1.5 s
        self.assertEqual(g.float_joystick(270, 1, 4.5, 3).duration, 4.5)
        g.check_gesture(g.float_joystick(270, 1, 4.5, 3))
        with self.assertRaisesRegex(UnsupportedInput, "超过上限 4.5 秒"):
            g.check_gesture(g.float_joystick(270, 1, 4.6, 3))  # beyond the float's cap
        plain = g.joystick(270, 1, 1.5).steps
        long_hold = g.Gesture(g.JOYSTICK, plain[:-1] + (replace(plain[-1], at=2.0),))
        with self.assertRaisesRegex(UnsupportedInput, "超过上限 1.5 秒"):
            g.check_gesture(long_hold)  # a long hold that is not a float keeps the 1.5 s cap
        rt = self.runtime()
        with android_run():
            self.assertTrue(g.float_step(rt, self.frame, 270, 1, 1.5, 3, not_after=LATER))
        self.assertEqual(self.presses(), [(.35, .65), (.75, .83), (1.19, 1.27)])
        self.assertEqual(self.controller.touches()[-1], ("up", (0,)))
        self.assertEqual(self.outcomes(), [("Gesture", "sending"), ("Gesture", "confirmed")])
        self.assertEqual(self.controller.held(), set())
        self.assertFalse(self.state.marker().exists())

    def test_the_builder_refuses_what_the_shape_cannot_hold(self):
        with self.assertRaisesRegex(UnsupportedInput, "推完摇杆之后"):  # before the ramp ends: the builder's own words
            g.float_joystick(270, 1, 1.5, 2, start_at_s=.04)
        for bad in (dict(presses=1), dict(presses=4), dict(presses=2.0), dict(presses=True),
                    dict(start_at_s=float("nan")),
                    dict(duration_s=.9),  # the second press ends at 0.83: no JUMP_TAP_S left before the lift
                    dict(presses=3, duration_s=1.3),
                    dict(presses=3, start_at_s=.51)):  # 1.43 + 0.08 is past the 1.5 s lift
            args = {"angle_deg": 270, "magnitude": 1, "duration_s": 1.5, "presses": 2, **bad}
            with self.subTest(bad=bad), self.assertRaises(UnsupportedInput):
                g.check_gesture(g.float_joystick(**args))
        g.check_gesture(g.float_joystick(270, 1, .91, 2))  # 0.83 + 0.08: just enough
        g.check_gesture(g.float_joystick(270, 1, 1.5, 3, start_at_s=.15))
        g.check_gesture(g.float_joystick(270, 1, 1.5, 3, start_at_s=.5))  # 1.42 + 0.08: the lift itself

    def test_the_float_shape_is_its_own_and_the_joystick_keeps_one_tap(self):
        rt = self.runtime()
        d0, u0 = g.Step(0, "down", 0, (212, 572)), g.Step(1.5, "up", 0)

        def press(at, length=.08, point=(965, 537)):
            return (g.Step(at, "down", 1, point), g.Step(round(at + length, 6), "up", 1))
        refused = {
            "one press": (d0, *press(.3), u0),
            "five presses": (d0, *press(.2), *press(.4), *press(.6), *press(.8), *press(1.0), u0),
            "presses at two points": (d0, *press(.3), *press(.5, point=(900, 537)), u0),
            "a press with contact 0's down": (g.Step(0, "down", 0, (212, 572)), g.Step(0, "down", 1, (965, 537)),
                                              g.Step(.08, "up", 1), *press(.3), u0),
            "a press lifted with contact 0": (d0, *press(.3), g.Step(1.42, "down", 1, (965, 537)),
                                              g.Step(1.5, "up", 1), u0),
            "a press shorter than the floor": (d0, *press(.3, .04), *press(.5), u0),
            "a gap shorter than the floor": (d0, *press(.3), *press(.42), u0),
            "no gap": (d0, *press(.3), *press(.38), u0),
            "contact 1 moves": (d0, g.Step(.3, "down", 1, (965, 537)), g.Step(.32, "move", 1, (966, 537)),
                                g.Step(.4, "up", 1), *press(.6), u0),
            "contact 0 lifted between presses": (d0, *press(.3), g.Step(.45, "up", 0),
                                                 g.Step(.5, "down", 0, (212, 572)), *press(.6), u0),
            "over the cap": (d0, *press(.3), *press(.5), g.Step(4.51, "up", 0)),  # the float's own cap, 4.5 s
        }
        for name, steps in refused.items():
            with self.subTest(name=name), android_run(), self.assertRaises(UnsupportedInput):
                rt.gesture(g.Gesture(g.FLOAT, steps), source_frame=self.frame, not_after=LATER)
        with self.assertRaises(UnsupportedInput):  # the plain joystick still holds at most one tap
            g.check_gesture(g.Gesture(g.JOYSTICK, g.float_joystick(270, 1, 1.5, 2).steps))
        self.assert_nothing_sent()  # refused before the reservation, the intent log or any call
        g.check_gesture(g.Gesture(g.FLOAT, (d0, *press(.3), *press(.43), u0)))  # gap 0.05: the floor itself

    def test_the_cancel_press_is_a_fourth_press_inside_the_hold(self):
        # walking lead 41 (the orchestrator 12-07 23:1x): the float's presses, then one more press at a given time,
        # the joystick lifted CANCEL_LIFT_S after it
        gesture = g.float_joystick(270, 1, 1.4 + 0.16, 3, cancel_at_s=1.4)
        g.check_gesture(gesture)
        c1 = [(s.at, s.kind) for s in gesture.steps if s.contact == 1]
        self.assertEqual(c1[-2:], [(1.4, "down"), (1.48, "up")])
        self.assertEqual((gesture.steps[-1].kind, gesture.steps[-1].contact), ("up", 0))
        self.assertAlmostEqual(gesture.steps[-1].at, 1.56)
        g.check_gesture(g.float_joystick(270, 1, 1.32 + .16, 3, cancel_at_s=1.32))  # 0.05 after 1.27: the floor
        with self.assertRaisesRegex(UnsupportedInput, "取消按键"):  # the builder's own words, before the shape's floor
            g.float_joystick(270, 1, 1.31 + .16, 3, cancel_at_s=1.31)
        for cancel, duration in ((1.31, 1.47), (1.4, 1.5), (1.4, 1.7), (float("nan"), 1.5), (4.4, 4.56)):
            with self.subTest(cancel=cancel, duration=duration), self.assertRaises(UnsupportedInput):
                g.check_gesture(g.float_joystick(270, 1, duration, 3, cancel_at_s=cancel))
        g.check_gesture(g.float_joystick(270, 1, 1.0 + .16, 2, cancel_at_s=1.0))  # two presses end at 0.83
        rt = self.runtime()
        with android_run():
            self.assertTrue(g.float_step(rt, self.frame, 270, 1, 1.8 + .16, 3, not_after=LATER, cancel_at_s=1.8))
        self.assertEqual(self.presses(), [(.35, .65), (.75, .83), (1.19, 1.27), (1.8, 1.88)])
        self.assertEqual(self.controller.touches()[-1], ("up", (0,)))
        self.assertEqual(self.outcomes(), [("Gesture", "sending"), ("Gesture", "confirmed")])

    def test_a_late_cancel_press_ends_the_float_early_lifted_and_confirmed(self):
        rt = self.runtime()
        self.controller.delay = {J + 6: g.PRESS_TOLERANCE_S + .02}  # the cancel press's down done late
        with android_run(), self.assertRaises(g.GestureMistimed):
            g.float_step(rt, self.frame, 270, 1, 1.8 + .16, 3, not_after=LATER, cancel_at_s=1.8)
        self.assertEqual(self.controller.touches()[-2:], [("up", (1,)), ("up", (0,))])
        self.assertLess(self.controller.calls[-1][0], 1.96)
        self.assertEqual(self.controller.held(), set())
        self.assertFalse(self.state.halted)
        self.assertEqual(self.outcomes(), [("Gesture", "sending"), ("Gesture", "mistimed, lifted early: confirmed")])

    def test_a_press_out_of_its_tolerance_ends_the_float_early_lifted_and_confirmed(self):
        # Call order: 0 down, the ramp's moves, J/J+1 press 1, J+2/J+3 press 2, then contact 0's up.
        cases = {"second press's down done late": dict(delay={J + 2: g.PRESS_TOLERANCE_S + .02}),
                 "first press's up returns late": dict(block={J + 1: g.PRESS_TOLERANCE_S + .01}),
                 "second press's down posted late": dict(block={J + 2: g.PRESS_TOLERANCE_S + .01}),
                 "a slow stop check right before the second press": dict(slow_check=(.74, g.PRESS_TOLERANCE_S + .01))}
        for name, script in cases.items():
            with self.subTest(name=name):
                self.setUp()
                rt = self.runtime()
                self.controller.delay = dict(script.get("delay", {}))
                self.controller.block = dict(script.get("block", {}))
                if "slow_check" in script:
                    (when, cost), real, slow = script["slow_check"], self.state.stop_requested, []

                    def stop_check():  # one stop-file check takes longer than the tolerance, just before the press
                        if self.clock.now >= when and not slow:
                            slow.append(True)
                            self.clock.now += cost
                        return real()
                    self.state.stop_requested = stop_check
                with android_run(), self.assertRaises(g.GestureMistimed):
                    g.float_step(rt, self.frame, 270, 1, 1.5, 2, not_after=LATER)
                calls = self.controller.calls
                self.assertEqual(self.controller.touches()[-2:], [("up", (1,)), ("up", (0,))])
                self.assertLess(calls[-1][0], .83)  # lifted at once, not at 1.5 s
                self.assertLessEqual(sum(1 for _t, kind, args, _m, _l in calls if kind == "down" and args[-1] == 1), 2)
                self.assertEqual(self.controller.held(), set())
                self.assertFalse(self.state.halted)  # no unconfirmed touch: the lift was confirmed
                self.assertFalse(self.state.marker().exists())
                self.assertEqual(self.outcomes(), [("Gesture", "sending"), ("Gesture", "mistimed, lifted early: confirmed")])

    def test_inside_the_tolerance_the_float_runs_whole_and_the_joystick_tap_keeps_its_own_limit(self):
        rt = self.runtime()
        self.controller.delay = {J + 2: g.PRESS_TOLERANCE_S - .01}
        with android_run():
            self.assertTrue(g.float_step(rt, self.frame, 270, 1, 1.5, 2, not_after=LATER))
        self.assertEqual(self.controller.touches()[-1], ("up", (0,)))
        self.setUp()
        rt = self.runtime()
        self.controller.delay = {J: .2}  # the single hop's tap done 0.2 s late: within OVERRUN_S, as before
        with android_run():
            self.assertTrue(g.joystick_step(rt, self.frame, 270, 1, 1.5, jump_at_s=.35, not_after=LATER))
        self.assertEqual(self.outcomes(), [("Gesture", "sending"), ("Gesture", "confirmed")])

    def test_a_stop_while_a_press_is_held_lifts_contact_1_first_and_is_a_stop_not_a_mistiming(self):
        rt = self.runtime()
        self.clock.at(.78, lambda: stop_requested(self.state))  # inside the second press (0.75-0.83)
        with android_run():
            self.assertFalse(g.float_step(rt, self.frame, 270, 1, 1.5, 2, not_after=LATER))
        self.assertEqual(self.controller.touches()[-2:], [("up", (1,)), ("up", (0,))])
        self.assertLess(self.controller.calls[-1][0], .78 + 2 * g.POLL_S)
        self.assertEqual(self.outcomes(), [("Gesture", "sending"), ("Gesture", "stopped early: confirmed")])
        self.assertFalse(self.state.halted)

    def test_a_stop_at_mid_hold_of_a_4_s_float_lifts_within_the_tolerance(self):
        # orchestrator 12-07 13:5x, before the first gesture longer than 1.5 s other than the bell: the stop path at a
        # hold of 4 s (the float's own cap 4.5 s), by the stop request and by the stop flag (the parent's exit)
        for name, stop in (("stop request", lambda: stop_requested(self.state)),
                           ("parent exited", lambda: self.state.mark_parent_exited())):
            with self.subTest(name=name):
                self.setUp()
                rt = self.runtime()
                self.clock.at(2.0, stop)  # mid-hold, after the three presses (they end at 1.27 s)
                with android_run():
                    self.assertFalse(g.float_step(rt, self.frame, 270, 1, 4.0, 3, not_after=LATER))
                last_t, kind, args, _m, _l = self.controller.calls[-1]
                self.assertEqual((kind, args), ("up", (0,)))
                self.assertLessEqual(last_t - 2.0, 0.02 + 1e-6)  # every contact up within 20 ms (decided), not at 4 s
                self.assertEqual(self.controller.held(), set())
                self.assertFalse(self.state.marker().exists())
                self.assertFalse(self.state.halted)
                self.assertEqual(self.outcomes(), [("Gesture", "sending"), ("Gesture", "stopped early: confirmed")])
        self.setUp()
        rt = self.runtime()
        with android_run():  # and unstopped, the 4 s float runs whole and its lift is confirmed
            self.assertTrue(g.float_step(rt, self.frame, 270, 1, 4.0, 3, not_after=LATER))
        self.assertEqual(self.controller.calls[-1][1:3], ("up", (0,)))
        self.assertGreaterEqual(self.controller.calls[-1][0], 4.0)
        self.assertEqual(self.controller.held(), set())

    def test_a_mistimed_float_whose_contact_1_stays_down_or_whose_press_never_completes_halts(self):
        # The confirmation argument after an early lift: with contact 1's lift lost, contact 0's lift is a
        # POINTER_UP, the device shows contact 1 held, and the touch is unconfirmed (halted, marker kept). A press
        # whose down never completes is past its ordinary limit in the cleanup: an overrun, never a clean mistiming.
        for name in ("contact 1's lift lost", "second press's down wedged"):
            with self.subTest(name=name):
                self.setUp()
                rt = self.runtime()
                if name == "contact 1's lift lost":
                    self.controller.delay = {J + 2: g.PRESS_TOLERANCE_S + .02}
                    self.controller.drop = lambda kind, args: kind == "up" and args == (1,)
                else:
                    self.controller.delay = {J + 2: NEVER}
                with android_run(), self.assertRaises(device.InputUnconfirmed):
                    g.float_step(rt, self.frame, 270, 1, 1.5, 2, not_after=LATER)
                self.assertTrue(self.state.halted and self.state.marker().exists())
                if name == "contact 1's lift lost":
                    self.assertEqual(self.controller.held(), {1})
                    self.assert_halted_with_marker("unconfirmed: device reports injected")
                else:
                    # the float decision: after an overrun the device is read for the lift (Codex l36-r1 finding 5);
                    # the touch stays unconfirmed, input halted, the marker kept
                    action, outcome = self.outcomes()[-1]
                    self.assertEqual(action, "Gesture")
                    self.assertTrue(outcome.startswith(f"{OVERRAN}; device reports "), outcome)  # its answer kept
                    self.assertGreater(len(self.reads), 0)


class ReassertTests(GestureTestCase):
    """The re-assertion pairs (orchestrator 2026-12-08 19:5x, walking lead 44): every joystick hold says its final
    position again after the ramp and at a regular beat, never near a press, skipped rather than late."""
    JUMP = (965, 537, 1)

    def pairs(self, gesture):
        return [s for s in gesture.steps if s.optional]

    def test_every_joystick_hold_reasserts_its_final_position_at_a_beat_away_from_the_presses(self):
        ramp_end = g.RAMP_MOVES * g.RAMP_STEP_S
        for gesture in (g.joystick(270, .52, 1.5, jump_at_s=.6), g.joystick(270, 1, .6),
                        g.float_joystick(270, .52, 2.0, 3), g.float_joystick(270, 1, 4.4, 3),
                        g.float_joystick(270, 1, 1.4 + .16, 3, cancel_at_s=1.4)):
            with self.subTest(gesture=gesture.name, duration=gesture.duration):
                g.check_gesture(gesture)
                self.assertLessEqual(len(gesture.steps), g.MAX_STEPS)
                ramp = [s for s in gesture.steps if s.kind == "move" and not s.optional]
                final = ramp[-1].point
                pairs = self.pairs(gesture)
                self.assertGreaterEqual(len(pairs), 4)
                self.assertEqual(len(pairs) % 2, 0)
                for off, back in zip(pairs[::2], pairs[1::2]):
                    self.assertEqual((off.point, back.point), ((final[0] + 1, final[1]), final))
                    self.assertAlmostEqual(back.at - off.at, g.REASSERT_PAIR_S)
                self.assertAlmostEqual(pairs[0].at, ramp_end + g.REASSERT_EARLY_S[0])
                self.assertLessEqual(pairs[-1].at, gesture.duration - g.REASSERT_TAIL_S + 1e-9)
                self.assertGreater(pairs[-1].at, gesture.duration - g.REASSERT_TAIL_S - g.REASSERT_BEAT_S - .1)
                starts = [ramp_end] + [s.at for s in pairs[::2]] + [gesture.duration]
                self.assertLessEqual(max(b - a for a, b in zip(starts, starts[1:])), 0.6)  # no long silence
                presses = [s.at for s in gesture.steps if s.contact == 1]
                for step in pairs:
                    self.assertTrue(all(abs(step.at - at) >= g.REASSERT_CLEAR_S - 1e-9 for at in presses))
                rest = [s.point for s in gesture.steps if s.contact == 0 and s.kind == "move"]
                self.assertEqual(rest[-1], final)  # the hold ends on the commanded position
                self.assertEqual([s.at for s in gesture.steps], sorted(s.at for s in gesture.steps))
        for short in (.35, .4, .45):  # too short for the early pairs: none past the tail bound
            pairs = self.pairs(g.joystick(270, 1, short))
            self.assertTrue(all(s.at <= short - g.REASSERT_TAIL_S + 1e-9 for s in pairs), short)
        long = g.float_joystick(270, 1, 4.4, 3)
        self.assertGreater(self.pairs(long)[-1].at, 4.0)  # the whole hold, not only its start
        with patch.object(g, "REASSERT", False):
            self.assertEqual(self.pairs(g.float_joystick(270, 1, 2.0, 3)), [])

    def test_the_shape_refuses_reassertion_moves_out_of_place(self):
        d0, u0 = g.Step(0.0, "down", 0, (212, 572)), g.Step(1.5, "up", 0)
        press = (g.Step(.35, "down", 1, (965, 537)), g.Step(.65, "up", 1), g.Step(.75, "down", 1, (965, 537)),
                 g.Step(.83, "up", 1))
        ok = g.Step(1.0, "move", 0, (213, 500), True)
        g.check_gesture(g.Gesture(g.FLOAT, (d0, *press, ok, u0)))
        refused = {
            "next to a press": (g.FLOAT, (d0, g.Step(.32, "move", 0, (213, 500), True), *press, u0)),
            "right after a press's up": (g.FLOAT, (d0, *press, g.Step(.87, "move", 0, (213, 500), True), u0)),
            "on a camera drag": (g.CAMERA, (d0, g.Step(.2, "move", 0, (300, 572), True), g.Step(.4, "up", 0))),
            "an optional down": (g.JOYSTICK, (d0, g.Step(.5, "down", 1, (965, 537), True), g.Step(.6, "up", 1), u0)),
        }
        for name, (kind, steps) in refused.items():
            with self.subTest(name=name), self.assertRaises(UnsupportedInput):
                g.check_gesture(g.Gesture(kind, steps))

    def test_a_late_pair_is_skipped_whole_and_no_press_moves(self):
        rt = self.runtime()
        gesture = g.float_joystick(270, .52, 2.0, 3)
        last_ramp = g.RAMP_MOVES  # call index of the ramp's last move
        self.controller.delay = {last_ramp: g.REASSERT_PAIR_S + g.REASSERT_LATE_S + .03}  # done after the pair's time
        with android_run():
            self.assertTrue(g.float_step(rt, self.frame, 270, .52, 2.0, 3, not_after=LATER))
        presses = [(t, kind) for t, kind, args, _m, _l in self.controller.calls if args[-1] == 1 and kind != "move"]
        self.assertEqual([round(t, 3) for t, _k in presses], [.35, .65, .75, .83, 1.19, 1.27])
        moves = [(t, args) for t, kind, args, _m, _l in self.controller.calls if kind == "move"]
        planned = [s for s in gesture.steps if s.kind == "move"]
        self.assertEqual(len(moves), len(planned) - 2)  # the first pair, both moves
        self.assertNotIn(round(planned[g.RAMP_MOVES].at, 3), [round(t, 3) for t, _a in moves])
        self.assertEqual(moves[-1][1][:2], planned[-1].point)  # still ends on the commanded position
        skipped = [t for t in g.LAST_TIMINGS if t.get("skipped")]
        self.assertEqual(len(skipped), 2)
        self.assertEqual(self.outcomes(), [("Gesture", "sending"), ("Gesture", "confirmed")])

    def test_a_late_second_move_does_not_skip_the_next_pair(self):
        steps = g.float_joystick(270, .52, 2.0, 3).steps
        backs = [i for i, s in enumerate(steps) if s.optional and not g._opens_pair(steps, i)]
        opens = [i for i, s in enumerate(steps) if s.optional and g._opens_pair(steps, i)]
        self.assertEqual(len(backs), len(opens))
        self.assertTrue(all(b == o + 1 for o, b in zip(opens, backs)))

    def test_a_slow_pair_move_is_no_failure_of_a_walk_step(self):
        # device 12-08 20:33: a re-assertion move done ~0.05 s late on a loaded host halted a walk step as unconfirmed
        rt = self.runtime()
        first_pair = g.RAMP_MOVES + 1  # call index of the first re-assertion move
        self.controller.delay = {first_pair: .12}
        with android_run():
            self.assertTrue(g.joystick_step(rt, self.frame, 270, 1, 1.3, not_after=LATER))
        self.assertEqual(self.outcomes(), [("Gesture", "sending"), ("Gesture", "confirmed")])
        self.assertFalse(self.state.halted)
        self.setUp()
        rt = self.runtime()
        self.controller.delay = {first_pair: g.OVERRUN_S + .05}  # past a move's ordinary limit: as any late move
        with android_run(), self.assertRaises(device.InputUnconfirmed):
            g.joystick_step(rt, self.frame, 270, 1, 1.3, not_after=LATER)
        self.assertTrue(self.state.halted)  # an ordinary late move's outcome, unchanged


    def test_a_reassertion_returning_late_is_judged_as_a_move(self):
        # device 12-10 07:34 (risk 516): a re-assertion posted in its window whose call returned 31 ms late halted a
        # walk step; it is judged by a move's limit, logged and counted, and nothing overlaps or reorders
        first_pair = g.RAMP_MOVES + 1  # call index of the first re-assertion move
        rt = self.runtime()
        before = len(g.LATE_REASSERTS)
        self.controller.block = {first_pair: .05}
        with android_run():
            self.assertTrue(g.joystick_step(rt, self.frame, 270, 1, 1.3, not_after=LATER))
        self.assertEqual(self.outcomes(), [("Gesture", "sending"), ("Gesture", "confirmed")])
        self.assertFalse(self.state.halted)
        late = g.LATE_REASSERTS[before:]
        self.assertEqual(len(late), 1)
        self.assertEqual((late[0]["step"], late[0]["late_reassert"]), (first_pair, True))
        self.assertGreaterEqual(late[0]["call"], .05 - 1e-9)
        self.assertGreater(late[0]["returned"] - late[0]["due"], g.REASSERT_LATE_S)
        self.assertIn(late[0], g.LAST_TIMINGS)
        calls = [(t, kind, args) for t, kind, args, _m, _l in self.controller.calls]
        self.assertEqual([t for t, _k, _a in calls], sorted(t for t, _k, _a in calls))  # in order, one at a time
        self.assertEqual(calls[-1][1], "up")
        planned = g.joystick(270, 1, 1.3).steps
        self.assertEqual(calls[-2][2][:2], [s for s in planned if s.kind == "move"][-1].point)  # ends where it held
        # its partner, whose window passed while the late call was in flight, was skipped before dispatch
        skipped = [t for t in g.LAST_TIMINGS if t.get("skipped")]
        self.assertEqual([t["step"] for t in skipped], [first_pair + 1])

    def test_a_reassertion_dispatched_late_is_still_skipped(self):
        first_pair = g.RAMP_MOVES + 1
        rt = self.runtime()
        before = len(g.LATE_REASSERTS)
        self.controller.block = {first_pair - 1: g.REASSERT_PAIR_S + g.REASSERT_LATE_S + .2}  # the ramp's last move
        with android_run():
            self.assertTrue(g.joystick_step(rt, self.frame, 270, 1, 1.3, not_after=LATER))
        self.assertEqual(g.LATE_REASSERTS[before:], [])
        self.assertEqual([t["step"] for t in g.LAST_TIMINGS if t.get("skipped")][:2], [first_pair, first_pair + 1])

    def test_a_reassertion_past_a_moves_limit_or_a_late_lift_still_halts(self):
        first_pair = g.RAMP_MOVES + 1
        for name, block in (("re-assertion past a move's limit", {first_pair: g.OVERRUN_S + .05}),
                            ("late lift after a late re-assertion", "lift")):
            with self.subTest(name=name):
                self.setUp()
                rt = self.runtime()
                if block == "lift":  # the same late re-assertion, then the lift's call returning past its limit
                    self.controller.block = {first_pair: .05}
                    with android_run():
                        g.joystick_step(rt, self.frame, 270, 1, 1.3, not_after=LATER)
                    up = len(self.controller.calls) - 1
                    self.setUp()
                    rt = self.runtime()
                    block = {first_pair: .05, up: g.OVERRUN_S + .05}
                self.controller.block = dict(block)
                with android_run(), self.assertRaises(device.InputUnconfirmed):
                    g.joystick_step(rt, self.frame, 270, 1, 1.3, not_after=LATER)
                self.assertTrue(self.state.halted)
                self.assertEqual(self.outcomes()[-1], ("Gesture", OVERRAN))

    def test_an_ordinary_moves_limits_are_unchanged(self):
        for block, ok in ((.05, True), (g.OVERRUN_S + .05, False)):  # a ramp move's call returning late
            with self.subTest(block=block):
                self.setUp()
                rt = self.runtime()
                before = len(g.LATE_REASSERTS)
                self.controller.block = {2: block}
                with android_run():
                    if ok:
                        self.assertTrue(g.joystick_step(rt, self.frame, 270, 1, 1.3, not_after=LATER))
                    else:
                        with self.assertRaises(device.InputUnconfirmed):
                            g.joystick_step(rt, self.frame, 270, 1, 1.3, not_after=LATER)
                self.assertEqual(self.state.halted, not ok)
                self.assertEqual(g.LATE_REASSERTS[before:], [])  # never counted as a re-assertion

class DispatchTests(unittest.TestCase):
    def test_dispatch_still_takes_only_taps_and_swipes(self):
        self.assertEqual(set(android.DISPATCHABLE_ACTIONS), {"Click", "Swipe"})
        with self.assertRaises(UnsupportedInput):
            android.check_touch_fields("Gesture", {"steps": []})


if __name__ == "__main__":
    unittest.main()
