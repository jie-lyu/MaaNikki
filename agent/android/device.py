"""Process-wide state of input to the Android device, the owner lock, the stop request, the record file lock and the
host-unique device lock (moved from the old stack's agent/host/__init__.py lines 96-388 and file_io.exclusive_file_lock;
docs/android-on-upstream-design.md 3.1 and 3.2).

The data root layout below is shared by the client (client/src-tauri/src/commands/android_input.rs), this agent and
the headless runner (scripts/android/runner.py): the client takes "the stop request is gone" as its signal that it may
stop the tasker, so the three must agree on every path. Only the relative paths are named here; the root is the data
directory the client (or the runner) gave this process (MAANIKKI_DATA_DIR), never the install directory.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import threading
import time
from typing import NamedTuple

from android.target import UnsupportedInput

# The data root layout (relative to the data directory; unchanged from the old stack).
ANDROID_INPUT_DIR = ("config", "android-input")  # stop requests, the owner lock, touch reservations
OWNER_LOCK = "owner.lock"
TOUCH_MARKER = "touch.json"
STOP_REQUEST = "stop.request"
ACCOUNTS_DIR = ("config", "android", "accounts")  # per-account records (android.account.record_path)
ANDROID_CONFIG_DIR = ("config", "android")  # other Android records (e.g. the monthly pass's closed levels)
INPUT_LOG = ("logs", "android-input.jsonl")  # one line per Android input: its intent, then its outcome
# Everything else an Android run writes for diagnosis (the framework's own log, the message log, failure scenes and
# their frames) goes under logs/android/, never under debug/: the desktop client's diagnostic collector walks the
# data directory's debug/ tree (client/src-tauri/src/commands/utils.rs get_logs_dir, scanned by
# task_diagnostics.rs capture_task_start/discover_files) and uploads log tails and on_error/ frames of a failed desktop
# task; those frames and logs of an Android run hold the game UID. logs/android/ is read by nothing that uploads.
ANDROID_OUTPUT_DIR = ("logs", "android")
FRAMEWORK_LOG_DIR = "framework"  # Tasker.set_log_dir of the Android agent (maafw.log)
MESSAGES_DIR = "messages"  # android.messages.write_message
EVIDENCE_DIR = "on_error"  # android.session.AndroidEvidence
AGENT_LOG_DIR = "agent"  # the client's run slot writes the agent process's stdout and stderr here (android_run.rs)

# The host-unique Android device lock (design 3.2): one fixed path, independent of the data directory and of the
# ADB serial (one emulator answers to several serials, e.g. 127.0.0.1:5555 and emulator-5554), so the client's run
# slot and the developer runner can never drive the emulator at the same time however each was launched. Whoever
# starts an Android run (the client, the runner) takes it before it spawns the agent and holds it for the whole run;
# the agent process never takes it (it would find it held by its own parent). Never under TMPDIR, which differs per
# process environment. A later multi-emulator version names it by device identity instead.
DEVICE_LOCK_PATH = Path("/tmp/maanikki-android.lock")


class DeviceUnreachable(Exception):
    """The ADB device stopped answering: several shell reads in a row failed (each has its own timeout). The run
    stops with advice instead of waiting on an unreadable focus forever."""


class InputUnconfirmed(Exception):
    """A touch the device may not have completed (its release was not confirmed). Like UnsupportedInput it is no
    OSError/RuntimeError/ValueError, so no fallback catches it: the run stops before any further input."""


class QuietDispatch:
    """Risk 735 (the photo freeze on BlueStacks), mixed into DeviceInputState: the shutter's quiet window and every
    frame request's admission. One plain lock, _dispatch_lock, guards quiet_until (no frame request is submitted
    before it), pending_until (admission closed while the shutter's Click is in progress, see close_pending),
    last_dispatch (when the latest submission ended) and each submission itself: dispatching() holds it from the
    admission through the request's submission (post_screencap's post in AndroidRuntime._capture, a fast frame's GET
    in FastFrames._fetch), and begin_quiet, close_pending, open_after_click and keep_gap's opening take it too, so no
    window opens between an admission and its submission, and no request slips between the shutter's gap check and
    its window. It is the innermost lock of the package: taken inside the input lock and FastFrames.lock, nothing is
    acquired while it is held, and nobody sleeps under it. quiet_left and pending_left read one float without it
    (wait_quiet's polling never waits on a request). All times are the host's time.monotonic, never device time."""
    QUIET_SLICE_S = .1  # how long wait_quiet sleeps between its stop checks
    PENDING_BOUND_S = 60  # close_pending's safety cap: a bug can never close admission for longer

    def init_quiet(self):
        self._dispatch_lock = threading.Lock()
        self.quiet_until, self.pending_until, self.last_dispatch = 0.0, 0.0, float("-inf")

    @contextmanager
    def dispatching(self):
        """Hold the dispatch lock around one frame request: yields True when admitted (no window open, admission not
        closed), and the caller submits its request inside the block, only then; False: nothing may be submitted.
        An admitted request's end (the block left, normally or by an exception) is noted as last_dispatch, so the
        shutter's band counts from when the submission ended, not from its admission (review round 3, finding 1)."""
        with self._dispatch_lock:
            now = time.monotonic()
            admitted = self.quiet_until <= now and self.pending_until <= now
            try:
                yield admitted
            finally:
                if admitted:
                    self.last_dispatch = max(self.last_dispatch, time.monotonic())

    def begin_quiet(self, seconds) -> None:
        """No frame request is submitted for ``seconds`` from now (a window already open is only ever lengthened);
        waits for a submission in progress."""
        with self._dispatch_lock:
            self.quiet_until = max(self.quiet_until, time.monotonic() + seconds)

    def close_pending(self, bound_s=None) -> None:
        """Right before the shutter's Click: no frame request is admitted until open_after_click (at most ``bound_s``),
        however long the Click takes to return (its focus checks, up to six lift reads of 5 s each, a pause for
        focus): the timed window, counted only from the Click's return, cannot run out during it. Default bound:
        PENDING_BOUND_S."""
        with self._dispatch_lock:
            bound_s = self.PENDING_BOUND_S if bound_s is None else bound_s
            self.pending_until = max(self.pending_until, time.monotonic() + bound_s)

    def open_after_click(self, quiet_s) -> None:
        """Right after the shutter's Click returned (and again in photo.press's finally, also for a Click refused
        unsent): admission no longer closed, and a ``quiet_s`` window from now, in one locked step."""
        with self._dispatch_lock:
            self.pending_until = 0.0
            self.quiet_until = max(self.quiet_until, time.monotonic() + quiet_s)

    @contextmanager
    def click_closed(self, quiet_s):
        """pages.tap_on_page's Click: with ``quiet_s`` (only the shutter's), close_pending before it and
        open_after_click whatever it did; with 0 nothing at all."""
        if quiet_s:
            self.close_pending()
        try:
            yield
        finally:
            if quiet_s:
                self.open_after_click(quiet_s)

    def quiet_left(self, now=None) -> float:
        """Seconds of the quiet window still to run at ``now`` (default: now; 0.0 when none is open)."""
        return max(0.0, self.quiet_until - (time.monotonic() if now is None else now))

    def pending_left(self) -> float:
        """Seconds admission stays closed at most (close_pending; 0.0 when it is not)."""
        return max(0.0, self.pending_until - time.monotonic())

    def wait_quiet(self, stopped, pending=False) -> bool:
        """Sleep out an open quiet window (with ``pending``, AndroidRuntime._capture's, also a closed admission) in
        QUIET_SLICE_S slices, capturing and sending nothing; False as soon as ``stopped()`` holds while it is open,
        True once none is."""
        while (left := max(self.quiet_left(), self.pending_left() if pending else 0.0)) > 0:
            if stopped():
                return False
            time.sleep(min(self.QUIET_SLICE_S, left))
        return True

    def hold_quiet(self) -> bool:
        """wait_quiet on the timed window only, never on a closed admission (a message posted from inside the Click
        would otherwise wait for itself; a message post takes no screencap: on the device 12-15 evening, 10 messages
        posted within 10 ms came with only 2 screencap connections, at the task's own ~0.7 s cadence). Ended early
        only by a genuine parent death (parent_exited without client_stopped): a client's Stop waits it out."""
        return self.wait_quiet(lambda: self.parent_exited and not self.client_stopped)

    def keep_gap(self, seconds, quiet=0) -> bool:
        """The shutter's band: sleep (outside the lock, capturing nothing) until ``seconds`` have passed since
        last_dispatch, then, under the dispatch lock, check the gap again and open a ``quiet`` window in the same
        step (a request submitted meanwhile means sleeping again). True when it slept."""
        slept = False
        while True:
            with self._dispatch_lock:
                now = time.monotonic()
                left = self.last_dispatch + seconds - now if seconds > 0 else 0
                if left <= 0:
                    self.quiet_until = max(self.quiet_until, now + quiet)
                    return slept
            time.sleep(left)
            slept = True


class DeviceInputState(QuietDispatch):
    """Process-wide state of input to Android devices; only Android code paths create or change it.

    Android input on this host has one owner and is scoped to the host, not to an ADB serial (one emulator is
    reachable under several serials, e.g. 127.0.0.1:5555 and emulator-5554):

    - owner: the first Android focus read, capture or touch takes an exclusive lock
      (config/android-input/owner.lock, held until the agent process exits). Another agent process gets nothing,
      so capture, decision and dispatch, and the focus epoch below, all belong to one process.
    - touch marker: before every touch config/android-input/touch.json is created exclusively (outside the cache
      the client can clear) and removed only after the touch is confirmed released: the framework reported it
      done and the device then showed this gesture's injected UP and no contact held (`dumpsys input`). A marker
      already present means an earlier touch was never confirmed: nothing is sent. The marker names the device
      the touch was meant for (serial and boot id), so the headless runner can clear it by reading that device
      before it connects (scripts/android/runner.py). When MaaNikki starts
      (phase B5) it takes the same owner lock and only then removes touch.json, never the lock file: the
      recovery boundary. Any storage error refuses the touch.
    - epoch: advanced by every observed loss of device focus (AndroidTarget records its own negative readings,
      under this lock); a frame captured before it is stale. Why it moved is kept for failure records only
      (epoch_causes: a count per cause, epoch_recent: the latest EPOCH_RECENT advances with their times); nothing
      decides on them.
    - account_epoch: advanced with the epoch by every cause except one: a focus reading whose shell call failed and
      whose immediate re-read in the same locked step named the game and the same process instance
      (AndroidTarget._read_focus; orchestrator 2026-12-06, option C). Such a reading still makes every earlier frame
      stale (the epoch moves); it no longer voids an account binding (android.account.Binding.valid compares this
      one, recorded with each frame's mark).
    - marks: (focus generation, epoch) per captured frame, recorded only if the epoch the capture started with is
      still current.
    - halted: this process saw an unconfirmed touch; nothing more is sent by it at all.
    - inputs: Android inputs this process sent (taps, swipes, gestures, text), counted under the lock as each is
      sent; every frame's mark records the count read when its capture began, under the lock, so every input it
      counts had been confirmed (or input halted) before that frame. Any input is sent only on a frame that counts
      every input sent so far (one input per deciding frame, deliberate difference 5; the old stack let a tap or a
      text input reuse a frame after another tap): a frame captured before an input that may have changed the screen
      authorises nothing after it, and the touch reading kept with the frame (the lift baseline) postdates the
      previous input's lift.
    - captures: Android screencaps completed (counted under the lock as each completes); a gesture is sent only on
      the latest one, so a gesture delayed behind another Runtime's capture decides again on the newer pixels.
    - last_lift: the injected UP that confirmed the latest touch (boot id, event time). A touch is confirmed only by
      an UP newer than both its frame's baseline and this one, so two taps decided on one frame cannot share a lift.
    - lifts_outstanding: a gesture ended with a lift posted but not reported done (a slow or wedged controller).
      Then nothing may stop the tasker: MaaFramework's Tasker::post_stop clears the controller's queued jobs, the
      queued UP included, while the running DOWN (posted without auto-up) still completes (Runtime._halt_unconfirmed).
    - lock: one touch at a time; reservation, halt, focus and marks are checked inside it right before dispatch.
      Android capture holds it from the touch reading until the frame is complete, so no frame is captured while
      a touch, a gesture's contact in particular, is down.
    - parent_exited: the agent's parent (the client side, or the runner) is gone (android.agent_main's parent
      watchdog). Every stop check of this process then answers "stopped" and a gesture in progress lifts early, so
      a running action ends through its normal path before the process exits. It is no user stop (android_user_stop
      stays False) and changes nothing on disk: no stop request, no touch marker is written or removed.
    - client_stopped: the client's run slot asked this run to stop through the stop pipe (android.agent_main's
      client_stop; P5 review round 2, finding 6). A user stop like stop.request (android_user_stop answers True,
      stop_requested too), carried without the data directory; it also sets parent_exited, whose checks are the ones
      every running action honours (a gesture lifts early), while a real parent exit leaves client_stopped False.
    - quiet_until, last_dispatch, _dispatch_lock (risk 735): QuietDispatch's, mixed in.
    """

    def __init__(self, root=None):
        import threading
        self.lock = threading.RLock()
        self.root = root
        self.halted = False
        self.recent_captures = []  # (requested, dispatched, returned) of the last accepted screencaps (diagnosis)
        self.epoch = 0
        self.account_epoch = 0
        self.epoch_causes = {}
        self.epoch_recent = []
        self.inputs = 0
        self.last_gesture = 0  # ``inputs`` right after the latest gesture was sent
        self.captures = 0
        self.last_lift = None
        self.lifts_outstanding = False
        self.parent_exited = False
        self.client_stopped = False
        self.game_instance = None  # the game process instance last read (android.target.game_instance)
        self.focus_reads = 0  # focus readings taken through AndroidTarget._read_focus
        self.instance_read = None  # the process instance that latest reading gave (None: unreadable)
        self.init_quiet()  # risk 735 (QuietDispatch)
        self._marks = {}
        self._owner = None

    def directory(self):
        return None if self.root is None else self.root.joinpath(*ANDROID_INPUT_DIR)

    def marker(self):
        directory = self.directory()
        return None if directory is None else directory / TOUCH_MARKER

    def stop_request(self):
        """config/android-input/stop.request: written by whoever stops a run (the client's Android finishing, the
        headless runner) before it waits for touch.json to go and then stops the tasker. Whoever starts a run
        removes a stale one before it spawns the agent."""
        directory = self.directory()
        return None if directory is None else directory / STOP_REQUEST

    def stop_requested(self) -> bool:
        """True when a stop was requested, or when that cannot be checked (nothing is sent then). Checked after the
        touch is reserved: a stopper that wrote the request before the reservation is seen here, and one that wrote
        it after finds touch.json and waits for this touch to finish before it stops the tasker."""
        if self.client_stopped:
            return True
        path = self.stop_request()
        if path is None:
            return True
        try:
            os.stat(path)
        except FileNotFoundError:
            return False
        except OSError:
            return True
        return True

    def claim(self):
        """Make this process the only one using Android input on this host; raises UnsupportedInput otherwise."""
        with self.lock:
            if self._owner is not None:
                return
            directory = self.directory()
            if directory is None:
                raise UnsupportedInput("没有 MaaNikki 的数据目录，无法记录安卓模拟器上的输入，暂不操作模拟器。")
            self._owner = take_owner_lock(directory / OWNER_LOCK)  # kept open: held as long as this process

    def begin_touch(self, device=None):
        """Reserve the next touch on disk, naming the device (serial and boot id) it is meant for; raises unless the
        reservation is there and this process owns it. A marker already present halts this process."""
        with self.lock:
            self.claim()
            path = self.marker()
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            except FileExistsError:
                self.halted = True
                raise InputUnconfirmed("安卓模拟器上一次的触摸没有确认抬起，设备也没有报告触点已经全部抬起，已停止所有输入；"
                                       "请检查模拟器后重新启动 MaaNikki。")
            except OSError:
                raise UnsupportedInput("无法记录安卓模拟器上的触摸（数据目录不可写），这一步暂不发送。") from None
            try:
                import datetime as _dt
                import uuid as _uuid
                # A nonce per reservation: no two markers are byte-identical, so a fingerprint taken from one can
                # never clear another. The whole payload must be on disk before the touch is sent.
                payload = json.dumps({"pid": os.getpid(), "since": _dt.datetime.now().astimezone().isoformat(),
                                      "nonce": _uuid.uuid4().hex, "device": device}).encode()
                written = 0
                while written < len(payload):
                    count = os.write(fd, payload[written:])
                    if count <= 0:
                        raise OSError("short write")
                    written += count
                os.fsync(fd)
                os.close(fd)
            except OSError:
                try:
                    os.close(fd)
                except OSError:
                    pass
                self.release_touch()  # nothing was sent: the half-written reservation is ours to remove
                raise UnsupportedInput("无法记录安卓模拟器上的触摸（数据目录不可写），这一步暂不发送。") from None

    def record_touch(self, action, fields, outcome) -> bool:
        """Append one touch to logs/android-input.jsonl under the data root (the rule: every input is logged): its
        intent ("sending") before it is dispatched, which must succeed or the touch is not sent, then its outcome.
        False when the line could not be written."""
        if self.root is None:
            return False
        import datetime as _dt
        logged = ("target", "begin", "end", "duration", "text", "gesture", "steps",  # gesture, steps: Runtime.gesture
                  "diagnosis")  # an overrun's timings (Runtime._overrun_diagnosis)
        entry = {"time": _dt.datetime.now().astimezone().isoformat(timespec="milliseconds"), "pid": os.getpid(),
                 "action": action, **{key: fields[key] for key in logged if key in fields},
                 "outcome": outcome}
        try:
            path = self.root.joinpath(*INPUT_LOG)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
            return True
        except OSError:
            return False

    def release_touch(self):
        """Remove this process's reservation: the touch was confirmed, or never sent. A reservation that cannot be
        removed halts this process (the next one will see it and refuse as well)."""
        with self.lock:
            try:
                self.marker().unlink()
            except FileNotFoundError:
                pass
            except OSError:
                self.halted = True
                raise UnsupportedInput("无法清除安卓模拟器的触摸记录，已停止所有输入；请重新启动 MaaNikki。") from None

    def halt(self):
        with self.lock:
            self.halted = True

    def mark_parent_exited(self):
        """The agent's parent is gone (deliberate difference 3, docs/android-p2-method-map.md): see parent_exited.
        Not under the input lock: a touch in its last checks holds it, and this flag must reach it."""
        self.parent_exited = True

    def mark_client_stop(self):
        """The client's stop pipe (see client_stopped): a user stop that every stop check of this process honours.
        Not under the input lock, like mark_parent_exited."""
        self.client_stopped = True
        self.parent_exited = True

    EPOCH_RECENT = 8

    def _advance(self, cause, account=True):
        """One epoch step (and one account_epoch step unless ``account`` is False), with its cause noted for failure
        records (epoch_details)."""
        import datetime as _dt
        self.epoch += 1
        if account:
            self.account_epoch += 1
        self.epoch_causes[cause] = self.epoch_causes.get(cause, 0) + 1
        when = _dt.datetime.now().astimezone().isoformat(timespec="milliseconds")
        self.epoch_recent = (self.epoch_recent + [{"epoch": self.epoch, "cause": cause, "time": when}])[
            -self.EPOCH_RECENT:]

    def observed_loss(self, cause="loss", *, account=True):
        """``cause``: why, for failure records only: "focus_unreadable" (a focus reading that could not be read and
        was not confirmed by its re-read), "focus_other" (one that named another package or none), "focus_reread"
        (a failed reading whose re-read confirmed the game and its process: ``account`` False, frames only),
        "unreachable" (ADB did not answer repeatedly), "not_ready" (a Runtime's own negative reading), "loss"
        (anything else)."""
        with self.lock:
            self._advance(cause, account)

    def epoch_details(self) -> dict:
        """The epochs, the count per cause and the latest advances (no device data, no UID): for failure records."""
        with self.lock:
            return {"epoch": self.epoch, "account_epoch": self.account_epoch, "causes": dict(self.epoch_causes),
                    "recent": list(self.epoch_recent)}

    def observed_instance(self, instance):
        """The game's process instance as just read (None: unreadable, changes nothing): a different one than last
        seen (a restart, or the first sight of a running game) advances the epoch like a loss of focus, so frames and
        account bindings from before it are stale (step P4, review round 1, finding 1)."""
        if instance is None:
            return
        with self.lock:
            if instance != self.game_instance:
                first = self.game_instance is None
                self.game_instance = instance
                self._advance("instance_first" if first else "instance")

    def mark_if_unchanged(self, frame, generation, epoch, touch=None, inputs=None, capture=None,
                          clock=None) -> bool:
        """Record the frame's (focus generation, epoch), the device's touch reading taken right before it was
        captured (``touch``: a TouchSnapshot, or None), the input count read then (``inputs``; None: the count now),
        its capture number (``capture``, from completed_capture; None: counted as completed now) and its clock
        (``clock``: a FrameClock, the capture call's start and the screencap's dispatch; None: no clock, so every
        decision deadline taken from the frame has already passed: decision_deadline), if ``epoch`` is still
        current."""
        import weakref
        with self.lock:
            if self.epoch != epoch:
                return False
            self._marks = {key: value for key, value in self._marks.items() if value[0]() is not None}
            # account_epoch now is the one the capture started with: it never moves without the epoch moving too.
            self._marks[id(frame)] = (weakref.ref(frame), (generation, epoch), touch,
                                      self.inputs if inputs is None else inputs,
                                      self.completed_capture() if capture is None else capture,
                                      (generation, self.account_epoch), clock)
            return True

    def note_capture(self, clock, returned):
        """Diagnosis only (risk 516): keep the last CAPTURES_KEPT accepted screencaps' timings (time.monotonic)."""
        with self.lock:
            self.recent_captures = (self.recent_captures + [(clock.requested, clock.dispatched, returned)])[
                -CAPTURES_KEPT:]

    def clock_of(self, frame):
        """The FrameClock recorded with ``frame``'s mark, or None (no mark, or a mark without a clock)."""
        entry = self._marks.get(id(frame)) if frame is not None else None
        return entry[6] if entry is not None and entry[0]() is frame else None

    def completed_capture(self) -> int:
        """Count a completed Android screencap (inside the capture's locked section); its number."""
        with self.lock:
            self.captures += 1
            return self.captures

    def superseded(self, frame) -> bool:
        """True when another screencap completed after ``frame`` (in any Runtime), or ``frame`` has no mark."""
        entry = self._marks.get(id(frame)) if frame is not None else None
        return entry is None or entry[0]() is not frame or entry[4] < self.captures

    def lift_floor(self, boot_id):
        """The event time of the UP that confirmed the latest touch on this guest (None: none, or another boot)."""
        if self.last_lift is None:
            return None
        seen, when = self.last_lift
        return None if seen is not None and boot_id is not None and seen != boot_id else when

    def consumed_lift(self, snapshot):
        """Record the UP that just confirmed a touch: a later touch needs a newer one."""
        with self.lock:
            self.last_lift = (snapshot.boot_id, snapshot.injected_up)

    def mark(self, frame, generation, touch=None, clock=None):
        """Tests only (AndroidRuntime._capture marks through mark_if_unchanged with the frame's own clock): ``clock``
        None stands for a screencap requested and dispatched now."""
        import time
        if clock is None:
            now = time.monotonic()
            clock = FrameClock(now, now)
        with self.lock:
            return self.mark_if_unchanged(frame, generation, self.epoch, touch, clock=clock)

    def sent_input(self, *, gesture=False):
        """Count an Android input as it is sent (under the lock, inside the dispatch)."""
        with self.lock:
            self.inputs += 1
            if gesture:
                self.last_gesture = self.inputs

    def predates_input(self, frame) -> bool:
        """True when ``frame`` was captured before any input sent so far (every input needs a frame captured after
        the previous one, deliberate difference 5), or has no mark."""
        entry = self._marks.get(id(frame)) if frame is not None else None
        if entry is None or entry[0]() is not frame:
            return True
        return entry[3] < self.inputs

    def marks_of(self, frame):
        entry = self._marks.get(id(frame)) if frame is not None else None
        return entry[1] if entry is not None and entry[0]() is frame else None

    def account_marks_of(self, frame):
        """(focus generation, account_epoch) recorded with ``frame``'s mark, or None (no mark)."""
        entry = self._marks.get(id(frame)) if frame is not None else None
        return entry[5] if entry is not None and entry[0]() is frame else None

    def touch_of(self, frame):
        """The device's touch reading taken right before ``frame`` was captured, or None."""
        entry = self._marks.get(id(frame)) if frame is not None else None
        return entry[2] if entry is not None and entry[0]() is frame else None


def take_owner_lock(path):
    """An open handle holding an exclusive, non-blocking flock on ``path``; UnsupportedInput if another process
    holds it or it cannot be taken. Released when the handle is closed or the process exits. The lock file itself
    is never removed (MaaNikki's startup cleanup takes this same lock before clearing a touch marker)."""
    try:
        import fcntl
    except ImportError:
        raise UnsupportedInput("这台电脑上无法独占安卓模拟器的输入，暂不操作模拟器。") from None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(path, "a+b")
    except OSError:
        raise UnsupportedInput("无法在数据目录里独占安卓模拟器的输入，暂不操作模拟器。") from None
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        raise UnsupportedInput("另一个 MaaNikki 任务正在操作安卓模拟器，这里不再操作。") from None
    except OSError:
        handle.close()
        raise UnsupportedInput("无法在数据目录里独占安卓模拟器的输入，暂不操作模拟器。") from None
    return handle


def take_device_lock(path=None):
    """An open handle holding an exclusive, non-blocking flock on the host-unique Android device lock
    (DEVICE_LOCK_PATH; ``path`` only in tests), held as long as the handle is open; UnsupportedInput when another
    process (the client's run slot, another runner) holds it or it cannot be taken. For whoever starts an Android
    run (scripts/android/runner.py; the client takes the same file in Rust), never for the agent process. The lock
    file is never removed."""
    try:
        import fcntl
    except ImportError:
        raise UnsupportedInput("这台电脑上无法独占安卓模拟器，暂不操作模拟器。") from None
    path = DEVICE_LOCK_PATH if path is None else Path(path)
    try:
        handle = open(path, "a+b")
    except OSError:
        raise UnsupportedInput(f"无法打开安卓模拟器的设备锁 {path}，暂不操作模拟器。") from None
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        raise UnsupportedInput("另一个 MaaNikki 进程正在驱动安卓模拟器（MaaNikki 客户端，或另一个运行器），"
                               "请等它结束后再运行。") from None
    except OSError:
        handle.close()
        raise UnsupportedInput(f"无法锁定安卓模拟器的设备锁 {path}，暂不操作模拟器。") from None
    return handle


@contextmanager
def exclusive_file_lock(path):
    """Hold an exclusive lock on path across processes (byte 0 via msvcrt on Windows, flock elsewhere): the per-record
    lock of the Android records (claim records, the 兑换码 record, the bell attempts). The old stack's
    file_io.exclusive_file_lock, which upstream does not have."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


_DEVICE_INPUT = None
_DEVICE_INPUT_INIT = threading.Lock()


def post_stop_unless_lift_queued(tasker) -> bool:
    """Stop the tasker's queue, unless a gesture's lift is still queued behind a pending job
    (DeviceInputState.lifts_outstanding): MaaFramework's Tasker::post_stop clears the controller's queued jobs, that
    UP included, while the running DOWN completes and stays held. Every post_stop of the Android package goes through
    here. True when it was posted.

    The check and the stop are one step under the input lock (review round 2 of P2, finding 1): a gesture holds that
    lock from its reservation through its cleanup and device confirmation, and sets the flag under it, so a stop from
    another thread waits for the gesture's outcome and then either goes ahead (lift confirmed) or is suppressed (lift
    still queued). Tasker.post_stop only posts the stop (MaaFramework's MaaTaskerPostStop returns at once), so nothing
    waits on the framework while holding the lock."""
    state = device_input()
    with state.lock:
        if state.lifts_outstanding:
            return False
        tasker.post_stop()
        return True


def android_user_stop(*, ask_tasker: bool = True) -> bool:
    """Whether the user stopped this Android run (android.target.user_stop): consulted to end such a run quietly as
    stopped, without a failure scene, an error message or a pause notice. (The old stack's version returned False
    off the Android backend; this package runs only on it.)"""
    from android.target import user_stop
    return user_stop(ask_tasker=ask_tasker)


CAPTURES_KEPT = 4


class FrameClock(NamedTuple):
    """When a frame's capture began (time.monotonic): ``requested``, as AndroidRuntime.capture was called, before the
    focus and touch reads and the wait for the input lock; ``dispatched``, right before the screencap command was
    issued to the device, after those reads. Every decision deadline of the Android runtime counts from
    ``dispatched`` (the orchestrator, 2026-12-08: the transfer, the recognition and the send path up to the last check
    before sending count, the pre-capture reads do not); ``requested`` is kept for the performance log."""
    requested: float
    dispatched: float


def frame_dispatched(frame) -> float:
    """The moment the screencap that produced ``frame`` was dispatched (time.monotonic): the origin of every decision
    age and deadline taken from the frame. 0.0 for a frame without a clock (never accepted by AndroidRuntime._capture):
    any deadline counted from it has long passed, so nothing is ever sent on it."""
    clock = device_input().clock_of(frame)
    return 0.0 if clock is None else clock.dispatched


def decision_deadline(frame, seconds: float) -> float:
    """``frame``'s decision deadline (time.monotonic): its screencap's dispatch + ``seconds`` (frame_dispatched)."""
    return frame_dispatched(frame) + seconds


def device_input() -> DeviceInputState:
    global _DEVICE_INPUT
    with _DEVICE_INPUT_INIT:
        if _DEVICE_INPUT is None:
            # Only a data directory MaaNikki chose: never the install directory a bare run would fall back to.
            from android.paths import chosen_data_root
            _DEVICE_INPUT = DeviceInputState(chosen_data_root())
        return _DEVICE_INPUT
