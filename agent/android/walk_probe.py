"""Dev-only Android entry MaaNikki_AndroidWalkProbe: walk to one nearby point with android.move on the agent's
Runtime, so a supervised device session exercises the real Runtime.gesture path (reservation, touch marker, intent
log, device-confirmed lift) end to end. Never a user task:

- its pipeline node exists only in resource_android/pipeline/android_walk_probe.json (the Windows package ships
  neither that directory nor host/android);
- it is not in agent/host/android/tasks.json, interface.json or any interface overlay, so no client offers it, and the
  agent refuses it unless the runner names it in MAANIKKI_ANDROID_DEV_ENTRIES (android.dev_actions.dev_entries; only
  scripts/android/runner.py sets that, and only for this entry);
- it is run by nikki.android.walk_probe only when both the task entry and the parameter's kind say so.

The parameters come from the runner's --option values (custom_action_param): map, hint [x, y], target [x, y], timeout,
leash, radius, and jump ("single": the target is a single-hop jump point, so the step that reaches it taps the jump
button once, move.JUMP_AT_S into the hold; for measuring the hop on open ground, P7 walk phase 2 step 4), and via
[x, y] (lead 36: a route-style float, the walker's own float step: the walk goes to ``via`` by normal steps, then
``target`` is a float point, reached by ONE float step from the model, the landing recognised and checked, the
remainder walked; move.float_plan refuses before anything when the segment does not fit), and arms (lead 38: the joystick
lead-in experiment, ArmIo, back and forth between ``target`` and ``back``). Every step's frame and numbers go to DATA_ROOT/logs/android/android_walk/<time>/ (walk.jsonl; the
frames with both UIDs masked, android.session.masked_frame); failure scenes go to logs/android/on_error as usual.
"""
from __future__ import annotations

from datetime import datetime
import json
import math
import time

from android.move import RuntimeIo

ENTRY = "MaaNikki_AndroidWalkProbe"
KIND = "android_walk_probe"
MAX_TIMEOUT_S = 120.0
MAX_LEASH_U = 20.0
MAX_OBSERVE_S = 10.0  # the float mode's frames-only time after its one gesture
MAX_LEGS = 16  # the arms mode's legs between target and back
ARM_MIN_U = 2.0  # a step expected to cover at least this is counted (and takes the next arm in turn)
MAX_PAUSE_S = 10.0  # the arms mode's standing pause before each leg
LEG_MIN_S = 10.0  # the arms mode starts no further leg with less than this of its timeout left
ARM_MAX_LOAD = 9.0  # the arms mode refuses a step while the host's 1-minute load is at or above this
RADIUS_RANGE = (0.5, 3.0)


class Params:
    def __init__(self, options: dict):
        def point(name):
            value = options.get(name)
            if not isinstance(value, (list, tuple)) or len(value) != 2 or any(
                    type(v) not in (int, float) or not math.isfinite(v) for v in value):
                raise ValueError(f"走路探针的参数 {name} 必须是两个数（x, y）")
            return float(value[0]), float(value[1])

        def number(name, default, low, high):
            value = options.get(name, default)
            if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f"走路探针的参数 {name} 必须在 {low}–{high} 之内")
            return float(value)

        self.map = options.get("map")
        if not isinstance(self.map, str) or not self.map:
            raise ValueError("走路探针缺少地图参数 map")
        self.hint, self.target = point("hint"), point("target")
        self.timeout = number("timeout", 60.0, 1.0, MAX_TIMEOUT_S)
        self.leash = number("leash", 12.0, 1.0, MAX_LEASH_U)
        self.radius = number("radius", 1.8, *RADIUS_RANGE)
        if math.dist(self.hint, self.target) > self.leash:
            raise ValueError("走路探针的目标超出了允许的范围（leash）")
        self.jump = options.get("jump")
        if self.jump not in (None, "single"):  # the phone has a single hop only (move.Goal.jump_mode)
            raise ValueError("走路探针的参数 jump 只能是 single（单跳）")
        # float=2|3: the float measurements (plan doc «走路线：第二十四任», items 1-6): the walk's first step is one
        # float gesture (android.gesture.float_step) instead of a joystick step, then frames only, nothing more sent
        self.float = options.get("float")
        if self.float is not None and (type(self.float) is not int or self.float not in (2, 3)):
            raise ValueError("走路探针的参数 float 只能是 2 或 3（按跳跃键的次数）")
        if self.float is not None and self.jump is not None:
            raise ValueError("走路探针的参数 float 和 jump 不能同时用")
        # float_at up to 1.2 s (walking lead 39, orchestrator 12-07 19:3x: the first press after a run-up, 0.35 against
        # 0.8 and 1.1 s; the gesture's own checks keep the presses inside the hold and the hold within FLOAT_MAX_S)
        self.float_at = number("float_at", 0.35, 0.05, 1.2)
        self.observe = number("observe", 6.0, 1.0, MAX_OBSERVE_S)
        # hold: the float gesture's length in seconds instead of the walker's step (the float model's measurements on
        # flat ground, orchestrator 12-07 13:35: holds of about 2, 3 and 4 s), within the float's own cap
        from android.gesture import FLOAT_MAX_S
        self.hold = None if options.get("hold") is None else number("hold", None, 1.0, FLOAT_MAX_S)
        if self.hold is not None and self.float is None:
            raise ValueError("走路探针的参数 hold 只能和 float 一起用")
        # magnitude: the joystick's deflection during a measured float (orchestrator 12-07 14:3x: half-push floats at
        # 0.5 and 0.3 next to full ones, to see whether a partial push shortens the float predictably)
        self.magnitude = number("magnitude", 1.0, 0.2, 1.0)
        # reach: the float's ramp ends beyond the ring at reach x its radius (walking lead 39, experiment O: does the
        # game take the stick's origin somewhere along the ramp? an over-travelled end keeps full deflection then)
        self.reach = number("reach", 1.0, 1.0, 1.8)
        # cancel: the cancel mode (walking lead 41, the orchestrator 12-07 23:1x; upstream ends a float at its point
        # with one more jump press): the float's presses as ever, then one more press ``cancel`` s after the joystick's
        # down, the joystick lifted gesture.CANCEL_LIFT_S after it (the hold follows from it: no hold with it)
        self.cancel = None if options.get("cancel") is None else number("cancel", None, 1.0, FLOAT_MAX_S - 0.2)
        if self.cancel is not None and (self.float is None or self.hold is not None):
            raise ValueError("走路探针的参数 cancel 只能和 float 一起用，不能再给 hold")
        if options.get("reach") is not None and self.float is None:
            raise ValueError("走路探针的参数 reach 只能和 float 一起用")
        if options.get("magnitude") is not None and self.float is None:
            raise ValueError("走路探针的参数 magnitude 只能和 float 一起用")
        # arms (walking lead 38, the H6 joystick experiment, orchestrator 12-07 17:1x): up to three joystick lead-ins
        # [dwell ms, ramp moves, ms between moves], used in turn by the walk's counted steps (expected >= ARM_MIN_U);
        # the walk goes back and forth between ``target`` and ``back`` for ``legs`` legs. Shorter steps use the first.
        self.arms = None
        if options.get("arms") is not None:
            arms = options["arms"]
            if not isinstance(arms, (list, tuple)) or not 1 <= len(arms) <= 3 or any(
                    not isinstance(a, (list, tuple)) or len(a) != 3 or any(type(v) is not int for v in a)
                    or not (0 <= a[0] <= 200 and 1 <= a[1] <= 10 and 1 <= a[2] <= 50) for a in arms):
                raise ValueError("走路探针的参数 arms 必须是 1–3 组 [停留毫秒 0–200, 移动次数 1–10, 间隔毫秒 1–50]")
            self.arms = [tuple(a) for a in arms]
            if self.float is not None or self.jump is not None or options.get("via") is not None:
                raise ValueError("走路探针的参数 arms 不能和 float、jump、via 一起用")
            self.back = point("back")
            self.legs = options.get("legs", 2)
            if type(self.legs) is not int or not 1 <= self.legs <= MAX_LEGS:
                raise ValueError(f"走路探针的参数 legs 必须是 1–{MAX_LEGS} 的整数")
            if math.dist(self.hint, self.back) > self.leash:
                raise ValueError("走路探针的折返点 back 超出了允许的范围（leash）")
            # far: a third point beyond ``target`` on the same line: the legs then run back -> target -> far -> target
            # -> back ..., so every other leg continues the way the character faces (after the pause) and the rest
            # turn round; pause: seconds of standing before every leg (lead 38, orchestrator 12-07 17:5x)
            self.far = point("far") if options.get("far") is not None else None
            if self.far is not None and math.dist(self.hint, self.far) > self.leash:
                raise ValueError("走路探针的远点 far 超出了允许的范围（leash）")
            self.pause = number("pause", 0.0, 0.0, MAX_PAUSE_S)
        elif any(options.get(name) is not None for name in ("back", "legs", "far", "pause")):
            raise ValueError("走路探针的参数 back、legs、far、pause 只能和 arms 一起用")
        # camera: degrees (-180..180, at least 5 either way) to turn the camera by ONE camera drag instead of the walk's
        # first step (walking lead 41, decision 1 of 12-07 22:4x: measuring pixels per degree and the drag's sign on the
        # device): move.camera_plan's drag at move.CAMERA_PX_PER_DEG on the row move.CAMERA_ROW_Y, its path held to
        # move.camera_path_clear on the deciding frame; then frames only for ``observe`` s, each one's minimap fix and
        # yaw recorded (the view cone before and after), nothing more sent
        self.camera = options.get("camera")
        if self.camera is not None:
            if type(self.camera) not in (int, float) or not math.isfinite(self.camera) \
                    or not 5 <= abs(self.camera) <= 180:
                raise ValueError("走路探针的参数 camera 必须是 -180–180 度之间、至少 5 度的数")
            if any(options.get(name) is not None for name in ("float", "jump", "via", "arms")):
                raise ValueError("走路探针的参数 camera 不能和 float、jump、via、arms 一起用")
        # via: the take-off point of one route-style float to ``target`` (the walker's float step, move.Walker._float)
        self.via = point("via") if options.get("via") is not None else None
        if self.via is not None:
            if self.float is not None or self.jump is not None:
                raise ValueError("走路探针的参数 via 不能和 float、jump 一起用")
            if math.dist(self.hint, self.via) > self.leash:
                raise ValueError("走路探针的起跳点 via 超出了允许的范围（leash）")


class DiagnosticIo(RuntimeIo):
    """move.RuntimeIo whose step records (and their frames) are kept in one folder under the data root's
    logs/android/."""

    steer = None  # crystal_walk's steer=chain only (chain_steer; risk 807): the walker's steered ground pushes

    def __init__(self, rt, folder):
        super().__init__(rt)
        self.folder, self.count = folder, 0
        folder.mkdir(parents=True, exist_ok=True)

    def record(self, kind, record, frame):
        path = None
        if frame is not None:
            from android.session import masked_frame
            from diagnostics import save_image
            path = save_image(self.folder / f"{self.count:03d}-{kind}.png", masked_frame(frame)).name
            self.count += 1
        line = {"time": datetime.now().astimezone().isoformat(timespec="milliseconds"), "kind": kind,
                "frame": path, **record}
        with (self.folder / "walk.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
        return path


class ArmIo(DiagnosticIo):
    """The arms mode (Params.arms): every step is the walker's own, decided as always; a counted step (expected at
    least ARM_MIN_U) takes the next arm's joystick lead-in in turn (A, B, A, B...), a shorter one the first arm's.
    The lead-in is added on top of the walker's seconds (the stick is deflected as long as in the plain gesture), the
    whole within move.MAX_STEP_S. Each step's arm, the host's 1-minute load and the host's step timings
    (gesture.LAST_TIMINGS) are recorded; at a load of ARM_MAX_LOAD or more the walk stops before the step."""

    PATTERN = (0, 1, 1, 0)  # two arms over the legs: each arm gets both a turning and a continuing leg

    def __init__(self, rt, folder, arms, by_leg=False):
        super().__init__(rt, folder)
        self.arms, self.turn = arms, 0
        # by_leg (the far/pause design): only a leg's first step takes an arm (two arms in PATTERN order); every
        # other step is the plain gesture
        self.by_leg, self.leg_first = by_leg, False

    def step(self, frame, angle, seconds, jump_at, *, not_after) -> bool:
        import os
        from android import gesture
        from android.move import MAX_STEP_S, Halt, WalkResult, expected_distance, joystick_reach
        load = os.getloadavg()[0]
        if jump_at is not None:
            raise Halt(WalkResult("refused", "摇杆实验：这一步要跳，实验里不跳，什么都没有发。"))
        if load >= ARM_MAX_LOAD:
            raise Halt(WalkResult("load", f"摇杆实验：主机 1 分钟负载 {load:.2f}，不低于 {ARM_MAX_LOAD}，什么都没有发。"))
        if self.by_leg:
            counted = self.leg_first and expected_distance(seconds) >= ARM_MIN_U
            index = (self.PATTERN[self.turn % 4] if len(self.arms) == 2 else self.turn % len(self.arms)) \
                if counted else None
        else:
            counted = expected_distance(seconds) >= ARM_MIN_U
            index = self.turn % len(self.arms) if counted else 0
        dwell_ms, moves, gap_ms = self.arms[index] if index is not None else \
            (0, gesture.RAMP_MOVES, round(gesture.RAMP_STEP_S * 1000))
        extra = dwell_ms / 1000 + moves * gap_ms / 1000 - gesture.RAMP_MOVES * gesture.RAMP_STEP_S
        sent_s = round(min(MAX_STEP_S, seconds + max(0.0, extra)), 3)
        self.leg_first = False
        self.record("arm", {"arm": index, "lead_in": [dwell_ms, moves, gap_ms], "counted": counted,
                            "seconds": round(seconds, 3), "sent_seconds": sent_s, "angle": round(angle, 1),
                            "reach": joystick_reach(angle),
                            "load1": round(load, 2)}, None)
        done = gesture.joystick_step(self.rt, frame, angle, 1.0, sent_s, None, not_after=not_after,
                                     dwell_s=dwell_ms / 1000, ramp_moves=moves, ramp_step_s=gap_ms / 1000,
                                     reach=joystick_reach(angle))
        self.record("arm_result", {"arm": index, "confirmed": bool(done), "timings": list(gesture.LAST_TIMINGS)},
                    None)
        if counted:
            self.turn += 1
        return bool(done)


class FloatSent(Exception):
    """The float mode's one gesture went out (raised inside the walk, ends it as a move.Halt)."""


class FloatIo(DiagnosticIo):
    """The float mode (Params.float): the walker decides its first step as always (a clean HUD, the fix and the
    yaw read on that very frame, the decision's age, the joystick ring clear); this sends it as ONE float gesture
    (``presses`` jump presses from ``float_at`` s), the jump button also clear of any prompt or text on the deciding
    frame, records the host's step timings (gesture.LAST_TIMINGS), then only captures frames for ``observe`` s (each
    saved UID-masked with its time; no recognition, no decision) and ends the walk. Nothing else is ever sent."""

    def __init__(self, rt, folder, presses, float_at, observe, hold=None, magnitude=1.0, reach=1.0, cancel=None):
        super().__init__(rt, folder)
        self.presses, self.float_at, self.observe_s, self.hold = presses, float_at, observe, hold
        self.cancel = cancel
        self.magnitude, self.reach = magnitude, reach
        self.last, self.sent = None, False

    def observe(self):
        self.last = super().observe()
        return self.last

    def step(self, frame, angle, seconds, jump_at, *, not_after) -> bool:
        from android import gesture
        from android.move import Halt, WalkResult, contacts_clear, controls_clear
        obs = self.last
        if self.sent or obs is None or obs.frame is not frame or jump_at is not None:
            raise Halt(WalkResult("refused", "漂浮跳测量：这一步不是在刚判断过的那张图上决定的，什么都没有发。"))
        if not all(controls_clear(extent, jump=True) for extent in obs.prompts) or not contacts_clear(obs, jump=True):
            raise Halt(WalkResult("screen", "漂浮跳测量：跳跃键上或旁边有提示或文字，什么都没有发。"))
        end = self.float_at + gesture.FLOAT_PRESSES[self.presses][-1][1] + gesture.JUMP_TAP_S
        if self.hold is not None:
            seconds = self.hold  # the measured hold (Params.hold), the direction still the walker's on this frame
        if self.cancel is not None:  # the cancel mode: the hold ends CANCEL_LIFT_S after the cancel press
            seconds = round(self.cancel + gesture.JUMP_TAP_S + gesture.CANCEL_LIFT_S, 6)
            if self.cancel < end - gesture.JUMP_TAP_S + gesture.FLOAT_MIN_GAP_S - 1e-9:
                raise Halt(WalkResult("refused", f"漂浮跳测量：取消按键 {self.cancel} 秒太早，按完 {self.presses} 次是 "
                                                 f"{end:.2f} 秒，什么都没有发。"))
        if seconds < end:
            raise Halt(WalkResult("refused", f"漂浮跳测量：这一步只有 {seconds:.2f} 秒，按完 {self.presses} 次要 {end:.2f} 秒"
                                             "（目标再远一点），什么都没有发。"))
        from android.move import joystick_reach
        reach = min(self.reach, joystick_reach(angle))  # never beyond the product's end for this direction (lead 40)
        self.sent = True
        self.record("float", {"angle": round(angle, 1), "seconds": round(seconds, 3), "presses": self.presses,
                              "float_at": self.float_at, "magnitude": self.magnitude, "reach": reach,
                              "reach_asked": self.reach, "cancel": self.cancel}, None)
        mistimed = None
        try:
            done = gesture.float_step(self.rt, frame, angle, self.magnitude, seconds, self.presses, self.float_at,
                                      not_after=not_after, reach=reach,
                                      **({"cancel_at_s": self.cancel} if self.cancel is not None else {}))
        except gesture.GestureMistimed as error:
            done, mistimed = True, str(error)
        self.record("float_result", {"confirmed": bool(done), "mistimed": mistimed,
                                     "timings": list(gesture.LAST_TIMINGS)}, None)
        if not done:
            raise Halt(WalkResult("stopped", "已停止。"))
        self.frames_only()
        raise Halt(WalkResult("float_sent", "漂浮跳测量：发了一次漂浮跳，设备确认已抬起；之后只截图。"
                              + ("（有一次按键没按准时间，提前抬起了）" if mistimed else "")))

    def frames_only(self):
        """Captures only (no recognition, no input) for observe_s seconds after the lift, as fast as they come."""
        from android.session import masked_frame
        from diagnostics import save_image
        start = time.monotonic()
        index = 0
        while time.monotonic() - start < self.observe_s and not self.stopped():
            at = time.monotonic() - start
            frame = self.rt._fresh_device_frame()
            done = time.monotonic() - start
            if frame is None:
                continue
            name = save_image(self.folder / f"air-{index:02d}.png", masked_frame(frame)).name
            self.record("air", {"index": index, "requested": round(at, 3), "captured": round(done, 3),
                                "file": name}, None)
            index += 1


class CameraIo(DiagnosticIo):
    """The camera mode (Params.camera): the walker decides its first step as always (a clean HUD, the fix and the
    yaw read on that very frame, the decision's age); this sends ONE camera drag of ``degrees`` instead
    (move.camera_plan at the assumed pixels per degree, the contact held still move.CAMERA_HOLD_S before the lift),
    its path clear by move.camera_path_clear on the deciding frame, then only captures frames for ``observe`` s, each
    saved UID-masked with its minimap fix and yaw, and ends the walk. Nothing else is ever sent."""

    def __init__(self, rt, folder, degrees, observe, reader, hint):
        super().__init__(rt, folder)
        self.degrees, self.observe_s, self.reader, self.hint = degrees, observe, reader, hint
        self.last, self.sent = None, False

    def observe(self):
        self.last = super().observe()
        return self.last

    def step(self, frame, angle, seconds, jump_at, *, not_after) -> bool:
        from android import gesture
        from android.move import CAMERA_DRAG_S, CAMERA_HOLD_S, Halt, WalkResult, camera_path_clear, camera_plan
        obs = self.last
        if self.sent or obs is None or obs.frame is not frame:
            raise Halt(WalkResult("refused", "转镜头测量：这一步不是在刚判断过的那张图上决定的，什么都没有发。"))
        begin, end, px = camera_plan(self.degrees)
        why = camera_path_clear(obs, begin, end)
        if why:
            raise Halt(WalkResult("screen", f"转镜头测量：{why}，什么都没有发。"))
        self.sent = True
        self.record("camera", {"degrees": self.degrees, "px": px, "begin": list(begin), "end": list(end),
                               "seconds": CAMERA_DRAG_S, "hold": CAMERA_HOLD_S,
                               "age": round(time.monotonic() - obs.at, 3),
                               "left": round(not_after - time.monotonic(), 3)}, None)
        try:
            done = gesture.camera_drag(self.rt, frame, begin, end, CAMERA_DRAG_S, not_after=not_after,
                                       end_hold_s=CAMERA_HOLD_S)
        except gesture.DecisionExpired:  # nothing went out: the walker decides again on a fresh frame
            self.sent = False
            self.record("camera_expired", {}, None)
            raise
        lift = time.monotonic()
        self.record("camera_result", {"confirmed": bool(done)}, None)
        self.record("cone", {"after_lift": None, **self.reading(frame)}, None)  # the deciding frame's own yaw
        if not done:
            raise Halt(WalkResult("stopped", "已停止。"))
        self.cones(lift)
        raise Halt(WalkResult("camera_sent", "转镜头测量：发了一次转镜头的滑动，设备确认已抬起；之后只截图、读小地图。"))

    def reading(self, frame) -> dict:
        fix = self.reader.fix(frame, self.hint, 40.0)
        return {"x": round(fix.x, 2), "y": round(fix.y, 2), "reliable": bool(fix.reliable),
                "heading": None if fix.heading is None else round(fix.heading, 1)}

    def cones(self, lift):
        """Frames for observe_s after the lift, each saved masked with its minimap fix and yaw (no input)."""
        from android.session import masked_frame
        from diagnostics import save_image
        index = 0
        while time.monotonic() - lift < self.observe_s and not self.stopped():
            at = time.monotonic() - lift
            frame = self.rt._fresh_device_frame()
            if frame is None:
                continue
            name = save_image(self.folder / f"cone-{index:02d}.png", masked_frame(frame)).name
            self.record("cone", {"index": index, "after_lift": round(at, 3), "file": name, **self.reading(frame)},
                        None)
            index += 1


def chain_steer(rt, io, reader):
    """steer=chain (android.crystal_walk, dev only; risk 807): give ``io`` (a DiagnosticIo) the walker's steered
    ground pushes (android.steer.chain, logged to steer.jsonl in io's folder) once the fast channel runs. Returns the
    log to close, or None (nothing set) without --fast-frames or when the channel does not start. This module is the
    one dev door to android.steer: no product module imports it."""
    from android import steer
    from android.fast_frames import source_for
    if source_for(rt.controller) is None:
        return None
    first = rt.look_frame()  # starts and calibrates the fast channel (a look; every read kept)
    source = source_for(rt.controller)
    if first is None or source is None or not source.running:
        return None
    out, write = steer._writer(io.folder)
    write("chain_start", params=steer.replace(steer.Params(), runon_u=steer.CHAIN_RUNON_U).__dict__)
    io.steer = steer.chain(rt, reader, write)
    return out


def run(rt, options: dict) -> bool:
    """The walk; True when the target was reached. Android only (refused before anything else elsewhere)."""
    if "look_bench" in options or "look_pairs" in options:  # the speed track's capture-only bench: no input at all
        from android import look_bench
        return look_bench.run(rt, options)
    if "steer" in options:  # the speed track's steered pushes (android.steer, lead 81): dev only
        from android import steer
        return steer.run(rt, options)
    from android.paths import android_output_dir
    from android.minimap import MinimapReader
    from android.move import Goal, Walker
    try:
        params = Params(options)
    except ValueError as error:
        rt.log(f"{error}，没有执行。")
        return False
    folder = android_output_dir("android_walk", datetime.now().strftime("%Y%m%d-%H%M%S"))
    if params.arms is not None:
        io = ArmIo(rt, folder, params.arms, by_leg=params.far is not None)
    elif params.camera is not None:
        io = CameraIo(rt, folder, params.camera, params.observe, MinimapReader(params.map), params.hint)
    else:
        io = DiagnosticIo(rt, folder) if params.float is None else \
            FloatIo(rt, folder, params.float, params.float_at, params.observe, params.hold, params.magnitude,
                    params.reach, params.cancel)
    io.record("start", {"map": params.map, "hint": params.hint, "target": params.target, "timeout": params.timeout,
                        "leash": params.leash, "radius": params.radius, "jump": params.jump, "float": params.float,
                        "float_at": params.float_at, "observe": params.observe, "hold": params.hold,
                        "via": params.via, "magnitude": params.magnitude, "reach": params.reach, "arms": params.arms,
                        "camera": params.camera, "cancel": params.cancel,
                        **({"back": params.back, "legs": params.legs, "far": params.far, "pause": params.pause}
                           if params.arms else {})}, None)
    jumps = params.jump is not None
    floats = params.via is not None
    reader = MinimapReader(params.map)
    walker = Walker(io, reader, leash=(*params.hint, params.leash), map_id=params.map,
                    allow_jump=jumps or floats, allow_float=floats)
    if params.arms is not None:
        result, walker = _legs(io, reader, params)
    elif floats:  # the take-off point, then the float point (as a route marks one)
        goals = [Goal(*params.via, params.radius), Goal(*params.target, params.radius, jump=True, jump_mode="float")]
    else:
        goals = [Goal(*params.target, params.radius, jump=jumps, jump_mode=params.jump or "")]
    if params.arms is None:
        result = walker.walk(goals, params.hint, params.timeout)

    def outcome():  # the loop's own stop check and its deadline, asked again after every blocking write
        if io.stopped():
            return "stopped", "已停止。"
        if result.ok and walker.deadline is not None and time.monotonic() > walker.deadline:
            return "timeout", "移动超时（写完记录时已经超过了限时），不算到达。"
        return result.outcome, result.message

    def terminal(decided, corrects=None):
        io.record("result", {"outcome": decided[0], "message": decided[1], "position": result.position,
                             "attempted": result.attempted, "confirmed": result.confirmed,
                             **({"corrects": corrects} if corrects else {})}, None)

    decided = outcome()
    terminal(decided)
    for _write in range(2):  # after the result write, then after the message file's copy of the report
        now = outcome()
        if now != decided:  # walk.jsonl's last record always says what is returned and shown
            terminal(now, corrects=decided[0])
            decided = now
        if decided[0] == "stopped":
            return False
        text = f"走路探针：{decided[1]}（发出 {result.attempted} 步，完成 {result.confirmed} 步）"
        if _write == 0:
            # The message file's copy (blocking I/O), not shown yet. Not Runtime.log: when its file append fails it
            # displays the text at once; here a failed append is followed by the same rechecks before any display.
            from android.registration import write_message
            write_message(text, None, report=text)
    _show(rt, text)  # shown only now: both rechecks passed immediately before it
    return decided[0] in ("arrived", "float_sent") and not io.stopped()


def _legs(io, reader, params):
    """The arms mode's walk: ``legs`` walks of their own, alternately to ``target`` and ``back``, each a fresh Walker
    to one precise point (its arrival judged on a settled frame) from where the last one arrived, all within the one
    timeout; it ends at the first leg that does not arrive, or when under LEG_MIN_S is left. Returns the last leg's
    result carrying every leg's steps, and its walker."""
    from android.move import Goal, Walker
    end = time.monotonic() + params.timeout
    hint, steps, result, walker = params.hint, [], None, None
    cycle = (params.target, params.back) if params.far is None else \
        (params.target, params.far, params.target, params.back)
    for leg in range(params.legs):
        if params.pause:  # standing before the leg (nothing sent); a stop ends it at once
            until = time.monotonic() + params.pause
            while time.monotonic() < until and not io.stopped():
                time.sleep(0.1)
            if io.stopped():
                break
        left = end - time.monotonic()
        if result is not None and left < LEG_MIN_S:
            break
        walker = Walker(io, reader, leash=(*params.hint, params.leash), map_id=params.map)
        io.leg_first = True
        result = walker.walk([Goal(*cycle[leg % len(cycle)], params.radius)], hint, left)
        steps += result.steps
        if not result.ok or io.stopped():
            break
        hint = result.position
    if result is None:  # stopped during the first pause: nothing was sent
        from android.move import WalkResult
        return WalkResult("stopped", "已停止。"), walker
    result.steps = steps
    return result, walker


def _show(rt, text):
    """Display an already logged report (Runtime.log's display step, without writing the message file again)."""
    from android.session import message_override
    rt.context.run_task("MaaNikki_Daily_Message", message_override({"Node.Action.Starting": text}))
