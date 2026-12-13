"""Developer probe for the game's Android client in an emulator, driven through MaaFramework's AdbController.

Never imported by the agent or the client; it exists to survey what the emulator route can do
(docs/android-support-plan.md). Every input it sends is appended to an input log (JSON lines,
default .build/android/input-log.jsonl) with the time, the command, its arguments and a required
--purpose. Before an input it checks that the game's activity is the focused window and refuses
otherwise. That narrows, but cannot rule out, input reaching something else: focus can change between
the check and the dispatch, and a touchable overlay can take a tap while the game keeps focus.

    python -I scripts/android/probe.py info
    python -I scripts/android/probe.py capture --out DIR [--count N] [--raw]
    python -I scripts/android/probe.py tap X Y --purpose TEXT [--hold MS] [--after DIR]
    python -I scripts/android/probe.py swipe X1 Y1 X2 Y2 --duration MS --purpose TEXT
    python -I scripts/android/probe.py gesture FILE.json --purpose TEXT
    python -I scripts/android/probe.py key KEYCODE --purpose TEXT
    python -I scripts/android/probe.py text STRING --purpose TEXT
    python -I scripts/android/probe.py hudtap menu|shop|monthly|calendar|dress|camera --purpose TEXT --out DIR
                                       [--after-ms MS]
    python -I scripts/android/probe.py pagetap --title TITLE (--back | --text LABEL [--roi x,y,w,h] | --node NODE)
                                               --purpose TEXT --out DIR [--after-ms MS]
    python -I scripts/android/probe.py layertap (--dig-confirm | --realm-cancel | --realm-overflow | --reward [--point X,Y]) --purpose TEXT --out DIR
                                                [--after-ms MS]
    python -I scripts/android/probe.py shell NAME [--grep REGEX]   (fixed read-only diagnostics)
    python -I scripts/android/probe.py reco NODE [NODE ...] (--frame PNG | --live) [--any-roi]
    python -I scripts/android/probe.py reco-all --frame PNG [--filter REGEX] [--any-roi] [--json OUT]
    python -I scripts/android/probe.py steps FILE.json --purpose TEXT
    python -I scripts/android/probe.py bgcheck --out FILE.jsonl --purpose TEXT [--samples N --interval S]
    python -I scripts/android/probe.py fix --map ID --hint X Y (--frame PNG ... | --live)   (no input)

`tap`, `swipe`, `key`, `text` and `steps`/`gesture` send what the caller gives at the caller's coordinates, with no
frame decision; they are not used in surveys. `hudtap`, `pagetap` and `layertap` send one tap only under the agent's
rules (guarded_tap): decided on a current frame and confirmed on a fresh one (the agent's screen reading,
exposed-control check and target tolerance), no forbidden word within the guard's margin on either, focus checked,
nothing held on the device before, every contact released in a finally, and the lift confirmed by the device
(`dumpsys input`: nothing held and this tap's own injected UP), sent no later than CONFIRM_DEADLINE_S after the
confirming capture was requested, the touch marker on disk from before the tap until its lift is confirmed; they
hold the emulator's device lock (the runner's and the client's) and save the frames they decided on. `bgcheck` opens
and closes 奇想日历 through the same guarded taps (hudtap calendar, then pagetap on the 奇想日历 back arrow) and stops
at the first refusal. SIGTERM is handled as an interrupt (Terminated): the release and recovery paths run for it.

Coordinates are in the agent's frame, whose short side is 720 (1280x720 on a 16:9 device; the controller scales
them to the device) unless
--raw is given, in which case they are device pixels of the raw frame. Common options: --adb PATH,
--serial ADDR, --input maatouch|minitouch|adbshell (default maatouch), --screencap
netcat|gzip|encode|encode-pull (default netcat), --log PATH.

A gesture or steps file is a JSON list of steps, run in order on one connection:

    {"down": [X, Y], "contact": 0}      touch down
    {"move": [X, Y], "contact": 0}      move a held contact
    {"up": 0}                           lift a contact
    {"drag": [X1, Y1, X2, Y2], "ms": 300, "contact": 0, "steps": 10}   down, interpolated moves, stays held
    {"tap": [X, Y], "contact": 1, "hold": 60}
    {"swipe": [X1, Y1, X2, Y2], "ms": 300}
    {"key": KEYCODE}
    {"text": "..."}
    {"input": "gamepad keyevent KEYCODE_BUTTON_A"}   one `adb shell input` key event or joystick axis
    {"wait": MS}
    {"capture": "NAME"}                 save a 720p frame as NAME.png under --out
    {"reco": ["NODE", ...]}             recognize on a fresh frame, printed and kept in the report

Contacts still held when the file ends, or when any step fails or raises, are lifted. `reco`
loads resource/ and resource_android/ as the Android client does (a steps file's `reco` and `reco-all`: resource/
only; pipeline, images, OCR model) and registers the agent's custom
recognitions (nikki.ui_template, nikki.crown_ready) with their analyze unwrapped from the agent's task-session
guard. A result describes the node's own definition on these pixels; it skips what the agent adds around it
(pause and recapture, frame-size checks, runtime pipeline overrides some tasks apply, and the Python-side
matching of the MaaNikki_Asset_* entries, which GameUI.asset_boxes does with caller-specific methods and
thresholds). --any-roi re-runs a missed node with its ROI widened to the whole frame (not And/Or nodes, and not custom nodes
without an explicit roi). A widened hit is only a
candidate: it can be the same element moved, or a different element with the same text or shape (the HUD's
商城 shortcut satisfies the shop page title), so each one needs a look at the frame.
"""
from __future__ import annotations

import argparse
import contextlib
import dataclasses
import datetime as dt
import json
import math
import os
import re
import signal
import sys
import threading
import time
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:  # the tool modules beside it (tool_runtime), also under -I
    sys.path.insert(0, str(Path(__file__).resolve().parent))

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


# ---------------------------------------------------------------- input log


class InputLog:
    """Append-only JSON lines: one record per input sent (or refused) with its purpose."""

    def __init__(self, path: Path, purpose: str | None):
        self.path = Path(path)
        self.purpose = purpose

    def write(self, command: str, args, ok: bool | None, **extra) -> dict:
        record = {"time": dt.datetime.now().astimezone().isoformat(timespec="milliseconds"),
                  "command": command, "args": args, "ok": ok, "purpose": self.purpose, **extra}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record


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


def connect(args):
    from maa.controller import AdbController
    from maa.tasker import Tasker

    native_log_off(Tasker)
    controller = AdbController(args.adb, args.serial, screencap_methods=SCREENCAP_METHODS[args.screencap],
                               input_methods=INPUT_METHODS[args.input], config={})
    if getattr(args, "raw", False):
        controller.set_screenshot_use_raw_size(True)
    else:
        controller.set_screenshot_target_short_side(FRAME[1])
    started = time.perf_counter()
    if not controller.post_connection().wait().succeeded:
        raise ProbeError(f"AdbController could not connect to {args.serial} with input={args.input} "
                         f"screencap={args.screencap} (no framework log on Android: risk 162)")
    connect_ms = (time.perf_counter() - started) * 1000
    # The core learns the frame size, which it needs to scale touch coordinates, from the first capture;
    # before that a click logs "Invalid image target size". Capture once so every input is scaled the same way.
    # A failed first capture leaves the scale unknown, and the core then sends touches to (0, 0).
    if not controller.post_screencap().wait().succeeded:
        raise ProbeError("the first capture after connecting failed; no input is sent without a known frame size")
    width, height = controller.resolution
    if width <= 0 or height <= 0:
        raise ProbeError(f"the device resolution is unknown ({width}x{height}); no input is sent")
    if width <= height or abs(width * 9 - height * 16) > 16:  # the resources and coordinates assume 16:9 landscape
        raise ProbeError(f"the device reports {width}x{height}, not 16:9 landscape; no input is sent")
    log = InputLog(Path(args.log), getattr(args, "purpose", None))
    device = Device(controller, log)
    device.connect_ms, device.serial = connect_ms, args.serial
    return device


# ---------------------------------------------------------------- recognition


class Recognizer:
    """resource/ loaded into a Tasker bound to `controller`, with the agent's custom recognitions.

    Nodes are judged with Context.run_recognition inside a probe action, which reports misses as
    well as hits (a task whose entry misses records no node at all). All nodes of one call share
    one capture.
    """

    ENTRY = "AndroidProbe_Recognize"
    ACTION = "android_probe.recognize"

    CPU_ENV = "MAANIKKI_PROBE_CPU"  # "1": CPU inference for a recognizer built without cpu= (tools started by tests)

    def __init__(self, controller, *, android_layer: bool = False, cpu: bool | None = None):
        # cpu: run recognition on the CPU (resource.use_cpu(), upstream's choice for its offline checks); the tests ask
        # for it so a CI runner's virtual GPU is never used. None: the MAANIKKI_PROBE_CPU environment variable, else
        # MaaFramework's default device, which device surveys and the saved old-versus-new evidence were taken on.
        if cpu is None:
            cpu = os.environ.get(self.CPU_ENV) == "1"
        self.tasker = self.resource = self._action = None
        try:
            self._build(controller, android_layer, cpu)
        except BaseException:
            self.release()  # a half-built recognizer: the tasker, then the resource (the controller is the caller's)
            raise

    def _build(self, controller, android_layer: bool, cpu: bool = False) -> None:
        from maa.custom_action import CustomAction
        from maa.resource import Resource
        from maa.tasker import Tasker

        native_log_off(Tasker)  # every recognizer: probe on the device, replay and the tools over saved frames
        self.resource = Resource()
        if cpu:
            self.resource.use_cpu()  # before the bundles load their OCR models
        # Both layers are loaded before the first recognition, as the client does for nikki_android.
        for bundle in (RESOURCE, ANDROID_RESOURCE) if android_layer else (RESOURCE,):
            if not self.resource.post_bundle(bundle).wait().succeeded:
                raise ProbeError(f"could not load {bundle}")
        for name, recognition in agent_recognitions().items():
            if not self.resource.register_custom_recognition(name, recognition):
                raise ProbeError(f"could not register {name}")
        recognizer = self

        class Recognize(CustomAction):
            def run(self, context, argv):
                # Caught here: an exception leaving the callback is printed whole (message included) by the binding.
                try:
                    recognizer._results = recognizer._judge(context)
                except BaseException as error:  # noqa: BLE001 - the type only; the caller raises it (_raise_failure)
                    recognizer._results, recognizer._failure = None, type(error)
                    return CustomAction.RunResult(success=False)
                return CustomAction.RunResult(success=True)

        self._action = Recognize()
        if not self.resource.register_custom_action(self.ACTION, self._action):
            raise ProbeError("could not register the probe action")
        self.tasker = Tasker()
        if not self.tasker.bind(self.resource, controller):
            raise ProbeError("could not bind the tasker")
        self.controller = controller
        self._request: tuple[list[str], bool, dict] = ([], False, {})
        self._results: list[dict] | None = None
        self._failure: type | None = None  # the judge's exception type when it raised in the probe action
        self.last_frame = None

    def node(self, name: str) -> dict:
        data = self.resource.get_node_data(name)
        if data is None:
            raise ProbeError(f"no pipeline node {name!r}")
        return data

    def _judge(self, context) -> list[dict]:
        if callable(self._request):  # a function of one frame: it gets recognize(node, override=None) on it
            job = context.tasker.controller.post_screencap().wait()
            if not job.succeeded:
                raise ProbeError("capture failed")
            image = self.last_frame = job.get()

            def recognize(name, override=None, image=None, frame=image):  # image: one made from the frame instead
                return context.run_recognition(name, frame if image is None else image,
                                               {name: override} if override else None)
            return [self._request(recognize)]  # wrapped: None is a valid answer
        names, any_roi, adhoc = self._request
        job = context.tasker.controller.post_screencap().wait()
        if not job.succeeded:
            return [{"node": name, "hit": False, "error": "capture failed"} for name in names]
        image = job.get()
        self.last_frame = image
        results = []
        for name in names:
            if name in adhoc:  # a probe-only node defined by its override, e.g. the mobile HUD check
                results.append(judged(name, context.run_recognition(name, image, {name: adhoc[name]})))
                continue
            result = judged(name, context.run_recognition(name, image))
            if any_roi and not result["hit"]:
                override = full_roi_override(self.node(name), image.shape[1], image.shape[0])
                if override:
                    widened = judged(name, context.run_recognition(name, image, {name: override}))
                    result.update(widened_hit=widened["hit"], widened_box=widened["box"],
                                  widened_detail=widened["detail"])
                else:
                    result["widened_hit"] = None  # And/Or/DirectHit: nothing to widen
            results.append(result)
        return results

    def run_many(self, names: list[str], *, any_roi: bool = False, adhoc: dict | None = None) -> list[dict]:
        adhoc = adhoc or {}
        for name in names:
            if name not in adhoc:
                self.node(name)
        self._request, self._results, self._failure = (list(names), any_roi, adhoc), None, None
        override = {self.ENTRY: {"recognition": "DirectHit", "action": "Custom", "custom_action": self.ACTION,
                                 "next": [], "pre_delay": 0, "post_delay": 0}}
        self.tasker.post_task(self.ENTRY, override).wait()
        self._raise_failure()
        if self._results is None:
            raise ProbeError("the probe action did not run")
        return self._results

    def on_one_frame(self, function):
        """``function(recognize)`` evaluated on one capture, inside the probe action."""
        self._request, self._results, self._failure = function, None, None
        override = {self.ENTRY: {"recognition": "DirectHit", "action": "Custom", "custom_action": self.ACTION,
                                 "next": [], "pre_delay": 0, "post_delay": 0}}
        self.tasker.post_task(self.ENTRY, override).wait()
        self._raise_failure()
        if self._results is None:
            raise ProbeError("the probe action did not run")
        return self._results[0]

    def _raise_failure(self) -> None:
        """Raise what the judge raised in the probe action, without its message: JudgeFailed (the type's name) for
        an Exception, a bare instance of the type otherwise (KeyboardInterrupt, SystemExit)."""
        kind, self._failure = self._failure, None
        if kind is None:
            return
        if not issubclass(kind, Exception):
            try:
                bare = kind()
            except Exception:  # noqa: BLE001 - a type that needs arguments: reported by name as below
                bare = None
            if bare is not None:
                raise bare
        raise JudgeFailed(kind.__name__)

    def run(self, name: str, *, any_roi: bool = False) -> dict:
        return self.run_many([name], any_roi=any_roi)[0]

    def release(self) -> None:
        """Free the tasker and the resource (OCR models, templates: about 100 MB once OCR ran) now. The controller
        is the caller's. The object is unusable afterwards; a second call does nothing."""
        tasker, resource = getattr(self, "tasker", None), getattr(self, "resource", None)
        self.tasker = self.resource = self._action = None  # the action's closure holds self: break the cycle
        self._request, self._results, self._failure, self.last_frame = ([], False, {}), None, None, None
        try:
            if tasker is not None:
                destroy_native(tasker)
                tasker._resource_holder = tasker._controller_holder = None
        finally:
            if resource is not None:
                destroy_native(resource)
                for holder in ("_custom_action_holder", "_custom_recognition_holder"):
                    getattr(resource, holder, {}).clear()


def judged(name: str, reco) -> dict:
    """JSON-friendly summary of a RecognitionDetail (None when the recognition could not start).

    A hit keeps the best result; a miss keeps the best score among all candidates and, for OCR, the
    texts that were read, so a near miss can be told from an absent element.
    """
    if reco is None:
        return {"node": name, "hit": False, "box": None, "detail": {"error": "recognition did not start"}}
    error = _find_error(reco.raw_detail) or _find_error([dataclasses.asdict(item) if dataclasses.is_dataclass(item)
                                                         else item for item in reco.all_results or []])
    best = reco.best_result
    if dataclasses.is_dataclass(best):
        detail = _short(dataclasses.asdict(best))
    else:
        candidates = []
        for item in reco.all_results or []:
            candidates.append(dataclasses.asdict(item) if dataclasses.is_dataclass(item) else item)
        scores = [_score(item) for item in candidates]
        scores = [score for score in scores if score is not None]
        detail = {"best_score": round(max(scores), 4) if scores else None}
        texts = [item.get("text") for item in candidates if isinstance(item, dict) and item.get("text")]
        if texts:
            detail["texts"] = texts[:16]
        if not candidates and isinstance(reco.raw_detail, dict):
            detail["raw"] = _short(reco.raw_detail)
    if error:
        detail = {**(detail or {}), "error": error}
    return {"node": name, "hit": bool(reco.hit), "box": list(reco.box) if reco.box else None,
            "algorithm": str(getattr(reco.algorithm, "value", reco.algorithm)), "detail": detail}


def _find_error(value, depth=0):
    """The first "error" string anywhere in a (nested) recognition detail: custom recognitions report failures that
    way, and And/Or nodes carry their children's details."""
    if depth > 8:
        return None
    if isinstance(value, dict):
        if isinstance(value.get("error"), str) and value["error"]:
            return value["error"]
        value = list(value.values())
    if isinstance(value, (list, tuple)):
        for item in value:
            found = _find_error(item, depth + 1)
            if found:
                return found
    return None


def _jsonable(value):
    """json.dumps fallback: recognition details can carry images (And/Or sub-results)."""
    shape = getattr(value, "shape", None)
    if shape is not None:
        return f"<array {list(shape)}>"
    return str(value)


def _score(item):
    if not isinstance(item, dict):
        return None
    if isinstance(item.get("score"), (int, float)):
        return float(item["score"])
    inner = item.get("detail")
    if isinstance(inner, dict) and isinstance(inner.get("score"), (int, float)):
        return float(inner["score"])
    return None


def full_roi_override(node: dict, width: int = FRAME[0], height: int = FRAME[1]) -> dict:
    """Pipeline override that widens a node's ROI to the whole width x height frame (built-in and nikki.ui_template).

    Returns {} for And/Or (their sub-recognitions carry their own ROIs) and anything else without one. Widening
    also drops the positional constraint between a ui_template's main template and its fallback_all templates.
    """
    whole = [0, 0, int(width), int(height)]
    reco = node.get("recognition") or {}
    kind = reco.get("type") if isinstance(reco, dict) else reco
    param = reco.get("param", {}) if isinstance(reco, dict) else {}
    if kind in ("TemplateMatch", "OCR", "FeatureMatch", "ColorMatch", "NeuralNetworkDetect"):
        return {"recognition": {"type": kind, "param": {**param, "roi": whole, "roi_offset": [0, 0, 0, 0]}}}
    if kind == "Custom":
        custom = json.loads(json.dumps(param.get("custom_recognition_param") or {}))
        if not isinstance(custom, dict) or "roi" not in custom:
            return {}
        custom["roi"] = whole
        for spec in custom.get("fallback_all") or []:
            if isinstance(spec, dict) and "roi" in spec:
                spec["roi"] = whole
        return {"recognition": {"type": kind, "param": {**param, "custom_recognition_param": custom}}}
    return {}


def _short(value):
    if isinstance(value, dict):
        keep = {k: value[k] for k in ("score", "text", "template", "box", "error", "blocking", "page",
                                      "detail") if k in value}
        if isinstance(keep.get("detail"), dict):
            keep["detail"] = _short(keep["detail"])
        if isinstance(keep.get("score"), float):
            keep["score"] = round(keep["score"], 4)
        return keep or {k: value[k] for k in list(value)[:4]}
    if isinstance(value, list):
        return [_short(item) for item in value[:3]]
    return value


def agent_recognitions() -> dict:
    """The agent's custom recognitions, with their analyze unwrapped from the task-session guard."""
    if str(AGENT) not in sys.path:
        sys.path.insert(0, str(AGENT))
    # Importing maa.agent reopens the binding in AgentServer mode, after which Resource calls in this
    # process go to the wrong library and crash. registration only needs the AgentServer name, which
    # local registration never calls, so stand in a placeholder for it.
    if "maa.agent" not in sys.modules:
        import types
        package, server = types.ModuleType("maa.agent"), types.ModuleType("maa.agent.agent_server")
        package.__path__ = []

        class AgentServer:  # never used under _LOCAL_REGISTRATION
            pass

        server.AgentServer = AgentServer
        package.agent_server = server
        sys.modules["maa.agent"], sys.modules["maa.agent.agent_server"] = package, server
    import registration
    token = registration._LOCAL_REGISTRATION.set(True)  # do not register on AgentServer
    try:
        import recognition.crown  # noqa: F401
        import recognition.ui_template  # noqa: F401
    finally:
        registration._LOCAL_REGISTRATION.reset(token)
    instances = {}
    for name, cls in registration._RECOGNITION_TYPES.items():
        original = getattr(cls.analyze, "__wrapped__", cls.analyze)
        unguarded = type(cls.__name__ + "Probe", (cls,), {"analyze": original})
        instances[name] = unguarded()
    return instances


def read_frame(path: Path):
    """The saved frame at `path` as a BGR array; refused unless it is 16:9 (the resources are 1280x720 and another
    aspect would not scale to them)."""
    import cv2

    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise ProbeError(f"could not read {path}")
    height, width = image.shape[:2]
    if abs(width * 9 - height * 16) > 16:
        raise ProbeError(f"{path} is {width}x{height}, not 16:9")
    return image


def frame_controller(path: Path | None = None):
    """A controller whose every capture is the saved frame at `path`, scaled to 720p by the core like a
    live capture. It refuses every input. (The pip runtime has no MaaDbgControlUnit.)

    Its frame is replaceable: ``controller.show(image)`` makes the next capture that image (the core rescales a
    frame of another 16:9 size). Without `path` it captures nothing until shown one. Replays over many saved frames
    use one such controller through scripts/android/replay.py, never one controller or Recognizer per frame."""
    from maa.controller import CustomController

    class FrameController(CustomController):
        image = None

        def show(self, image):
            self.image = image

        def connect(self):
            return True

        def request_uuid(self):
            return f"android-probe-frame:{path}" if path is not None else "android-probe-frame"

        def screencap(self):
            if self.image is None:
                raise ProbeError("no frame shown")
            return self.image

        def start_app(self, intent):
            return False

        stop_app = start_app

        def click(self, x, y):
            return False

        def swipe(self, x1, y1, x2, y2, duration):
            return False

        def touch_down(self, contact, x, y, pressure):
            return False

        touch_move = touch_down

        def touch_up(self, contact):
            return False

        def click_key(self, keycode):
            return False

        def input_text(self, text):
            return False

        key_down = key_up = click_key

    image = read_frame(path) if path is not None else None  # before anything native exists
    controller = FrameController()
    try:
        controller.show(image)
        controller.set_screenshot_target_short_side(FRAME[1])
        if not controller.post_connection().wait().succeeded:
            raise ProbeError(f"could not load {path} as a frame" if path is not None else "could not connect")
    except BaseException:
        destroy_native(controller)
        raise
    return controller


NATIVE_DESTROYED: dict[str, int] = {}  # destroy calls destroy_native made, by maafw function (tests read it)


def destroy_native(obj) -> bool:
    """Free a maafw Tasker, Resource or Controller now instead of whenever the garbage collector gets to it (the
    binding frees them only in __del__); its __del__ then does nothing. Free a tasker before what it is bound to.

    Only an object that owns a live handle is destroyed; its handle is then cleared, and only then, so a cleared
    handle means a destroy call ran. Returns whether one did."""
    from maa.controller import Controller
    from maa.library import Library
    from maa.resource import Resource
    from maa.tasker import Tasker

    for kind, destroy in ((Tasker, "MaaTaskerDestroy"), (Resource, "MaaResourceDestroy"),
                          (Controller, "MaaControllerDestroy")):
        if isinstance(obj, kind):
            if not (getattr(obj, "_handle", None) and getattr(obj, "_own", False)):
                return False
            getattr(Library.framework(), destroy)(obj._handle)
            obj._handle = None
            NATIVE_DESTROYED[destroy] = NATIVE_DESTROYED.get(destroy, 0) + 1
            return True
    raise TypeError(f"not a maafw object: {type(obj).__name__}")


def _replay_module():
    """scripts/android/replay.py, sharing this module with it also when probe.py runs as a script (-I leaves the
    script's folder off sys.path)."""
    sys.modules.setdefault("probe", sys.modules[__name__])
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import replay
    return replay


def recognition_nodes(pattern: str | None) -> list[str]:
    """Names of pipeline nodes that recognize something (not DirectHit), optionally filtered by regex."""
    names = []
    for path in sorted((RESOURCE / "pipeline").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for name, node in data.items():
            if not isinstance(node, dict):
                continue
            reco = node.get("recognition", "DirectHit")
            kind = reco.get("type") if isinstance(reco, dict) else reco
            if kind in (None, "DirectHit"):
                continue
            if pattern and not re.search(pattern, name):
                continue
            names.append(name)
    return names


# ---------------------------------------------------------------- steps


def run_steps(device: Device, steps: list, *, out: Path | None, recognizer=None) -> list[dict]:
    """Run a gesture/steps list on one connection; held contacts are lifted whatever happens."""
    report = []
    try:
        for index, step in enumerate(steps):
            if not isinstance(step, dict) or len(step.keys() - {"contact", "ms", "steps", "hold", "note"}) != 1:
                raise ProbeError(f"step {index} is not one action: {step!r}")
            contact = int(step.get("contact", 0))
            entry = {"step": index, **step}
            started = time.perf_counter()
            if "wait" in step:
                time.sleep(check_duration(step["wait"]) / 1000)
                ok = True
            elif "capture" in step:
                frame = device.capture()
                ok = frame is not None
                if ok and out is not None:
                    out.mkdir(parents=True, exist_ok=True)
                    write_image(out / f"{step['capture']}.png", frame)
            elif "reco" in step:
                if recognizer is None:
                    raise ProbeError("reco step without a recognizer")
                entry["results"] = recognizer.run_many(list(step["reco"]))
                # A capture or recognition error is not a miss: stop before any later input relies on it.
                ok = not any(isinstance(r.get("detail"), dict) and r["detail"].get("error") or r.get("error")
                             for r in entry["results"])
            else:
                ok = _input_step(device, step, contact)
            entry["ok"] = ok
            entry["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
            report.append(entry)
            print(json.dumps(entry, ensure_ascii=False, default=_jsonable), flush=True)
            if not ok:
                raise ProbeError(f"step {index} failed: {step!r}")
    finally:
        failed = device.release_all()
        if failed:
            print(f"ERROR: could not lift contacts {failed}; check the device before sending more input",
                  file=sys.stderr, flush=True)
    if failed:
        raise ProbeError(f"contacts {failed} may still be held on the device")
    return report


def _input_step(device: Device, step: dict, contact: int) -> bool:
    if "down" in step:
        return device.down(*step["down"], contact)
    if "move" in step:
        return device.move(*step["move"], contact)
    if "up" in step:
        if int(step["up"]) not in device.held:
            raise ProbeError(f"up on contact {step['up']}, which this run has not put down")
        return device.up(int(step["up"]))
    if "drag" in step:
        return device.drag(*step["drag"], int(step.get("ms", 300)), contact, int(step.get("steps", 10)))
    if "tap" in step:
        return device.tap(*step["tap"], contact, int(step.get("hold", 0)))
    if "swipe" in step:
        return device.swipe(*step["swipe"], int(step.get("ms", 300)), contact)
    if "key" in step:
        return device.key(int(step["key"]))
    if "text" in step:
        return device.text(str(step["text"]))
    if "input" in step:
        return device.shell_input(str(step["input"]))
    raise ProbeError(f"unknown step {step!r}")


def load_steps(path: Path) -> list:
    steps = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(steps, list):
        raise ProbeError(f"{path} is not a JSON list of steps")
    return steps


# ---------------------------------------------------------------- background check

# The mobile HUD's shortcut row carries text labels (换装 at its right end, 奇想日历 among them). The quit
# confirmation (opened by BACK in the open world) leaves that row visible behind it, so it is vetoed on the same frame.
HUD_CHECK = {
    "AndroidProbe_HudLabels": {"recognition": {"type": "OCR", "param": {"roi": [600, 55, 680, 40], "expected": ["换装"]}}},
    "AndroidProbe_QuitDialog": {"recognition": {"type": "OCR", "param": {
        "roi": [440, 160, 400, 80], "expected": ["退出游戏"]}}},
    "AndroidProbe_QuitCancel": {"recognition": {"type": "OCR", "param": {
        "roi": [380, 440, 240, 80], "expected": ["^取消$"]}}},
}
# OCR merges the densely packed HUD labels into one box over the whole row, so 奇想日历 is looked for in narrow
# overlapping windows along it. In each window that reads the label, its centre is estimated from its position in the
# (short) text; the median over those windows gives the shortcut's position.
CALENDAR_LABEL_WINDOWS = {
    f"AndroidProbe_CalendarLabel{x}": {"recognition": {"type": "OCR", "param": {
        "roi": [x, 55, 90, 40], "expected": ["奇想日历"]}}}
    for x in range(600, 1191, 10)}


def hud_state(recognizer) -> dict:
    """On one frame: whether the open-world HUD shows with no quit dialog, where 奇想日历's shortcut is, and the
    quit dialog's 取消 button if that dialog is open."""
    checks = {**HUD_CHECK, **CALENDAR_LABEL_WINDOWS}
    results = recognizer.run_many(list(checks), adhoc=checks)  # one capture for all of them
    labels, quit_dialog, cancel = results[:3]
    # The guard fails closed: a quit title that could not be recognised (an error) or a visible 取消 also rules the
    # HUD out, even if the HUD labels are readable behind it.
    guard_error = _find_error(quit_dialog.get("detail")) or _find_error(cancel.get("detail"))
    state = {"hud": bool(labels["hit"] and not quit_dialog["hit"] and not cancel["hit"] and not guard_error),
             "quit_dialog": bool(quit_dialog["hit"])}
    if guard_error:
        state["guard_error"] = guard_error
    centres, tops = [], []
    for result in results[3:]:
        text = str((result.get("detail") or {}).get("text") or "")
        at = text.find("奇想日历")
        if result["hit"] and result["box"] and at >= 0:
            x, y, w, _h = result["box"]
            centres.append(x + w * (at + 2) / len(text))
            tops.append(y)
    if len(centres) >= 2:
        centres.sort()
        median = centres[len(centres) // 2]
        if all(abs(c - median) <= 25 for c in centres):  # the windows agree on where the label is
            state["calendar_icon"] = [round(median), max(0, min(tops) - 15)]  # the icon sits just above its label
    if quit_dialog["hit"] and cancel["hit"] and cancel["box"]:
        x, y, w, h = cancel["box"]
        state["quit_cancel"] = [x + w // 2, y + h // 2]
    return state
EMULATOR_OWNERS = ("BlueStacks",)


def _quartz():
    """scripts/android/mac_quartz.py (read-only window server bindings), also when probe.py runs as a script (-I leaves
    the script's folder off sys.path)."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import mac_quartz
    return mac_quartz


def _window_rows(option: int) -> list[dict]:
    import ctypes

    q = _quartz()
    cf, cg = q._cf(), q._cg()
    rows = []
    array = cg.CGWindowListCopyWindowInfo(option, 0)
    if not array:  # the window server can return NULL (e.g. no session); report the state as unknown
        return []
    try:
        for index in range(cf.CFArrayGetCount(array)):
            entry = cf.CFArrayGetValueAtIndex(array, index)

            def get(name, entry=entry):
                return cf.CFDictionaryGetValue(entry, q._cg_key(name))
            rect = q.CGRect()
            bounds = get("kCGWindowBounds")
            if not bounds or not cg.CGRectMakeWithDictionaryRepresentation(bounds, ctypes.byref(rect)):
                continue
            on_screen = get("kCGWindowIsOnscreen")
            rows.append({"id": int(q._number(get("kCGWindowNumber")) or 0),
                         "owner": q._string(get("kCGWindowOwnerName")), "layer": int(q._number(get("kCGWindowLayer")) or 0),
                         "on_screen": bool(on_screen and cf.CFBooleanGetValue(on_screen)),
                         "bounds": (rect.origin.x, rect.origin.y, rect.size.width, rect.size.height)})
    finally:
        cf.CFRelease(array)
    return rows


# Window layers that hide what is under them: normal (0), floating (3) and modal panels (8). The Dock (20), the menu
# bar (24) and system overlays (cursor, screen-sharing tools) sit higher and are mostly transparent; they are
# reported but not counted as covering.
COVERING_LAYERS = range(0, 20)


def _is_emulator_window(row) -> bool:
    return row["owner"] in EMULATOR_OWNERS and row["layer"] == 0 and row["bounds"][2] > 300 and row["bounds"][3] > 200


def mac_window_state() -> dict:
    """Where the emulator's main window is, read from the window server (no permission needed): on screen or
    not, its bounds, how much of it windows in front cover, and which application is active."""
    if sys.platform != "darwin":
        return {"available": False}
    q = _quartz()

    on_screen = _window_rows(1 | 16)  # kCGWindowListOptionOnScreenOnly | ExcludeDesktopElements, front to back
    if not on_screen:
        return {"available": False, "reason": "the window server returned no windows"}
    front = q.front_pid() if "mac_quartz" in sys.modules else -1
    state = {"available": True, "front_app": Path(q.process_path(front)).name if front > 0 else None}
    index = next((i for i, row in enumerate(on_screen) if _is_emulator_window(row)), None)
    if index is None:
        # Not on screen: minimised, hidden, on another Space, or not running. The full list (not in z-order) tells
        # whether the window still exists.
        exists = any(_is_emulator_window(row) for row in _window_rows(0))
        return {**state, "window": {"on_screen": False, "exists": exists}}
    window = on_screen[index]
    above = [row for row in on_screen[:index] if row["owner"] not in EMULATOR_OWNERS]
    covering = [row for row in above if row["layer"] in COVERING_LAYERS]
    # The first large emulator window; with one BlueStacks instance this is the one ADB drives (not checked).
    state["window"] = {"id": window["id"], "on_screen": True, "bounds": [round(v) for v in window["bounds"]]}
    # Rectangle overlap only: transparent parts of covering windows count as opaque, opaque windows above layer 19
    # are not counted, and the grid rounds edges up. An estimate, not what is visible.
    state["covered_estimate"] = round(covered_fraction(window["bounds"], [row["bounds"] for row in covering]), 3)
    state["covered_by"] = sorted({row["owner"] for row in covering
                                  if covered_fraction(window["bounds"], [row["bounds"]]) > 0})
    state["overlays_above"] = sorted({row["owner"] for row in above if row["layer"] not in COVERING_LAYERS})
    return state


def covered_fraction(target, others, cell=8) -> float:
    """Fraction of the target rectangle covered by the union of the other rectangles (grid of `cell` points)."""
    import numpy as np

    x, y, w, h = target
    cols, rows = max(1, int(w // cell)), max(1, int(h // cell))
    grid = np.zeros((rows, cols), dtype=bool)
    for ox, oy, ow, oh in others:
        c0, c1 = int(max(0, (ox - x) // cell)), int(min(cols, -(-(ox + ow - x) // cell)))
        r0, r1 = int(max(0, (oy - y) // cell)), int(min(rows, -(-(oy + oh - y) // cell)))
        if c0 < c1 and r0 < r1:
            grid[r0:r1, c0:c1] = True
    return float(grid.mean())


def frame_change(a, b) -> float:
    """Mean absolute difference of two frames (0 means identical pixels)."""
    import cv2

    return float(cv2.absdiff(a, b).mean())


CALENDAR_TITLE = "奇想日历"  # the calendar page's title (android.daily.CALENDAR)
BGCHECK_AFTER_MS = 1500  # the wait after each guarded tap before its after frame (and before the next decision)


def background_sample(device: Device, recognizer, frames: Path | None = None) -> dict:
    """One measurement: a device touch reading (nothing held, else nothing is captured and input stops), window state,
    frame freshness, and (from the HUD only) a harmless input with an unambiguous result: open 奇想日历 by its shortcut
    and close it by its back arrow, each as one guarded tap (guarded_attempt: hudtap's and pagetap's rules, two
    frames, the exposed-control check, the forbidden-word guard, the device-confirmed lift; their frames and records
    under ``frames``). A refusal or an unconfirmed tap stops input (``stop``), never followed by a raw tap. The quit
    dialog, wherever it is seen, gets no tap: input stops and the frame it was seen on is saved. A failed sampling
    capture stops input too. Whenever input was attempted, the window state is recorded again afterwards."""
    sample = {"time": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "window": mac_window_state()}
    why = touch_free(touch_reading(device))
    if why:
        return {**sample, "touch": why, "input": "nothing captured or sent", "stop": True}
    started = time.perf_counter()
    first = device.capture()
    first_ms = (time.perf_counter() - started) * 1000
    time.sleep(1)
    started = time.perf_counter()
    second = device.capture()
    sample["capture_ms"] = [round(first_ms), round((time.perf_counter() - started) * 1000)]
    if first is None or second is None:
        return {**sample, "capture": "failed", "stop": True}
    # A stale frame repeats pixel for pixel; a live scene with motion (water, foliage) does not. A static scene would
    # also repeat, so a zero here is a question, not proof of staleness.
    sample["change_1s"] = round(frame_change(first, second), 2)
    try:
        _sample_input(device, recognizer, sample, frames)
    except ProbeError as error:  # e.g. focus left the game after an input: keep what was done, stop sending
        sample.update(error=str(error), stop=True)
    finally:
        if "tap_ok" in sample:
            sample["window_after"] = mac_window_state()
    return sample


def _attempt_summary(status: int, record: dict) -> dict:
    return {"status": status, "outcome": record.get("outcome"), "screens": record.get("screens"),
            "point": record.get("point"), "touch": record.get("touch")}


def _stop_on_state(recognizer, state: dict, sample: dict, frames: Path | None, when: str) -> bool:
    """True (and ``stop``, with the frame it was read on saved) when ``state`` shows the quit dialog or its guard
    could not be evaluated: no tap there, not even 取消."""
    if "guard_error" not in state and not state["quit_dialog"]:
        return False
    what = "quit_dialog" if state["quit_dialog"] else "quit_guard_error"
    name = save_frame(frames, f"{dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f')[:-3]}-bgcheck-{when}-{what}",
                      getattr(recognizer, "last_frame", None)) if frames is not None else None
    sample.update(input=("the quit dialog is showing" if state["quit_dialog"] else
                         "the quit-dialog guard could not be evaluated") + "; nothing sent", stop=True,
                  stop_frame=name)
    return True


def _sample_input(device: Device, recognizer, sample: dict, frames: Path | None) -> None:
    if frames is not None:
        Path(frames).mkdir(parents=True, exist_ok=True)
    state = hud_state(recognizer)
    sample.update(hud=state["hud"], quit_dialog=state["quit_dialog"])
    if _stop_on_state(recognizer, state, sample, frames, "before"):
        return
    if not state["hud"] or "calendar_icon" not in state:
        sample["input"] = "skipped: the open-world HUD or its 奇想日历 shortcut is not showing"
        return
    if frames is None:
        raise ProbeError("no frames directory for the guarded taps")
    status, record = guarded_attempt(device, recognizer, HudTap("calendar"), out=frames, after_ms=BGCHECK_AFTER_MS)
    sample["open"] = _attempt_summary(status, record)
    if status == STATUS_REFUSED:
        sample.update(input="the guarded 奇想日历 tap refused; nothing sent", stop=True)
        return
    sample["tap_ok"] = status == 0
    if not sample["tap_ok"]:
        sample.update(input="the 奇想日历 tap, its lift or its after frame was not confirmed; nothing else sent",
                      stop=True)
        return
    status, record = guarded_attempt(device, recognizer, PageTap(CALENDAR_TITLE, True, None), out=frames,
                                     after_ms=BGCHECK_AFTER_MS)
    sample["close"] = _attempt_summary(status, record)
    sample["calendar_opened"] = bool((record.get("title_match") or [False])[0])
    if status == STATUS_REFUSED:
        sample.update(input="the guarded back-arrow tap on 奇想日历 refused; nothing else sent", stop=True)
        return
    sample["back_ok"] = status == 0
    if not sample["back_ok"]:
        sample.update(input="the back-arrow tap, its lift or its after frame was not confirmed; nothing else sent",
                      stop=True)
        return
    after = hud_state(recognizer)
    sample.update(hud_after=after["hud"], quit_dialog_after=after["quit_dialog"])
    _stop_on_state(recognizer, after, sample, frames, "after")


# ---------------------------------------------------------------- commands


def cmd_info(args) -> int:
    device = connect(args)
    info = {"connect_ms": round(device.connect_ms), "controller": device.controller.info,
            "resolution": list(device.controller.resolution), "focused": focused_package(device.shell)}
    for key, command in (("android", "getprop ro.build.version.release"), ("sdk", "getprop ro.build.version.sdk"),
                         ("abi", "getprop ro.product.cpu.abi"), ("wm_size", "wm size"),
                         ("density", "wm density"), ("rotation", "dumpsys input | grep -m1 -i 'orientation'")):
        info[key] = (device.shell(command) or "").strip()
    print(json.dumps(info, ensure_ascii=False, indent=1, default=str))
    return 0


def cmd_capture(args) -> int:
    device = connect(args)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    timings = []
    for index in range(args.count):
        started = time.perf_counter()
        frame = device.capture()
        timings.append(round((time.perf_counter() - started) * 1000, 1))
        if frame is None:
            raise ProbeError(f"capture {index} failed")
        name = f"{args.prefix}{'raw' if args.raw else '720'}-{index:02d}.png"
        write_image(out / name, frame)
        if args.interval:
            time.sleep(args.interval / 1000)
    print(json.dumps({"connect_ms": round(device.connect_ms), "shape": list(frame.shape),
                      "capture_ms": timings}, ensure_ascii=False))
    return 0


def _with_after(device: Device, args, action) -> int:
    try:
        ok = action()
    finally:
        failed = device.release_all()
    if failed:
        print(f"ERROR: could not lift contacts {failed}; check the device before sending more input", file=sys.stderr)
        ok = False
    if args.after:
        time.sleep(args.after_ms / 1000)
        frame = device.capture()
        if frame is not None:
            out = Path(args.after)
            out.mkdir(parents=True, exist_ok=True)
            name = f"after-{dt.datetime.now().strftime('%H%M%S-%f')[:-3]}.png"
            write_image(out / name, frame)
            print(f"after frame: {out / name}")
    print(json.dumps({"ok": ok}))
    return 0 if ok else 1


def cmd_tap(args) -> int:
    device = connect(args)
    return _with_after(device, args, lambda: device.tap(args.x, args.y, args.contact, args.hold))


def cmd_swipe(args) -> int:
    device = connect(args)
    return _with_after(device, args, lambda: device.swipe(args.x1, args.y1, args.x2, args.y2, args.duration))


def cmd_key(args) -> int:
    device = connect(args)
    return _with_after(device, args, lambda: device.key(args.keycode))


def cmd_text(args) -> int:
    device = connect(args)
    return _with_after(device, args, lambda: device.text(args.value))


# ---------------------------------------------------------------- guarded taps (hudtap, pagetap)

# hudtap: the HUD taps the agent's exposed-control check covers (actions.duck_exposed, shortcut_exposed); not the
# minimap, which that check does not cover yet (plan risk 158).
HUD_TAP_ACTIONS = ("menu", "shop", "monthly", "calendar", "dress", "camera")
# pagetap --text never OCRs the bottom-left corner of the 720p frame, where the HUD shows the game UID.
UID_CORNER_X, UID_CORNER_Y = 260, 660  # the corner: x < 260 and y > 660
# pagetap --text taps only these labels, each only on the pages (by title) where the Android task code already taps it
# as read-only navigation, by an OCR node expecting exactly that text. No claim, buy or exchange word is among them.
SURVEY_LABELS = {
    "朝夕心愿": ("奇想日历", "每日灵感"),  # daily.CARD_NODES (the card on 奇想日历), daily.TAB_NODES (the 每日灵感 tab)
    "星海拾光": ("奇想日历", "每日灵感"),  # the same nodes for the other card and tab
    "旅行秘宝": ("奇迹之旅",),  # monthly.TAB_NODES
    "旅行任务": ("奇迹之旅",),  # monthly.TAB_NODES
    "甄选礼包": ("商城",),  # shop.GIFTS_TAB (the left list entry)
    # The monthly exchange's way in (page track lead 52; shop.RESONANCE_TAB): the left column's 「共鸣商店」 under the
    # orchestrator's narrow exception to the 共鸣 danger word (pages.resonance_shop_row; resonance_check below).
    "共鸣商店": ("商城",),
    # The 共鸣商店 page's survey (lead 52; upstream MaaNikki_Shop_QuietTab): the 静谧水滴兑换 tab, only with 共鸣商店
    # selected (exchange_check); 澎湃浪花兑换 (another currency) is never a label, and a row holding 澎湃 near it refuses.
    # No card is a probe label: a card is opened only by the task, on 静谧水滴兑换 positively selected (exchange.py).
    "静谧水滴兑换": ("商城",),
    # The realm survey (page track, lead 18; no task code taps these yet): the way to a 祝福闪光幻境 level's quick
    # challenge dialog, never past it. Each is checked by realm_check as well.
    "幻境挑战": ("奇想日历",),  # the calendar's realm card (upstream ui.realm: RealmPageReady from the calendar)
    "祝福闪光幻境": ("幻境挑战",),  # upstream MaaNikki_Bless_Entrance
    "福鸣之井": ("祝福闪光幻境",),  # upstream MaaNikki_Bless_Level (BlessTarget's default, Well)
    "困难": ("祝福闪光幻境",),  # upstream MaaNikki_Bless_Difficulty
    # Another difficulty tab (page track, lead 25, for plan risk 314: frames of 困难 not selected, then selected).
    # 简单/普通/困难 sit at [724|878|1032,347] on the saved page frames; a tab tap changes the selection only.
    "普通": ("祝福闪光幻境",),
    "快速挑战": ("祝福闪光幻境", "魔物试炼幻境"),  # upstream MaaNikki_Bless_Quick: opens the dialog whose 确认 spends (never tapped)
    # The 魔物试炼 survey (page track lead 65, 2026-12-10; read-only): the realm page's list entry (upstream
    # MaaNikki_Monster_Entrance, 「魔物试炼幻境」 in the left list, roi [70,210,250,140] on PC), only on 幻境挑战; the page
    # it opens is read and left by its back arrow, no level or button on it is a label.
    "魔物试炼幻境": ("幻境挑战",),
    # The 魔物试炼 step (page track lead 76, 2026-12-11; the orchestrator 16:4x): upstream's default level row (MonsterTarget
    # Climb, MaaNikki_Monster_Level 「攀越」; selecting only) and the page's 快速挑战 (opens the quantity box, never its 确认).
    "挑战幻象贪婪囚鸟·攀越": ("魔物试炼幻境",),
    # The 素材激化 survey (page track lead 79, 2026-12-11; upstream MaaNikki_Jihua_Entrance): the realm page's list entry,
    # only on 幻境挑战; the page it opens is read and left by its back arrow.
    "素材激化幻境": ("幻境挑战",),
    # Its 「前往」 (risk 717): only on the page titled exactly 素材激化幻境, only the button at its place
    # (pages.jihua_go_row), then realm_check (no other danger row near it).
    "前往": ("素材激化幻境",),
    # The 乐园构想 survey (page track, lead 20; no task code taps it yet): the entry at the 奇迹之旅 page's bottom left,
    # inside the corner pagetap --text otherwise never reads (paradise_label).
    "乐园构想": ("奇迹之旅",),  # upstream MaaNikki_Monthly_ToParadise
    # The 乐园构想 page's 乐园纪事 tab (page track, lead 25; upstream MaaNikki_Monthly_ParadiseTaskTab), left column
    # [24,291,85,28] on the saved frames, where upstream's claims live. The page opens on 构想契约, a paid offer
    # (「立即获得」 at ~[201,437], a price): the tab is checked like the realm labels (DANGER_CHECKED), so a REALM_DANGER
    # row (立即, 购买, 领取, ...) within the margin refuses.
    "乐园纪事": ("乐园构想",),
    # The 巅峰赛 survey (page track, lead 43; upstream agent/daily/crown.py open_crown, open_summit, rewards): the way
    # from the 美鸭梨 menu to the 赛事嘉奖 list, reading only. The menu entry (upstream MaaNikki_Crown_Open; 「奇迹之冠」
    # at ~[461,349,85,22] on the saved menu frames) only on the menu titled exactly 美鸭梨; the others only on a page
    # whose title starts with 奇迹之冠 (those pages were never seen on the phone: upstream reads 「奇迹之冠搭配赛」 and
    # 「奇迹之冠巅峰赛」 as their titles). Each is checked by crown_check (realm_check, and no 速报 anywhere: the survey
    # stops at the 巅峰赛速报 layer); 开始挑战, 晶石兑换, 领取奖励 near any of them refuse (REALM_DANGER).
    "奇迹之冠": ("美鸭梨",),
    # The 星绘图册 survey (page track lead 53; upstream MaaNikki_Xinghai_OpenLookbook, 「星绘图册」 in the menu's first
    # row at ~[480,190,50,22] on the 12-10 06:40 menu frame): the menu entry only on the menu titled exactly 美鸭梨.
    "星绘图册": ("美鸭梨",),
    "奇迹之冠搭配赛": ("奇迹之冠",),  # upstream MaaNikki_Crown_MatchOpen (tapped above the label: crown_aim)
    "巅峰赛": ("奇迹之冠",),  # upstream MaaNikki_Crown_SummitTab (a template on PC; the phone's tab text assumed)
    "赛事嘉奖": ("奇迹之冠",),  # upstream ButtonMiraCrownAward (an icon on PC; its caption assumed)
}
# 乐园构想 sits in the bottom-left corner pagetap --text otherwise never reads. The game 3.0 奇迹之旅 page (12-01 frames)
# shows 「⇌ 乐园构想」 at ~[61,637,109,36], a season timer right of it (x >= 254) and the UID row below it (boxes from
# y 699). It is read by itself (paradise_label), only on the page titled exactly 奇迹之旅, in PARADISE_READ: above the
# UID row (never read: the read stops at y 690) and left of the timer. Every text OCR reads there, the raw reads below
# the hit threshold included, must be that one label, read once, inside PARADISE_PLACE (upstream's roi for the entry);
# anything else read there (UID-like digits, another label, a fragment) refuses, except the ⇌ icon left of the label:
# OCR reads it as one or two characters (digits on the saved frames, boxes x 8-82, y 644-685), accepted only as at most
# PARADISE_ICON_CHARS characters wholly inside PARADISE_ICON. On the 21 saved 3.0 奇迹之旅 page frames the read holds the
# label and that icon read and nothing else. The texts are compared in memory and never recorded (only the box and
# fixed reasons are).
PARADISE_LABEL, PARADISE_PAGE = "乐园构想", "奇迹之旅"
PARADISE_READ = [0, 615, 250, 75]
PARADISE_PLACE = [0, 630, 260, 60]
PARADISE_ICON, PARADISE_ICON_CHARS = [0, 636, 86, 54], 2
# The labels above are tapped only on the page whose whole title is the one named (pages.is_exactly), and checked by
# realm_check on both tap frames against every text row read on the whole frame (frame_rows: all rows, whitespace
# removed, matched here in Python, never through an OCR expected that could drop a merged or spaced row): a row
# within pages.FORBIDDEN_MARGIN of the target that holds a REALM_DANGER word and is not exactly the target's own label
# in its own place (own_row) refuses, as a guard. REALM_DANGER: what starts or commits something on a realm page (挑战
# anywhere: 开始挑战, a merged 「快速挑战 挑战」; a confirmation, a purchase or exchange, a spend, a sweep, 前往), and what an
# energy-shortage answer to 快速挑战 may offer instead of the count dialog (upstream confirm_unavailable reads
# 「(活跃)?能量(不足|不够)|体力(不足|不够)」; a restore with an item or a currency: 补充, 恢复, 钻石, 水晶, 花露, 使用, 获取, 开通).
# The same list guards --realm-cancel's 取消.
REALM_LABELS = frozenset({"幻境挑战", "祝福闪光幻境", "福鸣之井", "困难", "普通", "快速挑战", "魔物试炼幻境",
                          "挑战幻象贪婪囚鸟·攀越", "素材激化幻境", "前往"})
PARADISE_TAB = "乐园纪事"
# The 巅峰赛 survey's labels (SURVEY_LABELS above): the menu entry on the page titled exactly 美鸭梨, the rest on a
# page whose title starts with 奇迹之冠 (CROWN_PREFIXED), each checked by crown_check on both frames.
CROWN_MENU = "奇迹之冠"
CROWN_PREFIXED = frozenset({"奇迹之冠搭配赛", "巅峰赛", "赛事嘉奖"})
CROWN_LABELS = CROWN_PREFIXED | {CROWN_MENU}
# Upstream taps the 搭配赛 arena above its label (MatchOpen's target (240,300) over the label's roi [180,380,340,100]:
# "the label identifies the mode; the arena above it receives the click"): the tap goes CROWN_MATCH_RISE px above
# the label's top at its centre, guarded around the label and the point together.
CROWN_MATCH, CROWN_MATCH_RISE = "奇迹之冠搭配赛", 90
# A 速报 row anywhere (the 巅峰赛速报 layer, upstream MaaNikki_Crown_ReportTitle) refuses every crown label.
CROWN_REPORT = re.compile("速报")
CROWN_SUMMIT_TAB = "MaaNikki_Android_CrownSummitTab"  # pagetap --node: the 巅峰赛 icon tab (SURVEY_NODES)
CROWN_AWARD_ICON = "MaaNikki_Android_CrownAwardIcon"  # pagetap --node: the 赛事嘉奖 gift icon (SURVEY_NODES)
CROWN_AWARD_CAPTION, CROWN_CAPTION_BELOW = "赛事嘉奖", 30  # the caption's top within this many px under the icon
# Labels tapped only on the page titled exactly so (CROWN_PREFIXED: whose title starts so) and checked by
# realm_check (crown labels: crown_check) on both frames.
DANGER_CHECKED = REALM_LABELS | {PARADISE_TAB} | CROWN_LABELS
# 「共鸣商店」 (2026-12-10, the orchestrator's narrow exception): only on the page titled exactly 商城, only with its box
# wholly in the left column's rail (x 0-pages.RESONANCE_SHOP_RIGHT) and inside shop.TAB_TAP_ZONE, and the shared
# forbidden-word check lets through only the label's own row (pages.resonance_shop_row); any other row holding 共鸣 (or
# any other forbidden word) within the margin still refuses.
RESONANCE_LABEL = "共鸣商店"
# The 共鸣商店 page's survey labels: on the page titled exactly 商城 with 共鸣商店 selected in the left column
# (shop.tab_state), the label's box where upstream reads it (EXCHANGE_PLACES, with slack), no reward layer, no dialog
# button on the frame, and as the guard no row holding 澎湃 (the other currency's tab or price) within
# EXCHANGE_SURGE_CLEAR px of the label's box (the shared forbidden words: the usual margin).
EXCHANGE_LABELS = {"静谧水滴兑换": [125, 75, 175, 225]}
EXCHANGE_SURGE = re.compile("澎湃")
EXCHANGE_SURGE_CLEAR = 12
REALM_DANGER = re.compile("挑战|确认|确定|注入|购买|兑换|消耗|扫荡|前往|领取|充值|立即|补充|恢复|钻石|水晶|花露|使用|获取|开通|不足|不够")
REALM_GUARD = "REALM_DANGER"
# A row that holds a REALM_DANGER word but is no control: the 活跃能量 refill timer the game 3.0 calendar shows right
# above its realm card (「10:49:12后全部恢复」, 2026-12-01 frames), matched as the whole row only.
REALM_INERT = re.compile(r"^\d{1,2}:\d{2}:\d{2}后全部恢复$")
# 快速挑战's own cost label (the maintainer, 2026-12-05 21:45, 「允许点」: one tap to see the dialog behind 快速挑战): on
# device slot 1 the 祝福闪光幻境 page read 「收取奖励消耗：40」 at [805,603,196,27], above and right of 快速挑战 at
# [706,648,129,34], and realm_check refused the label for it (消耗). For that label only, one row that is exactly the
# fixed text and digits, every observed box of it at that place relative to the label's box (REALM_COST_OFFSET, within
# REALM_COST_SLACK px, its size within REALM_COST_SIZE_SLACK), is not taken as a danger; a second such row, the text
# with anything else in it, split from its digits, or elsewhere still refuses, as does every other danger row.
REALM_COST_LABEL = "快速挑战"
REALM_COST = re.compile(r"^收取奖励消耗[：:]\d{1,3}$")
REALM_COST_OFFSET = (99, -45)  # the cost row's top-left minus the label's, device slot 1
REALM_COST_SIZE = (196, 27)
REALM_COST_SLACK, REALM_COST_SIZE_SLACK = 12, (40, 10)
# layertap --realm-cancel: the quick challenge dialog's 取消 (upstream MaaNikki_Bless_Cancel, left of 确认 on PC; on
# the phone the dialog is 「试炼奖励」, below). A page label is never tapped while a dialog button is read
# (realm_check: a dialog is open; DIALOG_BUTTON).
REALM_CONFIRM_CLEAR = 100
DIALOG_BUTTON = re.compile("^(取消|确认|确定)$")
# The dialog behind 快速挑战 as device slot 2 showed it (2026-12-06 00:32, three frames, game 3.0.1): titled
# 「试炼奖励」, the line 「注入活跃能量换取试炼奖励」 under it, 「换取次数」 with a |< - 1 + >| stepper, the cost line
# 「消耗40活跃能量，领取奖励1次」, then 「取消」 at the lower left and the commit button 「注入活跃能量」 (a 「2倍」 badge
# above its right end) on one row; the 祝福闪光幻境 page beneath, dimmed, still reads. The commit button is not 确认.
# --realm-cancel takes it only when it identifies itself (orchestrator, 12-06 after the first attempt): each TRIAL_ROWS text read exactly
# once, every box of it within TRIAL_TOLERANCE of its place; no other row anywhere holding a dialog's title or button
# wording (TRIAL_OTHER: a second dialog or button row); the tap point (取消's centre) at least REALM_CONFIRM_CLEAR from
# the commit button's every box and from any 「N倍」 badge; the buttons on one row. The quit dialog counts only by its
# own title here (foreign_layer's quit_by_title): its 取消 node alone matched this dialog's 取消 and refused the first
# attempt. The guard around 取消 ignores the cost line only as exactly TRIAL_COST at its place (33 px above 取消), and only when no second
# line reads as TRIAL_COST (Codex p8-unit1-r1, 7).
TRIAL_TITLE, TRIAL_LINE, TRIAL_CANCEL, TRIAL_COMMIT = "试炼奖励", "注入活跃能量换取试炼奖励", "取消", "注入活跃能量"
TRIAL_ROWS = {TRIAL_TITLE: (581, 163, 116, 35), TRIAL_LINE: (482, 225, 304, 28), TRIAL_CANCEL: (446, 483, 72, 41),
              TRIAL_COMMIT: (697, 483, 188, 37)}
TRIAL_TOLERANCE = 24
TRIAL_OTHER = re.compile("取消|确认|确定|注入|试炼奖励|提示|退出")
TRIAL_BADGE = re.compile(r"^\d+倍$")
TRIAL_COST = re.compile(r"^消耗\d{1,3}活跃能量[，,]领取奖励\d{1,2}次$")
TRIAL_COST_PLACE = (496, 422, 293, 28)
# Pages a modal may be read over (foreign_layer's ``over``): the dig choice over the dig page, the quick challenge
# dialog over the 祝福闪光幻境 page; each only with that exact title (pages.is_exactly), never another page.
DIG_PAGE_TITLE, BLESS_PAGE_TITLE = "美鸭梨挖掘", "祝福闪光幻境"
MONSTER_PAGE_TITLE = "魔物试炼幻境"
# pagetap --node taps only these recognition nodes, each only on the screen named here, as the task code taps it
# (pages.tap_on_page with exact=True: the page whose whole title is this one, whitespace aside; for the nodes in
# SURVEY_MODALS, kind="modal": the recognised modal of that name), with the task's own check on both frames
# (survey_check). Never the 兑换码 field, its clear X or the modal's 使用; nothing on the dig page but its back arrow.
SURVEY_NODES = {
    "MaaNikki_Android_MenuMail": "美鸭梨",  # mailbox.MENU_MAIL: the mail entry of the 美鸭梨 menu (a template)
    "MaaNikki_Android_MenuSettings": "美鸭梨",  # redeem.MENU_SETTINGS: the gear on the menu's bottom bar
    "MaaNikki_Android_SettingsOtherTab": "设置",  # redeem.OTHER_TAB: only while 设置 shows 图像 (redeem.image_view)
    "MaaNikki_Android_RedeemRowUse": "设置",  # redeem.ROW_USE: only on 其他 with the 兑换码 row whole (redeem.row_use)
    "MaaNikki_Android_ModalClose": "兑换奖励",  # actions.MODAL_CLOSE on the 兑换奖励 modal, no banner (redeem.quiet)
    "MaaNikki_Android_MenuDig": "美鸭梨",  # dig.MENU_DIG (page 1 only): dig's words clear, no reward layer (dig.guarded)
    "MaaNikki_Android_DigHarvestAll": "美鸭梨挖掘",  # the dig page's 一键收获 button: harvest_check (survey only)
    # The 巅峰赛 tab (crown.SUMMIT_TAB): an icon tab in the 搭配赛 page's left column (12-08 19:16: the crown at
    # [29,444,60,60], no caption; upstream's ButtonMiraCrownRank template at 1.2x matched 0.93), on the page titled
    # exactly 奇迹之冠; crown_check (realm danger words, no 速报 row).
    "MaaNikki_Android_CrownSummitTab": "奇迹之冠",
    # The 巅峰赛 page's 赛事嘉奖 button (12-08 19:18): the gift icon [1187,581,40,40] above its caption 「赛事嘉奖」
    # [1157,632,97,28]; a tap on the caption did nothing. Tapped at the icon's centre (crown_icon_aim), guarded
    # around that point (the 晶石兑换 caption ends 29 px above the icon's box, 49 px above the point) with the caption
    # read right under the icon (crown_icon_check).
    "MaaNikki_Android_CrownAwardIcon": "奇迹之冠",
    # D, the 星绘图册 like (orchestrator 12-10 after the maintainer's 12-09 approval; page track lead 53): the thumb at
    # the top right of the first card of the first screen, only on 星绘图册 as it opens, by like_check.
    "MaaNikki_Android_LookbookLike": "星绘图册",
}
SURVEY_MODALS = frozenset({"MaaNikki_Android_ModalClose"})
# The dig harvest survey (no task code taps these yet): the dig page's 「一键收获」 button (its label, OCR'd 「键收获」
# under the round check icon on the saved frames), and the PC flow's choice modal (Gameplay.dig): its 「确认收获」
# (tapped) and 「再次挖掘」 (never tapped; required on the same frame as the proof it is that modal). They are no
# pipeline nodes: each name stands for SURVEY_OCR_BASE (actions.EXPOSED_TEXT, a generic OCR node) recognised with
# the roi and expected of SURVEY_OCR (survey_recognize), as find_label and the tasks' blank_at_dismiss read text; a
# later product step can lift each entry into a real node of that name.
DIG_HARVEST_ALL = "MaaNikki_Android_DigHarvestAll"
DIG_GATHER_CONFIRM, DIG_AGAIN = "MaaNikki_Android_DigGatherConfirm", "MaaNikki_Android_DigAgain"
DIG_CHOICE_TEXT = "MaaNikki_Android_DigChoiceText"
# The harvest choice as device slot 1 showed it (2026-12-05 21:46-21:55, 11 frames, game 3.0.1): the dialog's title
# 「挖掘产出」 ~[568,165,138,40], 「确认收获」 ~[437,557,132,40], 「再次挖掘」 ~[708,559,132,38]. The dialog identifies itself
# by these (orchestrator 12-05 21:57): the dimmed page beneath it is not read (its title OCRs differently on every
# frame). Each must lie within CHOICE_PLACE_TOLERANCE of its place (every box edge).
CHOICE_TITLE_TEXT = "挖掘产出"
CHOICE_TITLE_BOX = (568, 165, 138, 40)
CHOICE_CONFIRM_BOX = (437, 557, 132, 40)
CHOICE_AGAIN_BOX = (708, 559, 132, 38)
CHOICE_PLACE_TOLERANCE = 24
SURVEY_OCR_BASE = "MaaNikki_Android_ExposedText"  # actions.EXPOSED_TEXT (resource_android/pipeline/android.json)
SURVEY_OCR = {
    DIG_HARVEST_ALL: {"roi": [1120, 590, 160, 120], "expected": "^一?键收获$"},
    DIG_GATHER_CONFIRM: {"roi": [0, 0, 1280, 720], "expected": "^确认收获$"},
    DIG_AGAIN: {"roi": [0, 0, 1280, 720], "expected": "^再次挖掘$"},
    # The choice's own title and any other dialog wording on the whole frame (a second dialog, a second button row).
    DIG_CHOICE_TEXT: {"roi": [0, 0, 1280, 720], "expected": "挖掘产出|确认|取消|确定"},
}
# 一键收获 is tapped on its round icon, not on the label: the label is a caption under the icon (the masked view of
# p7/s4-0104/03-dig), the icon is the button for certain. On both saved frames the label's OCR box ends at x 1249 and
# y 696 (its top and left vary with whether 「一」 is read: [1166,661,83,35], [1166,663,83,33]) and the icon's centre
# is (1197,636), ~33 px in radius: the tap point is that offset from the label box's bottom-right corner.
HARVEST_ICON_FROM_LABEL = (52, 60)  # px left of the label box's right edge, px above its bottom edge
HARVEST_ICON_HALF = 33  # the icon's half size: the guard box is the icon's square joined with the label box
HARVEST_POINT_REGION = (1150, 590, 1245, 700)  # x0, y0, x1, y1 (inclusive): where the tap point must fall
# The choice modal's two buttons are side by side on PC (确认收获 left of 再次挖掘, ~200 px apart).
CHOICE_ROW_DY = 40  # the two buttons' centres differ by less than this vertically
CHOICE_AGAIN_CLEAR = 100  # 再次挖掘's box at least this far from the tap point
# A row read by a word list counts as the target's own label only with every box edge within this of the target's.
OWN_ROW_EDGE = 8
# layertap --reward taps only within this of one of the tasks' dismissal points (dismiss_points), and only where the
# pixels around the point are plain on both frames (patch_plain). Measured (one replay, 2026-12-05) on the 10 saved
# 「恭喜获得」 frames (all over 奇迹之旅: monthly run 1 and the 2.11/3.0 monthly stops; daily.is_reward_layer and
# monthly.is_reward_layer both true, no OCR text within the margin of any of the three points): in the 33x33 patch the
# grey std is at most 10.43 (redeem's point; daily's 8.96, monthly's 7.66) and Canny(60,150) finds 0 edge pixels at
# every point; the undimmed dig page (p7 frames) reads std 11.1/14.6/7.5 and 0 edges there. A drawn icon or button
# gives a std far above and tens of edge pixels (a dust mote of a few px, seen near monthly's point, stays below 8).
DISMISS_POINT_TOLERANCE = 3
PATCH_HALF = 16
PATCH_CANNY = (60, 150)
PATCH_MAX_STD = 16.0
PATCH_MAX_EDGES = 8
# Where the game shows the UID or something as sensitive (1280x720): the HUD's bottom-left corner, the 美鸭梨 menu's
# profile panel, the top-right counter row. A layertap point within pages.FORBIDDEN_MARGIN of one is refused.
UID_REGIONS = ([0, 661, 260, 59], [900, 290, 280, 45], [1150, 15, 110, 35])
# The labels the tasks' own guards get in the records (never the OCR'd line): dig.DIG_WORDS near the target, and the
# shop's price zones over a 商城-like page's back arrow (pages.shop_arrow_clear).
DIG_GUARD, SHOP_GUARD = "dig.DIG_WORDS", "shop.arrow_clear"
# After the tap, as the agent's Runtime._device_touch_released for a tap: this many short device reads.
RELEASE_READS, RELEASE_PAUSE_S = 6, .15
GUARD_UNCHECKED = "检查不了要点的地方附近有没有危险按钮"  # what pages' guards return when their OCR could not run
ATTEMPTS_FILE = "attempts.jsonl"
# Exit statuses: nothing sent; sent but the tap or its lift was not confirmed; sent and its lift confirmed, but the
# after frame is missing.
STATUS_REFUSED, STATUS_UNCONFIRMED, STATUS_NO_AFTER_FRAME = 1, 3, 4
# The longest time from requesting the confirming capture to posting the tap (Device.tap checks it last: after its own
# focus query and the intent log write, right before post_click). Not measured yet: it covers the capture, the
# confirming frame's recognition (the screen reading, the exposed-control check, the full-frame forbidden-word OCR),
# saving that frame, one `dumpsys input` read and the final focus query; each attempt records confirm_to_send_ms so
# the first device session can set it from the real figure.
CONFIRM_DEADLINE_S = 3.0
# Created before each guarded tap and removed once the device showed its lift: a tap whose lift was never shown (even
# after an explicit UP, or the probe interrupted or killed in between) leaves it, and every later input command
# refuses while this file exists, until a reading shows nothing held and the operator passes --clear-touch-marker.
TOUCH_MARKER = ROOT / ".build" / "android" / "probe-touch-unresolved.json"
PROBE_CONTACT = 0  # the contact every guarded tap uses


class TapRefused(ProbeError):
    """A guarded tap refused before anything was sent; ``stage`` names the step that refused."""

    def __init__(self, reason: str, stage: str):
        super().__init__(reason)
        self.stage = stage


def _android():
    """The agent's Android modules the guarded taps share with the agent (imported on first use)."""
    if str(AGENT) not in sys.path:
        sys.path.insert(0, str(AGENT))
    from types import SimpleNamespace

    from android import (actions, daily, dig, jihua, monthly, pages, photo, realm, redeem, reward_layer, shop, signin,
                         target, touch_point)
    return SimpleNamespace(actions=actions, daily=daily, dig=dig, jihua=jihua, monthly=monthly, pages=pages, photo=photo,
                           realm=realm, redeem=redeem, reward_layer=reward_layer, shop=shop, signin=signin,
                           target=target, touch_point=touch_point)


def guard_label(found) -> str | None:
    """The forbidden-word guard's finding as a fixed label, never the OCR'd line it read: the pattern of
    pages.FORBIDDEN_WORDS that the finding matches, "unchecked" when the guard's OCR could not run, "unnamed" for
    anything else; None when nothing was found."""
    if not found:
        return None
    if found == GUARD_UNCHECKED:
        return "unchecked"
    for word in _android().pages.FORBIDDEN_WORDS.split("|"):
        if re.search(word, found):
            return word
    return "unnamed"


def survey_check(node: str | None, screen, image, recognize, target, *, back: bool = False,
                 label: str | None = None) -> tuple[str | None, str | None]:
    """``(refusal, guard)`` of the task's own rule for a pagetap target on one frame (``node``, or ``back`` for the back
    arrow), as the task code checks it on both tap frames: a fixed refusal reason, or a guard label (DIG_GUARD,
    SHOP_GUARD, "unchecked") for the task's own guard; (None, None) when clear.

    redeem.OTHER_TAB only on 设置 (titled exactly that) showing 图像 (redeem.image_view, as open_other taps it);
    redeem.ROW_USE only on 其他 with the 兑换码 row whole, its 使用 lined up with its label (redeem.other_view,
    redeem.row_use: a row cut by the list's fade is refused, never swiped here); the 兑换奖励 modal's ✕ only where that
    modal's ✕ matches (redeem.MODAL_CLOSE_BOX, as redeem.foreign tells another popup's close mark) and with no result
    banner (redeem.quiet, as to_hud closes it); dig.MENU_DIG as dig.guarded taps it (dig_guard); DIG_HARVEST_ALL
    by harvest_check (``target``: its label box); a DANGER_CHECKED ``label`` by realm_check. A back arrow: back_check."""
    m = _android()
    redeem, dig = m.redeem, m.dig
    if back:
        return back_check(screen, image, recognize, target)
    if label == m.pages.JIHUA_GO_LABEL and not m.pages.jihua_go_row(screen, label, target):
        return "前往 is not the 素材激化幻境 page's button at its place (risk 717)", None
    if label in CROWN_LABELS:
        return crown_check(recognize, label, target)
    if label in DANGER_CHECKED:
        return realm_check(recognize, label, target)
    if label == RESONANCE_LABEL:
        return resonance_check(screen, target)
    if label in EXCHANGE_LABELS:
        return exchange_check(screen, image, recognize, label, target)
    if label == PARADISE_LABEL and m.reward_layer.layer_evidence(recognize):
        return "a reward layer is read on the frame (or its check could not run)", None
    if node == redeem.OTHER_TAB and not redeem.image_view(screen, recognize):
        return "the settings page is not titled exactly so or does not show its image tab", None
    if node == redeem.ROW_USE and not (redeem.other_view(screen, recognize) and redeem.row_use(recognize) is not None):
        return "the redeem-code row is not whole on the other tab (its button not lined up with its label)", None
    if node == m.actions.MODAL_CLOSE:
        if not m.actions._near(target, list(redeem.MODAL_CLOSE_BOX)):
            return "the close mark is not where the redeem modal's is (another popup's?)", None
        if image is None or not redeem.quiet(image):
            return "a result banner shows over the modal (or the frame is missing)", None
    if node == dig.MENU_DIG:
        return dig_guard(recognize, target)
    if node == DIG_HARVEST_ALL:
        return harvest_check(recognize, target)
    if node == CROWN_SUMMIT_TAB:
        return crown_check(recognize, None, target)
    if node == CROWN_AWARD_ICON:
        return crown_icon_check(recognize, target)
    if node == LOOKBOOK_LIKE:
        return like_check(screen, image, recognize, target)
    return None, None


# D, the 星绘图册 like: the task's own rule (agent/android/lookbook.py): lookbook.view_refusal on each tap frame
# (星绘图册 as it opens, the votes and the first card's count read once, no layer or dialog) with the first card's
# thumb not liked yet (a red thumb is never tapped: that would take the like back), and the node's box on the judged
# glyph within lookbook.NODE_AGREE. The votes and the count must also read the same on both tap frames (PageTap).
LOOKBOOK_LIKE = "MaaNikki_Android_LookbookLike"


def like_check(screen, image, recognize, target) -> tuple[str | None, str | None]:
    """The like thumb's rule on one frame (see LOOKBOOK_LIKE); fixed reasons only."""
    from android import lookbook
    view, why = lookbook.view_refusal(screen, image, recognize)
    if view is None:
        return why, None
    if view.thumb != lookbook.UNLIKED:
        return "第一张卡已经点过赞（红色拇指），不点", None
    thumb, _why = lookbook.thumb_unliked(image)
    if target is None or thumb is None \
            or any(abs(a - b) > lookbook.NODE_AGREE for a, b in zip(list(target)[:2], thumb[:2])):
        return "the thumb found is not the first card's", None
    return None, None


def like_numbers(rows) -> tuple[list[int], list[int]]:
    """``(votes, counts)`` read on a frame's rows (lookbook.numbers)."""
    from android import lookbook
    return lookbook.numbers(rows)


def resonance_check(screen, target) -> tuple[str | None, str | None]:
    """The 共鸣商店 label's own rule on one frame: the page titled exactly 商城, the label's whole box in the left rail
    and inside shop.TAB_TAP_ZONE (as shop.tab_reachable)."""
    m = _android()
    if not m.pages.is_exactly(screen, m.pages.RESONANCE_SHOP_TITLE):
        return "the page is not titled exactly 商城", None
    box = list(target) if target is not None else None
    if box is None or len(box) != 4 or box[0] < 0 or box[0] + box[2] > m.pages.RESONANCE_SHOP_RIGHT:
        return "the label is not wholly in the left column (x 0-130)", None
    if not m.shop.tab_reachable(box):
        return "the label is outside the left column's tap zone", None
    return None, None


def exchange_check(screen, image, recognize, label, target) -> tuple[str | None, str | None]:
    """A 共鸣商店 page survey label on one frame (see EXCHANGE_LABELS)."""
    m = _android()
    if not m.pages.is_exactly(screen, m.shop.TITLE):
        return "the page is not titled exactly 商城", None
    if image is None or m.shop.tab_state(image, recognize, m.shop.RESONANCE_TAB) != "selected":
        return "共鸣商店 is not the selected tab of the left column (or the frame is missing)", None
    if target is None or not _inside(list(target), EXCHANGE_LABELS[label]):
        return "the label is not where the page shows it", None
    if m.reward_layer.layer_evidence(recognize):
        return "a reward layer is read on the frame (or its check could not run)", None
    rows = frame_rows(recognize)
    if not rows:
        return "the whole-frame text check could not run or read nothing", None
    if any(DIALOG_BUTTON.match(text) for text, _box in rows):
        return "a dialog's button is read on the frame (a dialog is open)", None
    x, y, w, h = target
    clear = [x - EXCHANGE_SURGE_CLEAR, y - EXCHANGE_SURGE_CLEAR, w + 2 * EXCHANGE_SURGE_CLEAR,
             h + 2 * EXCHANGE_SURGE_CLEAR]
    if any(EXCHANGE_SURGE.search(text) and _overlap(box, clear) for text, box in rows):
        return None, "SURGE"
    return None, None


def _overlap(a, b) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def frame_rows(recognize, boxes: bool = False) -> list | None:
    """Every text row read on the whole frame minus the UID corner (ocr_rects, as find_label reads: the generic text
    OCR with no expected of its own), each ``(text without whitespace, box)`` with the larger box of a row read in two
    overlapping regions (the same text in the same place: another text is another row, even overlapping, so a spaced
    确 认 inside 取消's box is a second row); with ``boxes`` each ``(text, box, every box it was read at)``, for the
    checks that must hold against every observed box (a clearance, a margin). None when a read could not run. The texts
    stay in memory only."""
    actions = _android().actions
    rows = []
    for rect in ocr_rects():
        result = recognize(actions.EXPOSED_TEXT, {"roi": list(rect)})
        if result is None:
            return None
        for text, box in actions._blocks(result):
            if in_uid_corner(box):
                continue
            same = next((index for index, (seen_text, seen, _all) in enumerate(rows)
                         if seen_text == text and _same_block(seen, box)), None)
            if same is None:
                rows.append((text, box, [box]))
                continue
            seen_text, seen, every = rows[same]
            every.append(box)
            if box[2] * box[3] > seen[2] * seen[3]:
                rows[same] = (text, box, every)
    return rows if boxes else [(text, box) for text, box, _all in rows]


def danger_near(rows, around, own=None, label=None) -> bool:
    """A row within pages.FORBIDDEN_MARGIN of ``around`` holding a REALM_DANGER word, other than ``own`` (the target's
    own row: exactly ``label`` in its own place, own_row) and other than a REALM_INERT row (the refill timer). ``rows``
    may carry every observed box of a row (frame_rows(boxes=True)): each counts."""
    pages = _android().pages
    pattern = None if label is None else "^" + re.escape(label) + "$"
    for row in rows:
        text, every = row[0], (row[2] if len(row) > 2 else [row[1]])
        if not REALM_DANGER.search(text) or REALM_INERT.match(text):
            continue
        for box in every:
            # an icon target (label None) has no own row: every danger row within the margin counts
            if pages._within_margin(box, around) and not (own is not None and pattern is not None
                                                           and own_row(text, box, pattern, own)):
                return True
    return False


def near_uid_corner(box) -> bool:
    """Whether ``box`` lies within pages.FORBIDDEN_MARGIN of the UID corner that is never read: a label there may be
    the readable part of a longer one (「确认取消」 cut to 「取消」), and its surroundings cannot all be checked."""
    margin = _android().pages.FORBIDDEN_MARGIN
    x, y, w, h = box
    return x < UID_CORNER_X + margin and y + h > UID_CORNER_Y - margin


def realm_check(recognize, label, target, rows=None) -> tuple[str | None, str | None]:
    """A realm survey label on one frame: no reward layer read (reward_layer.layer_evidence; a check that could not run counts);
    the whole frame's rows read (frame_rows: a read that could not run, or that read no row at all, refuses: these
    pages always show text, so an empty read is a failed one); no dialog button (取消, 确认, 确定 as a whole row) read
    anywhere (a dialog is open over the page); and, as the guard, no REALM_DANGER row within pages.FORBIDDEN_MARGIN of
    ``target`` but the label's own (danger_near)."""
    m = _android()
    if m.reward_layer.layer_evidence(recognize):
        return "a reward layer is read on the frame (or its check could not run)", None
    if rows is None:  # ``rows``: frame_rows(boxes=True) already read on this frame by the caller (crown_check)
        rows = frame_rows(recognize, boxes=True)
    if rows is None:
        return "the whole-frame text check could not run", None
    if not rows:
        return "the whole-frame text check read nothing (taken as a failed read)", None
    if any(DIALOG_BUTTON.match(row[0]) for row in rows):
        return "a dialog's button is read on the frame (a dialog is open)", None
    if near_uid_corner(target):
        return "the label lies at the edge of the unread UID corner", None
    if label == REALM_COST_LABEL:
        rows = without_cost_row(rows, target)
    return (None, REALM_GUARD) if danger_near(rows, target, target, label) else (None, None)


def crown_check(recognize, label, target, rows=None) -> tuple[str | None, str | None]:
    """A crown survey label on one frame: realm_check (no reward layer, the whole frame read, no dialog button, the
    UID corner's edge, no REALM_DANGER row within the margin of ``target`` but the label's own), and no row holding
    速报 anywhere (the 巅峰赛速报 layer: the survey stops there, nothing tapped). For 奇迹之冠搭配赛 ``target`` is the
    label's box; the guard covers the label and the tap point above it (crown_aim)."""
    # The whole frame is read once (realm_check takes the rows): a second read pushed the confirming frame past
    # actions.CONFIRM_DEADLINE_S on the device (12-08 19:15, nothing sent).
    if rows is None:
        rows = frame_rows(recognize, boxes=True)
    if rows is None:
        return "the whole-frame text check could not run", None
    if any(CROWN_REPORT.search(row[0]) for row in rows):
        return "a 速报 row is read on the frame (the summit report layer: nothing is tapped)", None
    # No crown label holds a REALM_DANGER word, so the own-row exception (the label's box) is not needed when the
    # guard box is the label and the point above it together.
    return realm_check(recognize, label, crown_aim(target)[1] if label == CROWN_MATCH else target, rows)


def crown_icon_check(recognize, icon) -> tuple[str | None, str | None]:
    """The 赛事嘉奖 icon on one frame: crown_check around the tap point (the icon's centre, crown_icon_aim), and the
    caption 「赛事嘉奖」 read once on the whole frame, its top within CROWN_CAPTION_BELOW px under the icon's bottom and
    its centre within the icon's width."""
    rows = frame_rows(recognize, boxes=True)
    if rows is None:
        return "the whole-frame text check could not run", None
    captions = [row[1] for row in rows if row[0] == CROWN_AWARD_CAPTION]
    x, y, w, h = icon
    if len(captions) != 1 or not (0 <= captions[0][1] - (y + h) <= CROWN_CAPTION_BELOW
                                  and x <= captions[0][0] + captions[0][2] / 2 <= x + w):
        return "the 赛事嘉奖 caption is not read once right under the icon", None
    return crown_check(recognize, None, crown_icon_aim(icon)[0], rows)


def crown_icon_aim(icon) -> tuple[list[int], list[int]]:
    """``(tap box, guard box)`` for the 赛事嘉奖 icon box: its centre pixel, both."""
    x, y, w, h = icon
    point = _point_box((x + (w - 1) // 2, y + (h - 1) // 2))
    return point, point


def crown_aim(label) -> tuple[list[int], list[int]]:
    """``(tap box, guard box)`` for the 奇迹之冠搭配赛 label box: a one-pixel box CROWN_MATCH_RISE px above the label's
    top at its centre (upstream taps the arena above the label), and the label joined with that point."""
    x, y, w, h = label
    point = (x + (w - 1) // 2, max(0, y - CROWN_MATCH_RISE))
    return _point_box(point), _union(label, _point_box(point))


def cost_row_at(row, target) -> bool:
    """Whether ``row`` (text, box, every box) is 快速挑战's own cost label at its place relative to ``target`` (the
    label's box): exactly REALM_COST, every observed box within REALM_COST_SLACK of REALM_COST_OFFSET from the
    label's top-left and of REALM_COST_SIZE within REALM_COST_SIZE_SLACK."""
    text, every = row[0], (row[2] if len(row) > 2 else [row[1]])
    if not REALM_COST.match(text):
        return False
    (dx, dy), (w, h) = REALM_COST_OFFSET, REALM_COST_SIZE
    return all(abs(box[0] - target[0] - dx) <= REALM_COST_SLACK and abs(box[1] - target[1] - dy) <= REALM_COST_SLACK
               and abs(box[2] - w) <= REALM_COST_SIZE_SLACK[0] and abs(box[3] - h) <= REALM_COST_SIZE_SLACK[1]
               for box in every)


def without_cost_row(rows, target) -> list:
    """``rows`` without 快速挑战's own cost label when exactly one row reads as REALM_COST and it is at its place
    (cost_row_at); otherwise ``rows`` unchanged (two cost rows, or one elsewhere, stay and refuse)."""
    costs = [row for row in rows if REALM_COST.match(row[0])]
    if len(costs) != 1 or not cost_row_at(costs[0], target):
        return rows
    return [row for row in rows if row is not costs[0]]


def dig_guard(recognize, target) -> tuple[str | None, str | None]:
    """dig.guarded on one frame: no reward layer read (reward_layer.layer_evidence; a check that could not run counts) and no
    dig.DIG_WORDS label within pages.FORBIDDEN_MARGIN of ``target`` (dig.dig_word_near)."""
    dig = _android().dig
    if _android().reward_layer.layer_evidence(recognize):
        return "a reward layer is read on the frame (or its check could not run)", None
    found = dig.dig_word_near(recognize, target)
    return (None, "unchecked" if found == GUARD_UNCHECKED else DIG_GUARD) if found else (None, None)


def back_check(screen, image, recognize, target) -> tuple[str | None, str | None]:
    """The task code's rule for the back arrow of the page observed on this frame (its own title, whatever --title
    prefix was given): a 商城-like title (pages.shop_like) needs the shop's price check (pages.shop_arrow_clear, as
    every task's back arrow on such a page); a title starting with 设置 is left only titled exactly 「设置」 on its 其他
    tab (redeem.other_view, as redeem.to_hud); a title starting with 美鸭梨挖掘 only exactly that, with the queue header
    and counter read (dig.dig_ready) and dig_guard, and 美鸭梨 with dig_guard (dig.to_hud on both pages)."""
    m = _android()
    pages, redeem, dig = m.pages, m.redeem, m.dig
    if pages.shop_like(screen.title):
        try:
            if not pages.shop_arrow_clear(image, recognize):
                return "the shop's back arrow is not recognised for its price check", None
        except pages.GuardRefusal:  # a price zone over the arrow, or the price check could not run
            return None, SHOP_GUARD
    if pages.is_page(screen, redeem.SETTINGS) and not redeem.other_view(screen, recognize):
        return "settings is left only titled exactly so on its other tab (the redeem-code row read)", None
    if pages.is_page(screen, dig.DIG):
        if not pages.is_exactly(screen, dig.DIG):
            return "the page's title starts like the dig page's but is not exactly it", None
        if not dig.dig_ready(image, recognize):
            return "the dig page's queue header and counter are not read", None
        return dig_guard(recognize, target)
    if pages.is_exactly(screen, dig.MENU):
        return dig_guard(recognize, target)
    return None, None


# ---- the dig harvest survey targets (pagetap --node DIG_HARVEST_ALL, layertap --dig-confirm, layertap --reward)

def survey_recognize(recognize, node):
    """``node`` recognised on this frame: a SURVEY_OCR name as SURVEY_OCR_BASE with that entry's roi and expected,
    any other name as the pipeline node it is."""
    if node in SURVEY_OCR:
        return recognize(SURVEY_OCR_BASE, dict(SURVEY_OCR[node]))
    return recognize(node)


def _ocr_boxes(result) -> list | None:
    """The boxes of every row an OCR node read (its filtered results, else its one hit), never their text; None when
    the recognition could not run."""
    if result is None:
        return None
    rows = list(getattr(result, "filtered_results", None) or [])
    if rows:
        return [[int(v) for v in row.box] for row in rows if getattr(row, "box", None) is not None]
    return [[int(v) for v in result.box]] if _android().actions._hit(result) else []


def _point_box(point) -> list[int]:
    return [int(point[0]), int(point[1]), 1, 1]


def _box_distance(point, box) -> float:
    """The distance from ``point`` to the nearest pixel of ``box`` (0 inside it)."""
    x, y, w, h = box
    dx = max(x - point[0], 0, point[0] - (x + w - 1))
    dy = max(y - point[1], 0, point[1] - (y + h - 1))
    return math.hypot(dx, dy)


def _union(a, b) -> list[int]:
    x0, y0 = min(a[0], b[0]), min(a[1], b[1])
    return [x0, y0, max(a[0] + a[2], b[0] + b[2]) - x0, max(a[1] + a[3], b[1] + b[3]) - y0]


def harvest_aim(label) -> tuple[list[int], list[int]]:
    """``(tap box, guard box)`` for the 一键收获 label box: a one-pixel box on the round icon above the label
    (HARVEST_ICON_FROM_LABEL from the label box's bottom-right corner), and the icon's square joined with the label
    box, around which no forbidden or dig word may lie."""
    x, y, w, h = label
    px, py = x + w - HARVEST_ICON_FROM_LABEL[0], y + h - HARVEST_ICON_FROM_LABEL[1]
    half = HARVEST_ICON_HALF
    return _point_box((px, py)), _union(label, [px - half, py - half, 2 * half + 1, 2 * half + 1])


def _edges(box) -> tuple:
    x, y, w, h = box
    return x, y, x + w, y + h


def own_row(text: str, box, pattern: str, own) -> bool:
    """Whether an OCR row is the target's own label: its text (whitespace stripped) is wholly the intended label
    (``pattern``, the target's SURVEY_OCR expected) and its box is the target's ``own`` box (every edge within
    OWN_ROW_EDGE px: a whole-frame read and the target's own read of one label differ by a few px). A merged row
    (「消耗 键收获」) or another word's box over the label is never the target's own."""
    return re.fullmatch(pattern, re.sub(r"\s", "", text)) is not None \
        and all(abs(a - b) <= OWN_ROW_EDGE for a, b in zip(_edges(box), _edges(own)))


def _other_word_near(recognize, node, own, pattern, around) -> str | None:
    """``node`` (an OCR word list, read on the whole frame) as a guard label: DIG_GUARD for a row within
    pages.FORBIDDEN_MARGIN of ``around`` that is not the target's own label (own_row), "unchecked" when the
    recognition could not run; None when clear. The rows' text is compared in memory only."""
    m = _android()
    result = recognize(node)
    if result is None:
        return "unchecked"
    for text, box in m.actions._blocks(result):
        if m.pages._within_margin(box, around) and not own_row(text, box, pattern, own):
            return DIG_GUARD
    return None


def harvest_check(recognize, label) -> tuple[str | None, str | None]:
    """The 一键收获 button on one frame (``label``: DIG_HARVEST_ALL's box; the caller has checked the page's whole
    title, 美鸭梨挖掘): that label read exactly once; the tap point (harvest_aim) within HARVEST_POINT_REGION; no reward
    layer read (reward_layer.layer_evidence); the queue header read and the counter reading n of 4 with n > 0 (dig.read_count,
    the surveyed four-slot layout); no harvest-like text (dig.HARVEST_LIKE: 确认收获, 再次挖掘, 领取, ...) anywhere but
    the label's own row (own_row; else a modal or another layer is up); and, as the guard, no dig.DIG_WORDS row
    within pages.FORBIDDEN_MARGIN of the button (icon and label) but the label's own row."""
    m = _android()
    dig, pattern = m.dig, SURVEY_OCR[DIG_HARVEST_ALL]["expected"]
    boxes = _ocr_boxes(survey_recognize(recognize, DIG_HARVEST_ALL))
    if not boxes or len(boxes) != 1:
        return "the harvest button's label is not read exactly once", None
    tap, around = harvest_aim(label)
    x0, y0, x1, y1 = HARVEST_POINT_REGION
    if not (x0 <= tap[0] <= x1 and y0 <= tap[1] <= y1):
        return "the harvest button is not where the dig page's is", None
    if m.reward_layer.layer_evidence(recognize):
        return "a reward layer is read on the frame (or its check could not run)", None
    counted = dig.read_count(recognize) if m.actions._hit(recognize(dig.QUEUE_HEADER)) else None
    if counted is None:
        return "the dig page's queue header and counter are not read", None
    if counted[1] != len(dig.SLOTS) or counted[0] == 0:
        return "the queue counter does not read a finished or running dig of the four-slot queue", None
    harvest = recognize(dig.HARVEST_LIKE)
    if harvest is None:
        return "the harvest-like text check could not run", None
    if any(not own_row(text, box, pattern, label) for text, box in m.actions._blocks(harvest)):
        return "harvest-like text besides the button's label is read (a modal or another layer?)", None
    return None, _other_word_near(recognize, dig.DIG_WORDS, label, pattern, around)


def foreign_layer(screen, recognize, *, paid: bool = False, over: str | None = None,
                  read_beneath: bool = True, quit_by_title: bool = False) -> str | None:
    """Why this frame is not a bare layer (the choice modal, the reward layer), or None: read_screen must classify it
    "unknown" (never a page: any page title read refuses, also the dig page's read through a modal's dim, a
    deliberate refusal until the device shows how the modal reads; never the HUD, the quit dialog, the 重复登录提醒
    or the 兑换奖励 modal), and the checks behind that must have run and missed on this frame: the 重复登录提醒
    (actions.duplicate_login), both quit-dialog checks (a 退出游戏 title with its 取消 unread reads "unknown" too),
    the 兑换奖励 modal's title. ``paid``: no shared forbidden word (pages.FORBIDDEN: 购买, 充值, ...) anywhere on the
    frame either, the evidence of a paid screen under or around the labels. ``over``: a page whose whole title is
    exactly this (pages.is_exactly) may be read under the layer too (the modal over its own page); any other page,
    the HUD and the rest still refuse. ``read_beneath=False`` (a dialog that identifies itself, the dig choice): the
    title an "unknown" frame may show through the dim is not read at all. ``quit_by_title`` (a dialog that identifies
    itself and has a 取消 of its own where the quit dialog's is, the 试炼奖励 dialog): the quit dialog counts only by
    its own title (actions.QUIT_TITLE), not by a lone 取消 in its place (actions.QUIT_CANCEL)."""
    m = _android()
    a = m.actions
    beneath = over is not None and screen.kind == "page" and m.pages.is_exactly(screen, over)
    if screen.kind != "unknown" and not beneath:
        return f"the frame is recognised as a {screen.kind} (no layer)"
    if over is not None and read_beneath:
        # An "unknown" frame may still show a readable page title under a dimmed arrow (actions.read_screen returns
        # before reading it): any title read there must be exactly ``over``.
        title = recognize(a.PAGE_TITLE)
        if title is None:
            return "the page title check could not run"
        wanted = re.sub(r"\s", "", over)
        if any(text != wanted for text, _box in a._blocks(title)):  # every row read there, not only the best one
            return "another page's title is read beneath the layer"
    seen = a.duplicate_login(recognize)
    if seen is None:
        return "the duplicate-login check could not run"
    if seen:
        return "the duplicate-login stop screen is read"
    quit_nodes = ((a.QUIT_TITLE, "quit dialog"),) if quit_by_title else \
        ((a.QUIT_TITLE, "quit dialog"), (a.QUIT_CANCEL, "quit dialog"))
    for node, name in (*quit_nodes, (a.REDEEM_TITLE, "redeem modal")):
        result = recognize(node)
        if result is None:
            return f"the {name} check could not run"
        if a._hit(result):
            return f"part of the {name} is read"
    if paid:
        result = recognize(m.pages.FORBIDDEN)
        if result is None:
            return "the forbidden-word check could not run"
        if getattr(result, "hit", False):
            return "a forbidden word is read on the frame (a paid screen?)"
    return None


def _at_place(box, place) -> bool:
    return all(abs(int(a) - int(b)) <= CHOICE_PLACE_TOLERANCE for a, b in zip(box, place))


def dig_choice(screen, recognize) -> tuple[list[int] | None, str | None, str | None]:
    """``(target, refusal, guard)`` for the choice modal's 确认收获 on one frame. The dialog identifies itself
    (orchestrator 12-05 21:57): a bare layer (foreign_layer with the paid-screen check: read as "unknown", or as the
    page titled exactly 美鸭梨挖掘, the 重复登录提醒, quit-dialog and 兑换奖励 checks run and missed, no shared
    forbidden word anywhere; the dimmed title of an "unknown" frame not read); no reward layer
    read; among the whole frame's dialog wording (DIG_CHOICE_TEXT) exactly one row, reading exactly 「挖掘产出」, at
    CHOICE_TITLE_BOX, and no 取消 or 确定 row and no row holding 确认 but 确认收获's own (a second dialog or button row);
    「确认收获」 and 「再次挖掘」 each read exactly once, at CHOICE_CONFIRM_BOX and CHOICE_AGAIN_BOX, their centres
    less than CHOICE_ROW_DY apart vertically, 再次挖掘's box at least CHOICE_AGAIN_CLEAR from the tap point
    (确认收获's centre). The dimmed page beneath is not read. The guard: no shared forbidden word (pages._forbidden_near)
    and no dig.DIG_WORDS row but 确认收获's own (own_row) within pages.FORBIDDEN_MARGIN of 确认收获's box."""
    m = _android()
    foreign = foreign_layer(screen, recognize, paid=True, over=DIG_PAGE_TITLE, read_beneath=False)
    if foreign:
        return None, foreign, None
    if m.reward_layer.layer_evidence(recognize):
        return None, "a reward layer is read on the frame (or its check could not run)", None
    found = {}
    for name, node in (("confirm", DIG_GATHER_CONFIRM), ("again", DIG_AGAIN)):
        boxes = _ocr_boxes(survey_recognize(recognize, node))
        if boxes is None:
            return None, f"the {name} button's check could not run", None
        if len(boxes) != 1:
            return None, f"the {name} button is read {len(boxes)} times (the choice modal shows each once)", None
        found[name] = boxes[0]
    confirm, again = found["confirm"], found["again"]
    if not (_at_place(confirm, CHOICE_CONFIRM_BOX) and _at_place(again, CHOICE_AGAIN_BOX)):
        return None, "the confirm and again buttons are not where the choice modal shows them", None
    wording = survey_recognize(recognize, DIG_CHOICE_TEXT)
    if wording is None:
        return None, "the dialog wording check could not run", None
    titles, others = [], 0
    for text, box in m.actions._blocks(wording):
        if text == CHOICE_TITLE_TEXT:
            titles.append(box)
        elif not (text == "确认收获" and _at_place(box, CHOICE_CONFIRM_BOX)):
            others += 1  # 取消, 确定, another 确认 row, a title merged with something else
    if len(titles) != 1 or not _at_place(titles[0], CHOICE_TITLE_BOX):
        return None, "the choice modal's own title is not read once in its place", None
    if others:
        return None, "other dialog wording is read on the frame (a second dialog or button row?)", None
    point = m.touch_point(confirm)
    if abs(point[1] - m.touch_point(again)[1]) >= CHOICE_ROW_DY:
        return None, "the confirm and again buttons are not on one row", None
    if _box_distance(point, again) < CHOICE_AGAIN_CLEAR:
        return None, f"the again button lies within {CHOICE_AGAIN_CLEAR} px of the tap point", None
    guard = guard_label(m.pages._forbidden_near(recognize, confirm)) \
        or _other_word_near(recognize, m.dig.DIG_WORDS, confirm, SURVEY_OCR[DIG_GATHER_CONFIRM]["expected"], confirm)
    return confirm, None, guard


def _trial_at(box, place) -> bool:
    return all(abs(int(v) - int(w)) <= TRIAL_TOLERANCE for v, w in zip(box, place))


def realm_cancel(screen, recognize) -> tuple[list[int] | None, str | None, str | None]:
    """``(target, refusal, guard)`` for the 试炼奖励 dialog's 取消 (the dialog 快速挑战 opens) on one frame. The dialog
    identifies itself: a bare layer, or one over the page titled exactly 祝福闪光幻境 (foreign_layer with the
    paid-screen check, the title beneath, and the quit dialog only by its own title; the 重复登录提醒 first); no reward
    layer read; among all rows read on the whole frame (frame_rows; a failed or empty read refuses) each TRIAL_ROWS
    text exactly once with every box at its place, and no other row holding TRIAL_OTHER wording; 取消 and 注入活跃能量
    on one row (CHOICE_ROW_DY), the tap point (取消's centre) at least REALM_CONFIRM_CLEAR from every box of the commit
    button and of any 「N倍」 badge. The guard: no shared forbidden word and no REALM_DANGER row within
    pages.FORBIDDEN_MARGIN of 取消's box but the dialog's own cost line (exactly TRIAL_COST at TRIAL_COST_PLACE)."""
    m = _android()
    # The same 试炼奖励 dialog opens over 魔物试炼幻境 (lead 76, 2026-12-11 16:30, 攀越: 「消耗40活跃能量，领取奖励1次」).
    # Either page may lie beneath; the dialog's own rows below are the same.
    foreign = foreign_layer(screen, recognize, paid=True, over=BLESS_PAGE_TITLE, quit_by_title=True)
    if foreign:
        foreign = foreign_layer(screen, recognize, paid=True, over=MONSTER_PAGE_TITLE, quit_by_title=True)
    if foreign:
        return None, foreign, None
    if m.reward_layer.layer_evidence(recognize):
        return None, "a reward layer is read on the frame (or its check could not run)", None
    rows = frame_rows(recognize, boxes=True)
    if rows is None:
        return None, "the whole-frame text check could not run", None
    if not rows:
        return None, "the whole-frame text check read nothing (taken as a failed read)", None
    found = {}
    for text, place in TRIAL_ROWS.items():
        same = [row for row in rows if row[0] == text]
        if len(same) != 1 or not all(_trial_at(box, place) for box in same[0][2]):
            return None, "the trial dialog's own rows are not each read once in their places", None
        found[text] = same[0]
    own = {id(row) for row in found.values()}
    if any(id(row) not in own and TRIAL_OTHER.search(row[0]) for row in rows):
        return None, "other dialog wording is read on the frame (a second dialog or button row?)", None
    cancel = found[TRIAL_CANCEL][1]
    if any(near_uid_corner(box) for box in found[TRIAL_CANCEL][2]):
        return None, "the cancel button lies at the edge of the unread UID corner", None
    point = m.touch_point(cancel)
    for box in found[TRIAL_COMMIT][2]:
        if abs(point[1] - m.touch_point(box)[1]) >= CHOICE_ROW_DY:
            return None, "the cancel and commit buttons are not on one row", None
        if _box_distance(point, box) < REALM_CONFIRM_CLEAR:
            return None, f"the commit button lies within {REALM_CONFIRM_CLEAR} px of the tap point", None
    for row in rows:
        if TRIAL_BADGE.match(row[0]) and any(_box_distance(point, box) < REALM_CONFIRM_CLEAR for box in row[2]):
            return None, f"a badge lies within {REALM_CONFIRM_CLEAR} px of the tap point", None
    costs = [row for row in rows if TRIAL_COST.match(row[0])]  # skipped only when it is the one cost line, in place
    skip = costs[0] if len(costs) == 1 and all(_trial_at(box, TRIAL_COST_PLACE) for box in costs[0][2]) else None
    guarded = [row for row in rows if row is not skip]
    guard = None
    for box in found[TRIAL_CANCEL][2]:
        guard = guard or guard_label(m.pages._forbidden_near(recognize, box))
        if not guard and danger_near(guarded, box):
            guard = REALM_GUARD
    return cancel, None, guard


def realm_overflow(screen, recognize) -> tuple[list[int] | None, str | None, str | None]:
    """``(target, refusal, guard)`` for the 「祝福闪光数量溢出」 dialog's 取消 (what 注入活跃能量 opened on 12-10 with the
    祝福闪光 over capacity) on one frame, from the product's own recognition (android.realm.overflow_dialog: title,
    capacity line, question, 取消 and 确认 each exactly once at their places and on one row, the tap at least
    TRIAL_CLEAR from 确认, no other dialog wording, stop screen, layer, other close mark or danger word but its own);
    the guard: android.realm.overflow_guard (a forbidden or realm word near 取消). Never 确认, never the ✕."""
    m = _android()
    found = m.realm.overflow_dialog(screen, recognize)
    if found is None:
        return None, "the blessing-overflow dialog is not recognised whole (or a check could not run)", None
    return found.cancel, None, REALM_GUARD if m.realm.overflow_guard(screen, recognize) else None


JIHUA_PROMPT = "打开素材激化台"  # the phone's prompt (survey 17:38; PC upstream reads 素材激化台)


def jihua_prompt(screen, recognize):
    """``(target, refusal, guard)``: the 素材激化 realm's interaction prompt (survey, lead 79): every text row whose
    centre lies in move.PROMPT_COLUMN; exactly one, reading exactly JIHUA_PROMPT; no dialog button on the frame; the
    shared forbidden words around its box."""
    m = _android()
    from android import move
    if screen.kind in ("page", "modal"):
        return None, f"the screen is a {screen.kind}", None
    rows = frame_rows(recognize)
    if rows is None:
        return None, "the whole-frame text check could not run", None
    if any(DIALOG_BUTTON.match(text) for text, _box in rows):
        return None, "a dialog's button is read on the frame", None
    x0, y0, x1, y1 = move.PROMPT_COLUMN
    column = [(text, box) for text, box in rows
              if x0 <= box[0] + box[2] / 2 <= x1 and y0 <= box[1] + box[3] / 2 <= y1]
    if len(column) != 1:
        return None, f"{len(column)} rows in the prompt column (one wanted)", None
    text, box = column[0]
    if text != JIHUA_PROMPT:
        return None, "the prompt is not exactly 打开素材激化台", None
    return list(box), None, guard_label(m.pages.forbidden_word_near(recognize, list(box)))


# The 素材激化 station (survey, lead 79, 17:39): untitled for read_screen (unknown), its own title 「素材激化」 at
# [76,17,92,29]; 选择产物 lists 噗灵, 丝线 and 闪亮泡泡 (upstream's default product). Selecting is no spend.
JIHUA_STATION_TITLE, JIHUA_STATION_TITLE_BOX = "素材激化", (76, 17, 92, 29)
JIHUA_STATION_LABELS = ("闪亮泡泡",)


JIHUA_MATERIALS = {"星荧草": "T_Icon_item_INS0038", "纽扣松果": "T_Icon_item_INS0028", "小绵菊": "T_Icon_item_INS0029"}
JIHUA_GRID = (51, 75, 628, 529)  # upstream AreaJihuaCostSelect's roi
JIHUA_ICON_SCALES, JIHUA_ICON_MIN = (0.39, 0.40, 0.41, 0.42), 0.9


def jihua_icon(image, name):
    """``(score, box)`` of upstream's icon of ``name`` in the grid (masked TM_CCOEFF_NORMED over JIHUA_ICON_SCALES)."""
    import cv2
    import numpy as np
    x, y, w, h = JIHUA_GRID
    roi = image[y:y + h, x:x + w]
    icon = cv2.imread(str(ROOT / "resource" / "image" / "game" / "ui" / (JIHUA_MATERIALS[name] + ".png")),
                      cv2.IMREAD_UNCHANGED)
    best = (-1.0, None)
    for scale in JIHUA_ICON_SCALES:
        small = cv2.resize(icon, None, fx=scale, fy=scale)
        mask = (small[:, :, 3] > 128).astype(np.uint8) * 255
        result = cv2.matchTemplate(roi, small[:, :, :3], cv2.TM_CCOEFF_NORMED, mask=mask)
        result[~np.isfinite(result)] = -1
        _, top, _, at = cv2.minMaxLoc(result)
        if top > best[0]:
            best = (float(top), [at[0] + x, at[1] + y, small.shape[1], small.shape[0]])
    return best


JIHUA_BOX = {"选择材料": (582, 173), "清空": (461, 504), "确认": (740, 505)}
JIHUA_BOX_CLOSE = [948, 173, 24, 24]  # the star-shaped close mark right of the title bar (survey 17:45)


JIHUA_STATION_BACK = [32, 20, 28, 26]  # the arrow left of the title (survey 17:39)


def jihua_station_back(recognize):
    _box, refusal, _guard = jihua_station_label(recognize, None)
    if refusal:
        return None, refusal, None
    rows = frame_rows(recognize)
    if any(t in ("选择材料", "清空", "确认", "最终确认") for t, _b in rows or []):
        return None, "a box is open over the station", None
    return list(JIHUA_STATION_BACK), None, guard_label(_android().pages.forbidden_word_near(recognize,
                                                                                            JIHUA_STATION_BACK))


def jihua_box_close(recognize):
    rows = frame_rows(recognize)
    if not rows:
        return None, "the whole-frame text check could not run", None
    for text, place in JIHUA_BOX.items():
        own = [box for t, box in rows if t == text]
        if len(own) != 1 or abs(own[0][0] - place[0]) > 16 or abs(own[0][1] - place[1]) > 16:
            return None, f"{text} not read once at its place", None
    confirm = [box for t, box in rows if t == "确认"][0]
    if abs(confirm[0] - JIHUA_BOX_CLOSE[0]) < 150 and abs(confirm[1] - JIHUA_BOX_CLOSE[1]) < 150:
        return None, "确认 too close", None
    return list(JIHUA_BOX_CLOSE), None, guard_label(_android().pages.forbidden_word_near(recognize, JIHUA_BOX_CLOSE))


def jihua_material(image, recognize, name):
    """``(target, refusal, guard)``: the grid cell holding ``name``'s icon (score >= JIHUA_ICON_MIN, wholly inside the
    grid), on the station (its title in place, no dialog button)."""
    if image is None:
        return None, "no frame", None
    box, refusal, _guard = jihua_station_label(recognize, None)
    if refusal:
        return None, refusal, None
    score, icon = jihua_icon(image, name)
    if score < JIHUA_ICON_MIN or icon is None:
        return None, f"{name}'s icon not found (best {score:.3f})", None
    gx, gy, gw, gh = JIHUA_GRID
    if icon[1] < gy + 10 or icon[1] + icon[3] > gy + gh - 10:
        return None, "the icon is cut by the grid's edge", None
    return icon, None, guard_label(_android().pages.forbidden_word_near(recognize, icon))


def jihua_final(image, recognize, spec):
    """``(target, refusal, guard)``: the station's 「激化材料」 (the final confirmation) only where the agent's
    jihua.final_ready holds on this frame for the material's cell (its icon) and the owned count read before."""
    jihua = _android().jihua
    name, _sep, count = spec.partition(":")
    if image is None:
        return None, "no frame", None
    rows = frame_rows(recognize, boxes=True)
    if not rows:
        return None, "the whole-frame text check could not run", None
    _score, cell = jihua.icon_cell(image, name)
    if cell is None:
        return None, f"{name}'s icon not found on the grid", None
    if not jihua.final_ready(rows, cell, int(count)):
        return None, "the filled slot is not as read before (jihua.final_ready)", None
    box = list(jihua.FINAL_BOX)
    return box, None, guard_label(_android().pages.forbidden_word_near(recognize, box))


def jihua_station_label(recognize, label):
    """``(target, refusal, guard)`` for a station label (see JIHUA_STATION_LABELS)."""
    m = _android()
    rows = frame_rows(recognize, boxes=True)
    if not rows:
        return None, "the whole-frame text check could not run or read nothing", None
    titles = [row for row in rows if row[0] == JIHUA_STATION_TITLE]
    if len(titles) != 1 or any(abs(a - b) > 16 for a, b in zip(titles[0][1][:2], JIHUA_STATION_TITLE_BOX[:2])):
        return None, "the station's title 素材激化 is not read once at its place", None
    if any(DIALOG_BUTTON.match(row[0]) for row in rows):
        return None, "a dialog's button is read on the frame", None
    if label is None:
        return None, None, None
    own = [row for row in rows if row[0] == label]
    if len(own) != 1:
        return None, f"{label} read {len(own)} times (once wanted)", None
    box = list(own[0][1])
    if danger_near(rows, box, box, label):
        return None, "a danger word is read near the label", None
    return box, None, guard_label(m.pages.forbidden_word_near(recognize, box))


def signin_row(screen, recognize):
    """``(target, refusal, guard, state)`` for the daily sign-in screen's prompt on one frame, from one
    android.signin.read (the product's own recognition: the state and the box come from the same reading, Codex
    p8-unit7-r2), the forbidden-word guard around the prompt's box; the state is a fixed label (STATES)."""
    m = _android()
    state, box, refusal = m.signin.read(screen, recognize)
    if refusal or state not in m.signin.STATES:
        return None, refusal or "no sign-in state read", None, None
    if near_uid_corner(box):
        return None, "the prompt lies at the edge of the unread UID corner", None, None
    return box, None, guard_label(m.pages._forbidden_near(recognize, box)), state


# The 商品详情 popup's close mark as seen on the phone (2026-12-07 05:25, one frame): ModalClose at [1022,96,36,36]
# (0.97), right of the title 「商品详情」 [581,97,111,34] on its row.
DETAIL_CLOSE_PLACE = (1022, 96, 36, 36)


# The 赛事嘉奖 list (12-08 19:19, one frame): a modal titled 「献予胜者的嘉奖」 at [522,143,182,33], 「24/24」 right of
# it, read_screen "unknown". A tap on the blurred background right of the panel (1180,300) did not close it (19:20);
# the x-shaped star at the panel's top-right corner did (19:21: layertap --crown-x).
CROWN_LIST_TITLE, CROWN_LIST_PLACE = "献予胜者的嘉奖", (522, 143, 182, 33)
CROWN_X_CLEAR = 40  # no text row within this many px of the star's centre


# layertap --crown-x: the ×-shaped star at the list panel's top-right corner (12-08 19:20: blank space beside the panel
# did not close it; the star's bright pixels (grey > CROWN_X_BRIGHT) 65 in [1048..1064]x[114..130]), tapped at its
# centre when at least CROWN_X_MIN bright pixels lie in CROWN_X_BOX on the frame.
CROWN_X_POINT, CROWN_X_BOX, CROWN_X_BRIGHT, CROWN_X_MIN = (1064, 130), (1040, 106, 50, 50), 215, 40


def crown_x(screen, image, recognize) -> tuple[list[int] | None, str | None, str | None]:
    """crown_list's checks on the frame (the list's title in place, no text near the star, ...) and the star's bright
    pixels in CROWN_X_BOX."""
    import cv2
    target, refusal, guard = crown_list(screen, recognize, CROWN_X_POINT)
    if refusal:
        return None, refusal, None
    if image is None:
        return None, "the frame is missing", None
    x, y, w, h = CROWN_X_BOX
    grey = cv2.cvtColor(image[y:y + h, x:x + w], cv2.COLOR_BGR2GRAY)
    if int((grey > CROWN_X_BRIGHT).sum()) < CROWN_X_MIN:
        return None, "the star at the panel's corner is not seen", None
    return target, None, guard


def crown_list(screen, recognize, point) -> tuple[list[int] | None, str | None, str | None]:
    """``(target, refusal, guard)`` for ``point`` on the 赛事嘉奖 list on one frame: read_screen does not take the
    frame for the HUD, a page, the quit dialog or the 重复登录提醒; no reward layer, no 速报, no dialog button; the
    list's title read exactly once within CHOICE_PLACE_TOLERANCE of CROWN_LIST_PLACE; no text row within
    CROWN_X_CLEAR px of the point. The guard: no shared forbidden word near the point."""
    m = _android()
    a = m.actions
    if screen.kind in ("hud", "page", "quit_dialog", a.DUPLICATE_LOGIN_KIND):
        return None, f"the frame is recognised as a {screen.kind}", None
    if a.duplicate_login(recognize) is not False:
        return None, "the duplicate-login stop screen is read (or its check could not run)", None
    if m.reward_layer.layer_evidence(recognize):
        return None, "a reward layer is read on the frame (or its check could not run)", None
    rows = frame_rows(recognize, boxes=True)
    if rows is None:
        return None, "the whole-frame text check could not run", None
    if any(CROWN_REPORT.search(row[0]) or DIALOG_BUTTON.match(row[0]) for row in rows):
        return None, "a 速报 row or a dialog button is read on the frame", None
    titles = [row for row in rows if row[0] == CROWN_LIST_TITLE]
    if len(titles) != 1 or not all(abs(a_ - b_) <= CHOICE_PLACE_TOLERANCE
                                   for box in titles[0][2] for a_, b_ in zip(box, CROWN_LIST_PLACE)):
        return None, "the 赛事嘉奖 list's title is not read once at its place", None
    point = list(point)
    if any(_box_distance(point, box) < CROWN_X_CLEAR for row in rows for box in row[2]):
        return None, "text is read near the blank point", None
    target = _point_box(point)
    return target, None, guard_label(m.pages._forbidden_near(recognize, target))


def detail_close(screen, recognize) -> tuple[list[int] | None, str | None, str | None]:
    """``(target, refusal, guard)`` for the 商品详情 popup's close mark on one frame: read_screen does not take the
    frame for the HUD, the quit dialog or the 重复登录提醒; the 重复登录提醒, the quit dialog (title or 取消), the
    兑换奖励 modal and the reward layer are not read; 「商品详情」 is read exactly once on the whole frame, inside
    shop.DETAIL_PANEL; ModalClose is hit within CHOICE_PLACE_TOLERANCE of DETAIL_CLOSE_PLACE. The guard: no shared
    forbidden word near the close mark."""
    m = _android()
    a = m.actions
    if screen.kind in ("hud", "quit_dialog", a.DUPLICATE_LOGIN_KIND):
        return None, f"the frame is recognised as a {screen.kind}", None
    seen = a.duplicate_login(recognize)
    if seen is not False:
        return None, "the duplicate-login stop screen is read (or its check could not run)", None
    for node, name in ((a.QUIT_TITLE, "quit dialog"), (a.QUIT_CANCEL, "quit dialog"), (a.REDEEM_TITLE, "redeem modal")):
        result = recognize(node)
        if result is None or a._hit(result):
            return None, f"part of the {name} is read (or its check could not run)", None
    if m.reward_layer.layer_evidence(recognize):
        return None, "a reward layer is read on the frame (or its check could not run)", None
    rows = m.shop.detail_rows(recognize)
    if rows is None:
        return None, "the whole-frame text check could not run", None
    titles = [box for text, box in rows if text == m.shop.DETAIL_TITLE]
    px, py, pw, ph = m.shop.DETAIL_PANEL
    if len(titles) != 1 or not (px <= titles[0][0] and titles[0][0] + titles[0][2] <= px + pw
                                and py <= titles[0][1] and titles[0][1] + titles[0][3] <= py + ph):
        return None, "the detail popup's title is not read exactly once inside its panel", None
    close = recognize(a.MODAL_CLOSE)
    if close is None or not a._hit(close) or not _at_place(list(close.box), DETAIL_CLOSE_PLACE):
        return None, "the popup's close mark is not at its place", None
    box = list(close.box)
    return box, None, guard_label(m.pages._forbidden_near(recognize, box))


def photo_back(screen, recognize) -> tuple[list[int] | None, str | None, str | None]:
    """``(target, refusal, guard)`` for the back arrow of the camera's page after the shutter (photo.preview_back: an
    untitled frame with the back arrow in place and lit, the labels 趣拼海报, 编辑照片, 投稿 and 留影 each read once in
    place, no dialog, no shared forbidden word). The guard: no shared forbidden word near the arrow. The page's other
    controls (share, rotate, the editors, 投稿, 留影) are never targets."""
    m = _android()
    target, refusal = m.photo.preview_back(screen, recognize)
    if refusal:
        return None, refusal, None
    return target, None, guard_label(m.pages._forbidden_near(recognize, target))


def dismiss_points() -> dict:
    """The tasks' verified dismissal points on the 「恭喜获得」 layer, by task: the only places layertap --reward taps
    (within DISMISS_POINT_TOLERANCE)."""
    m = _android()
    return {"redeem": tuple(m.redeem.DISMISS_POINT), "daily": tuple(m.daily.DISMISS_POINT),
            "monthly": tuple(m.monthly.DISMISS_POINT)}


def reward_point_problem(point) -> str | None:
    """Why ``point`` may not take a layertap --reward tap whatever the frame shows: not within
    DISMISS_POINT_TOLERANCE px of one of the tasks' dismissal points (dismiss_points), outside the frame, or within
    pages.FORBIDDEN_MARGIN of a UID region (UID_REGIONS); None when it may."""
    x, y = point
    if not any(abs(x - px) <= DISMISS_POINT_TOLERANCE and abs(y - py) <= DISMISS_POINT_TOLERANCE
               for px, py in dismiss_points().values()):
        return "--point must be one of the tasks' dismissal points: " + ", ".join(
            f"{x},{y} ({task})" for task, (x, y) in dismiss_points().items())
    if not (0 <= x < FRAME[0] and 0 <= y < FRAME[1]):
        return "--point must lie inside the 1280x720 frame"
    if any(_android().pages._within_margin(region, _point_box(point)) for region in UID_REGIONS):
        return "--point lies in or near a region that shows the UID (the HUD's corner, the menu's profile panel, " \
               "the top-right counter row)"
    return None


def patch_plain(image, point) -> dict:
    """The pixels around ``point`` (a square of 2 * PATCH_HALF + 1, clipped to the frame): ``plain`` when the grey
    levels' standard deviation is at most PATCH_MAX_STD and at most PATCH_MAX_EDGES Canny edge pixels lie in it
    (PATCH_CANNY): no icon, button or text drawn there. ``std``/``edges`` are recorded (numbers, no pixels)."""
    import cv2
    import numpy as np

    if image is None or getattr(image, "ndim", 0) != 3:
        return {"plain": False, "std": None, "edges": None}
    x, y = point
    h, w = image.shape[:2]
    patch = image[max(0, y - PATCH_HALF):min(h, y + PATCH_HALF + 1), max(0, x - PATCH_HALF):min(w, x + PATCH_HALF + 1)]
    grey = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    std = round(float(np.std(grey)), 2)
    edges = int(np.count_nonzero(cv2.Canny(grey, *PATCH_CANNY)))
    return {"plain": std <= PATCH_MAX_STD and edges <= PATCH_MAX_EDGES, "std": std, "edges": edges}


def text_near(recognize, point) -> str | None:
    """Why ``point`` is not blank on this frame: an OCR block (any text, a single character too; read on the whole
    frame minus the UID corner, ocr_rects) within pages.FORBIDDEN_MARGIN of it, or the text check not running. Every
    block's text is dropped, never kept or shown."""
    m = _android()
    for rect in ocr_rects():
        result = recognize(m.actions.EXPOSED_TEXT, {"roi": list(rect)})
        if result is None:
            return "the text check could not run"
        if any(m.pages._within_margin(box, _point_box(point)) for _text, box in m.actions._blocks(result)):
            return "text is read within the guard margin of the point (not blank space)"
    return None


def reward_blank(screen, image, recognize, point) -> tuple[str | None, str | None, dict | None]:
    """``(refusal, guard, patch)`` for a blank tap at ``point`` on the shared 「恭喜获得」 layer, on one frame: a bare
    layer (foreign_layer), the layer as the tasks recognise it (daily.is_reward_layer: no page, HUD, modal or quit
    dialog, the layer's title and hint read), the pixels around the point plain (patch_plain), no OCR block within
    the margin of the point (text_near); the guard: no shared forbidden word and no dig.DIG_WORDS row within
    pages.FORBIDDEN_MARGIN of it."""
    m = _android()
    foreign = foreign_layer(screen, recognize)
    if foreign:
        return foreign, None, None
    if not m.daily.is_reward_layer(screen, recognize):
        return "the shared reward layer is not recognised (its title and hint, nothing else)", None, None
    patch = patch_plain(image, point)
    if not patch["plain"]:
        return "the pixels around the point are not plain (something is drawn there, or no frame)", None, patch
    blank = text_near(recognize, point)
    if blank:
        return blank, None, patch
    found = m.pages._forbidden_near(recognize, _point_box(point))
    if found:
        return None, guard_label(found), patch
    word = m.dig.dig_word_near(recognize, _point_box(point))
    return None, ("unchecked" if word == GUARD_UNCHECKED else DIG_GUARD) if word else None, patch


def touch_reading(device: Device):
    """One device touch reading (android.target.TOUCH_READING: the guest's boot id and `dumpsys input`, one
    shell call) as a TouchSnapshot, or None when it cannot be read."""
    target = _android().target
    return target.touch_snapshot(device.shell(target.TOUCH_READING, 5000))


def adb_touch_reading(args):
    """The same reading through `adb shell`, for before the MaaFramework connection (whose setup takes a screenshot);
    None when it cannot be read."""
    import subprocess

    target = _android().target
    try:
        completed = subprocess.run([args.adb, "-s", args.serial, "shell", target.TOUCH_READING], capture_output=True,
                                   timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return target.touch_snapshot(completed.stdout.decode("utf-8", "replace"))


def touch_free(snapshot) -> str | None:
    """None when a reading shows nothing held with a valid boot id, else why not."""
    if snapshot is None:
        return "the device touch reading could not be read"
    if snapshot.boot_id is None:
        return "the device touch reading has no valid boot id"
    if snapshot.state != "none":
        return f"the device reports a contact held ({snapshot.state})"
    return None


def require_free_before_connecting(args) -> None:
    """Before connect() (its sizing screenshot is the first capture): nothing held on the device, read through adb."""
    why = touch_free(adb_touch_reading(args))
    if why:
        raise ProbeError(f"{why}; nothing captured or sent")


def lift_confirmed(device: Device, baseline):
    """``(True, snapshot)`` once a reading shows nothing held and an injected UP newer than ``baseline.latest`` (the
    dispatcher's latest event right before the tap: this tap's own lift, TouchSnapshot.released_after) with the
    baseline's (valid) boot id; else ``(False, last snapshot or None)`` after RELEASE_READS reads."""
    snapshot = None
    for attempt in range(RELEASE_READS):
        if attempt:
            time.sleep(RELEASE_PAUSE_S)
        snapshot = touch_reading(device)
        if snapshot is not None and baseline.boot_id is not None and snapshot.boot_id == baseline.boot_id \
                and snapshot.released_after(baseline.latest):
            return True, snapshot
    return False, snapshot


class Terminated(KeyboardInterrupt):
    """SIGTERM (e.g. from `timeout`), raised where the probe is, and handled as an interrupt (KeyboardInterrupt)."""


def _raise_terminated(_signum, _frame):
    raise Terminated()


@contextlib.contextmanager
def terminate_as_interrupt():
    """SIGTERM raises Terminated in the main thread while the block runs (the default would kill the process with a
    contact possibly down and no recovery); the previous handler is restored afterwards."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous = signal.signal(signal.SIGTERM, _raise_terminated)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


@contextlib.contextmanager
def deferred_interrupts(pending: list):
    """SIGINT and SIGTERM arriving while the block runs are only noted (as KeyboardInterrupt / Terminated appended to
    ``pending``), so the recovery inside cannot be cut short; the caller raises the first one afterwards. Main
    thread only (elsewhere signals do not reach Python code)."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}

    def note(signum, _frame):
        pending.append(Terminated() if signum == signal.SIGTERM else KeyboardInterrupt())
    for sig in previous:
        signal.signal(sig, note)
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def settle_contact(device: Device, baseline) -> dict:
    """After a tap that may have reached the device (also when it raised or was interrupted): every contact released
    (release_all), then the device must show this tap's lift (lift_confirmed); when it does not (a contact still down,
    no new UP or no reading), one explicit UP and the reads again. Only a confirmed lift removes the touch marker
    (TOUCH_MARKER, written before the tap); otherwise it stays (written again if it went missing) so no later probe
    input runs until the device has been checked.

    The recovery is not cut short: SIGINT/SIGTERM during it are deferred (deferred_interrupts), and an interruption
    or error raised by one of its steps (a read, the UP) is kept while the remaining steps still run. The first one
    is returned as ``_interruption`` (the caller records the result, then raises it)."""
    pending = []

    def step(action, fallback):
        try:
            return action()
        except BaseException as error:  # noqa: BLE001 - kept and raised by the caller once the recovery is done
            pending.append(error)
            return fallback

    with deferred_interrupts(pending):
        failed = step(device.release_all, sorted(device.held))
        lifted, after = step(lambda: lift_confirmed(device, baseline), (False, None))
        explicit = False
        if not lifted:
            explicit = True
            step(lambda: device.up(PROBE_CONTACT), False)
            lifted, after = step(lambda: lift_confirmed(device, baseline), (False, None))
        result = {"released_after": lifted, "after": after.state if after is not None else None,
                  "same_boot": after is not None and baseline.boot_id is not None
                  and after.boot_id == baseline.boot_id, "explicit_up": explicit, "release_failed": failed,
                  "interrupted": bool(pending)}
        if lifted:
            clear_touch_marker()
        else:
            result["marker"] = TOUCH_MARKER.exists() or write_touch_marker(device)
    if pending:
        result["_interruption"] = pending[0]
    return result


def _marker_text(device: Device, reason: str) -> str:
    return json.dumps({"serial": getattr(device, "serial", None),
                       "time": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "reason": reason}) + "\n"


def reserve_touch_marker(device: Device) -> bool:
    """Create TOUCH_MARKER exclusively right before a tap is sent (serial, time, reason only); False when it already
    exists or cannot be written: then nothing may be sent."""
    try:
        TOUCH_MARKER.parent.mkdir(parents=True, exist_ok=True)
        with TOUCH_MARKER.open("x", encoding="utf-8") as handle:
            handle.write(_marker_text(device, "a probe tap was sent and its lift is not confirmed yet"))
        return True
    except OSError:
        return False


def clear_touch_marker() -> None:
    """Remove TOUCH_MARKER after the device showed this tap's lift (or when nothing was sent after all)."""
    try:
        TOUCH_MARKER.unlink()
    except FileNotFoundError:
        pass


def write_touch_marker(device: Device) -> bool:
    """Persist an unresolved touch (serial and time only); False when the file could not be written (reported)."""
    try:
        TOUCH_MARKER.parent.mkdir(parents=True, exist_ok=True)
        TOUCH_MARKER.write_text(_marker_text(device, "a probe tap's lift was not confirmed by the device"),
                                encoding="utf-8")
        return True
    except OSError:
        print(f"ERROR: could not write {TOUCH_MARKER}; check the device before sending more input", file=sys.stderr,
              flush=True)
        return False


def check_touch_marker(args) -> None:
    """Before any input command: refuse while TOUCH_MARKER exists, unless --clear-touch-marker is given and a reading
    (through adb, before any connection) shows nothing held with a valid boot id; the marker is then removed."""
    if not TOUCH_MARKER.exists():
        return
    if not getattr(args, "clear_touch_marker", False):
        raise ProbeError(f"an earlier probe tap's lift was never confirmed ({TOUCH_MARKER}); check the device, then "
                         "rerun with --clear-touch-marker")
    why = touch_free(adb_touch_reading(args))
    if why:
        raise ProbeError(f"{why}; the touch marker stays")
    TOUCH_MARKER.unlink()
    print(f"removed {TOUCH_MARKER}: the device reports nothing held", file=sys.stderr, flush=True)


def parse_roi(text: str) -> list[int]:
    """x,y,w,h on the 1280x720 frame: integers inside it with a positive width and height."""
    try:
        values = [int(part) for part in text.split(",")]
    except ValueError:
        raise argparse.ArgumentTypeError("--roi wants x,y,w,h integers") from None
    if len(values) != 4:
        raise argparse.ArgumentTypeError("--roi wants four integers x,y,w,h")
    x, y, w, h = values
    if not (0 <= x < FRAME[0] and 0 <= y < FRAME[1] and 0 < w and 0 < h and x + w <= FRAME[0] and y + h <= FRAME[1]):
        raise argparse.ArgumentTypeError("--roi must lie inside the 1280x720 frame")
    return values


def ocr_rects(roi=None) -> list[list[int]]:
    """The regions pagetap --text reads: ``roi`` (default the whole 1280x720 frame) clipped to the frame, minus the
    UID corner (x < UID_CORNER_X and y > UID_CORNER_Y). When the roi takes in part of the corner it is read as two
    overlapping rectangles, the part above the corner and the part right of it (full height), so a bottom button row
    right of the corner or a line crossing x = UID_CORNER_X above it is read whole in one of them (find_label counts a
    block read in both once)."""
    x, y, w, h = roi if roi is not None else (0, 0, *FRAME)
    x0, y0, x1, y1 = max(0, x), max(0, y), min(FRAME[0], x + w), min(FRAME[1], y + h)
    if x1 <= x0 or y1 <= y0:
        raise ProbeError("--roi lies outside the 1280x720 frame")
    split = UID_CORNER_Y + 1  # the first row of the corner
    if x0 >= UID_CORNER_X or y1 <= split:
        return [[x0, y0, x1 - x0, y1 - y0]]
    rects = []
    if split > y0:
        rects.append([x0, y0, x1 - x0, split - y0])
    if x1 > UID_CORNER_X:
        rects.append([UID_CORNER_X, y0, x1 - UID_CORNER_X, y1 - y0])
    if not rects:
        raise ProbeError("--roi lies inside the bottom-left UID corner, which is never read")
    return rects


def _same_block(a, b) -> bool:
    """Two OCR boxes of one block read in two overlapping regions: their overlap covers half the smaller box."""
    width = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    height = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return width > 0 and height > 0 and width * height >= .5 * min(a[2] * a[3], b[2] * b[3])


def paradise_label(recognize):
    """``(box, None)`` for the 乐园构想 entry read alone in the bottom-left corner (PARADISE_READ), else ``(None,
    reason)``: every block OCR reads there, the raw rows below the hit threshold too, must read exactly 乐园构想, all of
    them one block (read once), inside PARADISE_PLACE. The texts are compared here and dropped."""
    actions = _android().actions
    result = recognize(actions.EXPOSED_TEXT, {"roi": list(PARADISE_READ)})
    if result is None:
        return None, "the corner's text check could not run"
    rows = list(actions._blocks(result))
    for raw in getattr(result, "all_results", None) or []:
        text, box = re.sub(r"\s", "", str(getattr(raw, "text", "") or "")), getattr(raw, "box", None)
        if text and box is not None and len(box) == 4:
            rows.append((text, [int(v) for v in box]))
    icon = [box for text, box in rows if len(text) <= PARADISE_ICON_CHARS and _inside(box, PARADISE_ICON)]
    if any(not _same_block(icon[0], box) for box in icon[1:]):  # the ⇌ icon is one block (review p8-unit3-r1, 9)
        return None, "the corner shows text other than the 乐园构想 label"
    rows = [(text, box) for text, box in rows
            if not (len(text) <= PARADISE_ICON_CHARS and _inside(box, PARADISE_ICON))]  # the ⇌ icon's own read
    if not any(text == PARADISE_LABEL for text, _box in actions._blocks(result)):
        return None, "the label is not read in the corner"  # a raw candidate below the threshold is no label
    if any(text != PARADISE_LABEL for text, _box in rows):
        return None, "the corner shows text other than the 乐园构想 label"
    found = []
    for _text, box in rows:
        same = next((index for index, seen in enumerate(found) if _same_block(seen, box)), None)
        if same is None:
            found.append(box)
        elif box[2] * box[3] > found[same][2] * found[same][3]:
            found[same] = box
    if len(found) != 1:
        return None, "the label is not read in the corner" if not found else "the label is read more than once"
    if not _inside(found[0], PARADISE_PLACE):
        return None, "the label lies outside the place upstream expects the entry"
    return found[0], None


# The regions the 乐园构想 target's forbidden-word guard reads: the whole frame but the corner's UID row (x < 260,
# y >= 692), as two overlapping rectangles, so that no OCR on this target ever covers that row (review p8-unit3-r1,
# finding 1: the shared guard reads the whole 1280x720 frame).
PARADISE_GUARD_RECTS = ([0, 0, 1280, 692], [260, 0, 1020, 720])


def paradise_forbidden_near(recognize, box) -> str | None:
    """pages._forbidden_near for the 乐园构想 target, read in PARADISE_GUARD_RECTS only: the first forbidden label
    whose box comes within pages.FORBIDDEN_MARGIN of ``box``, GUARD_UNCHECKED when a read could not run, else None."""
    pages = _android().pages
    for rect in PARADISE_GUARD_RECTS:
        result = recognize(pages.FORBIDDEN, {"roi": list(rect)})
        if result is None:
            return GUARD_UNCHECKED
        if not getattr(result, "hit", False):
            continue
        for row in pages._rows(result):
            found = [int(v) for v in getattr(row, "box", None) or []]
            if len(found) == 4 and pages._within_margin(found, box):
                return str(getattr(row, "text", "") or "危险按钮")
    return None


def in_uid_corner(box) -> bool:
    x, y, _w, h = box
    return x < UID_CORNER_X and y + h > UID_CORNER_Y + 1


def _inside(box, roi) -> bool:
    return roi[0] <= box[0] and roi[1] <= box[1] and box[0] + box[2] <= roi[0] + roi[2] \
        and box[1] + box[3] <= roi[1] + roi[3]


def find_label(recognize, label: str, roi=None):
    """``(box, None)`` for the one OCR block reading exactly ``label`` (whitespace aside) on the whole frame minus the
    UID corner, whatever ``roi`` says; ``roi`` only narrows where that one block may lie. Else ``(None, reason)``.
    A copy inside the UID corner is never seen (that corner is never read). Every other block's text is compared and
    dropped, never kept or shown."""
    actions = _android().actions
    wanted = re.sub(r"\s", "", label)
    found = []
    for rect in ocr_rects():
        result = recognize(actions.EXPOSED_TEXT, {"roi": list(rect)})
        if result is None:
            return None, "the text check could not run"
        for text, box in actions._blocks(result):
            if text != wanted or in_uid_corner(box):
                continue
            same = next((index for index, seen in enumerate(found) if _same_block(seen, box)), None)
            if same is None:
                found.append(box)
            elif box[2] * box[3] > found[same][2] * found[same][3]:  # the whole read beats a clipped one
                found[same] = box
    if len(found) != 1:
        return None, "the label is not read on this frame" if not found else \
            f"the label is read {len(found)} times on the frame (not unique)"
    if roi is not None and not _inside(found[0], roi):
        return None, "the label lies outside --roi"
    return found[0], None


class HudTap:
    """hudtap ACTION: the agent's shortcut and duck rules (pages.tap_shortcut, pages.tap_duck): the HUD on both frames,
    actions.plan_tap (with the exposed-control check) on the deciding frame, actions.confirm_tap on the fresh one, and
    pages.forbidden_word_near around the target on both (for the duck, around the whole duck box; for the camera, its
    fixed box)."""

    command = "hudtap"

    def __init__(self, action: str):
        self.action = action

    def args(self) -> dict:
        return {"action": self.action}

    def around(self, m, screen, target):
        """The guard's area: the whole duck box for the duck, the camera's fixed box for the camera, else the point."""
        if self.action == "menu":
            return screen.targets["duck"]
        return list(m.actions.CAMERA_BOX) if self.action == "camera" else target

    def decide(self, recognize, image=None) -> dict:
        m = _android()
        screen = m.actions.read_screen(recognize)
        result = {"kind": screen.kind}
        if screen.kind != "hud":
            return {**result, "refused": "the deciding frame is not the HUD", "detail": screen.reason}
        try:
            plan = m.actions.plan_tap(self.action, screen, recognize)
        except m.actions.ScreenUnrecognised as error:  # a fixed reason naming the control, never OCR text
            return {**result, "refused": "the control is not exposed on the deciding frame", "detail": str(error)}
        # For the duck, around the whole duck box as recognised on this frame (pages.tap_duck); else around the point.
        found = m.pages.forbidden_word_near(recognize, self.around(m, screen, plan.target))
        return {**result, "target": list(plan.target), "guard": guard_label(found), "_screen": screen, "_plan": plan}

    def confirm(self, recognize, decided: dict, image=None) -> dict:
        m = _android()
        fresh = m.actions.read_screen(recognize)
        result = {"kind": fresh.kind}
        # The confirming frame is classified first (stricter than tap_shortcut and Runtime.key, which confirm a
        # shortcut by actions.confirm_shortcut alone): another screen stops before confirm_tap.
        if fresh.kind != "hud":
            return {**result, "refused": "the confirming frame is not the HUD", "detail": fresh.reason}
        target = m.actions.confirm_tap(decided["_plan"], decided["_screen"], recognize)
        if target is None:
            return {**result, "refused": "the control is not exposed in the same place on the confirming frame"}
        around = self.around(m, fresh, target)
        return {**result, "target": list(target), "guard": guard_label(m.pages.forbidden_word_near(recognize, around))}


class PageTap:
    """pagetap --title TITLE (--back | --text LABEL [--roi] | --node NODE): the agent's page rule (pages.tap_on_page):
    a page whose title starts with TITLE (pages.is_page; exactly TITLE for --node, as the task code taps it; for the
    SURVEY_MODALS nodes the recognised modal named TITLE) on both frames with the same title on both
    (actions.same_title), the target on both within actions.CONFIRM_TOLERANCE (actions._near), pages._forbidden_near
    around its box on both, and the task's own rule on both (survey_check: its page state and danger words; for
    --back, back_check on the title observed on each frame). --text takes only SURVEY_LABELS, each only on its pages; --node only SURVEY_NODES on
    its screen. The OCR'd title and every OCR'd text stay in memory: only kinds, booleans and fixed labels are
    recorded."""

    command = "pagetap"

    def __init__(self, title: str, back: bool, label: str | None, roi=None, node: str | None = None):
        if label is not None:
            if label not in SURVEY_LABELS:
                raise ProbeError(f"--text takes only the survey labels: {', '.join(SURVEY_LABELS)}")
            if title not in SURVEY_LABELS[label]:
                raise ProbeError(f"{label} is tapped only on: {', '.join(SURVEY_LABELS[label])}")
        if node is not None and SURVEY_NODES.get(node) != title:
            raise ProbeError(f"--node takes only {', '.join(f'{n} (on {t})' for n, t in SURVEY_NODES.items())}")
        if roi is not None and label is None:
            raise ProbeError("--roi goes with --text")
        if roi is not None and label == PARADISE_LABEL:
            raise ProbeError("--roi does not go with 乐园构想 (read only at its own place)")
        self.title, self.back, self.label, self.roi, self.node = title, back, label, roi, node

    def args(self) -> dict:
        args = {"title": self.title, "back": self.back}
        if self.label is not None:
            args.update(text=self.label, roi=self.roi)
        if self.node is not None:
            args["node"] = self.node
        return args

    def _on_page(self, screen) -> bool:
        pages = _android().pages
        if self.node in SURVEY_MODALS:
            return pages.is_modal(screen, self.title)
        # The realm labels, 乐园纪事, 乐园构想 and the crown menu entry only on the page titled exactly so; the other
        # crown labels on a page whose title starts with 奇迹之冠.
        if self.label in CROWN_PREFIXED:
            return pages.is_page(screen, self.title)
        exact = self.node or self.label in DANGER_CHECKED or self.label in (PARADISE_LABEL, RESONANCE_LABEL) \
            or self.label in EXCHANGE_LABELS
        return pages.is_exactly(screen, self.title) if exact else pages.is_page(screen, self.title)

    def _checked(self, result: dict, screen, image, recognize, target, stage: str) -> dict:
        """``result`` with the target and the guard (the shared forbidden words, then the task's own), or refused by
        the task's rule (survey_check) on this frame."""
        m = _android()
        refusal, task_guard = survey_check(self.node, screen, image, recognize, target, back=self.back,
                                           label=self.label)
        if refusal:
            return {**result, "refused": f"on the {stage} frame: {refusal}"}
        if self.node == LOOKBOOK_LIKE:  # the numbers the like is judged by afterwards (no names, no card content)
            votes, counts = like_numbers(frame_rows(recognize) or [])
            result = {**result, "like": {"votes": votes, "count": counts}}
        tap, around = self._aim(target)
        if self.label == RESONANCE_LABEL:
            guard = m.pages._forbidden_near(recognize, around, lambda text, box: m.pages.resonance_shop_row(
                screen, text, box, around))
            return {**result, "target": tap, "guard": guard_label(guard) or task_guard}
        near = paradise_forbidden_near if self.label == PARADISE_LABEL else m.pages._forbidden_near
        return {**result, "target": tap, "guard": guard_label(near(recognize, around)) or task_guard}

    def _aim(self, target):
        """``(tap box, guard box)`` for the recognised ``target``: the target itself, except 一键收获, tapped on its
        icon above the label and guarded around both (harvest_aim)."""
        if self.label == CROWN_MATCH:
            return crown_aim(target)
        if self.node == CROWN_AWARD_ICON:
            return crown_icon_aim(target)
        return harvest_aim(target) if self.node == DIG_HARVEST_ALL else (target, target)

    def _target(self, screen, recognize):
        actions = _android().actions
        if self.back:
            box = screen.targets.get("back")
            return (list(box), None) if box else (None, "no back arrow")
        if self.node:
            result = survey_recognize(recognize, self.node)
            return (actions._box(result), None) if actions._hit(result) else (None, "the control is not recognised")
        if self.label == PARADISE_LABEL:
            return paradise_label(recognize)
        return find_label(recognize, self.label, self.roi)

    def decide(self, recognize, image=None) -> dict:
        m = _android()
        screen = m.actions.read_screen(recognize)
        result = {"kind": screen.kind, "title_match": self._on_page(screen)}
        if not result["title_match"]:
            return {**result, "refused": "the deciding frame is not the page with that title"}
        target, why = self._target(screen, recognize)
        if why:
            return {**result, "refused": f"on the deciding frame: {why}"}
        return {**self._checked(result, screen, image, recognize, target, "deciding"), "_screen": screen}

    def confirm(self, recognize, decided: dict, image=None) -> dict:
        m = _android()
        fresh = m.actions.read_screen(recognize)
        result = {"kind": fresh.kind, "title_match": self._on_page(fresh)
                  and m.actions.same_title(fresh.title, decided["_screen"].title)}
        if not result["title_match"]:
            return {**result, "refused": "the confirming frame is not the same page (kind or title differs)"}
        target, why = self._target(fresh, recognize)
        if why:
            return {**result, "refused": f"on the confirming frame: {why}"}
        if not m.actions._near(self._aim(target)[0], decided["target"]):
            return {**result, "refused": f"the target moved more than {m.actions.CONFIRM_TOLERANCE} px between the frames"}
        checked = self._checked(result, fresh, image, recognize, target, "confirming")
        if "like" in checked and checked["like"] != decided.get("like"):
            return {**checked, "refused": "the votes left or the card's count differ between the two frames"}
        return checked


class LayerTap:
    """layertap (--dig-confirm | --reward [--point X,Y]): one tap on a screen that is not a page, decided and
    confirmed on two fresh frames as pagetap's (the same rule on both, the target within actions.CONFIRM_TOLERANCE).
    --dig-confirm: the dig choice modal's 「确认收获」 (dig_choice). --reward: blank space at ``point`` (one of the
    tasks' dismissal points, default redeem.DISMISS_POINT, the plain layer's) on the shared 「恭喜获得」 layer
    (reward_blank, with the pixel check around the point on both frames). Survey only: never retried after a send.
    Only kinds, the target, fixed labels and the pixel check's numbers are recorded."""

    command = "layertap"
    MODES = ("dig-confirm", "reward", "realm-cancel", "realm-overflow", "signin", "detail-close", "crown-x",
             "photo-back", "jihua-prompt", "jihua-text", "jihua-material", "jihua-close", "jihua-back",
             "jihua-final")

    def __init__(self, mode: str, point=None, text: str | None = None):
        # 星荧草 never (the orchestrator 12-11 17:50): only the agent's jihua.MATERIALS are tapped.
        allowed = (tuple(n for n in JIHUA_MATERIALS if n in _android().jihua.MATERIALS) if mode == "jihua-material"
                   else JIHUA_STATION_LABELS)
        if mode == "jihua-final":  # text: "<material>:<owned before>" (the agent's jihua.MATERIALS only)
            name, _sep, count = (text or "").partition(":")
            if name not in _android().jihua.MATERIALS or not count.isdigit():
                raise ProbeError("--jihua-final takes <纽扣松果|小绵菊>:<owned count read before>")
        elif (mode in ("jihua-text", "jihua-material")) != (text is not None) or (text is not None and text not in allowed):
            raise ProbeError(f"--{mode} takes only {', '.join(allowed)}")
        self.text = text
        if mode not in self.MODES:
            raise ProbeError(f"layertap takes only {' or '.join('--' + m for m in self.MODES)}")
        if point is not None and mode != "reward":
            raise ProbeError("--point goes with --reward")
        if mode == "reward":
            point = list(point) if point is not None else list(_android().redeem.DISMISS_POINT)
            problem = reward_point_problem(point)
            if problem:
                raise ProbeError(problem)
        self.mode, self.point = mode, point

    def args(self) -> dict:
        return {"mode": self.mode, **({"point": self.point} if self.point is not None else {}),
                **({"text": self.text} if self.text is not None else {})}

    def _judge(self, recognize, image, stage: str) -> dict:
        screen = _android().actions.read_screen(recognize)
        result = {"kind": screen.kind}
        if self.mode == "reward":
            target = list(self.point)
            refusal, guard, patch = reward_blank(screen, image, recognize, target)
            if patch is not None:
                result["patch"] = {"std": patch["std"], "edges": patch["edges"]}
        elif self.mode == "realm-cancel":
            target, refusal, guard = realm_cancel(screen, recognize)
        elif self.mode == "realm-overflow":
            target, refusal, guard = realm_overflow(screen, recognize)
        elif self.mode == "signin":
            target, refusal, guard, result["state"] = signin_row(screen, recognize)
        elif self.mode == "detail-close":
            target, refusal, guard = detail_close(screen, recognize)
        elif self.mode == "crown-x":
            target, refusal, guard = crown_x(screen, image, recognize)
        elif self.mode == "photo-back":
            target, refusal, guard = photo_back(screen, recognize)
        elif self.mode == "jihua-prompt":
            target, refusal, guard = jihua_prompt(screen, recognize)
        elif self.mode == "jihua-text":
            target, refusal, guard = jihua_station_label(recognize, self.text)
        elif self.mode == "jihua-back":
            target, refusal, guard = jihua_station_back(recognize)
        elif self.mode == "jihua-close":
            target, refusal, guard = jihua_box_close(recognize)
        elif self.mode == "jihua-material":
            target, refusal, guard = jihua_material(image, recognize, self.text)
        elif self.mode == "jihua-final":
            target, refusal, guard = jihua_final(image, recognize, self.text)
        else:
            target, refusal, guard = dig_choice(screen, recognize)
        if refusal:
            return {**result, "refused": f"on the {stage} frame: {refusal}"}
        return {**result, "target": target, "guard": guard}

    def decide(self, recognize, image=None) -> dict:
        return self._judge(recognize, image, "deciding")

    def confirm(self, recognize, decided: dict, image=None) -> dict:
        m = _android()
        result = self._judge(recognize, image, "confirming")
        if not result.get("refused") and (self.mode == "signin" and decided.get("state") is None
                                           or result.get("state") != decided.get("state")):  # Codex p8-unit7-r1/r2, 3
            return {"kind": result["kind"], "refused": "the sign-in screen's state changed between the frames"}
        if not result.get("refused") and not m.actions._near(result["target"], decided["target"]):
            return {"kind": result["kind"],
                    "refused": f"the target moved more than {m.actions.CONFIRM_TOLERANCE} px between the frames"}
        return result


def write_image(path: Path, frame) -> bool:
    """Encode ``frame`` by ``path``'s suffix and write the bytes with Python's file API: cv2.imwrite opens the path
    with the C library's narrow-character API, which on Windows cannot open a path holding non-ASCII characters
    (it then returns False and writes nothing). True when written."""
    import cv2

    ok, encoded = cv2.imencode(Path(path).suffix or ".png", frame)
    if not ok:
        return False
    Path(path).write_bytes(encoded.tobytes())
    return True


def save_frame(out: Path, name: str, frame) -> str | None:
    """Write ``frame`` as ``out``/``name``.png; its file name, or None when there is no frame or it was not written."""
    if frame is None:
        return None
    path = out / f"{name}.png"
    try:
        written = write_image(path, frame)
    except Exception:  # noqa: BLE001 - any failure is a missing frame
        written = False
    return path.name if written else None


def guarded_tap(device: Device, recognizer, args, spec) -> int:
    """The exit status of one guarded_attempt with --out and --after-ms."""
    return guarded_attempt(device, recognizer, spec, out=Path(args.out), after_ms=args.after_ms)[0]


def guarded_attempt(device: Device, recognizer, spec, *, out: Path, after_ms: int) -> tuple[int, dict]:
    """One tap decided and confirmed by ``spec`` (HudTap, PageTap) under the agent's rules, sent only when every check
    passes; returns the status (0 tapped and lift confirmed, STATUS_REFUSED nothing sent, STATUS_UNCONFIRMED sent but
    the tap failed or its lift was not confirmed, STATUS_NO_AFTER_FRAME confirmed but no after frame) and the attempt's
    record. The purpose is the input log's.

    In order: a device touch reading (nothing held, a valid boot id); focus; the deciding frame (spec.decide, guard
    clear, saved); a reading; focus; a fresh confirming frame (spec.confirm, guard clear, saved); a reading (the
    baseline). Every reading must show the first reading's boot id and latest event: no input reached the device while
    the frames were captured and decided on. Then one tap at touch_point(confirmed target) through Device.tap (focus
    checked, intent logged, then CONFIRM_DEADLINE_S since the confirming capture was requested checked right before
    post_click; TOUCH_MARKER created before the tap, removed only after the device showed its lift).
    Once the tap may have reached the device, settle_contact runs in ``finally`` (also on an exception or an
    interrupt): release_all, the device must show nothing held and an injected UP newer than the baseline, else one
    explicit UP and read again, else the touch marker. Only after a confirmed lift, after ``after_ms``, the after
    frame. The frames are saved under ``out`` and one JSON line per attempt is appended to ``out``/attempts.jsonl
    (kinds, the target, guard labels, touch states, outcome; no OCR text, no event times)."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now().astimezone()
    stamp = f"{now.strftime('%Y%m%d-%H%M%S-%f')[:-3]}-{spec.command}"
    record = {"time": now.isoformat(timespec="milliseconds"), "command": spec.command, "args": spec.args(),
              "purpose": device.log.purpose, "screens": [], "guard": [], "target": None, "point": None, "touch": {},
              "frames": {}, "outcome": None}
    readings = {}

    def free(stage):
        snapshot = touch_reading(device)
        record["touch"][stage] = snapshot.state if snapshot is not None else None
        why = touch_free(snapshot)
        if why:
            raise TapRefused(why, stage)
        first = readings.get("before_decide")
        if first is not None and (snapshot.boot_id != first.boot_id or snapshot.latest != first.latest):
            raise TapRefused("the device dispatched input (or restarted) while the frames were decided on", stage)
        readings[stage] = snapshot
        return snapshot

    def frame(stage, judge):
        device.check_foreground(spec.command, record["args"])  # a refusal is logged by the device
        recognizer.last_frame = None  # a failed capture must not save an earlier frame as this one
        try:
            # The judge also gets the captured image (set before it runs), for checks by colour (redeem.quiet).
            result = recognizer.on_one_frame(lambda recognize: judge(recognize, recognizer.last_frame))
        finally:
            name = save_frame(out, f"{stamp}-{stage}", recognizer.last_frame)
            if name:
                record["frames"][stage] = name
        record["screens"].append(result.get("kind"))
        if "patch" in result:  # layertap --reward's pixel check: two numbers per frame
            record.setdefault("patch", []).append(result["patch"])
        if "title_match" in result:
            record.setdefault("title_match", []).append(result["title_match"])
        if "like" in result:  # the like's votes left and the first card's count on each frame (numbers only)
            record.setdefault("like", []).append(result["like"])
        if result.get("refused"):
            detail = result.get("detail")
            raise TapRefused(result["refused"] + (f" ({detail})" if detail else ""), stage)
        record["guard"].append(result["guard"])
        if result["guard"]:
            raise TapRefused(f"a forbidden word ({result['guard']}) lies within the guard margin", stage)
        if not name:
            raise TapRefused("the frame could not be saved", stage)
        return result

    m = _android()
    status, sent, settled = STATUS_REFUSED, False, None
    try:
        free("before_decide")
        decided = frame("decide", spec.decide)
        record["target"] = decided["target"]
        free("before_confirm")
        # The decision's deadline runs from before the confirming capture is even requested (a capture delivered
        # late cannot extend it) and goes with the tap to Device.tap, which refuses to post after it.
        requested = time.monotonic()
        not_after = requested + CONFIRM_DEADLINE_S
        confirmed = frame("confirm", lambda recognize, image: spec.confirm(recognize, decided, image))
        baseline = free("before_tap")
        point = [int(v) for v in m.touch_point(list(confirmed["target"]))]
        record["point"] = point
        dispatches, tapped, reserved = device.dispatches, False, False
        try:
            # As the agent's touch marker: on disk before anything is sent, removed only once the device has shown
            # this tap's lift (settle_contact); an interruption or a kill in between leaves it, and every later probe
            # input refuses until the device is checked.
            reserved = reserve_touch_marker(device)
            if not reserved:
                raise ProbeError("the touch marker could not be written before the tap")
            tapped = device.tap(point[0], point[1], PROBE_CONTACT, not_after=not_after)
        except ProbeError as error:  # the marker, the final focus query or the deadline, before anything was posted
            if device.dispatches != dispatches:
                raise
            record["confirm_to_send_ms"] = round((time.monotonic() - requested) * 1000)
            raise TapRefused(str(error), "deadline" if isinstance(error, DeadlineExpired) else "tap") from None
        finally:
            sent = device.dispatches != dispatches
            if sent:
                record["confirm_to_send_ms"] = round((device.dispatched_at - requested) * 1000)
                settled = settle_contact(device, baseline)
                interruption = settled.pop("_interruption", None)
                record["touch"].update(settled)
                if interruption is not None:  # the recovery is done; the stop goes on
                    raise interruption
            elif reserved:  # nothing reached the device
                clear_touch_marker()
        if not tapped or not settled["released_after"]:
            status = STATUS_UNCONFIRMED
            record["outcome"] = "sent: " + ("the tap failed; " if not tapped else "") + \
                ("lift confirmed by the device" if settled["released_after"] else
                 "the device did not show this tap's lift" + (" (touch marker written)" if settled.get("marker")
                                                              else " (touch marker NOT written)"))
        else:
            time.sleep(after_ms / 1000)
            name = save_frame(out, f"{stamp}-after", device.capture())
            if name:
                record["frames"]["after"] = name
                status, record["outcome"] = 0, "tapped; lift confirmed by the device" + (
                    " after an explicit UP" if settled["explicit_up"] else "")
            else:
                status, record["outcome"] = STATUS_NO_AFTER_FRAME, \
                    "tapped; lift confirmed by the device; after frame missing"
    except TapRefused as error:
        record.update(outcome=f"refused at {error.stage}: {error}", refused_at=error.stage)
        if not record["frames"]:
            record["frames_note"] = "no frame: refused before any capture or the capture failed"
    except ProbeError as error:  # focus, or the recognizer failed (JudgeFailed names only its kind)
        if sent:
            raise
        record["outcome"] = f"refused: {error}"
    finally:
        if record["outcome"] is None:
            lifted = bool(settled and settled["released_after"])
            record["outcome"] = "interrupted" + ((" after sending: lift " + ("confirmed" if lifted else "not confirmed"))
                                                 if sent else "; nothing sent")
            status = STATUS_UNCONFIRMED if sent else STATUS_REFUSED
        if status == STATUS_REFUSED:
            device.log.write(spec.command, record["args"], False, refused=record["outcome"])
        else:
            device.log.write(spec.command, record["args"], status == 0, point=record["point"], outcome=record["outcome"],
                             touch=record["touch"])
        with (out / ATTEMPTS_FILE).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(json.dumps(record, ensure_ascii=False), flush=True)
        if status:
            print(f"error: {record['outcome']}", file=sys.stderr, flush=True)
    return status, record


def _runner_module():
    """scripts/android/runner.py (its device lock), sharing this module with it as _replay_module does."""
    if __name__ in sys.modules:
        sys.modules.setdefault("probe", sys.modules[__name__])
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import runner
    return runner


def device_lock(serial: str):
    """The emulator's host-wide device lock (runner.take_device_lock, the one the runner and the client take), held
    until the returned handle is closed; ProbeError when another process holds it."""
    runner = _runner_module()
    try:
        return runner.take_device_lock(serial)
    except runner.RunnerError as error:
        raise ProbeError(str(error)) from None


def _guarded_command(args, spec) -> int:
    """Hold the emulator's host-wide device lock (the one the runner and the client take: no guarded tap while either
    drives this emulator), check through adb that nothing is held before connecting (connect() captures), connect, and
    run one guarded tap with one recognizer (both layers, as the client)."""
    if args.raw:
        raise ProbeError(f"{spec.command} decides on the 720p frame the agent's checks assume; drop --raw")
    check_duration(args.after_ms)
    lock = device_lock(args.serial)
    try:
        require_free_before_connecting(args)
        device = connect(args)
        recognizer = Recognizer(device.controller, android_layer=True)
        try:
            return guarded_tap(device, recognizer, args, spec)
        finally:
            recognizer.release()
    finally:
        lock.close()


def _plain_argument(name: str, value: str) -> str:
    if not re.sub(r"\s", "", value or ""):
        raise ProbeError(f"{name} must not be empty")
    if re.search(r"\d{8,}", value):  # nothing UID-shaped reaches the input log or the attempt records
        raise ProbeError(f"{name} must not hold 8 or more digits in a row")
    return value


def cmd_hudtap(args) -> int:
    return _guarded_command(args, HudTap(args.action))


def cmd_pagetap(args) -> int:
    _plain_argument("--title", args.title)
    if args.text is not None:
        _plain_argument("--text", args.text)
    return _guarded_command(args, PageTap(args.title, args.back, args.text, args.roi, args.node))


def cmd_layertap(args) -> int:
    mode = ("dig-confirm" if args.dig_confirm else "realm-cancel" if args.realm_cancel
            else "realm-overflow" if args.realm_overflow else "signin" if args.signin else "detail-close" if args.detail_close
            else "crown-x" if args.crown_x else "photo-back" if args.photo_back
            else "jihua-prompt" if args.jihua_prompt else "jihua-text" if args.jihua_text
            else "jihua-material" if args.jihua_material else "jihua-close" if args.jihua_close
            else "jihua-back" if args.jihua_back else "jihua-final" if args.jihua_final else "reward")
    return _guarded_command(args, LayerTap(mode, args.point, args.jihua_text or args.jihua_material
                                           or args.jihua_final))


def parse_point(text: str) -> list[int]:
    """X,Y on the 1280x720 frame (integers)."""
    try:
        values = [int(part) for part in text.split(",")]
    except ValueError:
        raise argparse.ArgumentTypeError("--point wants X,Y integers") from None
    if len(values) != 2:
        raise argparse.ArgumentTypeError("--point wants two integers X,Y")
    return values


def cmd_shell(args) -> int:
    """One of the fixed read-only DIAGNOSTICS; --grep filters its lines here, not on the device."""
    command = DIAGNOSTICS[args.name]
    pattern = re.compile(args.grep) if args.grep else None
    device = connect(args)
    output = device.shell(command, args.timeout)
    if output is None:
        print("shell command failed", file=sys.stderr)
        return 1
    for line in output.splitlines():
        if pattern is None or pattern.search(line):
            print(line)
    return 0


def cmd_steps(args) -> int:
    steps = load_steps(args.file)
    device = connect(args)
    recognizer = Recognizer(device.controller) if any(isinstance(s, dict) and "reco" in s for s in steps) else None
    report = run_steps(device, steps, out=Path(args.out) if args.out else None, recognizer=recognizer)
    if args.report:
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=_jsonable),
                                      encoding="utf-8")
    return 0


def cmd_bgcheck(args) -> int:
    """Sample the emulator window's state over time, with freshness and a harmless input each time (JSON lines).

    Holds the emulator's device lock. Stops, with a failing exit status, when a contact may still be held, a guarded
    tap refused or was not confirmed, an input failed, or the quit dialog showed (never tapped). The guarded taps'
    frames and records go to OUT's folder, under <OUT stem>-frames/."""
    if args.raw:
        raise ProbeError("bgcheck works on the 720p frame its coordinates and checks assume; drop --raw")
    lock = device_lock(args.serial)
    try:
        return _bgcheck(args)
    finally:
        lock.close()


def _bgcheck(args) -> int:
    require_free_before_connecting(args)
    device = connect(args)
    recognizer = Recognizer(device.controller, android_layer=True)  # the guarded taps need both layers
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    frames = out.parent / f"{out.stem}-frames"  # the guarded taps' frames and attempts.jsonl
    status = 0
    try:
        for index in range(args.samples):
            if index:
                time.sleep(args.interval)
            try:
                sample = background_sample(device, recognizer, frames)
            except ProbeError as error:  # e.g. focus left the game: record it and stop sending
                sample = {"time": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                          "window": mac_window_state(), "error": str(error), "stop": True}
            if device.held:
                sample["held_after_sample"] = sorted(device.held)
            with out.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(sample, ensure_ascii=False, default=_jsonable) + "\n")
            print(json.dumps(sample, ensure_ascii=False, default=_jsonable), flush=True)
            failed_input = sample.get("tap_ok") is False or sample.get("back_ok") is False
            if sample.get("stop") or failed_input or device.held:
                status = 1
                break
    finally:
        failed = device.release_all()
        if failed:
            print(f"ERROR: could not lift contacts {failed}; check the device before sending more input",
                  file=sys.stderr, flush=True)
            status = 2
    return status


UID_SHAPED = re.compile(r"\d{8,}")  # a run of 8 or more digits (any script's): possibly a game UID


def uid_masked(text: str) -> str:
    """``text`` with every run of 8 or more digits replaced by "#": what reco and reco-all print or write carries OCR
    text (rejected candidates and raw details too), and a frame can show the UID."""
    return UID_SHAPED.sub("#", text)


def cmd_reco(args) -> int:
    if args.live:
        controller = connect(args).controller
    else:
        controller = frame_controller(Path(args.frame))
    for result in Recognizer(controller, android_layer=True).run_many(args.nodes, any_roi=args.any_roi):
        print(uid_masked(json.dumps(result, ensure_ascii=False, default=_jsonable)))
    return 0


def cmd_reco_all(args) -> int:
    recognizer = Recognizer(frame_controller(Path(args.frame)))
    results = recognizer.run_many(recognition_nodes(args.filter), any_roi=args.any_roi)
    for result in results:
        if result["hit"] or result.get("widened_hit"):
            print(uid_masked(json.dumps(result, ensure_ascii=False, default=_jsonable)), flush=True)
    summary = {"frame": str(args.frame), "nodes": len(results), "hit": sum(r["hit"] for r in results),
               "widened_hit": sum(bool(r.get("widened_hit")) for r in results)}
    print(uid_masked(json.dumps(summary, ensure_ascii=False)))
    if args.json:
        Path(args.json).write_text(uid_masked(json.dumps({"summary": summary, "results": results}, ensure_ascii=False,
                                                         indent=1, default=_jsonable)), encoding="utf-8")
    return 0


def android_screen(recognize) -> dict:
    """What the Android action table would do on this frame: the screen and, per named action, the tap or the
    refusal. Read-only."""
    if str(AGENT) not in sys.path:
        sys.path.insert(0, str(AGENT))
    from android import actions

    screen = actions.read_screen(recognize)
    plans = {}
    for action in sorted(actions.ACTIONS):
        try:
            plan = actions.plan_tap(action, screen, recognize)
            plans[action] = {"tap": plan.target, "key": plan.key, "completes": plan.completes}
        except actions.ScreenUnrecognised as error:
            plans[action] = {"refused": str(error)}
    return {"screen": screen.kind, "targets": screen.targets, "reason": screen.reason, "plans": plans}


def cmd_screen(args) -> int:
    """Classify frames with the Android action table (resource/ plus resource_android/). Sends no input."""
    def show(name, result):
        print(json.dumps({"frame": str(name), **result}, ensure_ascii=False, default=_jsonable), flush=True)

    if args.live:
        show("live", Recognizer(connect(args).controller, android_layer=True).on_one_frame(android_screen))
        return 0
    replay = _replay_module()  # saved frames: one recognizer for all of them, under the replay's limits
    with replay.Replay() as session:
        for path, result in session.run(args.frame,
                                        lambda recognizer, _path, _image: recognizer.on_one_frame(android_screen)):
            show(path, result)
    return 0


# ---------------------------------------------------------------- fix (phase E movement, read-only)


def _opaque(text: str) -> dict:
    """A quest-tracker row without its OCR text: its length and a short hash (equal hashes: the same text)."""
    import hashlib
    return {"length": len(text), "sha1": hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]}


def cmd_fix(args) -> int:
    """The movement backend's reading of frames (android.minimap, android.move.classify): the minimap fix
    around --hint, the camera yaw, whether the chevron sits at the pivot, and the screen class the walk would act on.
    Sends no input (the device walk is the runner's dev-only MaaNikki_AndroidWalkProbe)."""
    if str(AGENT) not in sys.path:
        sys.path.insert(0, str(AGENT))
    from android import actions, move
    from android.minimap import MinimapReader

    reader = MinimapReader(args.map, RESOURCE)

    def judge(recognizer, name, _image=None):
        verdict = recognizer.on_one_frame(
            lambda recognize: move.classify(actions.read_screen(recognize), recognize, recognizer.last_frame))
        frame = recognizer.last_frame
        fix = reader.fix(frame, tuple(args.hint), args.search)
        print(json.dumps({"frame": str(name), "screen": verdict.kind, "reason": verdict.reason,
                          "tracker": [_opaque(entry) for entry in verdict.regions], "chevron": reader.present(frame),
                          "fix": fix.log(), "from_hint": round(math.dist((fix.x, fix.y), args.hint), 2)},
                         ensure_ascii=False), flush=True)

    if args.live:
        judge(Recognizer(connect(args).controller, android_layer=True), "live")
        return 0
    replay = _replay_module()  # saved frames: one recognizer for all of them, under the replay's limits
    with replay.Replay() as session:
        for _ in session.run(args.frame, judge):
            pass
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--adb", default=os.environ.get("MAANIKKI_ADB", DEFAULT_ADB))
    parser.add_argument("--serial", default=os.environ.get("MAANIKKI_ADB_SERIAL", DEFAULT_SERIAL))
    parser.add_argument("--input", choices=sorted(INPUT_METHODS), default="maatouch")
    parser.add_argument("--screencap", choices=sorted(SCREENCAP_METHODS), default="netcat")
    parser.add_argument("--log", default=str(DEFAULT_LOG))
    parser.add_argument("--raw", action="store_true", help="device pixels instead of the 1280x720 frame")
    parser.add_argument("--clear-touch-marker", action="store_true",
                        help=f"remove {TOUCH_MARKER.name} (an unconfirmed lift) once a reading shows nothing held")
    sub = parser.add_subparsers(dest="command", required=True)

    def with_purpose(p):
        p.add_argument("--purpose", required=True, help="why this input is sent; written to the input log")
        p.add_argument("--after", help="save a frame to this directory after the input")
        p.add_argument("--after-ms", type=int, default=600)
        return p

    sub.add_parser("info").set_defaults(func=cmd_info)
    p = sub.add_parser("capture")
    p.add_argument("--out", required=True)
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--interval", type=int, default=0)
    p.add_argument("--prefix", default="")
    p.set_defaults(func=cmd_capture)
    p = with_purpose(sub.add_parser("tap"))
    p.add_argument("x", type=int)
    p.add_argument("y", type=int)
    p.add_argument("--contact", type=int, default=0)
    p.add_argument("--hold", type=int, default=0, help="hold milliseconds (down/up instead of click)")
    p.set_defaults(func=cmd_tap)
    p = with_purpose(sub.add_parser("swipe"))
    for name in ("x1", "y1", "x2", "y2"):
        p.add_argument(name, type=int)
    p.add_argument("--duration", type=int, default=300)
    p.set_defaults(func=cmd_swipe)
    p = with_purpose(sub.add_parser("key"))
    p.add_argument("keycode", type=int, help="Android KEYCODE_* number")
    p.set_defaults(func=cmd_key)
    p = with_purpose(sub.add_parser("text"))
    p.add_argument("value")
    p.set_defaults(func=cmd_text)

    def guarded(p):
        p.add_argument("--purpose", required=True, help="why this input is sent; written to the input log")
        p.add_argument("--out", required=True, help="directory for the deciding, confirming and after frames and "
                                                    f"{ATTEMPTS_FILE}")
        p.add_argument("--after-ms", type=int, default=600, help="wait before the after frame")
        return p
    p = guarded(sub.add_parser("hudtap", help="one HUD tap under the agent's rules (two frames, guard, device lift)"))
    p.add_argument("action", choices=HUD_TAP_ACTIONS)
    p.set_defaults(func=cmd_hudtap)
    p = guarded(sub.add_parser("pagetap", help="one tap on a page under the agent's rules (two frames, guard, "
                                               "device lift)"))
    p.add_argument("--title", required=True, help="the page's title starts with this (whitespace aside)")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--back", action="store_true", help="the page's back arrow")
    group.add_argument("--text", help="the one OCR block on the frame reading exactly this text (whitespace aside); "
                                      f"only {', '.join(SURVEY_LABELS)}, each on its own pages")
    group.add_argument("--node", help="a recognised control, each only on its own screen (--title exactly that): "
                                      + ", ".join(f"{n} on {t}" for n, t in SURVEY_NODES.items()))
    p.add_argument("--roi", type=parse_roi, help="x,y,w,h where the --text block must lie (it must still be the only "
                                                 "one on the whole frame); the bottom-left UID corner is never read")
    p.set_defaults(func=cmd_pagetap)
    p = guarded(sub.add_parser("layertap", help="one tap on a screen that is not a page, under the agent's rules "
                                                "(two frames, guard, device lift); survey only, never retried"))
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--dig-confirm", action="store_true",
                       help="the dig choice modal's 确认收获: 确认收获 and 再次挖掘 each read once on one row, 再次挖掘 "
                            f"at least {CHOICE_AGAIN_CLEAR} px from the tap, no dig or forbidden word near it")
    group.add_argument("--reward", action="store_true",
                       help="blank space on the shared 恭喜获得 reward layer (its title and hint recognised, no text "
                            "near the point)")
    group.add_argument("--realm-cancel", action="store_true",
                       help="the 试炼奖励 dialog's 取消 (what 快速挑战 opens): its title, line, 取消 and 注入活跃能量 each "
                            f"read once at their places, no other dialog wording, 注入活跃能量 and any badge at least "
                            f"{REALM_CONFIRM_CLEAR} px from the tap, no realm or forbidden word near it")
    group.add_argument("--realm-overflow", action="store_true",
                       help="the 祝福闪光数量溢出 dialog's 取消 (android.realm.overflow_dialog: its title, capacity line, "
                            "question, 取消 and 确认 each read once at their places, 确认 at least "
                            f"{REALM_CONFIRM_CLEAR} px from the tap, no other dialog wording or danger word but its own); "
                            "never 确认")
    group.add_argument("--signin", action="store_true",
                       help="the daily sign-in screen's prompt 点击领取今日奖励 (android.signin.target: read exactly once "
                            "at its place, no other CJK text, no stop screen, dialog, layer, close mark or forbidden "
                            "word on the frame), no forbidden word near it")
    group.add_argument("--crown-x", action="store_true",
                       help="the x-shaped star at the 赛事嘉奖 list panel's top-right corner (the list's title in place, "
                            "the star's bright pixels in their box, no text near it)")
    group.add_argument("--photo-back", action="store_true",
                       help="the back arrow of the camera's page after the shutter (untitled; the arrow in place and "
                            "lit, 趣拼海报/编辑照片/投稿/留影 each read once in place, no dialog, no forbidden word)")
    group.add_argument("--jihua-prompt", action="store_true",
                       help="the 素材激化 realm's interaction prompt: exactly one text row in the prompt column "
                            "(move.PROMPT_COLUMN) reading exactly 打开素材激化台, no other row there, no forbidden word near")
    group.add_argument("--jihua-text", help="a label on the 素材激化 station (its title 素材激化 read at its place, the "
                                             "label read exactly once, no dialog button, no danger word near): "
                                             "survey labels only")
    group.add_argument("--jihua-material", help="a material cell on the 素材激化 station's grid, found by upstream's "
                                                 "icon (catalog game_img) at score >= 0.9, the station title in place")
    group.add_argument("--jihua-final", help="NAME:OWNED: the 素材激化 station's 「激化材料」 (the final confirmation), only "
                                              "where jihua.final_ready holds for NAME's cell and the owned count "
                                              "read before (the filled slot of 2026-12-11)")
    group.add_argument("--jihua-back", action="store_true",
                       help="the 素材激化 station's back arrow left of its title (no 选择材料 box open)")
    group.add_argument("--jihua-close", action="store_true",
                       help="the 选择材料 box's close mark at its top right (title, 清空 and 确认 read once at their places)")
    group.add_argument("--detail-close", action="store_true",
                       help="the weekly gift's 商品详情 popup's close mark (its title read once inside the popup's "
                            "panel, the close mark at its place, no stop screen, quit dialog, layer or 确认 tapped), "
                            "no forbidden word near it")
    p.add_argument("--point", type=parse_point, help="X,Y for --reward: one of the tasks' dismissal points, 600,705 "
                                                     "(redeem, the default), 800,705 (daily), 480,660 (monthly)")
    p.set_defaults(func=cmd_layertap)
    p = sub.add_parser("shell")
    p.add_argument("name", choices=sorted(DIAGNOSTICS))
    p.add_argument("--grep", help="keep only lines matching this regular expression")
    p.add_argument("--timeout", type=int, default=10000)
    p.set_defaults(func=cmd_shell)
    for name in ("steps", "gesture"):
        p = sub.add_parser(name)
        p.add_argument("file")
        p.add_argument("--purpose", required=True)
        p.add_argument("--out", help="directory for capture steps")
        p.add_argument("--report", help="write the step report as JSON")
        p.set_defaults(func=cmd_steps)
    p = sub.add_parser("bgcheck")
    p.add_argument("--purpose", required=True)
    p.add_argument("--out", required=True, help="JSON lines file to append samples to")
    p.add_argument("--samples", type=int, default=1)
    p.add_argument("--interval", type=float, default=120)
    p.set_defaults(func=cmd_bgcheck)
    p = sub.add_parser("reco")
    p.add_argument("nodes", nargs="+")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--frame")
    group.add_argument("--live", action="store_true")
    p.add_argument("--any-roi", action="store_true")
    p.set_defaults(func=cmd_reco)
    p = sub.add_parser("screen", help="what the Android action table would tap on a frame (no input)")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--frame", nargs="+")
    group.add_argument("--live", action="store_true")
    p.set_defaults(func=cmd_screen)
    p = sub.add_parser("fix", help="the movement backend's minimap fix and screen class on frames (no input)")
    p.add_argument("--map", required=True, help="map id in resource/navigation/maps.json, e.g. miraland")
    p.add_argument("--hint", type=float, nargs=2, required=True, metavar=("X", "Y"))
    p.add_argument("--search", type=float, default=40.0, help="search radius around the hint, map units")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--frame", nargs="+")
    group.add_argument("--live", action="store_true", help="one capture from the emulator (no input)")
    p.set_defaults(func=cmd_fix)
    p = sub.add_parser("reco-all")
    p.add_argument("--frame", required=True)
    p.add_argument("--filter")
    p.add_argument("--any-roi", action="store_true")
    p.add_argument("--json")
    p.set_defaults(func=cmd_reco_all)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        # SIGTERM (`timeout` sends it) becomes an interrupt: every command's release and recovery path runs for it.
        with terminate_as_interrupt():
            if hasattr(args, "purpose"):  # every command that sends input
                _plain_argument("--purpose", args.purpose)
                check_touch_marker(args)
            return args.func(args)
    except ProbeError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
