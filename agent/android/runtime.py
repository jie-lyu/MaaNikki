"""AndroidRuntime: capture, decisions' frame checks and every input an Android run sends (docs/android-on-upstream-
design.md 3.1). The Android paths of the old stack's daily.runtime.Runtime, moved line for line; branches that were
always false on an Android target (window input, hover, 16:9 fixes, background mode, desktop keys) are gone. The
method-by-method record, with the two deliberate differences, is docs/android-p2-method-map.md.

Only this module sends input to the device: taps and swipes through ``_android_dispatch`` (run_action_direct with
every parameter spelled out), gestures through android.gesture.perform (called from ``gesture``), text through
``input_text``. Each is decided on a current, focus-confirmed frame, reserved on disk, logged before it is sent,
checked against its frame's deadline right before it is sent, and confirmed afterwards (a touch: released on the
device; text: reported done).
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import math
import time as wall_time

from game_view import require_game_frame
from performance import count, measure

from android import check_touch_fields, touch_point
from android.device import (FrameClock, InputUnconfirmed, android_user_stop, decision_deadline, device_input,
                            frame_dispatched, post_stop_unless_lift_queued)
from android.messages import write_message
from android.session import ForegroundChanged, active_session, android_time as time, message_override
from android.gesture import DecisionExpired
from android.target import UnsupportedInput, connect_target
from android.uid_scrub import scrub as redact, uid_shaped  # no UID in what is written or shown


# The running action's performance profile (android.registration sets it around each action, from upstream's
# performance.action_profile), so that a duration measured elsewhere can be recorded as a stage.
_PROFILE = ContextVar("android_performance_profile", default=None)


@contextmanager
def profiled(profile):
    """Make ``profile`` (upstream's action_profile result; None for a nested action) the one ``record`` writes to."""
    if profile is None:
        yield
        return
    token = _PROFILE.set(profile)
    try:
        yield
    finally:
        _PROFILE.reset(token)


def record(name, seconds):
    """One duration measured elsewhere (e.g. from a deadline), as a stage like performance.measure's (the old stack's
    performance.record, which upstream does not have)."""
    profile = _PROFILE.get()
    if profile is not None:
        profile.record(name, seconds)


def _android_parameters(action, fields):
    """A validated tap or swipe as (action name, MaaFramework parameter) with every parameter spelled out: no
    pipeline node is involved, so nothing an earlier override set on one can be inherited (offsets, contact,
    hover-only). Prepared before the dispatch's last checks, so the deadline is checked after it (deliberate
    difference 6)."""
    from maa.pipeline import JClick, JSwipe
    if action == "Click":
        return "Click", JClick(target=list(fields["target"]), target_offset=(0, 0, 0, 0), contact=0, pressure=1)
    return "Swipe", JSwipe(
        starting=0, begin=list(fields["begin"]), begin_offset=(0, 0, 0, 0), end=[list(fields["end"])],
        end_offset=[(0, 0, 0, 0)], end_hold=[int(fields.get("end_hold", 0))], duration=[fields.get("duration", 200)],
        only_hover=False,
        contact=0, pressure=1)


def _android_dispatch(context, prepared):
    """Send a tap or swipe prepared by _android_parameters through run_action_direct."""
    name, parameter = prepared
    return context.run_action_direct(name, parameter)


def _overrun_diagnosis(sent_at, state) -> dict:
    """Diagnosis only (orchestrator 12-10 07:2x, risk 516; nothing reads it back): for a gesture that overran its time
    cap, each step's due, post and done times from the gesture's start (gesture.LAST_TIMINGS, the overrunning step
    marked "overran"), the 1-minute load, and the last screencaps' timings relative to the send."""
    import os
    from android import gesture
    try:
        load = round(os.getloadavg()[0], 2)
    except (AttributeError, OSError):
        load = None
    captures = [{"requested": round(requested - sent_at, 3), "dispatched": round(dispatched - sent_at, 3),
                 "returned": round(returned - sent_at, 3), "took": round(returned - dispatched, 3)}
                for requested, dispatched, returned in list(getattr(state, "recent_captures", ()))]
    return {"timings": [dict(entry) for entry in gesture.LAST_TIMINGS],
            "overran": next((dict(entry) for entry in gesture.LAST_TIMINGS if "overran" in entry), None),
            "load1": load, "captures": captures}


class _ExpiredBeforeSend(Exception):
    """Internal: the deadline passed at the last sample before the Maa call (nothing was posted)."""


class FramePredatesInput(DecisionExpired):
    """The deciding frame was captured before an input this process sent since (deliberate difference 5: one input
    per deciding frame): nothing was sent or reserved, nothing is halted, and the caller decides again on a fresh
    frame (every re-decide path that takes DecisionExpired takes this)."""


def _require_deadline(not_after, what):
    """Every input carries its deciding frame's deadline (deliberate difference 6): a finite time.monotonic value."""
    if type(not_after) not in (int, float) or not math.isfinite(not_after):
        raise UnsupportedInput(f"安卓模拟器上的{what}没有有效的截止时间，没有发送。")


def _refuse_fast_source(source_frame, what):
    """A fast frame (AndroidRuntime.look_frame) never decides or confirms an input (android.fast_frames)."""
    from android.fast_frames import is_fast
    if is_fast(source_frame):
        raise UnsupportedInput(f"安卓模拟器上的{what}依据的是快速截图（只供观察位置用），没有发送。")


class AndroidRuntime:
    OBSERVATION_MAX_AGE = .25
    GESTURE_ACTION = "Gesture"
    TEXT_ACTION = "InputText"  # how a text input is named in logs/android-input.jsonl (android.pages.TEXT_ACTION)
    TOUCH_KEY_ATTEMPTS = 3
    RELEASE_READS = 6
    MIN_READ_S = .2  # the shortest timeout a gesture's confirmation read gets, even past its deadline

    def __init__(self, context):
        self.context = context
        session = active_session()
        self.controller = session.controller if session else context.tasker.controller
        self.navigation_halted = False
        self._observations = []
        self._focus_generation = 0
        self._pause_generation = 0
        self._frame_validated = False
        self._evidence = None

    @property
    def stopped(self):
        if self.navigation_halted:
            return True
        if device_input().halted or device_input().parent_exited:
            return True
        session = active_session()
        return session.stopped() if session else self.context.tasker.stopping

    def _stopped_now(self):
        """Like ``stopped`` but asks the tasker afresh instead of reusing a recent answer."""
        if self.navigation_halted or device_input().halted or device_input().parent_exited:
            return True
        session = active_session()
        return session.stopped(fresh=True) if session else bool(self.context.tasker.stopping)

    def _active_inputs(self):
        session = active_session()
        if session is not None:
            return session.adapter
        return None

    def observation_generation(self):
        return self._focus_generation

    def check_focus(self, reuse=False):
        """``reuse``: AndroidSession.wait's (an exact repeat of a wait that just confirmed focus)."""
        session = active_session()
        if session is None or self.stopped:
            return False
        session.wait(None, reuse=reuse)
        pause_generation = getattr(session, "pause_generation", session.generation)
        if self._pause_generation != pause_generation:
            self._pause_generation = pause_generation
        resumed = self._focus_generation != session.generation
        if resumed:
            self._focus_generation = session.generation
            self.invalidate_frame()
        return resumed

    def pause(self, seconds):
        self.invalidate_frame()
        if self.stopped:
            return False
        session = active_session()

        def check_gate():
            if self.navigation_halted:
                return
            inputs = self._active_inputs()
            if inputs is not None:
                inputs.check()
            elif session is not None:
                session.wait()

        with measure("wait"):
            if session is None:
                if seconds > 0:
                    wall_time.sleep(seconds)
            else:
                time.sleep_for(seconds, check=check_gate, aborted=lambda: self.navigation_halted)
        return not self.stopped

    @contextmanager
    def observe(self, *, fresh=False):
        """Share pixels only within one explicit, read-only decision."""
        if self._observations and not fresh:
            yield
            return
        state = {"image": None, "captured": False, "captured_at": 0.0}
        self._observations.append(state)
        try:
            yield
        finally:
            self._observations.pop()

    def invalidate_frame(self):
        for state in self._observations:
            state.update(image=None, captured=False)

    def frame(self):
        if self.stopped:
            return None
        self.check_focus()
        if not self._observations:
            return self.capture()
        state = self._observations[-1]
        expired = state["captured"] and time.monotonic()-state["captured_at"] > self.OBSERVATION_MAX_AGE
        if not state["captured"] or expired:
            if expired:
                count("capture.expired")
            state["image"] = self.capture()
            state["captured"] = True
            state["captured_at"] = time.monotonic()
        else:
            count("capture.reused")
        return state["image"]

    def log(self, text, *, detail=False, ui_text=None, live=False):
        text, ui_text = redact(text), redact(ui_text)
        stopped = self.stopped
        display = None if detail or stopped else (text if ui_text is None else ui_text)
        saved = write_message(text, display)
        # A failed detail file must not silently swallow diagnostic messages.
        if not stopped and (display or not saved):
            payload = display if saved else text
            if live and saved and display:
                payload = f"[[LIVE]]{display}"
            self.context.run_task("MaaNikki_Daily_Message", message_override({
                "Node.Action.Starting": payload}))

    @property
    def evidence(self):
        session = active_session()
        if session:
            return session.evidence
        if self._evidence is None:
            from android.session import AndroidEvidence
            self._evidence = AndroidEvidence()
        return self._evidence

    def diagnostic(self, stage, reason, *, image=None, details=None):
        if android_user_stop():
            return None  # after a user stop a frame is no failure scene
        return self.evidence.save(stage, reason, image=image, details=details,
                                  generation=self._focus_generation)

    @staticmethod
    def _target_point(target, label):
        if not isinstance(target, (list, tuple)) or len(target) not in (2, 4):
            raise ValueError(f"{label}必须是坐标或矩形。")
        point = list(target[:2])
        if len(target) == 4:
            point = [target[0]+target[2]/2, target[1]+target[3]/2]
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in point):
            raise ValueError(f"{label}无效。")
        return [round(value) for value in point]

    def action(self, action, *, ui_click=True, focus_generation=None, source_frame=None, **fields):
        """A tap or swipe decided on ``source_frame``. ``ui_click`` is accepted for the callers' sake (it chose the
        desktop's hover and unhover, which an Android target never had)."""
        # android.gesture.camera_drag: a movement swipe, with the gesture freshness rule (_dispatch_touch)
        movement = bool(fields.pop("_movement", False))
        # The deciding frame's expiry (time.monotonic), checked by _dispatch_touch right before the input is
        # submitted, as a gesture's not_after: a movement input (android.teleport's map input) or a tap or swipe
        # confirmed on a fresh frame (actions.CONFIRM_DEADLINE_S: the named HUD actions, pages.py).
        not_after = fields.pop("_not_after", None)
        check_touch_fields(action, {k: v for k, v in fields.items() if k != "window_cursor_pos"})
        if source_frame is None:
            raise UnsupportedInput("安卓模拟器上的点击必须说明它依据的是哪一张截图，这一步暂不支持。")
        _refuse_fast_source(source_frame, "点击")
        _require_deadline(not_after, "点击")  # required (deliberate difference 6)
        fields = {**fields, **{name: touch_point(fields[name]) for name in ("target", "begin", "end")
                               if name in fields}}
        if self.stopped:
            return False
        self.check_focus()
        if not self.ensure_frame():
            return False
        if focus_generation is not None and self._focus_generation != focus_generation:
            raise ForegroundChanged("前台切换后已取消本次输入，等待重新核对")
        self.invalidate_frame()
        self.evidence.observe("input", action=action, fields={
            name: value for name, value in fields.items()
            if name in {"target", "begin", "end", "key", "duration", "end_hold", "dx", "dy"}})
        inputs = self._active_inputs()
        if inputs is not None:
            inputs.check()
        fields.pop("window_cursor_pos", True)
        if action == "Click":
            # Without hover the control unit places the touch for the click.
            fields = {**fields, "target": self._target_point(fields.get("target"), "界面点击目标")}
        if focus_generation is not None:
            self.check_focus()
            if self._focus_generation != focus_generation:
                raise ForegroundChanged("前台切换后已取消本次输入，等待重新核对")
        inputs = self._active_inputs()
        if inputs is not None:
            inputs.check()
        if movement:
            return self._dispatch_touch(action, fields, focus_generation, source_frame, movement=True,
                                        not_after=not_after)
        return self._dispatch_touch(action, fields, focus_generation, source_frame, not_after=not_after)

    def _dispatch_touch(self, action, fields, focus_generation, source_frame, send=None, movement=False,
                        not_after=None, confirm_overrun=False):
        """The last checks and the dispatch of a validated tap or swipe decided on ``source_frame``; with
        ``send``, a gesture (AndroidRuntime.gesture) is sent by calling it instead, under the same reservation, intent
        log, checks and device lift confirmation. ``send`` returns android.gesture's DONE, ABORTED (a stop seen during
        the gesture: it lifted early, and once that lift is confirmed this returns False), MISTIMED (a float press
        missed its timing: lifted early, and once that lift is confirmed android.gesture.GestureMistimed is raised,
        nothing halted), FAILED or OVERRUN (both unconfirmed). A gesture (and a ``movement`` swipe, camera_drag) needs a source frame captured after every
        earlier input and counts as a gesture; any input needs one captured after the latest gesture
        (DeviceInputState.inputs); a gesture or movement swipe also needs the latest completed capture
        (DeviceInputState.captures), and its device confirmation ends by a wall-clock deadline.
        Every touch is confirmed by an UP newer than its frame's baseline and the last UP that confirmed a touch.
        ``not_after`` (a gesture's, or a tap's or swipe's from AndroidRuntime.action's _not_after: a movement input's
        frame age, or a confirmed tap's actions.CONFIRM_DEADLINE_S, each counted from the source frame's screencap
        dispatch, android.device.decision_deadline; wall_time.monotonic): past it at the very last check before
        sending, android.gesture.DecisionExpired, nothing sent, nothing halted."""
        if send is not None:
            from android.gesture import ABORTED, DONE, EXPIRED, MISTIMED, OVERRUN, GestureMistimed
        _require_deadline(not_after, f"「{action}」")
        prepared = _android_parameters(action, fields) if send is None else None
        self.check_focus()
        if focus_generation is not None and self._focus_generation != focus_generation:
            raise ForegroundChanged("前台切换后已取消本次输入，等待重新核对")
        # The frame the decision was made on must have been captured with device focus confirmed, and no focus loss
        # may have been observed since (by any Runtime), nor a session resume.
        if device_input().marks_of(source_frame) != (self._focus_generation, device_input().epoch):
            raise ForegroundChanged("依据的截图已经过时（之后焦点变过），已取消本次输入，等待重新核对")
        state = device_input()
        with state.lock:
            if state.halted or self.stopped:
                return False
            # A frame captured before any earlier input shows a screen that input may have changed, and its touch
            # reading predates that input's lift: nothing is sent, the caller decides again on a fresh frame (one
            # input per deciding frame, deliberate difference 5; the old rule let a tap reuse a frame after a tap).
            fresh = send is not None or movement
            if state.predates_input(source_frame):
                raise FramePredatesInput(f"安卓模拟器上的「{action}」依据的截图是在上一次输入之前截的，画面可能已经变了，"
                                         "没有发送；要在新截图上重新判断。")
            # A gesture or camera drag delayed behind another capture (any Runtime) decides again on the newer pixels.
            if fresh and state.superseded(source_frame):
                raise UnsupportedInput(f"安卓模拟器上的「{action}」依据的截图之后又截过新图，画面可能已经变了，没有发送；"
                                       "要在最新的截图上重新判断。")
            target = self._sessionless_target()
            # The device reading kept with the source frame (no device I/O between the decision and the send): the
            # touch state and baseline below, and the guest the reservation names.
            before = state.touch_of(source_frame)
            booted = getattr(before, "boot_id", None)
            try:
                state.begin_touch({"serial": target.serial, "boot_id": booted} if booted else None)
            except BaseException:
                if state.halted:
                    self._halt_unconfirmed()
                raise
            sent = intent = cut_short = mistimed = False
            try:
                # The intent is logged first (file I/O), so every check below comes after all the I/O: another caller
                # may have halted input, the run may be stopping, or the player may have switched apps meanwhile.
                if not state.record_touch(action, fields, "sending"):
                    raise UnsupportedInput("无法写入安卓模拟器的输入记录，这一步暂不发送。")
                intent = True
                # Nothing may have been held when the source frame was captured (a contact left by anything earlier
                # stops all input), and the dispatcher's latest event then is the baseline this touch's own lift
                # must come after. A contact seen held is reported first, whatever else happened meanwhile.
                if before is not None and before.state != "none":
                    self._report_held_contact()
                if state.halted or self.stopped:
                    return False
                # A source frame whose touch reading was unreadable, with the user's stop seen here (e.g. requested
                # during the intent write): the unsent touch is cancelled as a stop.
                if before is None and android_user_stop(ask_tasker=False):
                    return False
                if before is None:
                    self._report_held_contact()
                # A stop published by now (or the cached stop) frees the reservation before any focus/ADB I/O.
                if state.halted or self.stopped or android_user_stop(ask_tasker=False):
                    return False
                reads = state.focus_reads
                if not self._device_focus_now():
                    raise ForegroundChanged("设备上游戏不在前台，已取消本次输入，等待重新核对")
                # The last reading must also name the game's process: unreadable or empty, a restart may be under
                # way that it could not see (a different one advanced the epoch, refused just below). Codex p7-confirm
                # r1, finding 2: the waits that used to read it again before the dispatch are reused now.
                if state.focus_reads != reads and not state.instance_read:
                    raise ForegroundChanged("读不出设备上游戏的进程，已取消本次输入，等待重新核对")
                if state.marks_of(source_frame) != (self._focus_generation, state.epoch):
                    raise ForegroundChanged("依据的截图已经过时（之后焦点变过），已取消本次输入，等待重新核对")
                if self._stopped_now():  # Stop may have been pressed during the focus query
                    return False
                # A stopper's request, checked with this touch reserved (see DeviceInputState.stop_requested): the
                # framework's stop could otherwise cut into the gesture and leave its contact held.
                if state.stop_requested():
                    return False
                # The deciding frame's expiry (gestures only): the last check, so no I/O above can outlast it. Its
                # clock sample is the last thing before the send; confirm.elapsed is recorded from it only after the
                # send (or the expiry), so the telemetry cannot delay a send past not_after.
                # (Review round 2 of P2, finding 3: the profiling block starts before the final sample, so its entry
                # cannot push a send past not_after; the sample is the last thing before the Maa call.)
                expired = False
                try:
                    with measure("input.action"):
                        checked = wall_time.monotonic()
                        if checked > not_after:
                            raise _ExpiredBeforeSend()  # nothing posted: cancelled and released below
                        sent = True
                        state.sent_input(gesture=fresh)
                        if send is None:
                            result = _android_dispatch(self.context, prepared)
                            succeeded = result is not None and bool(result.success)
                        else:
                            performed = send()  # every contact it put down is lifted before it returns or raises
                            succeeded = performed in (DONE, ABORTED, MISTIMED)
                            cut_short, mistimed = performed in (ABORTED, MISTIMED), performed == MISTIMED
                            # the frame's not_after passed right before the first down: nothing was posted
                            expired = performed == EXPIRED
                    if expired:
                        sent = False  # definitely unsent: cancelled and released below, nothing halted
                    outcome = "unconfirmed: overran its time cap" if send is not None and performed == OVERRUN \
                        else "unconfirmed"
                    if confirm_overrun and send is not None and performed == OVERRUN:
                        # The float decision (orchestrator 2026-12-07 13:35): an overrun lifts everything, waits for
                        # the device to confirm and stops the walk. The lifts went out in perform's finally; the
                        # device is read within the confirmation clock and its answer recorded; the touch stays
                        # unconfirmed whatever it says (input halted, marker kept: Codex l36-r1 finding 5).
                        from android.gesture import confirmation_clock
                        after = self._device_touch_released(target, before.latest, confirmation_clock())
                        why = "released" if after is True else "nothing readable" if after is None else \
                            after.state if after.state != "none" else "no new lift"
                        outcome = f"{outcome}; device reports {why}"
                    if succeeded:
                        # The framework reports a lift as done once it is written to MaaTouch, even when MaaTouch
                        # is gone (measured 2026-11-26): only the device showing this touch's UP, after the
                        # baseline, with nothing held confirms it.
                        timing = None
                        if fresh:  # a gesture or camera drag: confirmed by a wall-clock deadline (stop window)
                            from android.gesture import confirmation_clock
                            timing = confirmation_clock()
                        after = self._device_touch_released(target, before.latest, timing)
                        succeeded = after is True
                        if not succeeded:
                            why = "nothing readable" if after is None else \
                                after.state if after.state != "none" else "no new lift"
                            outcome = f"unconfirmed: device reports {why}"
                        else:
                            outcome = "mistimed, lifted early: confirmed" if mistimed else \
                                "stopped early: confirmed" if cut_short else "confirmed"
                except _ExpiredBeforeSend:
                    self._record_confirm_elapsed(source_frame, checked, send, movement)
                    late = DecisionExpired(f"安卓模拟器上的「{action}」依据的截图已经超过了有效时间，没有发送；"
                                           "要在新截图上重新判断。")
                    late.age = checked - frame_dispatched(source_frame)  # for the stop message (pages.Expiries)
                    raise late from None
                except BaseException as error:
                    state.record_touch(action, fields, f"raised {type(error).__name__}")
                    self._halt_unconfirmed()
                    if not isinstance(error, Exception):
                        raise
                    # Always reported as an unconfirmed touch, whatever was raised: no handler that turns an ordinary
                    # error into a failure result or a quiet stop may hide a touch that may be held.
                    raise InputUnconfirmed(f"安卓模拟器上的「{action}」发出后没能确认完成（{type(error).__name__}: {error}），"
                                           "可能留下按住的触点，已停止所有输入；请检查模拟器后重新启动 MaaNikki。") from error
                if not expired:
                    if send is not None and performed == OVERRUN:
                        fields = {**fields, "diagnosis": _overrun_diagnosis(checked, state)}
                    state.record_touch(action, fields, outcome)
            finally:
                if not sent:
                    if intent:
                        state.record_touch(action, fields, "cancelled")  # logged as not sent
                    self._release_touch(state)
            if expired:
                raise DecisionExpired(f"安卓模拟器上的「{action}」依据的截图在第一个触点按下之前超过了有效时间，没有发送；"
                                      "要在新截图上重新判断。")
            if succeeded:
                self._release_touch(state)
            else:
                self._halt_unconfirmed()
                raise InputUnconfirmed(f"安卓模拟器上的「{action}」没有确认完成（可能留下按住的触点），已停止所有输入；"
                                       "请检查模拟器后重新启动 MaaNikki。")
        # sent and confirmed (a refusal or an expiry returned or raised above)
        self._record_confirm_elapsed(source_frame, checked, send, movement)
        if mistimed:
            raise GestureMistimed("安卓模拟器上的漂浮跳有一次按键没能按准时间，已提前抬起所有触点（设备确认已抬起）。")
        if cut_short:
            return False
        if action == "Click":
            # Deliberate difference 1 (docs/android-p2-method-map.md): the old code called GameUI.unhover() here,
            # which on Android only answered "not stopped"; upstream's unhover would move a pointer. A short settle
            # and the same stop answer, and no pointer event of any kind.
            if not self.pause(.1):
                return False
            return not self.stopped
        return True

    @staticmethod
    def _record_confirm_elapsed(source_frame, checked, send, movement):
        """For a tap or swipe confirmed on a fresh frame (pages.py, AndroidRuntime._touch_key; its not_after is the
        confirming frame's screencap dispatch + its limit), the confirming frame's age at the dispatch's last check
        (``checked``), sent or expired, twice: "confirm.elapsed" from the screencap's dispatch (what the deadline
        counts) and "confirm.elapsed_call" from the capture call (the pre-capture reads included, the old definition).
        The performance JSON's max_ms is the worst case. Movement inputs and gestures carry other deadlines and are
        not recorded; nor is a frame without a clock (android.device.FrameClock)."""
        if send is not None or movement:
            return
        clock = device_input().clock_of(source_frame)
        if clock is None:
            return
        record("confirm.elapsed", checked - clock.dispatched)
        record("confirm.elapsed_call", checked - clock.requested)

    def gesture(self, gesture, *, source_frame, not_after):
        """Send a scripted multi-contact gesture (android.gesture: joystick steps, the bell press) decided on
        ``source_frame``, a current frame captured with device focus confirmed. The script is checked first (contacts
        0 and 1, points inside the frame, its time cap); then it takes the tap's path: refused on a stop, a halt or a
        contact held when the frame was captured, the touch marker held and the intent logged before the first down,
        every contact lifted in ``finally``, and the device must show the final lift with nothing held before this
        returns, so no capture or decision happens during the gesture or before its lift is confirmed (Android
        capture waits for the input lock the gesture holds). ``source_frame`` must have been captured after every
        earlier Android input (UnsupportedInput otherwise, nothing sent), and no later input may use a frame captured
        before this gesture. True when it ran whole and its lift was confirmed; False on a stop (before it started,
        or seen while it held a contact: it then lifts early). A float press that missed its timing (android.gesture
        PRESS_TOLERANCE_S) lifts early too; once that lift is confirmed, GestureMistimed (nothing halted). A failed
        call, an overrun of its time limits or a lift not confirmed raises InputUnconfirmed (input halted, marker
        kept). ``not_after`` (time.monotonic): the
        deciding frame's expiry, checked right before the first contact goes down, after every other check; past it,
        android.gesture.DecisionExpired and nothing sent (the caller decides again on a new frame)."""
        from android.gesture import check_gesture, perform
        _refuse_fast_source(source_frame, "手势")
        check_gesture(gesture)
        _require_deadline(not_after, "手势")
        if source_frame is None:
            raise UnsupportedInput("安卓模拟器上的手势必须说明它依据的是哪一张截图，这一步暂不支持。")
        if self.stopped:
            return False
        self.check_focus()
        if not self.ensure_frame():
            return False
        self.invalidate_frame()
        fields = gesture.log_fields()
        self.evidence.observe("input", action=self.GESTURE_ACTION, fields=fields)
        inputs = self._active_inputs()
        if inputs is not None:
            inputs.check()
        state = device_input()

        def abort():  # local checks only (no IPC or device read while a contact is held): a halt, the stop request,
            # the parent's exit (deliberate difference 3)
            return state.halted or self.navigation_halted or state.stop_requested() or state.parent_exited

        def keep_queue():  # a lift is still queued behind a pending job: the tasker must not be stopped (it clears it)
            with state.lock:  # the lock post_stop_unless_lift_queued checks the flag under (already held here)
                state.lifts_outstanding = True
        from android.gesture import FLOAT
        return self._dispatch_touch(self.GESTURE_ACTION, fields, None, source_frame,
                                    send=lambda: perform(self.controller, gesture, abort, keep_queue,
                                                         not_after),
                                    not_after=not_after, confirm_overrun=gesture.name == FLOAT)

    def steered(self, drive, *, source_frame, not_after, fields, limit=None):
        """A steered hold (android.gesture.perform_steered; dev only, android.steer, risk 805) decided on
        ``source_frame``: the gesture's rules for its begin (a controller frame, never a fast one; focus; the frame
        captured after every earlier input and not superseded; the touch marker and intent first; not_after right
        before the down) and its end (every contact lifted in ``finally``, also when ``drive`` raises; the device
        must show the final lift). ``drive(move)`` decides the moves while the contact is held; ``move(point)``:
        True (done), False (failed), None (overran: the hold ends); ``limit``: perform_steered's. Returns (sent, drive's value)."""
        from android.gesture import perform_steered
        _refuse_fast_source(source_frame, "手势")
        _require_deadline(not_after, "手势")
        if source_frame is None:
            raise UnsupportedInput("安卓模拟器上的手势必须说明它依据的是哪一张截图，这一步暂不支持。")
        if self.stopped:
            return False, None
        self.check_focus()
        if not self.ensure_frame():
            return False, None
        self.invalidate_frame()
        self.evidence.observe("input", action=self.GESTURE_ACTION, fields=fields)
        inputs = self._active_inputs()
        if inputs is not None:
            inputs.check()
        state = device_input()

        def abort():  # local checks only, as gesture()'s
            return state.halted or self.navigation_halted or state.stop_requested() or state.parent_exited

        def keep_queue():
            with state.lock:
                state.lifts_outstanding = True
        value = [None]

        def send():
            result, value[0] = perform_steered(self.controller, drive, abort, keep_queue, not_after, limit=limit)  # 1005: untested here; dropped -> 4.5 s default, wrong -> refused
            return result
        sent = self._dispatch_touch(self.GESTURE_ACTION, fields, None, source_frame, send=send, not_after=not_after)
        return sent, value[0]

    def _device_touch_released(self, target, baseline, timing=None):
        """True once the device shows an injected UP newer than ``baseline`` and than the UP that confirmed
        the latest touch (DeviceInputState.last_lift: no two touches share a lift), with no contact held; otherwise
        the last snapshot (None when unreadable). Taps and swipes: RELEASE_READS short reads. A gesture
        (``timing``: now, sleep and deadline from android.gesture.confirmation_clock): reads until the
        deadline, each read's own timeout capped by the time left, so device reads count against it too."""
        state = device_input()

        def released(snapshot):
            if snapshot is None:
                return False
            floor = state.lift_floor(snapshot.boot_id)
            if not snapshot.released_after(baseline if floor is None else max(baseline, floor)):
                return False
            state.consumed_lift(snapshot)
            return True
        snapshot = None
        if timing is None:
            for attempt in range(self.RELEASE_READS):
                if attempt:
                    wall_time.sleep(.15)
                snapshot = target.touch_snapshot()
                if released(snapshot):
                    return True
            return snapshot
        now, sleep, deadline = timing
        while True:
            snapshot = target.touch_snapshot(timeout_s=max(self.MIN_READ_S, deadline - now()))
            if released(snapshot):
                return True
            left = deadline - now()
            if left <= 0:
                return snapshot
            sleep(min(.15, left))

    def input_text(self, text, *, source_frame, not_after):
        """Deliberate difference 2 (docs/android-p2-method-map.md): the only place text is sent to the device. The
        last checks and the dispatch of one text input decided on ``source_frame`` (moved from the old stack's
        pages.send_text, which called Controller.post_input_text itself), in the order of a touch
        (_dispatch_touch): the frame's marks still current; under the input lock, nothing halted or stopping; the
        device's reading taken with the frame reserved as for a touch (config/android-input/touch.json, so a stopper
        waits for it and an interrupted input is left for the runner to check), the intent logged
        ("sending"; not sent when that line cannot be written), then no contact held when the frame was captured, the
        game focused on the device now, the frame still current, no stop and no stop request; then, new, the
        deciding frame's deadline ``not_after`` (wall-clock monotonic, required) as the very last check: past it,
        android.gesture.DecisionExpired, nothing sent, the reservation released and nothing halted (the caller decides
        again on new frames); then Controller.post_input_text and its outcome logged. A text input has no lift to
        confirm (it is a paste key, no contact): the reservation is removed once the framework reports it done. A
        failure or an exception halts all input and leaves the reservation (as an unconfirmed touch does): what reached
        the field is unknown. The caller refuses UID-shaped text before this (pages.send_text)."""
        # Text that is or holds a UID is refused first: never reserved, journalled or typed (whoever calls this).
        if uid_shaped(text):
            raise UnsupportedInput("要输入的文字像游戏 UID，没有输入，也没有写进输入记录。")
        _require_deadline(not_after, "文字输入")
        _refuse_fast_source(source_frame, "文字输入")
        self.check_focus()
        state = device_input()
        if state.marks_of(source_frame) != (self._focus_generation, state.epoch):
            raise ForegroundChanged("依据的截图已经过时（之后焦点变过），已取消本次文字输入，等待重新核对")
        fields = {"text": text}
        with state.lock:
            if state.halted or self.stopped:
                return False
            if state.predates_input(source_frame):  # captured before any input sent since (_dispatch_touch)
                raise FramePredatesInput("依据的截图是在上一次输入之前截的，画面可能已经变了，这次文字输入没有发送；"
                                         "要在新截图上重新判断。")
            target = self._sessionless_target()
            before = state.touch_of(source_frame)
            booted = getattr(before, "boot_id", None)
            try:
                state.begin_touch({"serial": target.serial, "boot_id": booted} if booted else None)
            except BaseException:
                if state.halted:
                    self._halt_unconfirmed()
                raise
            sent = intent = False
            try:
                if not state.record_touch(self.TEXT_ACTION, fields, "sending"):
                    raise UnsupportedInput("无法写入安卓模拟器的输入记录，这次文字输入没有发送。")
                intent = True
                # In the order of _dispatch_touch: a contact seen held is reported first; an unreadable touch
                # reading with the user's stop already published is cancelled as a stop; a stop published by now frees
                # the reservation before any focus/ADB I/O.
                if before is not None and before.state != "none":
                    self._report_held_contact_text()
                if state.halted or self.stopped:
                    return False
                if before is None and android_user_stop(ask_tasker=False):
                    return False
                if before is None:
                    self._report_held_contact_text()
                if state.halted or self.stopped or android_user_stop(ask_tasker=False):
                    return False
                if not self._device_focus_now():
                    raise ForegroundChanged("设备上游戏不在前台，已取消本次文字输入，等待重新核对")
                if state.marks_of(source_frame) != (self._focus_generation, state.epoch):
                    raise ForegroundChanged("依据的截图已经过时（之后焦点变过），已取消本次文字输入，等待重新核对")
                if self._stopped_now() or state.stop_requested():
                    return False
                # The deciding frame's expiry, as for a tap (_dispatch_touch): the last check before the send.
                checked = wall_time.monotonic()
                if checked > not_after:
                    late = DecisionExpired("安卓模拟器上的文字输入依据的截图已经超过了有效时间，没有输入；要在新截图上重新判断。")
                    late.age = checked - frame_dispatched(source_frame)  # at this check (pages.Expiries)
                    raise late
                sent = True
                state.sent_input()  # a gesture after this needs a frame captured after it
                try:
                    succeeded = bool(self.controller.post_input_text(text).wait().succeeded)
                except BaseException as error:
                    state.record_touch(self.TEXT_ACTION, fields, f"raised {type(error).__name__}")
                    self._halt_unconfirmed()
                    if not isinstance(error, Exception):
                        raise
                    # Always reported as an unconfirmed input, whatever was raised (as _dispatch_touch does): no
                    # handler that turns an ordinary error into a failure result or a quiet stop may hide it.
                    raise InputUnconfirmed(f"安卓模拟器上的文字输入发出后没能确认完成（{type(error).__name__}: {error}），"
                                           "输入框里是什么不确定，已停止所有输入；请检查模拟器后重新启动 MaaNikki。") from error
                state.record_touch(self.TEXT_ACTION, fields, "sent" if succeeded else "failed")
            finally:
                if not sent:
                    if intent:
                        state.record_touch(self.TEXT_ACTION, fields, "cancelled")
                    self._release_touch(state)
            if not succeeded:
                self._halt_unconfirmed()
                raise InputUnconfirmed("安卓模拟器上的文字输入没有报告完成，输入框里是什么不确定，已停止所有输入；"
                                       "请检查模拟器后重新启动 MaaNikki。")
            self._release_touch(state)
        return True

    def _report_held_contact_text(self):
        """Before a text input: the source frame showed a contact held (or no readable touch state): all input halts
        (the old stack's pages.held_contact)."""
        self._halt_unconfirmed()
        raise InputUnconfirmed("安卓模拟器上还有按住的触点（或读不出设备的触摸状态），文字没有输入，已停止所有输入；"
                               "请检查模拟器后重新启动 MaaNikki。")

    def escape(self, delay=0.35):
        """Back out of the current screen: ``leave_page`` (Esc's menu key maps to the duck, which would open the menu
        instead of leaving)."""
        return self.leave_page(delay)

    def leave_page(self, delay=0.35):
        """Leave the current screen (a modal by its close mark, a page by its back arrow, the quit confirmation by
        取消); True at once on the open-world HUD. The PC counterpart is pressing Esc."""
        if self.stopped:
            return False
        return self._touch_key("leave", delay)

    def _touch_key(self, name, delay):
        """A named game action as at most one tap, decided on one recognised, focus-confirmed frame and
        confirmed on a fresh one, which the tap carries as its source (android.actions). The quit
        confirmation is cancelled first if it is showing. No tap within 40 px of a forbidden word (each word located
        on its own, android.pages.forbidden_word_near) on either frame."""
        from android import actions, pages
        from android.gesture import DecisionExpired
        from navigation.models import NavigationError
        if name not in actions.ACTIONS:
            raise UnsupportedInput(f"安卓模拟器上还不支持「{name}」这个游戏动作，任务已停止。")
        guard_taps = 0
        focus_change = None
        expiries = pages.Expiries(actions.CONFIRM_DEADLINE_S)

        def sent_so_far():
            return f"已点过 {guard_taps} 次退出确认框的「取消」" if guard_taps else "没有发送任何输入"

        def refuse_near_forbidden(recognize, target):
            word = pages.forbidden_word_near(recognize, target)
            if word:
                raise NavigationError(f"「{actions.ACTION_NAMES[name]}」要点的地方旁边有「{word}」，没有点，"
                                      f"{sent_so_far()}，任务停止。")
        for _attempt in range(self.TOUCH_KEY_ATTEMPTS):
            if self.stopped:
                return False
            decided = self._fresh_device_frame()
            if decided is None:
                return False
            recognize = self._recognizer_on(decided)
            try:
                screen = actions.read_screen(recognize)
                plan = actions.plan_tap(name, screen, recognize)
            except actions.ScreenUnrecognised as error:
                if not self._frame_still_valid(decided):
                    continue  # focus changed while recognising: decide again on a new frame
                raise NavigationError(f"{error}，{sent_so_far()}。") from error
            if not self._frame_still_valid(decided):
                continue  # a focus loss was observed while deciding: nothing decided on this frame counts
            if plan.target is None:
                return True  # nothing to do (e.g. leaving while already in the open world)
            # The duck's danger-word guard covers its whole box as recognised on the deciding frame (as pages.tap_duck
            # does), not only the tap point on its artwork; on the confirming frame that box widened by the
            # tolerance within which confirm_tap found the duck again.
            # The camera icon's (a fixed element, actions.camera_exposed) covers its whole box the same way.
            guard_area = plan.target
            boxed = plan.key in ("duck", "camera")
            if boxed:
                x, y, w, h = screen.targets["duck"] if plan.key == "duck" else actions.CAMERA_BOX
                tol = actions.CONFIRM_TOLERANCE
                guard_area = [x, y, w, h]
            refuse_near_forbidden(recognize, guard_area)
            if boxed:
                guard_area = [max(0, x - tol), max(0, y - tol), w + 2 * tol, h + 2 * tol]
            # Right before sending: the same screen with the same thing in the same place on a fresh frame, which
            # the tap then carries, so a page that changed during the (long) search is not tapped (a shortcut: only
            # what its tap needs, actions.confirm_shortcut, without reading the screen again). The confirmation
            # stands for CONFIRM_DEADLINE_S from that capture's screencap dispatch (android.device.decision_deadline):
            # past it at the dispatch's last check (under the input lock), nothing is sent and this decides again on
            # new frames.
            started = wall_time.perf_counter()
            confirming = self._fresh_device_frame()
            if confirming is None:
                return False
            not_after = decision_deadline(confirming, actions.CONFIRM_DEADLINE_S)
            recognize_confirming = self._recognizer_on(confirming)
            target = actions.confirm_tap(plan, screen, recognize_confirming)
            # Both frames must still carry the current focus generation and epoch: a loss observed at any point
            # since the decision began voids it (the dispatch then rechecks the confirming frame under its lock).
            if target is None or not (self._frame_still_valid(decided) and self._frame_still_valid(confirming)):
                continue
            refuse_near_forbidden(recognize_confirming, guard_area if boxed else target)
            # A shortcut's confirming side up to the dispatch call, recorded (as "confirm.shortcut") after that call
            # and only for attempts that reach it, so the recording cannot use up the confirmation's time.
            confirmed = wall_time.perf_counter() - started
            try:
                if not self.action("Click", target=target, source_frame=confirming, _not_after=not_after):
                    return False
            except ForegroundChanged as error:
                focus_change = error  # cancelled before sending: decide again within the same limit
                continue
            except DecisionExpired as error:
                expiries.note(error, confirming)
                continue  # the confirmation outlived its deadline before sending: decide again on new frames
            finally:
                if plan.key == "label":
                    record("confirm.shortcut", confirmed)
            if plan.completes:
                return self.pause(delay)
            guard_taps += 1
            self.pause(delay)  # the quit confirmation was cancelled: look again before the asked action
        if focus_change is not None and not guard_taps:
            raise focus_change
        if expiries.ages and not guard_taps:
            raise NavigationError(f"「{actions.ACTION_NAMES[name]}」：" + expiries.text(
                self.TOUCH_KEY_ATTEMPTS, f"连续 {self.TOUCH_KEY_ATTEMPTS} 次没能在稳定的画面上完成") + "，已停止。")
        raise NavigationError(f"「{actions.ACTION_NAMES[name]}」连续 {self.TOUCH_KEY_ATTEMPTS} 次没能在稳定的画面上完成，"
                              f"{sent_so_far()}，已停止。")

    def _fresh_device_frame(self):
        self.invalidate_frame()
        return self.capture()

    def _recognizer_on(self, frame):
        """Recognition on ``frame`` without a focus poll per call (the frame's mark is checked before any tap).
        ``image``: an image made from that frame to run the node on instead (android.account's enlarged UID slot);
        it carries no mark and decides no tap."""
        def recognize(node, override=None, image=None):
            with measure("recognition.native"):
                return self.context.run_recognition(node, frame if image is None else image,
                                                    {node: override} if override else None)
        return recognize

    def _frame_still_valid(self, frame):
        """The frame still stands for the screen: same focus generation and epoch, and captured after every input sent
        so far (review round 2 of P2, finding 2: both frames of a two-frame decision must follow the previous input;
        the dispatch rechecks the source frame under its lock)."""
        state = device_input()
        return state.marks_of(frame) == (self._focus_generation, state.epoch) and not state.predates_input(frame)

    def _release_touch(self, state):
        try:
            state.release_touch()
        except BaseException:
            self._halt_unconfirmed()
            raise

    def _report_held_contact(self):
        """Before a touch is sent: the source frame showed a contact held (or no readable touch state)."""
        self._halt_unconfirmed()
        raise InputUnconfirmed("安卓模拟器上还有按住的触点（或读不出设备的触摸状态），这一步没有发送，已停止所有输入；"
                               "请检查模拟器后重新启动 MaaNikki。")

    def _halt_unconfirmed(self):
        """The touch may have gone down without coming up: nothing more is sent by this process, and the tasker's
        queue is stopped so later tasks of the batch do not start."""
        device_input().halt()
        self.navigation_halted = True
        session = active_session()
        if session is not None:
            session.input_unconfirmed = True
        if device_input().lifts_outstanding:
            # A gesture's lift is still queued behind a pending job: MaaFramework's Tasker::post_stop clears the
            # controller's queued jobs (that UP included) while the running DOWN, posted without auto-up, completes
            # and stays held. The tasker is not stopped; this process is halted, so every Android task sends nothing
            # (Android pipelines run only custom actions), and the marker stays (the client's stopper does not stop
            # the tasker while touch.json exists).
            return
        try:
            post_stop_unless_lift_queued(self.context.tasker)
        except Exception:
            pass

    def key(self, value, delay=0.35):
        """A named game action (a string) as a touch (_touch_key); an integer key code is refused by Runtime.action's
        touch check before anything is sent (an Android target has no keyboard)."""
        if self.stopped:
            return False
        if isinstance(value, str):
            return self._touch_key(value, delay)
        return self.action("ClickKey", key=value) and self.pause(delay)

    def hold(self, key, seconds):
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 <= seconds <= 8 or self.stopped:
            return False
        raise UnsupportedInput("安卓模拟器上还不能按住按键（移动和摇杆在导航阶段实现），任务已停止。")

    def capture(self):
        """A fresh focus-confirmed frame, marked with its clock (android.device.FrameClock): this call's start and the
        moment its screencap command was issued; every decision deadline counts from the latter."""
        requested = wall_time.monotonic()
        with measure("capture.call"):  # the whole capture: focus and touch reads, screencap, transfer, checks
            return self._capture(requested)

    def look_frame(self):
        """A frame for a look only (position, heading, the look between steps; later steering): from the fast source
        when its dev switch is on (android.fast_frames), otherwise as capture(). Every read and check of capture()
        is kept. Such a frame never decides or confirms a tap, a key, a gesture or text (the orchestrator,
        2026-12-11: guards are fitted on the controller's RGB888 frames): action, gesture and input_text refuse a
        fast frame as their source, and frame() never returns one."""
        requested = wall_time.monotonic()
        with measure("capture.call"):
            return self._capture(requested, look=True)

    def _sessionless_target(self):
        target = getattr(self, "_device_target", None)
        if target is None:
            target = self._device_target = connect_target(self.controller)
        return target

    def _device_focus_now(self):
        """A positive reading that the game has focus on the device right now (no waiting)."""
        inputs = self._active_inputs()
        if inputs is None:
            session = active_session()
            inputs = session.ensure_adapter() if session is not None else None
        target = inputs if inputs is not None else self._sessionless_target()
        focused = bool(target.foreground())
        if not focused:
            device_input().observed_loss("not_ready")
        return focused

    def _device_focus_ready(self):
        """True when the game has focus on the device now; otherwise wait for it (a pause) and return False so the
        caller captures again."""
        inputs = self._active_inputs()
        if inputs is None:
            session = active_session()
            inputs = session.ensure_adapter() if session is not None else None
        if inputs is None:
            # No session to wait in: still a positive reading from the device, never an assumption.
            target = self._sessionless_target()
            if target.foreground():
                return True
            device_input().observed_loss("not_ready")  # frames captured before this are stale
            if not target.exists():
                from navigation.models import GameWindowClosed
                raise GameWindowClosed("模拟器里的游戏已经退出。")
            wall_time.sleep(.3)
            return False
        if inputs.foreground():
            return True
        device_input().observed_loss("not_ready")
        inputs.check(require_foreground=True)
        return False

    def ensure_frame(self):
        """Reuse an existing geometry check; capture only before the first input."""
        session = active_session()
        validated = session.frame_validated if session else self._frame_validated
        if validated:
            return True
        return self.capture() is not None

    def validate_frame(self, image):
        session = active_session()
        if session:
            session.validate_frame(image)
        else:
            require_game_frame(image)
        self._frame_validated = True

    def _capture(self, requested=None, look=False):
        self.invalidate_frame()
        if requested is None:
            requested = wall_time.monotonic()
        if self.stopped:
            return None
        self.check_focus()
        # The input gate and the loop's first check repeat that wait with nothing in between: its readings are reused
        # (AndroidSession.wait's reuse; a discarded frame changes the focus token, so a later turn reads again). The
        # frame's own focus reads are always taken: _device_focus_ready right before the touch reading and the
        # screencap, _device_focus_now as the screencap completes, and the wait and _device_focus_ready after it.
        inputs = self._active_inputs()
        if inputs is not None:
            inputs.check(reuse=True)
        # The dev switch's fast frames (android.fast_frames; None when off): started or restarted here, outside the
        # input lock; inside it only the frame request replaces the screencap, every read and check stays.
        from android.fast_frames import mark_fast, source_for
        fast = source_for(self.controller) if look else None  # only look_frame() may take a fast frame
        while not self.stopped:
            if not device_input().wait_quiet(lambda: self.stopped, pending=True):  # risk 735: window, Click
                return None
            if fast is not None:
                fast.prepare(log=lambda text: self.log(text, detail=True))
            self.check_focus(reuse=True)
            device_input().claim()  # capture, decision and dispatch belong to one agent process
            # The epoch is read before the focus check, so a loss seen anywhere after it discards this frame.
            epoch = device_input().epoch
            if not self._device_focus_ready():
                continue
            # The device's touch state and latest input event right before this frame, kept with it; a tap decided on
            # the frame is sent only if nothing was held then, and its lift must come after that event. Under the
            # input lock from that reading until the frame is complete: no touch, a gesture's contact in particular,
            # can be down while this frame is captured, from this Runtime or any other in the process, and the input
            # count read here (DeviceInputState.inputs) counts only inputs confirmed before the reading.
            with device_input().lock:
                inputs_sent = device_input().inputs
                touch = self._sessionless_target().touch_snapshot()
                obs_gen = self.observation_generation()
                with measure("capture"):
                    # The frame's age starts here, after the pre-capture reads (focus, touch, the input lock) and
                    # right before the screencap command is issued: every decision deadline taken from this frame
                    # (android.device.decision_deadline) counts from this sample (the orchestrator, 2026-12-08).
                    dispatched, result, fast_image = wall_time.monotonic(), None, None
                    if fast is not None and not device_input().quiet_left():  # risk 735: its GET gated in _fetch
                        with measure("capture.fast"):
                            fast_image = fast.grab()
                    if fast_image is None:
                        dispatched = wall_time.monotonic()  # the screencap's own dispatch
                        with measure("capture.post"), device_input().dispatching() as admitted:  # risk 735: the post
                            result = self.controller.post_screencap() if admitted else None  # under the admission
                        if result is None:
                            continue  # a quiet window: nothing dispatched; out of the lock, waited out at the top
                        # Drained even on Stop/focus exceptions: no capture left queued for the next task to inherit.
                        with measure("capture.wait"):
                            result.wait()
                    # This screencap's number, counted as it completes (DeviceInputState.captures)
                    capture_no = device_input().completed_capture()
                    # One bounded focus read as the screencap completes, before the pixels are transferred (narrow
                    # review of P2 round 3): no waiting, sleeping or polling here. A negative or unreadable reading
                    # (it also advances the epoch) discards the frame: the game may come back during the transfer,
                    # and a later reading must not make a launcher frame current.
                    focused = self._device_focus_now()
                    image = None
                    if focused and result is None:
                        image = mark_fast(fast_image)  # fetched before this focus read, like a screencap's pixels
                    elif focused:
                        with measure("capture.transfer"):
                            image = result.get() if result.succeeded else None
            if fast is not None and result is not None and image is not None and image.size:
                fast.reference(image)  # calibration, or the referee, against this controller frame
            # Only the touch reading, the screencap, that one focus read and the transfer hold the input lock (review
            # round 3 of P2): the stop check and the focus wait, which can pause for the game, come after it is
            # released, so a stop on another callback (post_stop_unless_lift_queued takes this lock) is never kept
            # waiting behind a focus pause; a rejected frame is captured again.
            if not focused:
                count("capture.discarded")
                continue  # the loop's own focus check waits for the game, outside the lock
            if self.stopped:
                return None
            self.check_focus()
            if obs_gen != self.observation_generation():
                count("capture.discarded")
                continue
            if image is not None and image.size and (
                    not self._device_focus_ready() or device_input().epoch != epoch):
                count("capture.discarded")  # focus was (or was seen) away from the game while capturing
                continue
            if image is None or image.size == 0:
                count("capture.failed")
                return None
            # One locked step: no focus loss can be recorded between the epoch check, the validation (which on a
            # wrong-size frame saves it as evidence and stops the task) and the mark.
            with device_input().lock:
                if device_input().epoch != epoch:
                    count("capture.discarded")
                    continue
                # Rechecked under this lock: input may have halted (a gesture's lift still queued, perhaps) while
                # this capture waited; a frame validated now could stop the tasker and clear that lift.
                if device_input().halted or device_input().parent_exited or self.navigation_halted:
                    return None
                self.validate_frame(image)
                marked = device_input().mark_if_unchanged(image, self._focus_generation, epoch, touch,
                                                             inputs=inputs_sent, capture=capture_no,
                                                             clock=FrameClock(requested, dispatched))
            if not marked:
                count("capture.discarded")
                continue
            device_input().note_capture(FrameClock(requested, dispatched), wall_time.monotonic())
            self.evidence.remember_frame(image, self._focus_generation)  # only an accepted frame is evidence
            return image
        return None

    def run(self, entry, overrides=None):
        """A child task runs pipeline nodes whose actions (and any override set earlier in the run) the touch checks
        cannot see: never on Android."""
        raise UnsupportedInput(f"安卓模拟器上暂不运行子任务「{entry}」。")
