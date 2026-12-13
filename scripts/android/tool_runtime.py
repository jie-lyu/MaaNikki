"""The probe's device plumbing (refactor stage 9, moved verbatim from scripts/android/probe.py, which re-exports every
name): the repository paths and the AdbController's method tables, the probe's errors, MaaFramework's native log
switched off (native_log_off, also used by runner.py), the focused-window reading, the duration bound, the fixed
read-only shell diagnostics, and Device (one AdbController connection plus the focus guard and the input log every
input goes through). Imports nothing from probe.py or runner.py; connect() and InputLog stay in probe.py."""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT = ROOT / "agent"
RESOURCE = ROOT / "resource"
ANDROID_RESOURCE = ROOT / "resource_android"
DEFAULT_LOG = ROOT / ".build" / "android" / "input-log.jsonl"
DEFAULT_ADB = "/opt/homebrew/bin/adb"
DEFAULT_SERIAL = "127.0.0.1:5555"
GAME_PACKAGE = "com.papegames.infinitynikki"
FRAME = (1280, 720)

INPUT_METHODS = {"adbshell": 1, "minitouch": 1 << 1, "maatouch": 1 << 2}
SCREENCAP_METHODS = {"encode-pull": 1, "encode": 1 << 1, "gzip": 1 << 2, "netcat": 1 << 3}


class ProbeError(Exception):
    pass


class DeadlineExpired(ProbeError):
    """An input's decision deadline passed before it was posted; nothing was sent."""


class JudgeFailed(ProbeError):
    """The probe action's judge raised inside the MaaFramework callback; only its exception type is kept (``kind``,
    a name), never its message: the message may hold OCR text, and the binding would print it to stderr."""

    def __init__(self, kind: str):
        super().__init__(f"the probe action's judge raised {kind} (message not shown)")
        self.kind = kind


def native_log_off(tasker_class) -> None:
    """MaaFramework's own log off disk and off stdout, for every Android tool (runner, probe, replay and the tools
    over saved frames). Its file log records every OCR candidate's text, rejected candidates included, so a UID read
    in the HUD corner (MaaNikki_Android_Forbidden, the shop's price guard, ...) would reach disk before any Python
    redaction (docs/android-support-plan.md, risk 162). Called with maa.tasker.Tasker (process-wide options):
      - no log directory is ever set: without one the native logger opens no file at all (MaaUtils' Logger::open
        returns while the log path is empty, MaaFramework 5.16.1), and nothing is written to the working directory;
      - stdout level Off: no native line on stdout either (an error line may carry a message body, and a tool's
        stdout may be redirected into a report);
      - save_draw, save_on_error and debug_mode off: no recognition draws and no on_error screenshot (both would go
        under the unset log directory, i.e. the working directory, and an on_error frame shows the UID)."""
    tasker_class.set_stdout_level(0)  # maa.define.LoggingLevelEnum.Off
    tasker_class.set_save_draw(False)
    tasker_class.set_save_on_error(False)
    tasker_class.set_debug_mode(False)


# ---------------------------------------------------------------- device


def focused_package(shell) -> str | None:
    """Package of the window that has input focus (`mCurrentFocus`), or None when there is none or it cannot be read.

    Only mCurrentFocus counts: mFocusedApp still names the game while a system dialog, the launcher or
    `mCurrentFocus=null` (no focused window) holds focus.
    """
    output = shell("dumpsys window | grep mCurrentFocus") or ""
    packages = set()
    for line in output.splitlines():
        if "mCurrentFocus" not in line:
            continue
        match = re.search(r"\su\d+\s+([\w.]+)/", line)
        packages.add(match.group(1) if match else None)
    return packages.pop() if len(packages) == 1 else None


MAX_DURATION_MS = 20000  # swipe, drag, hold and wait; MaaFramework casts a negative duration to a ~49-day hold
# Fixed read-only diagnostics for `shell NAME`; output is filtered on the host (--grep), never on the device.
DIAGNOSTICS = {
    "focus": "dumpsys window",
    "activities": "dumpsys activity activities",
    "input": "dumpsys input",
    "input-method": "dumpsys input_method",
    "input-devices": "getevent -pl",
    "display": "dumpsys display",
    "size": "wm size",
    "density": "wm density",
    "props": "getprop",
    "processes": "ps -A",
    "packages": "cmd package list packages",
}
INPUT_STEP = re.compile(r"(gamepad|dpad|keyboard|joystick) keyevent KEYCODE_[A-Z0-9_]+"
                        r"|joystick motionevent MOVE -?[01](\.[0-9]+)? -?[01](\.[0-9]+)?")


def check_duration(ms) -> int:
    value = int(ms)
    if not 0 <= value <= MAX_DURATION_MS:
        raise ProbeError(f"duration {ms!r} ms is outside 0..{MAX_DURATION_MS}")
    return value


class Device:
    """One AdbController connection plus the guard and log every input goes through.

    Every input that starts a gesture or sends a key or text (tap, swipe, down, key, text, input) is preceded by a
    check that the game's window has input focus, and moves of a held contact recheck it at most every 0.2 s.
    Releases are never held back. The check narrows the window for mistakes but is not a guarantee: focus can
    change between the check and the dispatch, and a touchable overlay can take a tap while the game keeps
    focus. Each input is logged before it is sent (an unwritable log stops it, except a release) and its outcome
    after.
    """

    FOCUS_RECHECK_S = 0.2  # during a held gesture, recheck focus before a move at most this often

    def __init__(self, controller, log: InputLog):
        self.controller = controller
        self.log = log
        self.held: set[int] = set()
        self.release_failed: set[int] = set()
        self._focus_checked = 0.0
        self.dispatches = 0  # inputs posted (or being posted): a guarded tap tells from it whether anything went out
        self.dispatched_at = None  # time.monotonic() of the latest one
        self.serial = None  # set by connect()

    # Shell runs through the controller's own adb, so it shares the transport the inputs use.
    def shell(self, command: str, timeout_ms: int = 10000) -> str | None:
        job = self.controller.post_shell(command, timeout_ms).wait()
        return job.get() if job.succeeded else None

    def check_foreground(self, command="input", args=None) -> None:
        package = focused_package(self.shell)
        self._focus_checked = time.monotonic()
        if package != GAME_PACKAGE:
            self.log.write(command, args, False, refused=f"focused window is {package!r}, not the game")
            raise ProbeError(f"the focused window is {package!r}, not the game; refusing to send {command}")

    def _send(self, command: str, args, job_factory, *, starts=True) -> bool:
        if starts:
            self.check_foreground(command, args)
        self.log.write(command, args, None, phase="sending")
        return self._dispatch(command, args, job_factory)

    def _dispatch(self, command: str, args, job_factory) -> bool:
        """Post one input whose intent is already logged, and log its outcome."""
        started = time.perf_counter()
        self.dispatches += 1  # from here the input may have reached the device
        self.dispatched_at = time.monotonic()
        try:
            ok = bool(job_factory().wait().succeeded)
        except BaseException:
            self.log.write(command, args, None, phase="interrupted", error="interrupted or raised while waiting")
            raise
        # ok means the request reached the input tool (for Maatouch a pipe write), not that the game acted on it.
        self.log.write(command, args, ok, phase="done", ms=round((time.perf_counter() - started) * 1000, 1))
        return ok

    def _check_deadline(self, command, args, not_after) -> None:
        """``not_after`` (time.monotonic) passed: nothing is sent (checked last, right before posting)."""
        if not_after is not None and time.monotonic() > not_after:
            self.log.write(command, args, False, phase="cancelled", refused="the decision's deadline passed")
            raise DeadlineExpired(f"the decision's deadline passed before {command} was posted; nothing sent")

    def tap(self, x, y, contact=0, hold_ms=0, *, not_after=None) -> bool:
        """``not_after`` (time.monotonic): past it, after the focus check and the intent log, DeadlineExpired and
        nothing sent."""
        hold_ms = check_duration(hold_ms)
        if hold_ms == 0:
            return self._down_up("tap", [x, y, contact], contact, lambda: self.controller.post_click(x, y, contact, 1),
                                 not_after)
        if not self.down(x, y, contact, not_after=not_after):
            return False
        time.sleep(hold_ms / 1000)
        return self.up(contact)

    def swipe(self, x1, y1, x2, y2, ms, contact=0) -> bool:
        ms = check_duration(ms)
        return self._down_up("swipe", [x1, y1, x2, y2, ms, contact], contact,
                             lambda: self.controller.post_swipe(x1, y1, x2, y2, ms, contact, 1))

    def _down_up(self, command, args, contact, job_factory, not_after=None) -> bool:
        """A click or swipe is down/move/up inside the core, which forgets the contact before sending the up. The
        intent is logged first (an unwritable log sends nothing and holds nothing); the contact counts as held from
        just before dispatch until the call succeeds, so a failure or an interruption leaves it for release_all, which
        sends an explicit up."""
        self.check_foreground(command, args)
        self.log.write(command, args, None, phase="sending")
        self._check_deadline(command, args, not_after)
        self.held.add(contact)
        ok = self._dispatch(command, args, job_factory)
        if ok:
            self.held.discard(contact)
        else:
            self.up(contact)
        return ok

    def down(self, x, y, contact=0, *, not_after=None) -> bool:
        self.check_foreground("touch_down", [x, y, contact])
        self.log.write("touch_down", [x, y, contact], None, phase="sending")  # an unwritable log sends nothing
        self._check_deadline("touch_down", [x, y, contact], not_after)
        self.held.add(contact)  # before dispatch: a down that raised may still have reached the device
        return self._dispatch("touch_down", [x, y, contact], lambda: self.controller.post_touch_down(x, y, contact, 1))

    def move(self, x, y, contact=0) -> bool:
        if contact not in self.held:
            raise ProbeError(f"touch_move on contact {contact}, which this run has not put down")
        # Android normally keeps a gesture with the window of its down, but a gesture can be transferred; recheck
        # focus during long gestures (throttled so drags keep their timing) and stop moving if it was lost.
        if time.monotonic() - self._focus_checked >= self.FOCUS_RECHECK_S:
            self.check_foreground("touch_move", [x, y, contact])
        return self._send("touch_move", [x, y, contact], lambda: self.controller.post_touch_move(x, y, contact, 1),
                          starts=False)

    def up(self, contact=0) -> bool:
        """Release a contact. Never blocked by focus, and a failing input log does not stop the release itself."""
        ok = False
        for _attempt in range(2):  # one retry: an up that failed leaves the finger on the screen
            try:
                ok = self._send("touch_up", [contact], lambda: self.controller.post_touch_up(contact), starts=False)
            except OSError:  # the log could not be written: release anyway, then report
                try:
                    ok = bool(self.controller.post_touch_up(contact).wait().succeeded)
                except Exception:
                    ok = False
                print(f"ERROR: input log unwritable while releasing contact {contact}", file=sys.stderr)
            except Exception:
                ok = False
            if ok:
                break
        if ok:
            self.held.discard(contact)
            self.release_failed.discard(contact)
        else:
            self.release_failed.add(contact)
        return ok

    def release_all(self) -> list[int]:
        """Lift every contact this connection may still hold; returns the contacts whose up failed."""
        for contact in sorted(self.held):
            self.up(contact)
        return sorted(self.release_failed)

    def key(self, code) -> bool:
        return self._send("key", [code], lambda: self.controller.post_click_key(code))

    def text(self, value) -> bool:
        # Maatouch writes text into its line-oriented command stream: a line break would start another command.
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ProbeError("text must not contain line breaks or other control characters")
        return self._send("text", [value], lambda: self.controller.post_input_text(value))

    def shell_input(self, arguments: str) -> bool:
        """`input <arguments>` on the device (for sources the controller has no call for, e.g. gamepad).

        Only the `input` command: anything else is a shell command, not an input, and goes through `shell`.
        """
        # One key event, or one joystick axis position: nothing that can leave a pointer down or send several keys
        # after a single focus check.
        if not INPUT_STEP.fullmatch(arguments):
            raise ProbeError(f"input step allows one '<source> keyevent KEYCODE_X' or 'joystick motionevent MOVE x y', "
                             f"got {arguments!r}")
        self.check_foreground("input", [arguments])
        command = f"input {arguments}; echo __exit=$?"
        self.log.write("input", [arguments], None, phase="sending")
        started = time.perf_counter()
        try:
            result = self.controller.post_shell(command, 10000).wait()
        except BaseException:
            self.log.write("input", [arguments], None, phase="interrupted", error="interrupted or raised while waiting")
            raise
        output = result.get() if result.succeeded else None
        ok = bool(output is not None and "__exit=0" in output)
        self.log.write("input", [arguments], ok, phase="done", ms=round((time.perf_counter() - started) * 1000, 1),
                       output=(output or "").replace("__exit=0", "").strip()[:300] or None)
        return ok

    def drag(self, x1, y1, x2, y2, ms, contact=0, steps=10) -> bool:
        """Touch down and move in `steps` even moves over `ms`; the contact stays held."""
        ms = check_duration(ms)
        steps = int(steps)
        if not 1 <= steps <= 200:
            raise ProbeError(f"drag steps {steps} outside 1..200")
        if not self.down(x1, y1, contact):
            return False
        for index in range(1, steps + 1):
            time.sleep(ms / 1000 / steps)
            x = round(x1 + (x2 - x1) * index / steps)
            y = round(y1 + (y2 - y1) * index / steps)
            if not self.move(x, y, contact):
                return False
        return True

    def capture(self):
        job = self.controller.post_screencap().wait()
        if not job.succeeded:
            return None  # get() would return an earlier cached frame
        frame = job.get()
        return frame if frame is not None and getattr(frame, "size", 0) else None
