"""The Android emulator agent: everything an Android run executes in the agent process.

agent/main.py hands the process to ``android.agent_main`` before importing anything else when the submitted
controller is an Adb controller (agent/android_dispatch.py). From then on only this package and the upstream
modules it explicitly allows (scripts/test_android_isolation.py) are loaded; no desktop task, input, window or
overlay module is.

docs/android-on-upstream-design.md describes the design; docs/android-support-plan.md is the working record.
"""
from __future__ import annotations

from android.screen_size import FRAME_SIZE

# Moved from the old stack's agent/host/android/__init__.py (lines 19-64; its CAPABILITIES and the task list are not
# needed here, docs/android-on-upstream-design.md 3.1 and 3.3).

# Runtime.action types an Android run may dispatch (exact spelling) and the only fields each may carry; anything
# else (offsets, hover-only swipes, contacts, pressure) would change what reaches the device after the checks.
DISPATCHABLE_ACTIONS = {"Click": frozenset({"target"}), "Swipe": frozenset({"begin", "end", "duration", "end_hold"})}


def touch_point(target):
    """The integer pixel a tap on ``target`` uses: the point itself, or the middle pixel of a rectangle (always
    inside it, also for a one-pixel rectangle on the frame's edge)."""
    if len(target) == 2:
        return [target[0], target[1]]
    x, y, w, h = target
    return [x + (w - 1) // 2, y + (h - 1) // 2]


def check_touch_fields(action, fields) -> None:
    """Raise UnsupportedInput unless ``action`` is a tap or swipe with only its own fields, inside the frame."""
    from android.target import UnsupportedInput
    allowed = DISPATCHABLE_ACTIONS.get(action)
    if allowed is None:
        raise UnsupportedInput(f"安卓模拟器上不能发送「{action}」，这一步暂不支持。")
    extra = set(fields) - allowed
    if extra:
        raise UnsupportedInput(f"安卓模拟器上的「{action}」不支持参数 {sorted(extra)}，这一步暂不支持。")
    width, height = FRAME_SIZE
    for name in ("target", "begin", "end"):
        if name not in fields:
            continue
        value = fields[name]
        if (not isinstance(value, (list, tuple)) or len(value) not in (2, 4)
                or any(type(v) is not int for v in value)):
            raise UnsupportedInput(f"安卓模拟器上的点击位置 {name}={value!r} 无效。")
        x, y = value[0], value[1]
        if len(value) == 4:
            w, h = value[2], value[3]
            inside = w > 0 and h > 0 and 0 <= x and x + w <= width and 0 <= y and y + h <= height
        else:
            inside = 0 <= x < width and 0 <= y < height
        if not inside:
            raise UnsupportedInput(f"安卓模拟器上的点击位置 {name}={list(value)} 超出画面。")
    if action == "Click" and "target" not in fields:
        raise UnsupportedInput("安卓模拟器上的点击需要明确的位置。")
    if action == "Swipe":
        duration = fields.get("duration", 200)
        if "begin" not in fields or "end" not in fields or type(duration) is not int or not 0 < duration <= 5000:
            raise UnsupportedInput("安卓模拟器上的滑动需要起点、终点和 1–5000 毫秒的时长。")
        hold = fields.get("end_hold", 0)  # still at the end before the lift (the map's drags: teleport.DRAG_HOLD_MS)
        if type(hold) is not int or not 0 <= hold <= 1000:
            raise UnsupportedInput("安卓模拟器上的滑动在终点停留的时间要在 0–1000 毫秒之间。")
