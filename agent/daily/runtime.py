from __future__ import annotations

from file_io import write_json

import math
from datetime import datetime
import re
import time as wall_time
import weakref
from task_control import active_session, task_time as time
import cv2
from contextlib import contextmanager, nullcontext

from .planner import Card
from app_paths import DATA_ROOT, RESOURCE_ROOT
from .settings import foreground_inputs
from client_config import node_action_params as parameters
from game_keys import GameKeys
from performance import count, measure
from message_log import write_message
from game_view import ALLOWED_FRAME_SIZES, is_clipped_game_frame, require_game_frame
from host import capabilities, device_input, native_key, game_backend


RESOURCE = RESOURCE_ROOT / "resource"
# Pipeline actions whose "key" goes to the controller unchanged; host.native_key translates it.
NATIVE_KEY_ACTIONS = frozenset({"ClickKey", "KeyDown", "KeyUp", "LongPressKey"})


def native_key_fields(action, fields):
    """Fields of a pipeline action with its key ids turned into the connected controller's codes."""
    if action not in NATIVE_KEY_ACTIONS or "key" not in fields:
        return fields
    key = fields["key"]
    return {**fields, "key": [native_key(item) for item in key] if isinstance(key, list) else native_key(key)}




def _android_dispatch(context, action, fields):
    """Send a validated tap or swipe with every parameter spelled out, through run_action_direct: no pipeline node
    is involved, so nothing an earlier override set on one can be inherited (offsets, contact, hover-only)."""
    from maa.pipeline import JClick, JSwipe
    if action == "Click":
        return context.run_action_direct("Click", JClick(
            target=list(fields["target"]), target_offset=(0, 0, 0, 0), contact=0, pressure=1))
    return context.run_action_direct("Swipe", JSwipe(
        starting=0, begin=list(fields["begin"]), begin_offset=(0, 0, 0, 0), end=[list(fields["end"])],
        end_offset=[(0, 0, 0, 0)], end_hold=[0], duration=[fields.get("duration", 200)], only_hover=False,
        contact=0, pressure=1))


class Runtime:
    OBSERVATION_MAX_AGE = .25

    def __init__(self, context):
        self.context = context
        session = active_session()
        self.controller = session.controller if session else context.tasker.controller
        self.navigation_inputs = None
        self._bg_adapter = None
        self.navigation_halted = False
        self.game_keys = GameKeys(context)
        self._observations = []
        self._focus_generation = 0
        self._pause_generation = 0
        self._stale_images = []
        self._frame_validated = False
        self._capture_size = None
        self._evidence = None
        self._account_uid = None
        self._account_generation = None
        self._account_pause_generation = None
        self._account_mismatch = False
        self._frame_incomplete = False
        self._work_area_warned = False
        self._pending_route_telemetry = None
        if session is not None:
            session.ensure_hud()
        from .ui import GameUI
        self.ui = GameUI(self, RESOURCE)

    @property
    def stopped(self):
        if self.navigation_halted:
            return True
        if capabilities(game_backend()).touch_actions_only and device_input().halted:
            return True
        session = active_session()
        return session.stopped() if session else self.context.tasker.stopping

    def _stopped_now(self):
        """Like ``stopped`` but asks the tasker afresh instead of reusing a recent answer."""
        if self.navigation_halted or device_input().halted:
            return True
        session = active_session()
        return session.stopped(fresh=True) if session else bool(self.context.tasker.stopping)

    def background_mode(self):
        session = active_session()
        if session is not None and session.context is self.context:
            return session._background_mode()
        try:
            from task_control import focus_lost_mode
            return focus_lost_mode(parameters(self.context, "MaaNikki_FocusLost").get("mode")) == "background"
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return False

    def _active_inputs(self):
        if self.navigation_inputs is not None:
            return self.navigation_inputs
        session = active_session()
        if session is not None:
            return session.adapter
        if self.background_mode():
            if self._bg_adapter is None:
                from navigation.controller import BackgroundInput
                self._bg_adapter = BackgroundInput(
                    self.controller, lambda: self.stopped, bindings=self.game_keys
                )
            return self._bg_adapter
        return None

    @staticmethod
    def _use_window_input(inputs):
        return bool(
            getattr(inputs, "window_only", False)
            and (not inputs.foreground() or not foreground_inputs())
        )

    @contextmanager
    def foreground_task(self, reason="当前操作需要使用前台鼠标或视角控制"):
        """Grab and auto-refocus game foreground until this mouse-dependent phase finishes."""
        session = active_session()
        if not self.background_mode() or session is None:
            with (session.foreground_required() if session is not None else nullcontext()):
                yield
            return
        outermost = session._foreground_required_depth == 0
        inputs = self._active_inputs()
        was_background = outermost and inputs is not None and not inputs.foreground()
        if outermost:
            self.log(
                f"{reason}，正在抢占并将游戏保持在前台，完成后自动恢复后台模式。",
                detail=not was_background,
                ui_text=f"{reason}：临时切回游戏前台",
                live=True,
            )
        with session.foreground_required(message=f"{reason}，正在自动拉回游戏前台并保持至本阶段结束。"):
            active = self._active_inputs()
            if active is not None:
                active.check(require_foreground=True)
            else:
                session.wait(require_foreground=True)
            try:
                yield
            finally:
                if outermost and not self.stopped:
                    self.log("前台鼠标操作阶段已结束，恢复后台运行模式。", detail=True)

    def _seamless_background(self):
        session = active_session()
        if session is None or not session._background_active() or session._foreground_required_depth > 0:
            return False
        inputs = self._active_inputs()
        if inputs is not None:
            return bool(getattr(inputs, "window_only", False) and inputs.capturable())
        return bool(session._background_observation)

    def observation_generation(self):
        return self._pause_generation if self._seamless_background() else self._focus_generation

    def check_focus(self):
        session = active_session()
        if session is None or self.stopped:
            return False
        session.wait(self.navigation_inputs)
        pause_generation = getattr(session, "pause_generation", session.generation)
        if self._pause_generation != pause_generation:
            self._pause_generation = pause_generation
        resumed = self._focus_generation != session.generation
        if resumed:
            self._focus_generation = session.generation
            self.invalidate_frame()
        return resumed

    def image_current(self, image):
        before_obs = self.observation_generation()
        resumed = self.check_focus()
        if image is None:
            return True
        self._stale_images = [ref for ref in self._stale_images if ref() is not None]
        if resumed and (self.observation_generation() != before_obs or not self._seamless_background()):
            self._stale_images.append(weakref.ref(image))
        return not any(ref() is image for ref in self._stale_images)

    @staticmethod
    def _check_inputs(inputs, session):
        """Check input readiness while honoring non-intrusive background observation."""
        if session is not None and session._background_observation:
            inputs.check(require_foreground=False)
        else:
            inputs.check()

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
                self._check_inputs(inputs, session)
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
        from message_log import redact  # Android: no UID in what is written or shown (desktop: unchanged)
        text, ui_text = redact(text), redact(ui_text)
        stopped = self.stopped
        display = None if detail or stopped else (text if ui_text is None else ui_text)
        saved = write_message(text, display)
        # A failed detail file must not silently swallow diagnostic messages.
        if not stopped and (display or not saved):
            payload = display if saved else text
            if live and saved and display:
                payload = f"[[LIVE]]{display}"
            from task_control import message_override
            self.context.run_task("MaaNikki_Daily_Message", message_override({
                "Node.Action.Starting": payload}))
        session = active_session()
        if session is not None and not detail and not stopped and display:
            clean = display.strip()
            if (clean
                    and not clean.startswith(("游戏已", "游戏窗口已", "当前操作需要使用前台", "前台鼠标操作阶段已结束"))
                    and "正在抢占并将游戏保持在前台" not in clean):
                session.set_step_text(clean)

    @property
    def evidence(self):
        session = active_session()
        if session:
            return session.evidence
        if self._evidence is None:
            from diagnostics import FailureEvidence
            self._evidence = FailureEvidence()
        return self._evidence

    def diagnostic(self, stage, reason, *, image=None, details=None):
        from host import android_user_stop
        if android_user_stop():
            return None  # Android: after a user stop a frame is no failure scene (False on the desktop)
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

    def set_capture_size(self, size):
        if size is None:
            self._capture_size = None
        else:
            self._capture_size = (int(size[0]), int(size[1]))

    def _pointer_guard_context(self, inputs=None):
        hwnd = getattr(inputs, "hwnd", None)
        if not hwnd:
            try:
                info = self.controller.info
                if isinstance(info, dict):
                    hwnd = info.get("hwnd") or info.get("handle")
            except Exception:
                hwnd = None
        cap_size = self._capture_size
        if cap_size is None:
            from tall_window import BASE_CAPTURE_HEIGHT, BASE_CAPTURE_WIDTH, TALL_CAPTURE_HEIGHT, TALL_CAPTURE_WIDTH
            if (TALL_CAPTURE_WIDTH, TALL_CAPTURE_HEIGHT) in ALLOWED_FRAME_SIZES:
                cap_size = (TALL_CAPTURE_WIDTH, TALL_CAPTURE_HEIGHT)
            else:
                cap_size = (BASE_CAPTURE_WIDTH, BASE_CAPTURE_HEIGHT)
        return hwnd, cap_size

    def _validate_pointer_targets(self, action, fields, inputs=None, *, require_work_area=None):
        from host import capabilities, game_backend
        from tall_window import (
            BASE_CAPTURE_HEIGHT,
            BASE_CAPTURE_WIDTH,
            ensure_16_9_window,
            is_auto_adjust_resolution_enabled,
            is_capture_point_safe,
        )
        hwnd, cap_size = self._pointer_guard_context(inputs)
        if action in {"Click", "TouchMove", "Scroll"}:
            candidates = [("target", fields.get("target"))]
        elif action == "Swipe":
            candidates = [("begin", fields.get("begin")), ("end", fields.get("end"))]
        else:
            return cap_size
        tried_adjust = False
        for label, raw in candidates:
            safe = is_capture_point_safe(
                hwnd,
                raw,
                capture_size=cap_size,
                margin_px=4,
                require_work_area=require_work_area,
            )
            if (
                not safe
                and not tried_adjust
                and cap_size == (BASE_CAPTURE_WIDTH, BASE_CAPTURE_HEIGHT)
                and capabilities(game_backend()).tall_window
                and is_auto_adjust_resolution_enabled(self.context)
            ):
                tried_adjust = True
                ensure_16_9_window(
                    self.controller,
                    context=self.context,
                    hwnd=hwnd,
                    notify=self.log,
                    write_log=False,
                    fit_work_area=True,
                )
                self.invalidate_frame()
                hwnd, cap_size = self._pointer_guard_context(inputs)
                safe = is_capture_point_safe(
                    hwnd,
                    raw,
                    capture_size=cap_size,
                    margin_px=4,
                    require_work_area=require_work_area,
                )
            if not safe:
                write_message(
                    f"已拦截超出安全可点击工作区的输入：action={action}, field={label}, target={raw}, cap_size={cap_size}",
                    None,
                )
                if not self._work_area_warned:
                    self._work_area_warned = True
                    self.log("游戏窗口部分区域被系统任务栏遮挡或超出屏幕可用边界，已拦截边缘点击以避免误触桌面；请将游戏窗口移至屏幕可用区域内，或在设置中开启自动调整游戏窗口。")
                return None
        return cap_size

    def _dispatch_window_action(self, inputs, action, fields, *, cap_size, window_cursor_pos):
        if action == "Click":
            point = self._target_point(fields.get("target"), "界面点击目标")
            with measure("input.action"):
                succeeded = bool(inputs.click_window_point(
                    point[0], point[1], self.pause, with_cursor_pos=window_cursor_pos, capture_size=cap_size))
            if succeeded and fields.get("_ui_click", True):
                return self.pause(.1) and self.ui.unhover()
            return succeeded
        if action == "TouchMove":
            point = self._target_point(fields.get("target"), "界面移动坐标")
            with measure("input.action"):
                return bool(inputs.move_window_point(
                    point[0], point[1], capture_size=cap_size, with_cursor_pos=window_cursor_pos))
        if action == "Scroll":
            point = self._target_point(fields.get("target"), "界面滚动目标")
            with measure("input.action"):
                return bool(inputs.scroll_window_point(
                    point[0], point[1], fields.get("dx", 0), fields.get("dy", 0), capture_size=cap_size))
        if action == "Swipe":
            with measure("input.action"):
                return bool(inputs.swipe_window_points(
                    fields.get("begin"), fields.get("end"), fields.get("duration", 300), capture_size=cap_size))
        return None

    def action(self, action, *, ui_click=True, focus_generation=None, source_frame=None, **fields):
        touch_only = capabilities(game_backend()).touch_actions_only
        movement, not_after = False, None
        if touch_only:
            # host.android.gesture.camera_drag: a movement swipe, with the gesture freshness rule (_dispatch_touch)
            movement = bool(fields.pop("_movement", False))
            # Android only: the deciding frame's expiry (time.monotonic), checked by _dispatch_touch right before the
            # input is submitted, as a gesture's not_after: a movement input (host.android.teleport's map input) or a
            # tap or swipe confirmed on a fresh frame (actions.CONFIRM_DEADLINE_S: the named HUD actions, pages.py).
            not_after = fields.pop("_not_after", None)
            if not_after is not None and (type(not_after) not in (int, float) or not math.isfinite(not_after)):
                from host import UnsupportedInput
                raise UnsupportedInput("安卓模拟器上的点击的截止时间无效，没有发送。")
            from host.android import check_touch_fields
            check_touch_fields(action, {k: v for k, v in fields.items() if k != "window_cursor_pos"})
            if source_frame is None:
                from host import UnsupportedInput
                raise UnsupportedInput("安卓模拟器上的点击必须说明它依据的是哪一张截图，这一步暂不支持。")
            from host.android import touch_point
            fields = {**fields, **{name: touch_point(fields[name]) for name in ("target", "begin", "end")
                                   if name in fields}}
        if self.stopped:
            return False
        self.check_focus()
        if not self.ensure_frame():
            return False
        if focus_generation is not None and self._focus_generation != focus_generation:
            from task_control import ForegroundChanged
            raise ForegroundChanged("前台切换后已取消本次输入，等待重新核对")
        self.invalidate_frame()
        self.evidence.observe("input", action=action, fields={
            name: value for name, value in fields.items()
            if name in {"target", "begin", "end", "key", "duration", "dx", "dy"}})
        inputs = self._active_inputs()
        if inputs is not None:
            inputs.check()
        window_only = bool(getattr(inputs, "window_only", False))
        use_window = self._use_window_input(inputs)
        window_cursor_pos = bool(fields.pop("window_cursor_pos", True))
        cap_size = None
        if action in {"Click", "TouchMove", "Scroll", "Swipe"}:
            cap_size = self._validate_pointer_targets(action, fields, inputs)
            if cap_size is None:
                return False
        if action in {"KeyDown", "KeyUp"}:
            if inputs is not None:
                from game_keys import Binding
                if action == "KeyDown":
                    inputs._down(Binding("key", fields["key"]))
                else:
                    inputs._up(Binding("key", fields["key"]))
                return True
        if action == "ClickKey" and window_only:
            with measure("input.action"):
                return bool(inputs.click_window_key(fields["key"], self.pause))
        if action in {"TouchMove", "Scroll", "Swipe"} and use_window:
            dispatched = self._dispatch_window_action(
                inputs, action, fields, cap_size=cap_size, window_cursor_pos=window_cursor_pos)
            if dispatched is not None:
                return dispatched
        hover = capabilities(game_backend()).pointer_hover
        if action == "Click" and ui_click and hover:
            point = self._target_point(fields.get("target"), "界面点击目标")
            # Maa's rectangular Click target is random inside the box. UI
            # icons can have dead edges, and Seize must settle after moving.
            # When using window input, click_window_point borrows the cursor itself.
            if (not self.action("TouchMove", target=point, focus_generation=focus_generation,
                                window_cursor_pos=window_cursor_pos and not use_window)
                    or not self.pause(.3)):
                return False
            fields = {**fields, "target": point}
        elif action == "Click" and not hover:
            # Without hover the control unit places the cursor for the click and restores it.
            fields = {**fields, "target": self._target_point(fields.get("target"), "界面点击目标")}
        if focus_generation is not None:
            self.check_focus()
            if self._focus_generation != focus_generation:
                from task_control import ForegroundChanged
                raise ForegroundChanged("前台切换后已取消本次输入，等待重新核对")
        inputs = self._active_inputs()
        if inputs is not None:
            inputs.check()
            if focus_generation is not None and game_backend() == "macos":
                # inputs.check() may have waited for the game to come back: a click checked on an older frame is
                # cancelled here, right before dispatch. Win32 keeps its existing order.
                self.check_focus()
                if self._focus_generation != focus_generation:
                    from task_control import ForegroundChanged
                    raise ForegroundChanged("前台切换后已取消本次输入，等待重新核对")
        window_only = bool(getattr(inputs, "window_only", False))
        use_window = self._use_window_input(inputs)
        if use_window:
            window_fields = {**fields, "_ui_click": ui_click} if action == "Click" else fields
            dispatched = self._dispatch_window_action(
                inputs, action, window_fields, cap_size=cap_size, window_cursor_pos=window_cursor_pos)
            if dispatched is not None:
                return dispatched
        if window_only and not inputs.foreground():
            # Never dispatch fallback Seize actions when the game is unfocused.
            inputs.check(require_foreground=True)
        if touch_only:
            if movement:
                return self._dispatch_touch(action, fields, focus_generation, source_frame, movement=True,
                                            not_after=not_after)
            return self._dispatch_touch(action, fields, focus_generation, source_frame, not_after=not_after)
        fields = native_key_fields(action, fields)
        with measure("input.action"):
            result = self.context.run_action("MaaNikki_Daily_Action", pipeline_override={
                "MaaNikki_Daily_Action": {"action": action, **fields}})
        succeeded = result is not None and result.success
        if succeeded and action == "Click" and ui_click:
            return self.pause(.1) and self.ui.unhover()
        return succeeded

    def _dispatch_touch(self, action, fields, focus_generation, source_frame, send=None, movement=False,
                        not_after=None):
        """Android: the last checks and the dispatch of a validated tap or swipe decided on ``source_frame``; with
        ``send``, a gesture (Runtime.gesture) is sent by calling it instead, under the same reservation, intent log,
        checks and device lift confirmation. ``send`` returns host.android.gesture's DONE, ABORTED (a stop seen during
        the gesture: it lifted early, and once that lift is confirmed this returns False), FAILED or OVERRUN (both
        unconfirmed). A gesture (and a ``movement`` swipe, camera_drag) needs a source frame captured after every
        earlier input and counts as a gesture; any input needs one captured after the latest gesture
        (DeviceInputState.inputs); a gesture or movement swipe also needs the latest completed capture
        (DeviceInputState.captures), and its device confirmation ends by a wall-clock deadline.
        Every touch is confirmed by an UP newer than its frame's baseline and the last UP that confirmed a touch.
        ``not_after`` (a gesture's, or a tap's or swipe's from Runtime.action's _not_after: a movement input's frame
        age, or a confirmed tap's actions.CONFIRM_DEADLINE_S; wall_time.monotonic): past it at the very last check
        before sending, host.android.gesture.DecisionExpired, nothing sent, nothing halted."""
        from task_control import ForegroundChanged
        if send is not None:
            from host.android.gesture import ABORTED, DONE, EXPIRED, OVERRUN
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
            # A frame captured before an earlier gesture (or, for a gesture, before any earlier input) shows a screen
            # that input may have changed, and its touch reading predates that input's lift: nothing is sent.
            fresh = send is not None or movement
            if state.predates_input(source_frame, gesture=fresh):
                from host import UnsupportedInput
                raise UnsupportedInput(f"安卓模拟器上的「{action}」依据的截图是在上一次输入之前截的，画面可能已经变了，"
                                       "没有发送；手势前后都要重新截图再判断。")
            # A gesture or camera drag delayed behind another capture (any Runtime) decides again on the newer pixels.
            if fresh and state.superseded(source_frame):
                from host import UnsupportedInput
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
            sent = intent = cut_short = False
            try:
                # The intent is logged first (file I/O), so every check below comes after all the I/O: another caller
                # may have halted input, the run may be stopping, or the player may have switched apps meanwhile.
                if not state.record_touch(action, fields, "sending"):
                    from host import UnsupportedInput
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
                from host import android_user_stop
                if before is None and android_user_stop(ask_tasker=False):
                    return False
                if before is None:
                    self._report_held_contact()
                # A stop published by now (or the cached stop) frees the reservation before any focus/ADB I/O.
                if state.halted or self.stopped or android_user_stop(ask_tasker=False):
                    return False
                if not self._device_focus_now():
                    raise ForegroundChanged("设备上游戏不在前台，已取消本次输入，等待重新核对")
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
                checked = wall_time.monotonic()
                if not_after is not None and checked > not_after:
                    self._record_confirm_elapsed(not_after, checked, send, movement)
                    from host.android.gesture import DecisionExpired
                    raise DecisionExpired(f"安卓模拟器上的「{action}」依据的截图已经超过了有效时间，没有发送；要在新截图上重新判断。")
                sent = True
                state.sent_input(gesture=fresh)
                expired = False
                try:
                    with measure("input.action"):
                        if send is None:
                            result = _android_dispatch(self.context, action, fields)
                            succeeded = result is not None and bool(result.success)
                        else:
                            performed = send()  # every contact it put down is lifted before it returns or raises
                            succeeded, cut_short = performed in (DONE, ABORTED), performed == ABORTED
                            # the frame's not_after passed right before the first down: nothing was posted
                            expired = performed == EXPIRED
                    if expired:
                        sent = False  # definitely unsent: cancelled and released below, nothing halted
                    outcome = "unconfirmed: overran its time cap" if send is not None and performed == OVERRUN \
                        else "unconfirmed"
                    if succeeded:
                        # The framework reports a lift as done once it is written to MaaTouch, even when MaaTouch
                        # is gone (measured 2026-11-26): only the device showing this touch's UP, after the
                        # baseline, with nothing held confirms it.
                        timing = None
                        if fresh:  # a gesture or camera drag: confirmed by a wall-clock deadline (stop window)
                            from host.android.gesture import confirmation_clock
                            timing = confirmation_clock()
                        after = self._device_touch_released(target, before.latest, timing)
                        succeeded = after is True
                        if not succeeded:
                            why = "nothing readable" if after is None else \
                                after.state if after.state != "none" else "no new lift"
                            outcome = f"unconfirmed: device reports {why}"
                        else:
                            outcome = "stopped early: confirmed" if cut_short else "confirmed"
                except BaseException as error:
                    state.record_touch(action, fields, f"raised {type(error).__name__}")
                    self._halt_unconfirmed()
                    if not isinstance(error, Exception):
                        raise
                    # Always reported as an unconfirmed touch, whatever was raised: no handler that turns an ordinary
                    # error into a failure result or a quiet stop may hide a touch that may be held.
                    from host import InputUnconfirmed
                    raise InputUnconfirmed(f"安卓模拟器上的「{action}」发出后没能确认完成（{type(error).__name__}: {error}），"
                                           "可能留下按住的触点，已停止所有输入；请检查模拟器后重新启动 MaaNikki。") from error
                if not expired:
                    state.record_touch(action, fields, outcome)
            finally:
                if not sent:
                    if intent:
                        state.record_touch(action, fields, "cancelled")  # logged as not sent
                    self._release_touch(state)
            if expired:
                from host.android.gesture import DecisionExpired
                raise DecisionExpired(f"安卓模拟器上的「{action}」依据的截图在第一个触点按下之前超过了有效时间，没有发送；"
                                      "要在新截图上重新判断。")
            if succeeded:
                self._release_touch(state)
            else:
                self._halt_unconfirmed()
                from host import InputUnconfirmed
                raise InputUnconfirmed(f"安卓模拟器上的「{action}」没有确认完成（可能留下按住的触点），已停止所有输入；"
                                       "请检查模拟器后重新启动 MaaNikki。")
        if not_after is not None:  # sent and confirmed (a refusal or an expiry returned or raised above)
            self._record_confirm_elapsed(not_after, checked, send, movement)
        if cut_short:
            return False
        if action == "Click":
            return self.pause(.1) and self.ui.unhover()
        return True

    @staticmethod
    def _record_confirm_elapsed(not_after, checked, send, movement):
        """Android: for a tap or swipe confirmed on a fresh frame (pages.py, Runtime._touch_key; its not_after is the
        confirming capture's request + CONFIRM_DEADLINE_S), the time from that request to the dispatch's last check
        (``checked``), sent or expired, as "confirm.elapsed": the performance JSON's max_ms is the worst case against
        the deadline. Movement inputs and gestures carry other deadlines and are not recorded."""
        if send is not None or movement:
            return
        from host.android.actions import CONFIRM_DEADLINE_S
        from performance import record
        record("confirm.elapsed", CONFIRM_DEADLINE_S - (not_after - checked))

    def gesture(self, gesture, *, source_frame, not_after=None):
        """Android only: send a scripted multi-contact gesture (host.android.gesture: joystick steps, the bell press)
        decided on ``source_frame``, a current frame captured with device focus confirmed. The script is checked
        first (contacts 0 and 1, points inside the frame, its time cap); then it takes the tap's path: refused on a
        stop, a halt or a contact held when the frame was captured, the touch marker held and the intent logged before
        the first down, every contact lifted in ``finally``, and the device must show the final lift with nothing held
        before this returns, so no capture or decision happens during the gesture or before its lift is confirmed
        (Android capture waits for the input lock the gesture holds). ``source_frame`` must have been captured after
        every earlier Android input (UnsupportedInput otherwise, nothing sent), and no later input may use a frame
        captured before this gesture. True when it ran whole and its lift was confirmed; False on a stop (before it
        started, or seen while it held a contact: it then lifts early). A failed call, an overrun of its time limits
        or a lift not confirmed raises InputUnconfirmed (input halted, marker kept). ``not_after`` (time.monotonic):
        the deciding frame's expiry, checked right before the first contact goes down, after every other check;
        past it, host.android.gesture.DecisionExpired and nothing sent (the caller decides again on a new frame).
        Every other backend raises UnsupportedInput, as ``hold`` does on Android."""
        from host import UnsupportedInput
        if not capabilities(game_backend()).touch_actions_only:
            raise UnsupportedInput("多触点手势只在安卓模拟器上使用，这里不发送。")
        from host.android.gesture import check_gesture, perform
        check_gesture(gesture)
        if not_after is not None and (type(not_after) not in (int, float) or not math.isfinite(not_after)):
            raise UnsupportedInput("安卓模拟器上的手势的截止时间无效，没有发送。")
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

        def abort():  # local checks only (no IPC or device read while a contact is held): a halt, the stop request
            return state.halted or self.navigation_halted or state.stop_requested()

        def keep_queue():  # a lift is still queued behind a pending job: the tasker must not be stopped (it clears it)
            state.lifts_outstanding = True
        return self._dispatch_touch(self.GESTURE_ACTION, fields, None, source_frame,
                                    send=lambda: perform(self.controller, gesture, abort, keep_queue,
                                                         not_after),
                                    not_after=not_after)

    GESTURE_ACTION = "Gesture"
    TOUCH_KEY_ATTEMPTS = 3
    RELEASE_READS = 6
    MIN_READ_S = .2  # the shortest timeout a gesture's confirmation read gets, even past its deadline

    def _device_touch_released(self, target, baseline, timing=None):
        """Android: True once the device shows an injected UP newer than ``baseline`` and than the UP that confirmed
        the latest touch (DeviceInputState.last_lift: no two touches share a lift), with no contact held; otherwise
        the last snapshot (None when unreadable). Taps and swipes: RELEASE_READS short reads. A gesture
        (``timing``: now, sleep and deadline from host.android.gesture.confirmation_clock): reads until the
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

    def escape(self, delay=0.35):
        """Back out of the current screen: Esc (``key("menu")``) on the desktop, ``leave_page`` on Android, where
        the duck that Esc's menu key maps to would open the menu instead of leaving."""
        if capabilities(game_backend()).touch_actions_only:
            return self.leave_page(delay)
        return self.key("menu", delay)

    def leave_page(self, delay=0.35):
        """Android: leave the current screen (a modal by its close mark, a page by its back arrow, the quit
        confirmation by 取消); True at once on the open-world HUD. The PC counterpart is pressing Esc."""
        if self.stopped:
            return False
        if not capabilities(game_backend()).touch_actions_only:
            raise NotImplementedError("leave_page is the Android counterpart of key('menu') on a page")
        return self._touch_key("leave", delay)

    def _touch_key(self, name, delay):
        """Android: a named game action as at most one tap, decided on one recognised, focus-confirmed frame and
        confirmed on a fresh one, which the tap carries as its source (host.android.actions). The quit
        confirmation is cancelled first if it is showing. No tap within 40 px of a forbidden word (each word located
        on its own, host.android.pages.forbidden_word_near) on either frame."""
        from host import UnsupportedInput
        from host.android import actions, pages
        from host.android.gesture import DecisionExpired
        from navigation.models import NavigationError
        from task_control import ForegroundChanged
        if name not in actions.ACTIONS:
            raise UnsupportedInput(f"安卓模拟器上还不支持「{name}」这个游戏动作，任务已停止。")
        guard_taps = 0
        focus_change = None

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
            guard_area = plan.target
            if plan.key == "duck":
                x, y, w, h = screen.targets["duck"]
                tol = actions.CONFIRM_TOLERANCE
                guard_area = [x, y, w, h]
            refuse_near_forbidden(recognize, guard_area)
            if plan.key == "duck":
                guard_area = [max(0, x - tol), max(0, y - tol), w + 2 * tol, h + 2 * tol]
            # Right before sending: the same screen with the same thing in the same place on a fresh frame, which
            # the tap then carries, so a page that changed during the (long) search is not tapped (a shortcut: only
            # what its tap needs, actions.confirm_shortcut, without reading the screen again). The confirmation
            # stands for CONFIRM_DEADLINE_S from that capture's request: past it at the dispatch's last check
            # (under the input lock), nothing is sent and this decides again on new frames.
            started = wall_time.perf_counter()
            not_after = wall_time.monotonic() + actions.CONFIRM_DEADLINE_S
            confirming = self._fresh_device_frame()
            if confirming is None:
                return False
            recognize_confirming = self._recognizer_on(confirming)
            target = actions.confirm_tap(plan, screen, recognize_confirming)
            # Both frames must still carry the current focus generation and epoch: a loss observed at any point
            # since the decision began voids it (the dispatch then rechecks the confirming frame under its lock).
            if target is None or not (self._frame_still_valid(decided) and self._frame_still_valid(confirming)):
                continue
            refuse_near_forbidden(recognize_confirming, guard_area if plan.key == "duck" else target)
            # A shortcut's confirming side up to the dispatch call, recorded (as "confirm.shortcut") after that call
            # and only for attempts that reach it, so the recording cannot use up the confirmation's time.
            confirmed = wall_time.perf_counter() - started
            try:
                if not self.action("Click", target=target, source_frame=confirming, _not_after=not_after):
                    return False
            except ForegroundChanged as error:
                focus_change = error  # cancelled before sending: decide again within the same limit
                continue
            except DecisionExpired:
                continue  # the confirmation outlived its deadline before sending: decide again on new frames
            finally:
                if plan.key == "label":
                    from performance import record
                    record("confirm.shortcut", confirmed)
            if plan.completes:
                return self.pause(delay)
            guard_taps += 1
            self.pause(delay)  # the quit confirmation was cancelled: look again before the asked action
        if focus_change is not None and not guard_taps:
            raise focus_change
        raise NavigationError(f"「{actions.ACTION_NAMES[name]}」连续 {self.TOUCH_KEY_ATTEMPTS} 次没能在稳定的画面上完成，"
                              f"{sent_so_far()}，已停止。")

    def _fresh_device_frame(self):
        self.invalidate_frame()
        return self.capture()

    def _recognizer_on(self, frame):
        """Recognition on ``frame`` without a focus poll per call (the frame's mark is checked before any tap)."""
        def recognize(node, override=None):
            with measure("recognition.native"):
                return self.context.run_recognition(node, frame, {node: override} if override else None)
        return recognize

    def _frame_still_valid(self, frame):
        return device_input().marks_of(frame) == (self._focus_generation, device_input().epoch)

    def _release_touch(self, state):
        try:
            state.release_touch()
        except BaseException:
            self._halt_unconfirmed()
            raise

    def _report_held_contact(self):
        """Android, before a touch is sent: the source frame showed a contact held (or no readable touch state)."""
        self._halt_unconfirmed()
        from host import InputUnconfirmed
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
            self.context.tasker.post_stop()
        except Exception:
            pass

    def key(self, value, delay=0.35):
        # Integer keys are physical UI shortcuts / legacy physical recordings.
        # Never remap Ctrl+A to the configured left-movement key.
        if self.stopped:
            return False
        if isinstance(value, str) and capabilities(game_backend()).touch_actions_only:
            return self._touch_key(value, delay)
        if isinstance(value, str):
            try:
                binding = self.game_keys.get(value)
            except ValueError as error:
                self.log(str(error))
                return False
            if binding.kind == "mouse":
                self.invalidate_frame()
                with self.foreground_task("执行鼠标按键动作"):
                    with self.input_guard() as inputs:
                        clicked = inputs.click_mouse(binding.code)
                    return clicked and self.pause(delay)
            value = binding.code
        return self.action("ClickKey", key=value) and self.pause(delay)

    def hold(self, key, seconds):
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 <= seconds <= 8 or self.stopped:
            return False
        if capabilities(game_backend()).touch_actions_only:
            from host import UnsupportedInput
            raise UnsupportedInput("安卓模拟器上还不能按住按键（移动和摇杆在导航阶段实现），任务已停止。")
        self.invalidate_frame()
        binding = self.game_keys.get(key) if isinstance(key, str) else None
        is_mouse = binding is not None and binding.kind == "mouse"
        with (self.foreground_task("执行鼠标按键动作") if is_mouse else nullcontext()):
            if active_session() is not None or self.background_mode() or binding and (is_mouse or foreground_inputs()):
                if binding is None:
                    from game_keys import Binding
                    binding = Binding("key", key)
                with self.input_guard() as inputs:
                    if key in {"forward", "left", "backward", "right"}:
                        self.game_keys.movement()
                    try:
                        inputs._down(binding)
                        inputs.wait(seconds)
                        return not self.stopped
                    finally:
                        inputs.release()
            key = binding.code if binding else key
            if not self.action("KeyDown", key=key):
                return False
            try:
                return self.pause(seconds)
            finally:
                # Release even when the user presses Stop.
                self.release_key(key)

    def capture(self):
        return self._capture()

    def _sessionless_target(self):
        target = getattr(self, "_device_target", None)
        if target is None:
            from host import connect_target
            target = self._device_target = connect_target(self.controller)
        return target

    def _device_focus_now(self):
        """Android: a positive reading that the game has focus on the device right now (no waiting)."""
        inputs = self._active_inputs()
        if inputs is None:
            session = active_session()
            inputs = session.ensure_adapter() if session is not None else None
        target = inputs if inputs is not None else self._sessionless_target()
        focused = bool(target.foreground())
        if not focused:
            device_input().observed_loss()
        return focused

    def _device_focus_ready(self):
        """Android: True when the game has focus on the device now; otherwise wait for it (a pause, also in
        background observation, which does not wait on its own) and return False so the caller captures again."""
        inputs = self._active_inputs()
        if inputs is None:
            session = active_session()
            inputs = session.ensure_adapter() if session is not None else None
        if inputs is None:
            # No session to wait in: still a positive reading from the device, never an assumption.
            target = self._sessionless_target()
            if target.foreground():
                return True
            device_input().observed_loss()  # frames captured before this are stale
            if not target.exists():
                from navigation.models import GameWindowClosed
                raise GameWindowClosed("模拟器里的游戏已经退出。")
            wall_time.sleep(.3)
            return False
        if inputs.foreground():
            return True
        device_input().observed_loss()
        inputs.check(require_foreground=True)
        return False

    def capture_parked(self, park_point, *, settle_s: float = 0.08):
        """Capture one frame while temporarily holding the cursor at ``park_point`` in window-input mode."""
        self.invalidate_frame()
        if self.stopped:
            return None
        session = active_session()
        self.check_focus()
        inputs = self._active_inputs()
        if inputs is not None:
            self._check_inputs(inputs, session)
        hwnd, cap_size = self._pointer_guard_context(inputs)
        if self._use_window_input(inputs) and hasattr(inputs, "run_with_window_point"):
            from tall_window import clamp_capture_park_point
            park = clamp_capture_park_point(hwnd, park_point, capture_size=cap_size)

            def _capture_once():
                with measure("capture"):
                    with measure("capture.post"):
                        result = self.controller.post_screencap()
                    with measure("capture.wait"):
                        result.wait()
                    if self.stopped:
                        return None
                    with measure("capture.transfer"):
                        return result.get() if result.succeeded else None

            deadline = wall_time.monotonic() + 3.0
            while not self.stopped:
                generation = self._focus_generation
                image = inputs.run_with_window_point(
                    park[0],
                    park[1],
                    _capture_once,
                    capture_size=cap_size,
                    settle_s=settle_s,
                )
                self.check_focus()
                if (image is not None and image.size > 0
                        and (generation == self._focus_generation
                             or (self._seamless_background() and not inputs.foreground()))
                        and (image.shape[1], image.shape[0]) in ALLOWED_FRAME_SIZES
                        and not is_clipped_game_frame(image)):
                    self.evidence.remember_frame(image, self._focus_generation)
                    self.validate_frame(image)
                    return image
                if generation == self._focus_generation or wall_time.monotonic() >= deadline:
                    break
                inputs = self._active_inputs()
                if not self._use_window_input(inputs) or not hasattr(inputs, "run_with_window_point"):
                    break
        return self.capture()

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
        self.set_capture_size((image.shape[1], image.shape[0]))

    def capture_at(self, deadline, *, available, lead=.03):
        """Overlap native capture with a resident check's remaining idle time.

        Deadlines use the wall monotonic clock. There is one in-flight job and
        no worker thread or image queue. Call only between completed decisions.
        Ordinary capture() still requests a fresh frame immediately.
        """
        if not math.isfinite(deadline) or not math.isfinite(lead) or not 0 <= lead <= .05:
            raise ValueError("截图调度时间无效。")
        delay = deadline-wall_time.monotonic()-lead
        if delay > 0 and not self.pause(delay):
            return None
        return self._capture(deadline=deadline, available=available)

    def _capture(self, *, deadline=None, available=None):
        self.invalidate_frame()
        if self.stopped:
            return None
        session = active_session()
        self.check_focus()
        inputs = self._active_inputs()
        if inputs is not None:
            self._check_inputs(inputs, session)
        device_focus = capabilities(game_backend()).capture_needs_device_focus
        while not self.stopped:
            if available is not None and not available():
                return None
            self.check_focus()
            if device_focus:
                device_input().claim()  # capture, decision and dispatch belong to one agent process
            # The epoch is read before the focus check, so a loss seen anywhere after it discards this frame.
            epoch = device_input().epoch if device_focus else None
            if device_focus and not self._device_focus_ready():
                continue
            # Android: the device's touch state and latest input event right before this frame, kept with it; a tap
            # decided on the frame is sent only if nothing was held then, and its lift must come after that event.
            # Under the input lock from that reading until the frame is complete (Android only; off Android this is
            # nullcontext and device_input() is not touched): no touch, a gesture's contact in particular, can be down
            # while this frame is captured, from this Runtime or any other in the process, and the input count read
            # here (DeviceInputState.inputs) counts only inputs confirmed before the reading.
            with (device_input().lock if device_focus else nullcontext()):
                inputs_sent = device_input().inputs if device_focus else None
                touch = self._sessionless_target().touch_snapshot() if device_focus else None
                obs_gen = self.observation_generation()
                with measure("capture"):
                    with measure("capture.post"):
                        result = self.controller.post_screencap()
                    submitted_at = wall_time.monotonic()
                    expired = False
                    try:
                        idle = 0 if deadline is None else deadline-wall_time.monotonic()
                        if idle > 0:
                            count("capture.prefetched")
                            with measure("capture.overlap_idle"):
                                self.pause(idle)
                            # A delayed wake-up must not act on a prefetched frame
                            # which could have completed long before this decision.
                            expired = wall_time.monotonic()-submitted_at > .1
                    finally:
                        # Drain the one native job even on Stop/focus exceptions;
                        # never leave a capture queued for the next task to inherit.
                        with measure("capture.wait"):
                            result.wait()
                    # Android: this screencap's number, counted as it completes (DeviceInputState.captures)
                    capture_no = device_input().completed_capture() if device_focus else None
                    if self.stopped or available is not None and not available():
                        return None
                    self.check_focus()
                    if expired or obs_gen != self.observation_generation():
                        count("capture.discarded")
                        continue
                    with measure("capture.transfer"):
                        image = result.get() if result.succeeded else None
            self.check_focus()
            if obs_gen != self.observation_generation():
                count("capture.discarded")
                continue
            if device_focus and image is not None and image.size and (
                    not self._device_focus_ready() or device_input().epoch != epoch):
                count("capture.discarded")  # focus was (or was seen) away from the game while capturing
                continue
            if image is None or image.size == 0:
                inputs = self._active_inputs()
                if getattr(inputs, "window_only", False) and not inputs.capturable():
                    inputs.check()
                    continue
                count("capture.failed")
                return None
            if ((image.shape[1], image.shape[0]) not in ALLOWED_FRAME_SIZES or is_clipped_game_frame(image)) \
                    and capabilities(game_backend()).tall_window:
                from tall_window import ensure_16_9_window
                adjusted = ensure_16_9_window(
                    self.controller, context=self.context, notify=self.log, write_log=False
                )
                if adjusted is not None:
                    image = adjusted
            if device_focus:
                # One locked step: no focus loss can be recorded between the epoch check, the validation (which on
                # a wrong-size frame saves it as evidence and stops the task) and the mark.
                with device_input().lock:
                    if device_input().epoch != epoch:
                        count("capture.discarded")
                        continue
                    self.validate_frame(image)
                    marked = device_input().mark_if_unchanged(image, self._focus_generation, epoch, touch,
                                                                 inputs=inputs_sent, capture=capture_no)
                if not marked:
                    count("capture.discarded")
                    continue
                self.evidence.remember_frame(image, self._focus_generation)  # only an accepted frame is evidence
                return image
            self.evidence.remember_frame(image, self._focus_generation)
            self.validate_frame(image)
            return image

    def recognize(self, node, fields=None, image=None):
        if not self.image_current(image):
            return None
        before_obs = self.observation_generation()
        image = self.frame() if image is None else image
        if image is None or image.size == 0:
            return None
        with measure("recognition.native"):
            result = self.context.run_recognition(node, image, {node: fields} if fields else None)
        if not node.startswith("MaaNikki_Asset_"):
            rows = ((getattr(result, "filtered_results", None) or getattr(result, "all_results", None) or
                     [getattr(result, "best_result", None)]) if result else [])
            self.evidence.observe("recognition", node=node, fields=fields,
                hit=bool(result and result.hit),
                results=[{key: getattr(row, key, None) for key in ("text", "score", "box")}
                         for row in rows[:6] if row is not None],
                detail=getattr(result, "detail", None))
        self.check_focus()
        if self.observation_generation() != before_obs:
            self._stale_images.append(weakref.ref(image))
            return None
        return result

    def release_key(self, key):
        session = active_session()
        if session is None:
            self.controller.post_key_up(native_key(key)).wait()
        else:
            for inputs in list(session.inputs):
                inputs.release_key(key)

    def hit(self, node, *, image=None):
        if callable(node):
            if image is not None:
                raise TypeError("页面检查函数不能与 image 参数同时传入 hit()")
            return bool(node())
        result = self.recognize(node, image=image)
        return bool(result and result.hit)

    def input_text(self, content):
        if capabilities(game_backend()).touch_actions_only:
            from host import UnsupportedInput
            raise UnsupportedInput("安卓模拟器上的文字输入还在开发中，这一步暂不支持。")
        if self.stopped:
            return False
        # Taken before the first focus check: a pause and resume consumed by it or by ensure_frame()
        # still ends the Mac text (the field may no longer have focus).
        start = getattr(self, "_focus_generation", 0)
        self.check_focus()
        if not self.ensure_frame():
            return False
        self.invalidate_frame()
        inputs = self._active_inputs()
        if self._use_window_input(inputs):
            with measure("input.text"):
                return bool(inputs.input_window_text(content))
        if game_backend() == "macos":
            return self._input_text_by_character(content, start)
        with measure("input.text"):
            return self.controller.post_input_text(content).wait().succeeded

    def _input_text_by_character(self, content, start):
        """macOS: one character per controller request, checking Stop and focus before each.

        The patched unit posts each character as its own keyboard event, but one request is one job that
        a Stop cannot interrupt part-way; submitting characters separately lets a Stop end the text at the
        next character. The pause keeps each character in its own game frame. ``start`` is the focus generation
        when input_text was called.
        """

        def focus_kept():
            # A focus loss and return part-way (the user may have clicked another field to bring the game
            # back) ends the text; the caller revalidates the partly filled field.
            if self.check_focus() or getattr(self, "_focus_generation", 0) != start:
                self.log("输入文字时游戏离开过前台，已停止输入，剩余文字没有输入。")
                return False
            return True
        with measure("input.text"):
            for index, character in enumerate(str(content)):
                if self.stopped or not focus_kept():
                    return False
                if index and (not self.pause(.03) or not focus_kept()):
                    return False
                if not self.controller.post_input_text(character).wait().succeeded:
                    return False
        return not self.stopped

    def text(self, roi, expected=".+", image=None):
        result = self.recognize("MaaNikki_Daily_OCR", {"roi": roi, "expected": expected}, image)
        if not result or not result.hit:
            return ""
        results = getattr(result, "filtered_results", []) or [result.best_result]
        return " ".join(getattr(item, "text", "") for item in results)

    def click_text(self, words, roi=None):
        from task_control import ForegroundChanged
        fields = {"expected": words, "roi": roi or [0, 0, 1280, 720]}
        misses = 0
        while not self.stopped and misses < 2:
            self.check_focus()
            before = self._focus_generation
            frame = self.frame()
            if frame is None:
                break
            result = self.recognize("MaaNikki_Daily_OCR", fields, image=frame)
            if self.stopped:
                break
            if result is None:
                if self._focus_generation == before:
                    misses += 1
                self.invalidate_frame()
                continue
            if not result.hit:
                if self._focus_generation != before:
                    self.invalidate_frame()
                    continue
                return False
            try:
                return bool(self.ui.click_box(list(result.box), focus_generation=before) and self.pause(0.5))
            except ForegroundChanged:
                self.invalidate_frame()
        return False

    def click_template(self, node, attempts=3, wait_seconds=None, *, ready=None, verify=True):
        config = parameters(self.context, node)
        ready = ready or config.get("ready")
        if ready and verify:
            return self.ui.enter_page(lambda: self.click_template(
                node, attempts=1, wait_seconds=0, verify=False), ready,
                source=config.get("source"), attempts=attempts,
                seconds=config.get("ready_timeout", 5),
                recover=(lambda: self.ui.recover_page(config["source"]))
                if config.get("source") else None)
        if wait_seconds is None:
            delay = (self.context.get_node_data(node) or {}).get("post_delay", 500)
            if isinstance(delay, (list, tuple)) and delay:
                delay = max(delay)
            wait_seconds = delay / 1000 if type(delay) in (int, float) else .5
        if not math.isfinite(wait_seconds) or not 0 <= wait_seconds <= 60:
            raise ValueError("按钮等待时间无效。")
        from task_control import ForegroundChanged
        misses = 0
        while not self.stopped and misses < attempts:
            self.check_focus()
            before = self._focus_generation
            frame = self.frame()
            result = self.recognize(node, image=frame) if frame is not None else None
            if self.stopped:
                break
            if result is None:
                if self._focus_generation == before:
                    misses += 1
                    if misses < attempts and not self.pause(1):
                        break
                self.invalidate_frame()
                continue
            if result.hit:
                target = config.get("target", True)
                box = list(result.box) if target is True else target
                try:
                    return self.action("Click", target=box, focus_generation=before) and self.pause(wait_seconds)
                except ForegroundChanged:
                    self.invalidate_frame()
                    continue
            if self._focus_generation != before:
                self.invalidate_frame()
                continue
            misses += 1
            if misses < attempts and not self.pause(1):
                break
        return False

    def wait_hit(self, node, seconds=5):
        """Compatibility entry point for the shared feature confirmation."""
        return self.ui.wait_page(node, seconds=seconds)

    def main(self, event=lambda value: None):
        return self.ui.main(event)

    def account_uid(self):
        """Confirm identity from the game, never from the desktop selection/login."""
        from account_state import AccountState
        session = active_session()
        if self._account_mismatch or getattr(session, "account_mismatch", False):
            raise ValueError("游戏 UID 已变化，请重新运行任务")
        uid = self._account_uid or (getattr(session, "account_uid", None) if session else None)
        if uid:
            self._account_uid = uid
            self.verify_account_uid()
            return uid
        image = self.frame()
        observed = self.read_account_uid(image)
        if observed is None:
            if not self.main():
                raise ValueError("未能打开游戏主界面确认 UID")
            for attempt in range(4):
                observed = self.read_account_uid(self.capture())
                if observed is not None or attempt == 3 or not self.pause(.25):
                    break
        if observed is None and not self.stopped:
            # Bright sunlit overworld scenes (e.g. Star Sea beach sand) can wash
            # out the translucent white footer UID. Opening a dimmed full-screen
            # UI overlay restores contrast behind the same bottom-left watermark.
            opened_overlay = False
            try:
                for opener in (self.ui.menu, self.ui.calendar):
                    if self.stopped or not opener():
                        continue
                    opened_overlay = True
                    for attempt in range(2):
                        observed = self.read_account_uid(self.capture())
                        if observed is not None or attempt == 1 or not self.pause(.25):
                            break
                    if observed is not None:
                        break
            finally:
                if opened_overlay and not self.stopped:
                    self.main()
        if observed is None:
            self._frame_incomplete = True
            raise ValueError("未能识别左下角 UID，请确认游戏画面完整")
        AccountState.bind(DATA_ROOT, observed)
        self._account_uid = observed
        self._account_generation = self._focus_generation
        self._account_pause_generation = self._pause_generation
        if session:
            session.account_uid = observed
            session.account_generation = session.generation
            session.account_pause_generation = session.pause_generation
        return observed

    def read_account_uid(self, image):
        from tall_window import TALL_CAPTURE_WIDTH, TALL_CAPTURE_HEIGHT
        if (
            image is None
            or image.shape[:2] not in ((720, 1280), (TALL_CAPTURE_HEIGHT, TALL_CAPTURE_WIDTH))
            or not self.image_current(image)
        ):
            return None
        generation = self.observation_generation()
        from .ui import fields
        node = "MaaNikki_Asset_AccountUid"
        # This fixed footer crop contains only the UID digits, excluding the
        # Latin label on its left and status/artwork on its right. Diagnostic
        # masking intentionally covers a wider area than recognition.
        x, y, w, h = fields(self.context, node)["roi"]
        y += image.shape[0] - 720
        crop = image[y:y+h, x:x+w]
        if crop.size == 0:
            return None
        # The entire crop is one known text line. Recognition-only OCR avoids
        # detecting separate text blocks in its tiny margins/background.
        crop = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        result = self.recognize(node, {
            "roi": [0, 0, w*3, h*3], "only_rec": True,
            "expected": r"^[0-9\s]+$"}, image=crop)
        if self.observation_generation() != generation:
            return None
        candidates = self.account_uid_candidates(result)
        return next(iter(candidates)) if len(candidates) == 1 else None

    @staticmethod
    def account_uid_candidates(result):
        if not result or not result.hit:
            return set()
        rows = list(getattr(result, "filtered_results", []) or [result.best_result])
        candidates = set()
        for row in rows:
            score = getattr(row, "score", None)
            if isinstance(score, (int, float)) and score < .8:
                continue
            text = re.sub(r"\s+", "", str(getattr(row, "text", "")))
            # The cropped line contains digits only. Reject a mixed result
            # instead of extracting a shorter numeric suffix after a letter.
            match = re.fullmatch(r"[0-9]{6,32}", text)
            if match:
                candidates.add(match[0])
        return candidates

    def verify_account_uid(self):
        """Recheck visible identity before saving; hidden UID keeps only this task's binding."""
        session = active_session()
        generation = (getattr(session, "account_generation", None) if session else self._account_generation)
        pause_generation = (
            getattr(session, "account_pause_generation", None) if session else self._account_pause_generation
        )
        if self._account_mismatch or getattr(session, "account_mismatch", False):
            raise ValueError("游戏 UID 已变化，请重新运行任务")
        # Bind session UID onto fresh sub-task runtimes before comparing OCR reads.
        expected = self._account_uid or (getattr(session, "account_uid", None) if session else None)
        if expected is not None and self._account_uid is None:
            self._account_uid = expected
        # Stop still publishes the interrupted journal for its already-bound
        # owner, without requesting new game captures after cancellation.
        if self.stopped and generation == self._focus_generation:
            return
        from game_view import ALLOWED_FRAME_SIZES
        from tall_window import TALL_CAPTURE_WIDTH, TALL_CAPTURE_HEIGHT
        tall_allowed = (TALL_CAPTURE_WIDTH, TALL_CAPTURE_HEIGHT) in ALLOWED_FRAME_SIZES
        if tall_allowed and generation == self._focus_generation:
            return
        image = self.frame()
        observed = self.read_account_uid(image)
        if observed is not None and self._account_uid is not None and observed != self._account_uid:
            same_focus = generation == self._focus_generation
            if same_focus:
                # Without a foreground focus change the player cannot log out
                # and switch accounts; a conflicting read comes from scene/UI
                # glow bleeding through the translucent footer.
                self.evidence.observe("account_uid", method="same_focus_noise_ignored")
                observed = self._account_uid
            elif (len(observed) == len(self._account_uid)
                    and sum(left != right for left, right in zip(observed, self._account_uid)) == 1):
                self.evidence.observe("account_uid", method="bound_uid_reuse", differing_digits=1)
                observed = self._account_uid
            else:
                for _ in range(2):
                    if not self.pause(.2):
                        break
                    retry_uid = self.read_account_uid(self.capture())
                    if retry_uid == self._account_uid or (
                            retry_uid is not None and len(retry_uid) == len(self._account_uid)
                            and sum(l != r for l, r in zip(retry_uid, self._account_uid)) == 1):
                        observed = self._account_uid
                        break
        if observed is not None and self._account_uid is not None and observed != self._account_uid:
            self._account_mismatch = True
            if session:
                session.account_mismatch = True
            raise ValueError("游戏账号已切换，本次处理记录仍保留在原 UID，请重新运行任务")
        if (
            observed is None
            and tall_allowed
            and image is not None
            and image.shape[:2] == (TALL_CAPTURE_HEIGHT, TALL_CAPTURE_WIDTH)
        ):
            return
        paused_since_bind = (
            not self._seamless_background()
            or pause_generation is None
            or pause_generation != self._pause_generation
        )
        if observed is None and (image is None or generation != self._focus_generation):
            for _ in range(3):
                if self.stopped or not self.pause(.25):
                    break
                image = self.capture()
                observed = self.read_account_uid(image)
                if observed is not None:
                    if self._account_uid is not None and observed != self._account_uid:
                        if (
                            len(observed) == len(self._account_uid)
                            and sum(l != r for l, r in zip(observed, self._account_uid)) == 1
                        ):
                            self.evidence.observe("account_uid", method="bound_uid_reuse", differing_digits=1)
                            observed = self._account_uid
                        else:
                            self._account_mismatch = True
                            if session:
                                session.account_mismatch = True
                            raise ValueError("游戏账号已切换，本次处理记录仍保留在原 UID，请重新运行任务")
                    break
        if observed is None and paused_since_bind and (image is None or generation != self._focus_generation):
            raise ValueError("切回游戏后未能确认 UID，本次账号记录暂未更新")
        if observed is not None:
            if self._account_uid is None:
                self._account_uid = observed
                if session and getattr(session, "account_uid", None) is None:
                    session.account_uid = observed
            self._account_generation = self._focus_generation
            self._account_pause_generation = self._pause_generation
            if session:
                session.account_generation = session.generation
                session.account_pause_generation = session.pause_generation

    def finish(self, entry):
        """Leave a verified page suited to the next submitted task."""
        if self.stopped or self._frame_incomplete or self._account_mismatch:
            return None, False
        from .run_state import next_page
        page = next_page(entry)
        ok = self.ui.calendar() if page == "calendar" else self.main()
        if ok and page == "calendar":
            self.log("任务衔接：已保留奇想日历，下一项可直接继续。", detail=True)
        return page, ok

    @contextmanager
    def input_guard(self):
        """Guard all nested page operations as well as movement; never refocus on loss."""
        from navigation.controller import BackgroundInput, ForegroundInput
        if not self.ensure_frame():
            from navigation.models import NavigationError
            raise NavigationError("未获取到游戏画面，未执行输入。")
        previous = self.navigation_inputs
        inputs = previous or (
            BackgroundInput(self.controller, lambda: self.stopped, bindings=self.game_keys)
            if self.background_mode()
            else ForegroundInput(self.controller, lambda: self.stopped, bindings=self.game_keys)
        )
        self.navigation_inputs = inputs
        try:
            inputs.check()
            yield inputs
        finally:
            self.navigation_inputs = previous
            if previous is None:
                inputs.release()

    def run(self, entry, overrides=None):
        if capabilities(game_backend()).touch_actions_only:
            # A child task runs pipeline nodes whose actions (and any override set earlier in the run) this guard
            # cannot see; not needed on Android yet.
            from host import UnsupportedInput
            raise UnsupportedInput(f"安卓模拟器上暂不运行子任务「{entry}」。")
        if self.stopped:
            return False
        self.invalidate_frame()
        with measure("task.child"):
            result = self.context.clone().run_task(entry, overrides or {})
        return result is not None and result.status.succeeded and not self.stopped

    def setting(self, mode):
        if mode == "fishing":
            return {"ability_plan": parameters(self.context, "MaaNikki_Fishing_AbilityPlan").get("value", 3),
                    "use_rhythms": parameters(self.context, "MaaNikki_Fishing_Rhythms").get("value", False)}
        if mode == "home":
            return {"ability_plan": parameters(self.context, "MaaNikki_Home_DailyAbilityPlan").get("value", 3),
                    "auto_complete": True}
        prefix = f"MaaNikki_{mode.capitalize()}_Daily"
        result = dict(parameters(self.context, prefix + "Settings"))
        # Maa replaces custom_action_param rather than deep-merging it. Keep
        # independently selectable options in separate parameter-only nodes.
        flags = [("Photo", "delete_photo")]
        if mode == "xinghai":
            flags += [("ChatText", "chat_text")]
        else:
            flags += [("AbilityPlan", "ability_plan"), ("Energy", "allow_energy")]
        for suffix, key in flags:
            value = parameters(self.context, prefix + suffix)
            if "value" in value:
                result[key] = value["value"]
        result["auto_complete"] = True
        if mode == "xinghai":
            result.update(bubble_equipped=True, allow_chat=True)
        return result

    def task_selected(self, mode, key):
        if mode != "xinghai":
            return True
        # Retain the original node name so existing crystal choices survive
        # the split into a standalone collector and an on-demand daily card.
        node = ("MaaNikki_Xinghai_DailyForceCrystal" if key == "crystal"
                else "MaaNikki_Xinghai_Selected_" + key)
        return parameters(self.context, node).get("value", True)

    def routes(self, name):
        from navigation.models import load_route
        route = load_route(RESOURCE, name)
        return route.document if route else None

    def navigate(self, name, mode=None, card=None, progress=None, *, meteor_travel=False,
                 crystal_map_open=False, defer_telemetry=False):
        bg = self.background_mode()
        if not bg and not foreground_inputs():
            self.log("路线导航需要前台鼠标和键盘输入，请将两者设置为 Seize。")
            return False
        route = self.routes(name)
        if route is None:
            self.log(f"路线无法读取：{name}。")
            return False
        from navigation.controller import BackgroundInput, ForegroundInput
        from navigation.session import create_navigator
        from navigation.models import NavigationError, NavigationMapMismatchError, NavigationStuckError, maps, parse_route
        from navigation.telemetry import record_route_telemetry, summarize_route_telemetry
        from navigation.vision import Locator
        from navigation.teleport import Teleporter
        inputs = actions = locator = teleporter = model = navigator = None
        nav_succeeded = False
        stage = "map_loading"
        events = [{"type": "initializing", "stage": stage}]
        previous_inputs = self.navigation_inputs
        try:
            model = parse_route(route, name)
            if meteor_travel and route["schema_version"] != 3:
                raise NavigationError("流星移动路线必须使用已验证的坐标路线格式。")
            locator = Locator(maps(RESOURCE)[model.map_id])
            stage = "window_binding"
            inputs = (
                BackgroundInput(self.controller, lambda: self.stopped,
                                lambda: self.hit("MaaNikki_MainDetected"), bindings=self.game_keys)
                if bg else
                ForegroundInput(self.controller, lambda: self.stopped,
                                lambda: self.hit("MaaNikki_MainDetected"), bindings=self.game_keys)
            )
            stage = "focus_game"
            if bg or previous_inputs:
                # Never steal foreground in background mode; parent guard stops cleanly on loss.
                if previous_inputs:
                    previous_inputs.check()
                inputs.check()
            else:
                from .startup import focus_game
                focus_game(self, inputs)
            self.navigation_inputs = inputs
            events.append({"type": "window_ready", "hwnd": inputs.hwnd, "foreground": inputs.foreground()})
            teleporter = Teleporter(self, locator, events.append, inputs)
            if route["schema_version"] == 3:
                from navigation.daily_route import RouteActions, preflight
                if mode is None or card is None:
                    raise NavigationError("此路线需要从相应日常任务执行。")
                stage = "action_validation"
                preflight(RESOURCE, model, card.rule.executor)
                if meteor_travel:
                    if (mode != "xinghai" or card.rule.executor != "meteor" or model.map_id != "starsea"
                            or any(point.action for point in model.points) or not route.get("teleport")):
                        raise NavigationError("流星移动路线配置无效。")
                else:
                    actions = RouteActions(self, RESOURCE, model, mode, card, inputs, events.append)
                    if progress is not None:
                        actions.count = progress
                if card.rule.executor == "bubble" and not self.setting(mode).get("bubble_equipped", False):
                    raise NavigationError("请先装备泡泡漂浮套装，并在星海任务设置中确认。")
                stage = "teleport"
                if actions:
                    actions.teleporter = teleporter
                if actions and card.rule.executor in {"home", "fishing"}:
                    stage = "ability_selection"
                    if not actions.fishing.configure():
                        raise NavigationError(f"{actions.fishing.label}能力配置未完成，本项尚未开始。")
                    stage = "teleport"
                if actions and card.rule.executor in {"plant", "insect"}:
                    from navigation.gingerbread_companion import is_gingerbread_active
                    if is_gingerbread_active(self):
                        actions.enable_gingerbread_proximity(reset_baseline=True)
                if meteor_travel:
                    # Keep the map opened by Go Now; transport handles an arbitrary viewport.
                    teleporter.transport(route["teleport"])
                elif crystal_map_open and actions.executor == "crystal" and model.map_id == "starsea":
                    # Crystal selection leaves a usable map open. Skip the
                    # main-page nearby check and continue selecting its start.
                    teleporter.transport(route["teleport"], reuse_map=True)
                else:
                    teleporter.prepare(model)
                if actions and card.rule.executor in {"plant", "insect"} and not actions.gingerbread_proximity:
                    from navigation.gingerbread_companion import is_gingerbread_active
                    if is_gingerbread_active(self):
                        actions.enable_gingerbread_proximity(reset_baseline=False)
                if actions and actions.gingerbread_proximity and card.rule.executor in {"plant", "insect"}:
                    self.log(
                        "已开启小姜饼人随行，采集与捕虫改为靠近附近自动完成，无需切换能力或精确操作。"
                    )
                stage = "ability_selection"
                if (card.rule.executor == "insect"
                        and not (actions and actions.gingerbread_proximity)
                        and not actions.select_insect()):
                    raise NavigationError("捕虫能力配置未完成，本项尚未开始。")
            crystal_retries = (3 if actions and actions.executor == "crystal"
                               and model.map_id == "starsea" and route.get("teleport") else 0)
            map_mismatch_retries = 2 if route.get("teleport") else 0
            crystal_attempts = 0
            mismatch_attempts = 0
            logged_start = False

            def set_teleport_stage():
                nonlocal stage
                stage = "teleport"

            while True:
                # Each attempt gets fresh calibration, stuck/recovery state and
                # its own route time budget.
                navigator = create_navigator(self, teleporter, actions=actions, event=events.append)
                if crystal_retries:
                    events.append({"type": "crystal_route_attempt", "attempt": crystal_attempts+1,
                                   "max_attempts": crystal_retries+1})
                if not logged_start:
                    logged_start = True
                    self.log(
                        "正在后台沿路线自动寻路（WASD 控向）；最小化窗口后暂停，恢复后自动继续。"
                        if bg else (
                            "正在沿路线前往任务位置（WASD 全向寻路）；切出游戏会暂停，切回后自动继续。"
                            if navigator.wasd_mode
                            else "正在沿路线前往任务位置（鼠标转视角寻路）；切出游戏会暂停，切回后自动继续。"
                        ),
                        detail=True,
                    )
                stage = "route_execution"
                try:
                    navigator.follow(model)
                    break
                except NavigationMapMismatchError as error:
                    if self.stopped or not map_mismatch_retries:
                        raise
                    mismatch_attempts += 1
                    teleporter.retry_after_map_mismatch(
                        route["teleport"],
                        error,
                        retry=mismatch_attempts,
                        max_retries=map_mismatch_retries,
                        on_transport=set_teleport_stage,
                    )
                except NavigationStuckError as error:
                    if self.stopped or not crystal_retries:
                        raise
                    if crystal_attempts >= crystal_retries:
                        raise NavigationStuckError(
                            f"星光结晶路线已重试 {crystal_retries} 次，仍卡住，本轮停止。") from error
                    crystal_attempts += 1
                    events.append({"type": "crystal_route_retry", "retry": crystal_attempts,
                                   "max_retries": crystal_retries, "reason": str(error),
                                   "pose": locator.previous.dict() if locator.previous else None})
                    self.log(f"星光结晶路线卡住，返回起点重试（{crystal_attempts}/{crystal_retries}）。")
                    # Bypass prepare's nearby shortcut: a lower island can have
                    # the same minimap position as the intended route start.
                    inputs.release()
                    inputs.check()
                    stage = "teleport"
                    teleporter.transport(route["teleport"])
            result = actions.complete() if actions else True
            nav_succeeded = bool(result)
            if actions and not result:
                self.log(f"路线动作结束，获得 {actions.count}，目标 {actions.quota}。")
            self.navigation_count = actions.count if actions else 0
            events.append({"type": "execution_result", "success": result,
                           **({"count": self.navigation_count}
                              if actions is None or actions.executor != "crystal" else {})})
            if actions and not result and not self.stopped and model is not None:
                active_route = getattr(navigator, "active_route", None) or model
                summary = summarize_route_telemetry(
                    active_route, events, executor=actions.executor,
                    mode=mode or "daily", success=False, stage=stage)
                self.diagnostic("navigation_action_incomplete",
                                f"路线动作未达标（获得 {actions.count}，目标 {actions.quota}）",
                                details={"route": name, "stage": stage, "route_telemetry": summary,
                                         "events": events[-8:]})
            return result
        except (NavigationError, KeyError, OSError, TypeError, ValueError, RuntimeError, cv2.error) as error:
            if actions:
                self.navigation_count = actions.count
            events.append({"type": "stopped", "stage": stage, "error_type": type(error).__name__, "reason": str(error)})
            if not self.stopped:
                active_route = getattr(navigator, "active_route", None) or model
                summary = (summarize_route_telemetry(
                    active_route, events,
                    executor=actions.executor if actions else ("meteor" if meteor_travel else "navigation"),
                    mode=mode or "daily", success=False, stage=stage)
                    if active_route is not None else None)
                self.diagnostic("navigation_"+stage, str(error),
                                details={"route": name, "stage": stage,
                                         **({"route_telemetry": summary} if summary else {}),
                                         "events": events[-8:]})
            # Save the actual recognition frame, before map closure or task
            # cleanup can replace it. Crops exclude account information.
            selection_view = (stage == 'teleport' and teleporter is not None
                              and teleporter.last_selection_frame is not None)
            map_view = (
                (stage == 'teleport' or isinstance(error, NavigationMapMismatchError))
                and teleporter is not None and teleporter.last_frame is not None
            )
            frame = (
                teleporter.last_selection_frame if selection_view
                else teleporter.last_frame if map_view
                else (locator.last_frame if locator else None)
            )
            if frame is not None and frame.shape[:2] == (720, 1280):
                try:
                    folder = DATA_ROOT / 'logs' / 'navigation'
                    folder.mkdir(parents=True, exist_ok=True)
                    roi = ([830, 105, 440, 600] if selection_view else
                           [240, 180, 590, 365] if map_view else [54, 14, 134, 134])
                    filename = datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'-'+(
                        'map-details' if selection_view else 'bigmap' if map_view else 'minimap')+'.png'
                    from diagnostics import save_image
                    if save_image(folder / filename, frame, roi=roi):
                        events.append({'type': 'failure_frame', 'file': filename, 'roi': roi,
                                       'heading_diagnostics': dict(locator.heading_diagnostics) if locator else {}})
                    if stage == 'route_execution':
                        # Keep terrain and bottom prompts with the shared UID mask.
                        scene_file = filename.replace('-minimap.png', '-scene.png')
                        if save_image(folder / scene_file, frame):
                            events.append({'type': 'failure_scene', 'file': scene_file,
                                           'roi': [0, 0, 1280, 720]})
                except (OSError, ValueError, cv2.error):
                    self.log('导航失败时的地图裁图未能保存。')
            if isinstance(error, NavigationError):
                self.log(f"导航停止：{error}")
            else:
                self.log("导航未能完成，本项已停止；具体原因已记录在导航日志中。")
            return False
        finally:
            self.navigation_inputs = previous_inputs
            if inputs:
                try:
                    inputs.release()
                except (OSError, RuntimeError, ValueError) as error:
                    events.append({"type": "release_failed", "error_type": type(error).__name__, "reason": str(error)})
                    self.log("无法确认导航按键已全部释放，本轮停止，请检查游戏状态。")
                    self.navigation_halted = True
            active_route = getattr(navigator, "active_route", None) or model
            self._pending_route_telemetry = {
                "name": name,
                "active_route": active_route,
                "events": events,
                "executor": actions.executor if actions else ("meteor" if meteor_travel else "navigation"),
                "mode": mode or "daily",
                "success": nav_succeeded,
                "stage": stage,
            }
            if not defer_telemetry:
                self.flush_route_telemetry()

    def flush_route_telemetry(self, *, crystal=None):
        pending = getattr(self, "_pending_route_telemetry", None)
        if not pending:
            return None
        self._pending_route_telemetry = None
        from navigation.telemetry import record_route_telemetry
        active_route = pending["active_route"]
        telemetry = None
        if active_route is not None:
            telemetry = record_route_telemetry(
                DATA_ROOT,
                active_route,
                pending["events"],
                executor=pending["executor"],
                mode=pending["mode"],
                success=pending["success"],
                stage=pending["stage"],
                crystal=crystal,
            )
        folder = DATA_ROOT / "logs" / "navigation"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            write_json(
                folder / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json"),
                {"route": pending["name"], **({"telemetry": telemetry} if telemetry else {}), "events": pending["events"]},
            )
        except (OSError, ValueError):
            self.log("导航日志保存失败，请检查日志目录权限和磁盘空间。")
        return telemetry


PROMPTS = {"music": "更改音乐", "bottle": "漂流瓶|查看", "delivery": "投递",
           "animal": "变身", "chat": "坐下", "bell": "召唤摇铃|摇动星之铃|摇铃"}
INTERACTION_ROI = [265, 97, 897, 534]


class Executors(Runtime):
    def available(self, mode: str, card: Card) -> bool:
        rule = card.rule
        if not rule or not rule.executor or not self.task_selected(mode, rule.key):
            return False
        options = self.setting(mode)
        if not options.get("auto_complete", True):
            return False
        if rule.energy:
            return options.get("allow_energy", True)
        if rule.key == "chat" and not options.get("allow_chat", False):
            return False
        if rule.key == "chat" and not capabilities(game_backend()).text_input:
            return False  # macOS: public chat needs text input, not yet verified there
        if rule.key == "bubble" and not options.get("bubble_equipped", False):
            return False
        if rule.executor == "crystal":
            return any(self.usable_route(self.routes(f"xinghai_crystal_{index}"), "crystal") for index in range(1, 9))
        if rule.executor == "meteor":
            from .meteor import meteor_routes
            try:
                return mode == "xinghai" and bool(meteor_routes(RESOURCE))
            except (ValueError, KeyError, TypeError, OSError):
                return False
        if rule.route:
            route = self.routes(rule.route)
            if route:
                if route.get("schema_version") == 3 and not self.usable_route(route, rule.executor):
                    return False
                if rule.executor in ("plant", "insect", "fight", "bubble"):
                    if route.get("schema_version") == 2:
                        # A coordinate walking route alone must not pretend to
                        # collect, fight or use an ability.
                        return False
                    capacity = route.get("capacity")
                    needed = card.remaining if card.remaining is not None else {"plant": 5, "insect": 3, "fight": 1, "bubble": 1}[rule.executor]
                    return (rule.executor == "bubble" and route.get("schema_version") == 3 or
                            type(capacity) is int and capacity >= needed)
                return True
            prompt = PROMPTS.get(rule.executor)
            return bool(prompt and self.main() and self.text(INTERACTION_ROI, prompt))
        return True

    @staticmethod
    def usable_route(value, executor):
        if not value:
            return False
        if value.get("schema_version") != 3:
            return False
        from navigation.daily_route import preflight
        from navigation.models import NavigationError, parse_route
        try:
            preflight(RESOURCE, parse_route(value), executor)
            return True
        except (NavigationError, KeyError, TypeError):
            return False

    def execute(self, mode: str, card: Card):
        rule = card.rule
        if not rule or not self.task_selected(mode, rule.key):
            return False
        if not self.main() or self.stopped:
            return False
        if rule.executor == "crystal":
            return self.crystals(mode, card)
        if rule.executor == "bell":
            return self.ring_bell()
        if rule.executor == "meteor":
            from .meteor import Meteor
            return Meteor(self, RESOURCE).run(mode, card)
        if rule.executor == "bottle":
            from .starsea import Starsea
            return Starsea(self, RESOURCE).bottles(mode, card)
        if rule.route and (route := self.routes(rule.route)):
            if route.get("schema_version") == 3:
                return self.navigate(rule.route, mode, card)
            if not self.navigate(rule.route):
                self.log(f"{rule.label}的路线起点或途经画面不匹配，停止本项。")
                return False
        elif rule.route and rule.executor not in PROMPTS:
            return False
        if rule.executor in ("plant", "insect", "fight", "bubble"):
            # Their calibrated route includes collection/ability/combat inputs.
            return self.main()
        if rule.executor == "photo":
            result = self.photo(mode)
        elif rule.executor == "like":
            result = self.run("MaaNikki_Xinghai_OpenEscMenu")
        elif rule.executor == "dig":
            result = self.run("MaaNikki_Dig")
        elif rule.executor == "place":
            result = self.place()
        elif rule.executor == "music":
            result = self.interaction("music")
        elif rule.executor == "delivery":
            result = self.interaction("delivery")
        elif rule.executor == "chat":
            result = self.chat(mode)
        elif rule.executor == "animal":
            result = self.animal(card)
        elif rule.executor == "upgrade":
            from collection.daily_upgrade import upgrade_once
            try:
                self.daily_upgrade_result = upgrade_once(self)
            except (OSError, ValueError, KeyError, TypeError, RuntimeError, cv2.error) as error:
                if self.stopped or self._account_mismatch:
                    raise
                self.daily_upgrade_result = {"status": "failed", "reason": str(error)}
                self.log(f"朝夕心愿：升级祝福闪光未完成（{error}）。")
                result = False
            else:
                result = self.daily_upgrade_result["status"] == "upgraded"
        else:
            return False
        return self.main() and result

    def hub(self):
        from .starsea import Starsea
        return Starsea(self, RESOURCE).hub()

    def crystals(self, mode, card):
        from .starsea import Starsea
        return Starsea(self, RESOURCE).crystals(mode, card)

    def ring_bell(self):
        from .starsea import Starsea
        return Starsea(self, RESOURCE).ring()

    def _wait_world_prompt(self, prompt):
        if self.ui.wait_text(prompt, INTERACTION_ROI, attempts=3):
            return True
        adjustments = (
            (("forward", .18),),
            (("backward", .30), ("forward", .08)),
            (("right", .28), ("left", .08)),
            (("left", .52), ("right", .08)),
        )
        for steps in adjustments:
            if self.stopped or not self.ui.page_matches("MaaNikki_MainDetected"):
                return False
            for key_name, seconds in steps:
                if not self.hold(key_name, seconds) or not self.pause(.12):
                    return False
            if not self.pause(.15):
                return False
            if self.ui.wait_text(prompt, INTERACTION_ROI, attempts=2):
                return True
        return False

    def interaction(self, kind):
        if not self._wait_world_prompt(PROMPTS[kind]):
            return False
        scope = (
            self.foreground_task("鼠标绑定交互操作")
            if self.game_keys.get("interact").kind == "mouse" else nullcontext()
        )
        with scope:
            if kind == "music":
                # No dedicated music-page marker is available; submit only once.
                return self.key("interact", 1)
            if kind == "delivery":
                return self.delivery_page() and self.delivery_confirm()
        return False

    def delivery_page(self):
        source = self.ui.feature(text=PROMPTS["delivery"], roi=INTERACTION_ROI)
        destination = self.ui.feature(text="^确认投递$", roi=self.ui.roi("AreaDialog"))
        return self.ui.enter_page(lambda: self.key("interact", 0), destination, source=source,
                                  recover=lambda: self.main() and self.ui.wait_page(source))

    def delivery_confirm(self):
        roi = self.ui.roi("AreaDialog")
        destination = self.ui.feature(text="^确认$", roi=roi)
        return (self.ui.enter_page(lambda: self.ui.find(roi=roi, text="确认投递", exact=True, scroll=False),
                    destination, source=self.ui.feature(text="^确认投递$", roi=roi),
                    recover=self.delivery_page)
                and self.ui.find(roi=roi, text="确认", exact=True, scroll=False))

    def photo_open(self):
        return self.ui.enter_page(lambda: self.key("photo", 0), "MaaNikki_Daily_PhotoReady",
                                  source="MaaNikki_MainDetected", recover=self.main)

    def photo_shutter(self):
        if not self.key("shutter", .8):
            return False
        if self.wait_hit("MaaNikki_Daily_PhotoTaken", 10):
            return True
        if not self.stopped:
            self.diagnostic("photo_shutter", "未能确认照片已拍摄")
        self.log("未能确认照片已拍摄，请检查相机界面和快门键设置。")
        return False

    def photo(self, mode):
        if not self.photo_open() or not self.photo_shutter():
            return False
        # Only this newly produced photo can be deleted, never an album item.
        if self.setting(mode).get("delete_photo", False):
            return self.click_template("MaaNikki_Daily_PhotoDelete") and self.click_template("MaaNikki_Daily_PhotoDeleteConfirm")
        return True

    def chat(self, mode):
        if not capabilities(game_backend()).text_input:
            # Before sitting down or opening the channel: nothing is committed.
            self.log("聚会聊天需要文字输入，Mac 版尚未验证，已跳过。")
            return False

        def sit_on_couch():
            for _ in range(2):
                if not self.main() or not self._wait_world_prompt(PROMPTS["chat"]):
                    return False
                if not self.key("interact", 2):
                    return False
                if self.text([1050, 120, 220, 500], r"牵手|添加好友"):
                    self.escape(.5)
                    if not self.hold("forward", .25) or not self.pause(.2):
                        return False
                    continue
                if not self.text(INTERACTION_ROI, PROMPTS["chat"]):
                    return True
            return False

        mouse_interact = self.game_keys.get("interact").kind == "mouse"
        with (self.foreground_task("鼠标绑定坐下交互") if mouse_interact else nullcontext()):
            # Gathering chat only appears while seated; never open chat standing.
            if not sit_on_couch():
                return False
        if not self.ui.enter_page(lambda: self.key("chat", 0), "MaaNikki_Daily_GroupChat",
                                  source="MaaNikki_MainDetected", recover=sit_on_couch):
            return False
        # An unread message opens its own conversation first while the party
        # channel entry stays visible, so the entry must be clicked. Wait for
        # the panel to finish sliding in so the click lands on the entry.
        def party_ready():
            return self.ui.wait_page("MaaNikki_Daily_GroupChat", stable=True)
        if not (party_ready() and self.click_template("MaaNikki_Daily_GroupChat", attempts=1)
                and party_ready()):
            self.log("未能切换到聚会频道，本次不发言。")
            self.main()
            return False
        raw_chat = self.setting(mode).get("chat_text")
        content = (str(raw_chat).strip() if raw_chat is not None else "")[:40] or "1"
        # Selecting the channel removes editor focus. Refocus inside the text
        # field, clear of the emoji and Send buttons, in the 1280x720 frame.
        if (not content or not self.action("Click", target=[500, 680])
                or not self.pause(.3) or not self.input_text(content)):
            return False
        with (self.foreground_task("鼠标绑定起身交互") if mouse_interact else nullcontext()):
            # Chat opening is rebindable; the text editor's Send is always Enter.
            return self.key(13, .5) and self.main() and self.key("interact", .5)

    def animal(self, card, times=None):
        if times is None:
            times = card.remaining if card.remaining is not None else (3 if card.rule.key == "animal_three" else 1)
        if type(times) is not int or not 1 <= times <= 3:
            return False
        mouse_interact = self.game_keys.get("interact").kind == "mouse"
        with (self.foreground_task("鼠标绑定动物互动") if mouse_interact else nullcontext()):
            for _ in range(times):
                if not self.ui.wait_text("变身", INTERACTION_ROI, attempts=10) or not self.key("interact", 2):
                    return False
        roi = self.ui.roi("AreaDialog")
        return (self.key("exit", 0) and self.ui.wait_page(text="^确认$", roi=roi)
                and self.ui.find(roi=roi, text="确认", exact=True, scroll=False))

    def select_item(self):
        def item_browser_ready():
            # The category icon is also present while configuring quick slots.
            # It cannot prove that Finish Settings has actually been clicked.
            return (self.hit("MaaNikki_Daily_ItemCategory")
                    and not self.hit("MaaNikki_Daily_ItemFinish"))

        def open_wheel():
            return self.main() and self.ui.enter_page(lambda: self.hold("item", 3),
                "MaaNikki_Daily_ItemSetting", source="MaaNikki_MainDetected", recover=self.main)
        def open_settings():
            return open_wheel() and self.ui.enter_page(lambda: self.click_template(
                "MaaNikki_Daily_ItemSetting", attempts=1, wait_seconds=0), "MaaNikki_Daily_ItemFinish",
                source="MaaNikki_Daily_ItemSetting", recover=open_wheel)
        if not (open_settings() and self.ui.enter_page(lambda: self.click_template(
                    "MaaNikki_Daily_ItemFinish", attempts=1, wait_seconds=0), item_browser_ready,
                    source="MaaNikki_Daily_ItemFinish", recover=open_settings)
                and self.click_template("MaaNikki_Daily_ItemCategory")
                and self.pause(.5) and self.action("Click", target=self.ui.roi("AreaItemFirstItem"))
                and self.pause(.5)):
            return False
        # Large 3D ornaments can take over a second to load their preview and
        # close the item browser. Because MouseLeft is also the default Place
        # binding in placement mode, wait for that transition before concluding
        # that the first click merely recalled an already deployed ornament.
        deadline = time.monotonic()+2.5
        recalled = False
        while not self.stopped and time.monotonic() < deadline:
            with self.observe(fresh=True):
                if (self.placement_ready()
                        or self.hit("MaaNikki_Daily_LanternConfirm")
                        or not item_browser_ready()
                        or not self.hit("MaaNikki_Daily_ItemSetting")):
                    recalled = False
                    break
                recalled = True
            if not self.pause(.25):
                return False
        if recalled:
            self.log("摆饰选择面板仍打开，可能已收回原有摆饰，再选择一次进入放置。")
            return self.action("Click", target=self.ui.roi("AreaItemFirstItem")) and self.pause(.5)
        return True

    def placement_ready(self):
        # The category tab and minimap can remain visible in placement mode.
        # Require the actual placement control instead of their disappearance.
        return bool(self.text([0, 500, 1210, 200], r"放置|摆放"))

    def _try_place_angles(self):
        from navigation.controller import relative_camera

        if not relative_camera(self.controller, 0, -133) or not self.pause(.3):
            return "error"
        recover_before = bool(self.text([0, 500, 1210, 200], r"收回|回收"))
        for _ in range(8):
            if not self.key("place", .3):
                return "error"
            deadline = time.monotonic() + 4
            confirmations = 0
            rejected = False
            while not self.stopped and time.monotonic() < deadline:
                frame = self.capture()
                if frame is None:
                    return "error"
                if self.hit("MaaNikki_Daily_CantPlace", image=frame):
                    rejected = True
                    break
                toast = self.text([250, 100, 780, 420], r"放置成功|已放置|不可放置|无法放置", image=frame)
                if re.search(r"不可放置|无法放置", toast):
                    rejected = True
                    break
                success = bool(re.search(r"放置成功|已放置", toast))
                controls = "" if success else self.text([0, 500, 1210, 200], r"放置|摆放|收回|回收", image=frame)
                preview = bool(re.search(r"放置|摆放", controls))
                recover_ready = bool(re.search(r"收回|回收", controls))
                returned = self.hit("MaaNikki_MainDetected", image=frame)
                confirmed = success or returned and not preview or recover_ready and not recover_before
                confirmations = confirmations + 1 if confirmed else 0
                if confirmations >= 2:
                    self.log("已确认摆饰放置完成，稍后核实任务积分。", detail=True)
                    return "placed" if self.main() else "error"
                if not self.pause(.3):
                    return "error"
            # Retry only after an explicit cannot-place response. An ambiguous
            # submitted placement must not create another object.
            if not rejected:
                self.log("摆饰停止：点击后未能确认放置结果。")
                self.save_placement_failure("placement_unconfirmed")
                self.main()
                return "error"
            if not relative_camera(self.controller, -133, 0) or not self.pause(.3):
                return "error"
            deadline = time.monotonic() + 3
            while not self.stopped and self.hit("MaaNikki_Daily_CantPlace"):
                if time.monotonic() >= deadline or not self.pause(.3):
                    self.log("无法放置提示未消失，本项停止，避免重复提交。")
                    self.main()
                    return "error"
        return "cannot_place"

    def place(self):
        # Retry once after shifting to a fresh spot if all orientations are blocked
        # (for instance by a nearby prop in Starsea co-op).
        for spot in range(2):
            # Selecting the item / confirming a lantern can activate placement
            # immediately. Do not move away from UI controls after these inputs.
            with self.ui.preserve_cursor():
                if (not self.background_mode() and not foreground_inputs()) or not self.select_item():
                    self.log("摆饰停止：未能选择摆饰。")
                    return False
                lantern = self.hit("MaaNikki_Daily_LanternConfirm")
                if lantern:
                    if (not self.click_template("MaaNikki_Daily_LanternConfirm")
                            or not self.ui.find(roi=self.ui.roi("AreaDialog"), text="确认", exact=True, scroll=False)):
                        return False
                if not self.ui.wait_page(self.placement_ready, seconds=20):
                    self.log("摆饰停止：选中物品后未出现放置操作提示。")
                    self.save_placement_failure("placement_not_ready")
                    self.main()
                    return False
            if not foreground_inputs():
                self.log("摆饰调整视角需要前台鼠标和键盘输入，请设置为 Seize。")
                self.main()
                return False
            with self.foreground_task("放置摆饰（需控制视角与鼠标放置）"):
                outcome = self._try_place_angles()
                if outcome == "placed":
                    return True
                if outcome != "cannot_place":
                    return False
                if spot == 0:
                    self.key("recover", .3)
                    if not self.pause(.5) or not self.main() or not self.hold("forward", 1.4):
                        return False
                    self.log("当前位置摆饰受阻，微调站位后重试放置。", detail=True)
                    continue
                self.save_placement_failure("cannot_place")
                self.key("recover", .3)
        self.log("当前朝向均无法放置摆饰，本项停止。")
        self.main()
        return False

    def save_placement_failure(self, stage):
        self.diagnostic("placement", stage)

    def energy(self, card, preferred, overrides, *, cache=None):
        import re
        from account_state import AccountState
        from collection.double_rewards import (
            JIHUA_LEVEL_IDS,
            load_realm_policy,
            material_mode_uses_default,
            read_stage_double_quota,
            run_shared_bless_collection,
        )
        from collection.material_pursuit import (
            goal_missing_baseline,
            load_catalogs,
            pick_realm_material_deficit,
            record_accrual,
            record_material_history,
        )
        from collection.realm_goals import GOAL_LABELS
        from .gameplay import Gameplay
        from .ui import expected_text, fields

        if card.rule.key == "energy":
            self.log("累计活跃能量条件不在朝夕中额外增加挑战次数。")
            return False
        kind = card.rule.key
        clone = self.context.clone()
        if overrides and not clone.override_pipeline(overrides):
            self.log("幻境设置未能应用，本次不消耗活跃能量。")
            return False
        # Supplement a specific realm card with its default minimum, never Max.
        child = Executors(clone)
        game = Gameplay(child)
        policy = load_realm_policy(child)
        account = AccountState.for_runtime(DATA_ROOT, child)
        state = cache if cache is not None else {}

        try:
            if kind == "bless":
                if policy["bless_mode"] == "glow_pursuit":
                    res = run_shared_bless_collection(
                        child,
                        account,
                        policy,
                        max_runs=1,
                        full_workflow=False,
                        organize_if_missing=False,
                        farm_only_override=True,
                        skip_prefix_scan=True,
                        allow_always_organize=False,
                        run_mode="zhaoxi_bless",
                    )
                    status = res.get("status")
                    if status == "spent":
                        child.ui.calendar()
                        return True
                    if status == "energy_exhausted":
                        game.exhausted(False)
                        child.ui.calendar()
                        return False
                    if status == "warehouse_full":
                        child.ui.calendar()
                        return False
                    if status == "complete":
                        child.log("朝夕心愿补分 · 祝福闪光：所选范围五星颜色已收齐，改刷默认「祝福闪光关卡」。")
                    elif res.get("reason") == "no_organization":
                        child.log("朝夕心愿补分 · 祝福闪光：尚未建立祝福闪光仓库记录，改刷默认「祝福闪光关卡」（不中断全仓扫描）。")
                    elif res.get("reason") == "recovery_pending":
                        child.log("朝夕心愿补分 · 祝福闪光：存在待核对仓库恢复状态，改刷默认「祝福闪光关卡」（不中断全仓扫描）。")
                    else:
                        child.log("朝夕心愿补分 · 祝福闪光：未找到可用的缺色关卡，改刷默认「祝福闪光关卡」。")
                else:
                    child.log("朝夕心愿补分 · 祝福闪光（使用默认设置）：挑战默认「祝福闪光关卡」。", detail=True)
                return game.realm("bless", maximize=False, return_page="calendar")

            if kind in ("jihua", "monster"):
                use_default, auto_fallback = material_mode_uses_default(policy, kind)
                crafting, scoring = load_catalogs()
                inv = state.get("inventory")
                synced = bool(state.get("wardrobe_synced"))
                picked = None
                missing_baseline = False
                if not use_default:
                    role_now = account.load()
                    ready_goals = [
                        g for g in policy["queue_goals"]
                        if goal_missing_baseline(g, role_now, crafting, scoring, realm=kind, allow_tab2_init=False) is None
                    ]
                    if not ready_goals:
                        missing_baseline = True
                    else:
                        picked, inv, synced, _ = pick_realm_material_deficit(
                            child,
                            account,
                            kind,
                            ready_goals,
                            inventory=inv,
                            multiplier=1,
                            wardrobe_synced=True,
                            crafting=crafting,
                            scoring=scoring,
                            allow_scan=False,
                        )
                        state["inventory"] = inv
                        state["wardrobe_synced"] = synced

                mid = None
                meta = None
                level_name = None
                mat_defs = crafting.get("materials") or {}
                if picked:
                    goal, mid, meta, deficit = picked
                    level_name = str(meta["level"])
                    if kind == "jihua":
                        if not clone.override_pipeline({
                            "MaaNikki_Jihua_Target": {"expected": level_name},
                            "MaaNikki_Jihua_TargetRetry": {"expected": level_name},
                        }):
                            raise RuntimeError("素材激化目标设置未能应用")
                        child.log(
                            f"朝夕心愿补分 · 素材激化（{GOAL_LABELS[goal]}）：{meta['name']} 还差 {deficit}，挑战「{level_name}」1 次。"
                        )
                    else:
                        if not clone.override_pipeline({
                            "MaaNikki_Monster_Level": {"expected": re.escape(level_name)},
                        }):
                            raise RuntimeError("魔物试炼关卡设置未能应用")
                        child.log(
                            f"朝夕心愿补分 · 魔物试炼（{GOAL_LABELS[goal]}）：{meta['name']} 还差 {deficit}，挑战「{level_name}」1 次。"
                        )
                else:
                    if auto_fallback:
                        if kind == "jihua":
                            child.log("朝夕心愿补分 · 素材激化：未开启材料计划，自动回退默认「素材激化奖励」。")
                        else:
                            child.log("朝夕心愿补分 · 魔物试炼：未开启材料计划，自动回退默认「魔物试炼关卡」。")
                    elif missing_baseline:
                        if kind == "jihua":
                            child.log("朝夕心愿补分 · 素材激化：尚未建立本地衣柜或背包记录，改用默认「素材激化奖励」（不中断扫描）。")
                        else:
                            child.log("朝夕心愿补分 · 魔物试炼：尚未建立本地衣柜或背包记录，改用默认「魔物试炼关卡」（不中断扫描）。")
                    elif not use_default:
                        if kind == "jihua":
                            child.log("朝夕心愿补分 · 素材激化：所选焕新／制衣目标材料已备齐，改刷默认「素材激化奖励」。")
                        else:
                            child.log("朝夕心愿补分 · 魔物试炼：所选焕新／制衣目标试炼素材已备齐，改刷默认「魔物试炼关卡」。")
                    if kind == "jihua":
                        level_name = expected_text((fields(clone, "MaaNikki_Jihua_Target") or {}).get("expected"), "闪亮泡泡")
                        mid = JIHUA_LEVEL_IDS.get(level_name)
                        meta = mat_defs.get(mid or "") if mid else None
                    else:
                        level_name = expected_text((fields(clone, "MaaNikki_Monster_Level") or {}).get("expected"), "")
                        matches = [
                            (k, m) for k, m in mat_defs.items()
                            if m.get("realm") == "monster" and m.get("level") == level_name
                        ]
                        if len(matches) == 1:
                            mid, meta = matches[0]

                double_rem = None
                entered = False
                if kind == "jihua":
                    if not child.ui.realm("jihua"):
                        return False
                    entered = True
                    double_rem, _, stage_energy = read_stage_double_quota(child, "jihua")
                    if stage_energy is not None and stage_energy < game.MIN_ENERGY["jihua"]:
                        game.exhausted(False, stage_energy)
                        child.ui.calendar()
                        return False

                ok = game.realm(kind, maximize=False, entered=entered, return_page="calendar")
                if entered and not child.stopped and not child.ui.calendar():
                    child.log("未能返回后续步骤需要的页面，本项停止。")
                    ok = False
                if ok and mid:
                    meta = meta or mat_defs.get(mid) or {}
                    base_drop = int(meta.get("drop") or 0)
                    if base_drop > 0:
                        mult = 2 if (kind == "jihua" and double_rem and double_rem >= 10) else 1
                        gained = base_drop * mult
                        record_accrual(account, mid, gained)
                        if isinstance(state.get("inventory"), dict):
                            state["inventory"][mid] = int(state["inventory"].get(mid, 0)) + gained
                        record_material_history(account, crafting, scoring)
                        child.log(
                            f"朝夕心愿补分 · {'素材激化' if kind == 'jihua' else '魔物试炼'}：获得 {meta.get('name', level_name or mid)} +{gained}。"
                        )
                return ok

            return game.realm(kind, maximize=False, return_page="calendar")
        finally:
            self.navigation_halted |= child.navigation_halted
            exhausted = bool(game.energy_exhausted or game.jihua_exhausted)
            self.last_energy_exhausted = exhausted
            self.energy_exhausted = getattr(self, "energy_exhausted", False) or exhausted

    def set_amount(self, kind, minimum_energy, *, desired_count=None, allow_partial_cap=False):
        self._last_jihua_capped = False
        self._last_jihua_staged_energy = 0
        if kind != "jihua":
            def read_quick_count():
                res = self.recognize("MaaNikki_Daily_QuickCount")
                raw_frac = getattr(res.best_result, "text", "") if res and res.hit else ""
                m_frac = re.search(r"(\d+)\s*[/／]\s*(\d+)", raw_frac)
                if m_frac:
                    cur, cap = int(m_frac.group(1)), int(m_frac.group(2))
                    if 1 <= cur <= cap <= 99:
                        return cur, cap
                summary = self.text([470, 396, 340, 38])
                m_sum = re.search(r"领取奖励\s*(\d+)\s*次", summary)
                if m_sum and 1 <= int(m_sum.group(1)) <= 99:
                    return int(m_sum.group(1)), None
                return None, None

            current, max_count = read_quick_count()
            if current is None:
                self.diagnostic("realm_amount", "无法读取快速挑战次数", details={"kind": kind})
                self.log("无法读取挑战数量，请补充数量弹窗截图；本次未确认消耗。")
                return False
            desired = int(desired_count) if desired_count is not None else 1
            if desired_count is None and minimum_energy:
                text = self.text([400, 215, 480, 225])
                match = re.search(r"(?:消耗|投入|注入)\D{0,8}(\d+)\s*(?:点|活跃能量)", text)
                if not match or int(match.group(1)) <= 0 or int(match.group(1)) % current:
                    self.diagnostic("realm_amount", "无法读取本次活跃能量消耗", details={"kind": kind, "text": text})
                    self.log("无法读取本次活跃能量消耗，不自动调整挑战次数。")
                    return False
                desired = math.ceil(minimum_energy / (int(match.group(1)) // current))
            if max_count is not None and desired > max_count:
                desired = max_count
            if current != desired:
                if max_count is not None and desired == max_count:
                    prefix = {"bless": "Bless", "monster": "Monster", "weekly": "Weekly"}.get(kind)
                    clicked = (
                        self.click_template(f"MaaNikki_{prefix}_Max", wait_seconds=0.25)
                        if prefix and self.context.get_node_data(f"MaaNikki_{prefix}_Max")
                        else (self.action("Click", target=[733, 338, 27, 27]) and self.pause(0.25))
                    )
                    if not clicked:
                        return False
                else:
                    plus_box = [698, 338, 27, 27]
                    if current < desired:
                        # Try the + step button immediately left of Max ([733, 338, 27, 27]),
                        # falling back to proportional slider track selection if unchanged.
                        if not (self.action("Click", target=plus_box) and self.pause(0.2)):
                            return False
                        stepped, new_max = read_quick_count()
                        if new_max is not None:
                            max_count = new_max
                        if stepped == current + 1:
                            current = stepped
                            while current < desired:
                                if not (self.action("Click", target=plus_box) and self.pause(0.2)):
                                    return False
                                nxt, _ = read_quick_count()
                                if nxt is None or nxt <= current:
                                    break
                                current = nxt
                        elif max_count is not None and max_count > 1:
                            track_x = round(562 + (desired - 1) / (max_count - 1) * (718 - 562))
                            if not (self.action("Click", target=[track_x, 351]) and self.pause(0.25)):
                                return False
                    elif max_count is not None and max_count > 1:
                        # When opening count already exceeds desired, jump along the slider track
                        # and fine-tune upward if rounding landed short of desired.
                        track_x = round(562 + (desired - 1) / (max_count - 1) * (718 - 562))
                        if not (self.action("Click", target=[track_x, 351]) and self.pause(0.25)):
                            return False
                        slid, _ = read_quick_count()
                        while slid is not None and slid < desired:
                            if not (self.action("Click", target=plus_box) and self.pause(0.2)):
                                return False
                            nxt, _ = read_quick_count()
                            if nxt is None or nxt <= slid:
                                break
                            slid = nxt
                adjusted_cur, _ = read_quick_count()
                if adjusted_cur != desired:
                    self.diagnostic(
                        "realm_amount",
                        "快速挑战数量未能设置为目标值",
                        details={"kind": kind, "desired": desired, "actual": adjusted_cur, "max": max_count},
                    )
                    self.log("挑战数量未能设置为要求值，取消本项。")
                    return False
            self.log(f"已确认本次挑战数量：{desired} 次。")
            return True

        count_node = "MaaNikki_Daily_JihuaCount"
        data = self.context.get_node_data(count_node) or {}
        recognition = data.get("recognition")
        roi = recognition.get("param", {}).get("roi") if isinstance(recognition, dict) else data.get("roi")
        if not roi:
            return False

        is_kg_unit = False

        def _parse_jihua_units(raw_str):
            nonlocal is_kg_unit
            m = re.fullmatch(r"\s*(\d+)(?:\.0+)?\s*([kK][gG])?\s*", raw_str or "")
            if not m:
                return None
            val = int(m.group(1))
            if not (1 <= val <= 999):
                return None
            if m.group(2) or "." in (raw_str or ""):
                is_kg_unit = True
            return val

        def read_jihua_count():
            res = self.recognize(count_node)
            raw_text = getattr(res.best_result, "text", "") if res and res.hit else ""
            val = _parse_jihua_units(raw_text)
            if val is not None:
                return val
            frame = self.frame()
            if frame is not None and len(roi) == 4:
                rx, ry, rw, rh = map(int, roi)
                crop = frame[max(0, ry):min(frame.shape[0], ry + rh), max(0, rx):min(frame.shape[1], rx + rw)]
                if crop.size > 0:
                    up = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
                    padded = cv2.copyMakeBorder(up, 12, 12, 12, 12, cv2.BORDER_REPLICATE)
                    ph, pw = padded.shape[:2]
                    for only_rec in (True, False):
                        res_up = self.recognize("MaaNikki_Daily_OCR", {
                            "roi": [0, 0, pw, ph],
                            "only_rec": only_rec,
                            "expected": r"^\s*\d+(?:\.0+)?\s*(?:[kK][gG])?\s*$",
                            "threshold": 0.45,
                        }, image=padded)
                        txt_up = getattr(res_up.best_result, "text", "") if res_up and res_up.hit else ""
                        val = _parse_jihua_units(txt_up)
                        if val is not None:
                            return val
            return None

        def read_jihua_energy():
            # Dedicated single-row ROI below "预计获得 ... 100" so gain digits never shadow cost digits.
            row_text = self.text([485, 408, 320, 36])
            m_row = re.search(r"(?:消耗|投入|注入)\D{0,16}(\d+)", row_text)
            if m_row and int(m_row.group(1)) > 0:
                return int(m_row.group(1)), row_text
            if "消耗" in row_text:
                frame = self.frame()
                if frame is not None:
                    crop = frame[408:444, 640:805]
                    if crop.size > 0:
                        up = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
                        padded = cv2.copyMakeBorder(up, 12, 12, 12, 12, cv2.BORDER_REPLICATE)
                        ph, pw = padded.shape[:2]
                        res_cost = self.recognize("MaaNikki_Daily_OCR", {
                            "roi": [0, 0, pw, ph],
                            "expected": r"^\s*\d+\s*$",
                            "threshold": 0.45,
                        }, image=padded)
                        txt_cost = getattr(res_cost.best_result, "text", "") if res_cost and res_cost.hit else ""
                        m_num = re.search(r"\d+", txt_cost)
                        if m_num and int(m_num.group(0)) > 0:
                            return int(m_num.group(0)), f"{row_text} {txt_cost}".strip()
            wide_text = self.text([400, 215, 480, 240])
            m_wide = re.search(r"(?:消耗|投入|注入)\D{0,8}(\d+)\s*(?:点|活跃能量)", wide_text)
            if not m_wide and "预计获得" not in wide_text:
                m_wide = re.search(r"(?:消耗|投入|注入)\D{0,8}(\d+)", wide_text)
            if m_wide and int(m_wide.group(1)) > 0:
                return int(m_wide.group(1)), wide_text
            return None, (row_text or wide_text)

        current = read_jihua_count()
        if current is None:
            self.diagnostic("realm_amount", "无法读取激化投入数量", details={"kind": kind, "roi": list(roi)})
            self.log("无法读取挑战数量，请补充数量弹窗截图；本次未确认消耗。")
            return False
        desired = int(desired_count) if desired_count is not None else 1
        cost = None
        if desired_count is None and minimum_energy:
            cost, cost_text = read_jihua_energy()
            if cost is None or cost <= 0:
                self.diagnostic("realm_amount", "无法读取激化活跃能量消耗", details={"kind": kind, "text": cost_text})
                self.log("无法读取本次活跃能量消耗，不自动调整挑战次数。")
                return False
            desired = (
                math.ceil(minimum_energy / (cost // current))
                if cost % current == 0
                else math.ceil(minimum_energy * current / cost)
            )
        desired = max(1, min(999, desired))

        unit_suffix = ".0kg" if is_kg_unit else " 个"
        if current != desired:
            minus_box = [568, 301, 22, 22]
            plus_box = [697, 301, 22, 22]
            input_box = list(roi)

            def step_adjust(cur_val, target_val, max_passes=2):
                val = cur_val
                for _ in range(max_passes):
                    diff = target_val - val
                    if diff == 0:
                        return val
                    btn = plus_box if diff > 0 else minus_box
                    steps = min(abs(diff), 45)
                    for _click in range(steps):
                        if not (self.action("Click", target=btn) and self.pause(0.16)):
                            return None
                    nxt = read_jihua_count()
                    if nxt is None or nxt == val:
                        return nxt
                    val = nxt
                    if abs(target_val - val) > (45 if is_kg_unit else 8):
                        break
                return val

            adjusted = None
            if abs(desired - current) <= (45 if is_kg_unit else 8):
                adjusted = step_adjust(current, desired)
            else:
                if not capabilities(game_backend()).text_input:
                    from host import UnsupportedInput
                    # Before clicking the field or Ctrl+A: a plain failure here would let the realm queue spend the
                    # remaining energy on the default realm.
                    raise UnsupportedInput(f"Mac 版暂不支持输入数量（需要从 {current} 改为 {desired}）")
                if not self.action("Click", target=input_box):
                    return False
                active = self._active_inputs()
                if self._use_window_input(active):
                    if not self.action("ClickKey", key=35):
                        return False
                    for _ in range(max(4, len(str(current)) + 2)):
                        if not self.action("ClickKey", key=8):
                            return False
                    for _ in range(2):
                        if not self.action("ClickKey", key=46):
                            return False
                else:
                    if not self.action("KeyDown", key=17):
                        return False
                    try:
                        if not self.key(65, 0.1):
                            return False
                    finally:
                        self.release_key(17)
                if not self.input_text(str(desired)):
                    return False
                self.action("ClickKey", key=13)
                if not self.pause(0.25):
                    return False
                adjusted = read_jihua_count()
                if adjusted is not None and adjusted != desired:
                    if abs(desired - adjusted) <= 12:
                        adjusted = step_adjust(adjusted, desired)
                    elif adjusted == current and abs(desired - current) <= 45:
                        adjusted = step_adjust(current, desired)

            capped_at = None
            if adjusted is not None and adjusted < desired:
                if self.action("Click", target=plus_box) and self.pause(0.18):
                    probe = read_jihua_count()
                    if probe == adjusted:
                        capped_at = adjusted
            if adjusted != desired:
                if allow_partial_cap and capped_at is not None and 1 <= capped_at < desired:
                    self._last_jihua_capped = True
                    if cost is not None and current > 0:
                        self._last_jihua_staged_energy = max(1, round(capped_at * cost / current))
                    self.log(f"当前所选激化材料已达持有上限，本次先投入 {capped_at}{unit_suffix}。")
                    return True
                self.diagnostic(
                    "realm_amount",
                    "激化投入数量达到材料上限" if capped_at is not None else "激化数量未能设置为目标值",
                    details={"kind": kind, "desired": desired, "actual": adjusted, "capped_at": capped_at},
                )
                self.log(
                    f"当前所选激化材料最多仅可投入 {capped_at}{unit_suffix}（不足所需 {desired}{unit_suffix}），取消本项。"
                    if capped_at is not None
                    else "挑战数量未能设置为要求值，取消本项。"
                )
                return False
        if cost is not None and current > 0:
            self._last_jihua_staged_energy = max(1, round(desired * cost / current))
        self.log(f"已确认本次激化投入数量：{desired}{unit_suffix}。")
        return True
