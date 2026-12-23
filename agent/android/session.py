"""The Android session: one per running task of a tasker, the Android paths of the old stack's
task_control.ForegroundSession and its helpers (docs/android-on-upstream-design.md 3.1; method by method in
docs/android-p2-method-map.md).

- A loss of device focus pauses the task, says so once, waits until the game has focus on the device again (stable
  for 0.15 s) and says so again; a user stop ends the wait as stopped. The lost-focus behaviour is always "pause":
  nothing here ever brings an app forward on the device or sends a key (the old stack's Android target had no
  "return to the game", no background mode and no startup Alt).
- Stop polling: the tasker's stop answer, reused for a short interval, plus the two local stops (an unconfirmed
  touch, a rejected frame).
- The input gate (AndroidInput): what the old stack's navigation.controller.ForegroundInput was for an Android target
  (check, foreground, release, stopped). Upstream's ForegroundInput, which binds a desktop window, is never built.
- android_time: active time for an Android task (the old TaskTime, looking up this module's session).
- Failure evidence (AndroidEvidence): upstream's FailureEvidence with every text redacted before it is kept or
  written, every frame masked, written under logs/android/ (never debug/, which the desktop collector uploads).

No HUD, no window, no background observation: those never applied to an Android target.
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime
import json
import re
from threading import RLock
import time as wall_time
import traceback
from uuid import uuid4
from weakref import WeakSet

from diagnostics import FailureEvidence, brief, diagnostic_image, save_image
from file_io import write_json
from game_view import GameFrameSizeError, require_game_frame
from navigation.models import GameWindowClosed, NavigationError
from performance import count

from android.messages import write_message
from android.task_context import ACTIVE as _ACTIVE, active_session
from android.uid_scrub import scrub


def message_override(focus):
    """The override that shows ``focus`` messages through MaaNikki_Daily_Message, with the node's recognition, action
    and next pinned as well: an earlier override in the same task could otherwise give the message node an action
    that reaches the device. (MaaFramework 5.16.1 rejects an "interrupt" field here, even empty.) Risk 735: every
    post of that node (run_task) builds its override here right before it, and whether MaaFramework captures a frame
    for it is not established, so an open quiet window is waited out first (DeviceInputState.hold_quiet)."""
    from android.device import device_input
    device_input().hold_quiet()
    node = {"focus": focus}
    node.update(recognition="DirectHit", action="DoNothing", next=[], on_error=[])
    return {"MaaNikki_Daily_Message": node}


class TaskStopped(NavigationError):
    """The task was stopped (the Android package's own; upstream's task_control.TaskStopped is not used here)."""


class ForegroundChanged(RuntimeError):
    """A guarded input was cancelled before submission after a focus pause."""


_SESSIONS_LOCK = RLock()
_SESSIONS = OrderedDict()
_RUNNING = {}


def _epoch_details():
    """The device epochs and why they moved (DeviceInputState.epoch_details: counts and times, no device data, no UID)
    for a failure record; None when unavailable (a record is never worth failing for)."""
    try:
        from android.device import device_input
        return device_input().epoch_details()
    except Exception:
        return None


def _redact(value):
    return scrub(value)


def post_stop_unless_lift_queued(tasker):
    from android.device import post_stop_unless_lift_queued as guarded
    return guarded(tasker)


# The game's second place showing the UID on Android frames: the 美鸭梨 menu's profile panel (搭配师编号, about
# x 940-1135, y 300-325 on the 1280x720 frame; it fades in). Blacked out with margin, x 900-1180, y 290-335, on every
# frame Android saves, whatever the page (deliberate difference 4, docs/android-p2-method-map.md). Upstream's image
# policy (resource/data/diagnostic_images.json, uid_roi) still blacks out the HUD's bottom-left corner.
MENU_UID_ROI = (900, 290, 280, 45)  # x, y, w, h on the 1280x720 reference frame
MASK_REFERENCE = (1280, 720)


def menu_box(frame):
    """MENU_UID_ROI on ``frame`` as [x, y, w, h] in its pixels (scaled like upstream's corner mask: by the shorter
    reference axis, here from the top-left); None for a frame without pixels or when nothing of it falls inside."""
    if frame is None or not getattr(frame, "size", 0) or getattr(frame, "ndim", 0) < 2:
        return None
    height, width = frame.shape[:2]
    scale = min(width / MASK_REFERENCE[0], height / MASK_REFERENCE[1])
    x, y, w, h = MENU_UID_ROI
    left, top = max(0, round(x * scale)), max(0, round(y * scale))
    right, bottom = min(width, round((x + w) * scale)), min(height, round((y + h) * scale))
    return [left, top, right - left, bottom - top] if right > left and bottom > top else None


# Risk 713: OCR answers differently on a frame and on its JPEG copy (22 of 22 lossless frames read other full-frame
# text after JPEG q85, the screen kind never), so a stop frame read offline was not the image the task judged. The
# frames of a stop are saved lossless (PNG, save_image's compression 1), UID places masked as before; only the stages
# saved routinely while a run goes on as planned stay JPEG (about 1.1 MB a PNG against 0.12 MB a JPEG; the walker's
# shadow frames were 1071 of 12-10's 1228). The kind is told by the stage's name alone, nothing in the callers.
ROUTINE_STAGES = frozenset({"android_move_shadow", "android_move_float_air"})


def evidence_suffix(stage: str) -> str:
    """The file extension of a saved frame of ``stage``: ".jpg" for ROUTINE_STAGES, ".png" (lossless) for any other."""
    return ".jpg" if stage in ROUTINE_STAGES else ".png"


def masked_frame(frame):
    """A copy of ``frame`` with MENU_UID_ROI blacked out (menu_box); ``frame`` itself is not changed. Frames without
    pixels are returned as they are."""
    if frame is None or not getattr(frame, "size", 0) or getattr(frame, "ndim", 0) < 2:
        return frame
    image = frame.copy()
    box = menu_box(frame)
    if box:
        left, top, w, h = box
        image[top:top + h, left:left + w] = 0
    return image


class AndroidEvidence(FailureEvidence):
    """Failure evidence of an Android run: upstream's FailureEvidence (its frame, observations and records) with
    everything it keeps or writes redacted, every saved frame masked, and its scenes written under
    logs/android/on_error/ instead of upstream's debug/on_error/ (android.device.ANDROID_OUTPUT_DIR: the desktop
    collector uploads debug/on_error/ frames with a failed desktop task). ``save`` follows upstream's
    FailureEvidence.save (record fields, dedupe, "失败现场" message) on that root. One lock covers remembering,
    releasing and saving the frame, so a save never picks up a frame that was not masked."""

    def __init__(self):
        super().__init__()
        self._lock = RLock()

    def remember_frame(self, image, generation):
        with self._lock:
            super().remember_frame(image, generation)

    def release_frame(self):
        with self._lock:
            super().release_frame()

    def observe(self, kind, **detail):
        try:
            entry = {"time": datetime.now().astimezone().isoformat(timespec="milliseconds"), "kind": kind,
                     **brief(_redact(detail))}
            entry = _redact(entry)  # the bounded form too (brief turns objects into text after the first pass)
        except Exception:
            return  # an observation is never worth failing for, and never kept unredacted
        with self._lock:
            self.observations.append(entry)

    def save(self, stage, reason, *, image=None, details=None, generation=None):
        """Never capture, send input, or raise over the original task failure."""
        from android.device import EVIDENCE_DIR
        from android.messages import write_message
        from android.paths import android_output_dir
        try:
            reason, details = _redact(str(reason)), _redact(details)
            # Before the evidence lock: epoch_details takes the device-input lock, which a frame's validation holds
            # while it may save evidence here (Codex p8-unit5-r1, 4: no lock inversion).
            epoch = _epoch_details()
            with self._lock:
                frame = self.frame if image is None else image
                frame_at, observed_generation = self.frame_at, self.generation
                observations = list(self.observations)
                key = (stage, reason, id(frame), frame_at)
                if key == self._last_saved:
                    return None
                now = datetime.now().astimezone()
                label = re.sub(r"[^a-zA-Z0-9_-]", "_", stage)[:72]
                stem = now.strftime("%Y%m%d-%H%M%S-%f") + "-" + label + "-" + uuid4().hex[:8]
                folder = android_output_dir(EVIDENCE_DIR)
                folder.mkdir(parents=True, exist_ok=True)
                record = {"time": now.isoformat(timespec="milliseconds"), "stage": stage,
                          "reason": reason[:1200], "details": _redact(brief(details or {})),
                          "observations": observations, "image_status": "unavailable",
                          "frame_source": "last_observed" if image is None else "provided",
                          "frame_age_ms": round((wall_time.monotonic() - frame_at) * 1000)
                          if image is None and frame_at is not None else None,
                          "focus_generation": observed_generation,
                          "focus_changed": generation is not None and generation != observed_generation,
                          "device_epoch": epoch}
                if frame is not None and getattr(frame, "size", 0) and tuple(frame.shape[:2]) != MASK_REFERENCE[::-1]:
                    # Not the 1280x720 game frame (a letterboxed capture, say): where the game's UID lies in it is
                    # not known, so the frame is not saved; its size and the reason are (plan risk 179).
                    height, width = frame.shape[:2]
                    record.update(frame_size=[width, height], image_status="withheld",
                                  image_withheld="不是 1280×720 的游戏画面，找不准 UID 的位置，没有存图")
                elif frame is not None and getattr(frame, "size", 0):
                    height, width = frame.shape[:2]
                    record["frame_size"] = [width, height]
                    # Both UID places blacked out, and both recorded as applied (until 2026-12-07 the record named
                    # upstream's corner mask but listed only the menu panel's box): the HUD's bottom-left corner by
                    # upstream's image policy (diagnostic_image), the 美鸭梨 menu's profile panel (masked_frame).
                    image, corner = diagnostic_image(masked_frame(frame))
                    path = save_image(folder / (stem + evidence_suffix(stage)), image)  # (masks the corner again)
                    record.update(image=EVIDENCE_DIR + "/" + path.name, image_status="saved",
                                  masked=["uid_roi (resource/data/diagnostic_images.json)", corner,
                                          "menu profile panel (android.session.MENU_UID_ROI)", menu_box(frame)])
                write_json(folder / (stem + ".json"), record)
                self.saved += 1
                self._last_saved = key
                reference = {"image": record.get("image"), "image_status": record["image_status"],
                             "record": EVIDENCE_DIR + "/" + stem + ".json"}
                self.records.append(reference)
            write_message("失败现场：" + json.dumps(record, ensure_ascii=False, allow_nan=False), None)
            return reference
        except Exception as error:
            write_message(f"失败现场保存未完成：{type(error).__name__}", None)
            return {"image_status": "save_failed"}

    def republish(self, references):
        """Declined (review round 2 of P2, finding 4): upstream's republish copies a scene from debug/on_error/ into a
        failing desktop task's upload window and logs through upstream's writer into debug/messages/. Android scenes
        stay where they were written (logs/android/on_error/); nothing is copied, nothing is written."""
        return None


class AndroidInput:
    """The input gate of an Android task (the old stack's ForegroundInput bound to an AndroidTarget): it waits for
    device focus through the session and holds nothing that would need releasing (an Android target has no key or
    button that can be held: every input is a confirmed tap, swipe, gesture or text input sent by AndroidRuntime)."""

    window_only = False
    capture_requires_foreground = True

    def __init__(self, controller, stopped):
        from android.target import connect_target
        self.controller = controller
        self.stopped = stopped
        # The target verifies the connected device and owns focus queries.
        self.target = connect_target(controller)
        self.hwnd = self.target.handle
        self.capture_requires_foreground = self.target.capture_requires_foreground
        session = active_session()
        if session is not None:
            session.register(self)

    def foreground(self):
        return self.target.foreground()

    def capturable(self):
        """Whether the game runs on the device, is not minimized and satisfies the capture requirement."""
        return bool(
            self.target.exists()
            and not self.target.minimized()
            and (not self.capture_requires_foreground or self.foreground())
        )

    def hung(self):
        return self.target.hung()

    def hung_details(self):
        return self.target.hung_details()

    def focus_details(self):
        return self.target.focus_details()

    def _wait_without_session(self, ready):
        if not ready():
            self.release()
            while not ready():
                if self.stopped():
                    raise NavigationError("任务已停止。")
                if not self.target.exists():
                    raise GameWindowClosed("连接的游戏窗口已经关闭，请重新连接。")
                wall_time.sleep(.05)

    def check(self, *, require_foreground=True, reuse=False):
        """``reuse``: AndroidSession.wait's (the call is an exact repeat of a wait that just confirmed focus)."""
        if self.stopped():
            from android.device import android_user_stop, device_input
            # A user stop or the parent's exit ends as stopped, not as a navigation error.
            if android_user_stop() or device_input().parent_exited:
                raise TaskStopped("任务已停止。")
            raise NavigationError("已停止导航。")
        session = active_session()
        if session is not None:
            session.wait(self, require_foreground=require_foreground, reuse=reuse)
            return
        ready = self.foreground if require_foreground else self.capturable
        self._wait_without_session(ready)

    @property
    def generation(self):
        session = active_session()
        return session.generation if session else 0

    @property
    def pause_generation(self):
        session = active_session()
        return session.pause_generation if session else 0

    def release(self):
        """Nothing is ever held on an Android target (the old ForegroundInput released its held keys and buttons,
        which on Android were always none)."""
        return None


class AndroidSession:
    def __init__(self, context):
        self.context = context
        self._controller = None
        self.adapter = None
        self.inputs = WeakSet()
        self.started = False
        self.paused_seconds = 0.0
        self.generation = 0
        self.pause_generation = 0
        self.waiting = False
        self._confirmed = None  # focus_token() when a wait last confirmed focus (wait's ``reuse``)
        self._stop_poll_interval = 0.03
        self._stop_checked_at = None
        self._cached_stopping = False
        self._tasker_key = None
        self.frame_validated = False
        self._frame_failure = None
        # Set when a touch on the device was not confirmed released: every Runtime of this run stops.
        self.input_unconfirmed = False
        self.evidence = AndroidEvidence()

    def register(self, inputs):
        self.inputs.add(inputs)

    @property
    def controller(self):
        # Repeated Tasker.controller queries replace the Agent's native proxy,
        # invalidating controllers already held by Runtime/input adapters.
        # All nested callbacks must use one proxy for the active root scope.
        if self._controller is None:
            self._controller = self.context.tasker.controller
        return self._controller

    def notify(self, message):
        self.context.run_task("MaaNikki_Daily_Message", message_override({"Node.Action.Starting": message}))

    def validate_frame(self, frame):
        """Reject incompatible coordinates once, before any recovery can click."""
        if self._frame_failure:
            raise TaskStopped(self._frame_failure)
        try:
            require_game_frame(frame)
        except GameFrameSizeError as error:
            self.evidence.save("frame_size", str(error), image=frame, generation=self.generation)
            message = f"任务已停止：{error}"
            self._frame_failure = message
            write_message(message, message)
            for inputs in list(self.inputs):
                try:
                    inputs.release()
                except Exception:
                    traceback.print_exc()
            try:
                self.notify(message)
            except Exception:
                traceback.print_exc()
            finally:
                try:
                    post_stop_unless_lift_queued(self.context.tasker)  # never clears a queued lift
                except Exception:
                    traceback.print_exc()
            raise TaskStopped(message) from error
        self.frame_validated = True

    def ensure_adapter(self):
        if self.adapter is None:
            self.adapter = AndroidInput(self.controller, self.stopped)
        return self.adapter

    def window_closed(self):
        """Stop the queue: every task after a closed game could only fail too."""
        for inputs in list(self.inputs):
            inputs.release()
        try:
            self.notify("游戏窗口已关闭，后续任务已停止。重新打开游戏后再运行。")
        except Exception:
            traceback.print_exc()
        finally:
            try:
                post_stop_unless_lift_queued(self.context.tasker)  # never clears a queued lift
            except Exception:
                traceback.print_exc()
        raise GameWindowClosed("连接的游戏窗口已经关闭，请重新连接。")

    def stopped(self, *, fresh=False):
        from android.device import device_input
        if self._frame_failure or self.input_unconfirmed or device_input().parent_exited:
            return True
        now = wall_time.monotonic()
        if (not fresh and self._stop_poll_interval > 0 and self._stop_checked_at is not None
                and (self._cached_stopping or now-self._stop_checked_at < self._stop_poll_interval)):
            count("control.stop_reused")
            return self._cached_stopping
        stopping = bool(self.context.tasker.stopping)
        # Timestamp after the IPC response so slow queries do not immediately repeat.
        self._stop_checked_at = wall_time.monotonic()
        self._cached_stopping = stopping
        count("control.stop_queries")
        return stopping

    def bump_generation(self, *, paused=True):
        self.generation += 1
        if paused:
            self.pause_generation += 1

    def _wait_until(self, adapter, ready, pause_message, resume_message):
        """Pause until ``ready()`` holds for 0.15 s: the old ForegroundSession._wait_until with check_hung and
        bring_back both false (an Android target never hangs and nothing brings the game back)."""
        from android.device import android_user_stop
        # A user stop is no focus loss to pause for.
        if self.stopped() or android_user_stop():
            raise TaskStopped("任务已停止。")
        begin = wall_time.monotonic()
        self.waiting = True
        try:
            for inputs in list(self.inputs):
                inputs.release()
            if android_user_stop(ask_tasker=False):  # the stop may have been published meanwhile
                raise TaskStopped("任务已停止。")
            self.notify(pause_message)
            stable_since = None
            while True:
                if self.stopped() or adapter.stopped() or android_user_stop(ask_tasker=False):
                    raise TaskStopped("任务已停止。")
                if not adapter.target.exists():
                    self.window_closed()
                now = wall_time.monotonic()
                if ready():
                    stable_since = now if stable_since is None else stable_since
                    if now-stable_since >= .15:
                        break
                else:
                    stable_since = None
                wall_time.sleep(.05)
            self.bump_generation(paused=True)
            if android_user_stop(ask_tasker=False):  # no resume notice after a stop published meanwhile
                raise TaskStopped("任务已停止。")
            self.notify(resume_message)
        finally:
            self.paused_seconds += wall_time.monotonic()-begin
            self.waiting = False

    def focus_token(self):
        """What a confirmed wait stays valid for: this session's generations and the device's epoch (a focus loss or
        game restart seen anywhere), inputs sent, completed screencaps and halt state. Any input sent or capture
        taken changes it."""
        from android.device import device_input
        state = device_input()
        return self.generation, self.pause_generation, state.epoch, state.inputs, state.captures, state.halted

    def wait(self, adapter=None, *, require_foreground=False, require_capturable=False, reuse=False):
        """Return once the game has focus on the device (two positive readings in a row, as the old foreground path
        read it), pausing while it has not. ``require_foreground`` and ``require_capturable`` are accepted for the
        callers' sake: an Android task always needs device focus.

        ``reuse`` (only from Runtime._capture's input gate and its loop's first check, which repeat the capture's own
        first wait back to back): when the last wait confirmed focus and focus_token() is unchanged since (no input
        sent, no capture taken, no loss, restart, pause or resume seen), its readings are not taken again; the stop
        check still runs. The frame's own focus reads (before and after its screencap), the waits of a tap
        (AndroidRuntime.action, _dispatch_touch: focus may leave and come back while the confirming frame is
        recognised, Codex p7-confirm r1-r3) and the dispatch's last focus read never come from here."""
        if self.waiting:
            return
        if reuse and self._confirmed is not None:
            if self.stopped():  # before the comparison, so nothing it waits on can slip in after it (Codex r3)
                raise TaskStopped("任务已停止。")
            if self._confirmed == self.focus_token():
                count("focus.reused")
                return
        self._confirmed = None
        if adapter is None:
            adapter = self.ensure_adapter()
        if not adapter.target.exists():
            self.window_closed()
        if not self.started:
            if self.stopped():
                raise TaskStopped("任务已停止。")
            self.started = True
        while True:
            token = self.focus_token()  # before every reading of this turn (Codex p7-confirm r2)
            if self.stopped():
                raise TaskStopped("任务已停止。")
            if not adapter.target.exists():
                self.window_closed()
            if adapter.foreground():
                if not adapter.foreground():
                    continue
                # Kept only when nothing changed across the readings (Codex p7-confirm r1: a capture completed by
                # another callback meanwhile must not count as preceding them).
                self._confirmed = token if token == self.focus_token() else None
                return
            self._wait_until(
                adapter,
                adapter.foreground,
                "游戏已离开前台，任务暂停；切回无限暖暖后自动继续。",
                "游戏已回到前台，任务继续。",
            )


@contextmanager
def android_session(context, task_id):
    """The Android session of the task ``task_id`` of ``context``'s tasker, entered by android.registration around
    every Android action (the old task_session without the HUD)."""
    tasker = getattr(context, "tasker", None)
    if tasker is None:  # checked first: a callback without a tasker never inherits an outer session (refused)
        yield None
        return
    parent = active_session()
    if parent is not None:
        yield parent
        return
    handle = getattr(tasker, "_handle", None)
    handle = getattr(handle, "value", handle)
    tasker_key = handle if type(handle) is int else id(tasker)
    with _SESSIONS_LOCK:
        running = _RUNNING.get(tasker_key)
    if running is not None:
        # Native nested callbacks can arrive on another Python thread.
        # They must share their waiting parent's input gate and active clock.
        session = running
        token = _ACTIVE.set(session)
        try:
            yield session
        finally:
            _ACTIVE.reset(token)
        return
    key = (tasker_key, task_id)
    with _SESSIONS_LOCK:
        session = _SESSIONS.get(key)
        if session is None:
            session = AndroidSession(context)
            _SESSIONS[key] = session
            while len(_SESSIONS) > 16:
                _SESSIONS.popitem(last=False)
        else:
            _SESSIONS.move_to_end(key)
            session.context = context
        session._tasker_key = tasker_key
        _RUNNING[tasker_key] = session
    token = _ACTIVE.set(session)
    try:
        yield session
    finally:
        try:
            for inputs in list(session.inputs):
                inputs.release()
            stopping = bool(session._frame_failure or context.tasker.stopping)
            if stopping:
                with _SESSIONS_LOCK:
                    _SESSIONS.pop(key, None)
        finally:
            # Native proxy/context lifetimes end with the callback. Persist
            # only pause accounting across successive pipeline nodes.
            session.inputs.clear()
            session.evidence.release_frame()
            session.frame_validated = False
            session._stop_checked_at = None
            session._cached_stopping = False
            session.adapter = session._controller = session.context = None
            with _SESSIONS_LOCK:
                _RUNNING.pop(tasker_key, None)
            _ACTIVE.reset(token)


class AndroidTime:
    """Active time of the running Android task (the old task_control.TaskTime, on this module's session): paused
    time does not count, and every tick waits for device focus."""

    def monotonic(self):
        session = active_session()
        if session is not None:
            session.wait()
        return wall_time.monotonic()-(session.paused_seconds if session else 0)

    def sleep_for(self, seconds, *, check=None, aborted=None):
        """Sleep for `seconds` of active time, running `check` once per wakeup tick."""
        session = active_session()
        if session is None:
            if seconds > 0 and not (aborted and aborted()):
                wall_time.sleep(seconds)
            return
        gate = check or session.wait
        gate()
        deadline = wall_time.monotonic()-session.paused_seconds+seconds
        while True:
            if aborted and aborted():
                return
            if session.stopped():
                raise TaskStopped("任务已停止。")
            remaining = deadline-(wall_time.monotonic()-session.paused_seconds)
            if remaining <= 0:
                return
            wall_time.sleep(min(.05, remaining))
            gate()

    def sleep(self, seconds):
        self.sleep_for(seconds)

    def __getattr__(self, name):
        return getattr(wall_time, name)


android_time = AndroidTime()
