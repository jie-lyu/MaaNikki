"""Dev-only closed-loop steering (speed track, lead 81): one joystick push held while its direction is corrected from
fast frames (android.fast_frames), run through MaaNikki_AndroidWalkProbe with --option steer=... Off by default: the
product walker (android.move, the crystals task) never calls this module.

The rule (the orchestrator, 2026-12-11 19:00; it replaces risk 803's restriction only inside one steered push):

- A push BEGINS as a walker step begins: on a controller frame (never a fast one) classified "hud" by the walker's own
  observation (move.RuntimeIo.observe: focus mark current, nothing held, read_screen + full-frame OCR), its controls
  clear (move.controls_clear / contacts_clear), the minimap at its pivot and a trusted fix with the frame's own yaw,
  sent through Runtime._dispatch_touch (reservation, intent log, focus read, the frame's not_after, the device's
  confirmation of the final lift) exactly as Runtime.gesture sends a joystick step.
- WHILE the stick is held, only touch moves of contact 0 (never a lift and a new touch, never a second contact, a key
  or a tap) are decided from fast frames. Kept on every tick: the fast frame fetched (none -> lift) and no older than
  FRAME_MAX_AGE_S when its move is posted, the HUD landmark (actions.HUD_DUCK) present, the minimap fix trusted and not
  jumping; about every FOCUS_EVERY_S the game's focus read from the device; about every TEXT_EVERY_S the walker's
  classification (read_screen + full-frame OCR) on a fast frame must be "hud". Any of these failing, a move not
  completed within MOVE_LIMIT_S, a stop request, or PUSH_MAX_S reached -> the finger is lifted at once; the next
  decision is the caller's, on a controller frame.
- A large correction (over THROUGH_CENTRE_DEG) is never an instant reversal: the knob goes back to the centre and out
  again with the walker's slow ramp (gesture.RAMP_MOVES x RAMP_STEP_S), walking lead 38's finding.

The loop (steer_push) is pure: it talks to an ``io`` object (DeviceIo on the device, the simulator in
scripts/test_android_steer.py) and returns the reason it ended and one record per tick. Everything else here is the
dev entry's driver (run): ``steer=noise`` (capture only: fast frames, fix and yaw on a standing character) and
``steer=leg`` (pushes toward ``target`` and back to ``back``, ``legs`` legs, ``start_off`` degrees off at the start).
Risks 805-806 (docs/android-support-plan.md). One JSON line per tick/push/look to DATA_ROOT/logs/android/android_steer/<time>/steer.jsonl; no frame is written.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
import json
import math
import time

PUSH_MAX_S = 4.0  # the orchestrator's bound for one steered push (12-11)
FOCUS_EVERY_S = 0.25
TEXT_EVERY_S = 1.0
FRAME_MAX_AGE_S = 0.25  # a fast frame's request to its move's post
MOVE_LIMIT_S = 0.15  # a posted move must be reported done by then (gesture.OVERRUN_S is 0.3 for scripted steps)
DEAD_BAND_DEG = 6.0  # corrections smaller than this are not sent (the yaw's noise must not wiggle the knob)
MAX_TURN_DEG_S = 240.0  # the knob's angular rate limit along the rim
THROUGH_CENTRE_DEG = 100.0  # a larger correction re-ramps through the centre (no instant reversal)
REASSERT_BEAT_S = 0.27  # with no move for this long, the held point is said again (gesture.REASSERT_*'s 1 px pair)
STALL_WINDOW_S = 0.5  # blocked: moved less than STALL_MIN_U over this window (after STALL_GRACE_S)
STALL_MIN_U = 0.35
STALL_GRACE_S = 0.6
CONVERGE_WINDOW_S = 1.2  # not converging: the remaining distance shrank less than CONVERGE_MIN_U over this window
CONVERGE_MIN_U = 0.3
JUMP_SPEED_U_S = 9.0  # a fix farther from the previous one than this speed allows (plus slack) is a jump
JUMP_SLACK_U = 1.5
HEADING_MISSES = 3  # consecutive ticks without a yaw before the lift (the knob is kept meanwhile)
RUNON_U = 0.6  # lift this much early: the character runs on after the lift (to be measured: steer=leg's tail)
PASSED_U = 0.3  # within PASSED_NEAR_U of the target, remaining grew this much over its minimum: passed it
PASSED_NEAR_U = 2.0
TAIL_S = 1.2  # after the lift, fast frames for this long (looks only) to measure the run-on
# The tapered arrival (risk 809, lead 83; measured at the hub 12-11 22:17-22:24, steer=leg cap=, 2-5 pushes a value):
# the character runs at a knob radius of 0.52 ring and above (5.3-7.2 u/s, full reach 6.6-7.2) and walks at 0.45 and
# below (0.3 and 0.45: 1.46-1.67 u/s), nothing in between; the fix's run-on after the lift (inertia and the minimap's
# lag) 1.25-2.55 u running (median about 1.8), 0.5-0.67 u walking. A tapered push runs until TAPER_U from the target,
# then walks (WALK_CAP) and lifts when the remaining distance is the run-on of its current speed (runon_at).
WALK_CAP = 0.4  # ring units: a walk, clear of the run's lowest measured radius (0.52) and of the knob's dead centre
TAPER_U = 3.5
RUNON_WALK_U = 0.6
RUNON_RUN_U = 1.8
WALK_SPEED_U_S = 1.5
RUN_SPEED_U_S = 6.5
SPEED_WINDOW_S = 0.4  # the speed is the fix's travel over this window (the fixes come in steps of 0.5-0.9 u)
PASSED_WALK_U = 0.8  # "passed" while walking: one step of the fix's grid more (a slow walk's fix flickers a step)
SLOW_MOVES = 4  # the knob's radius drops to WALK_CAP in this many moves (ramp_step_s apart), its angle kept
MAX_TICKS = 400
MAX_PUSHES = 4  # per leg in the driver
MAX_LEGS = 24
NOISE_MAX = 300


@dataclass(frozen=True)
class Params:
    max_s: float = PUSH_MAX_S
    focus_every_s: float = FOCUS_EVERY_S
    text_every_s: float = TEXT_EVERY_S
    frame_max_age_s: float = FRAME_MAX_AGE_S
    dead_band_deg: float = DEAD_BAND_DEG
    max_turn_deg_s: float = MAX_TURN_DEG_S
    through_centre_deg: float = THROUGH_CENTRE_DEG
    reassert_beat_s: float = REASSERT_BEAT_S
    stall_window_s: float = STALL_WINDOW_S
    stall_min_u: float = STALL_MIN_U
    stall_grace_s: float = STALL_GRACE_S
    converge_window_s: float = CONVERGE_WINDOW_S
    converge_min_u: float = CONVERGE_MIN_U
    jump_speed_u_s: float = JUMP_SPEED_U_S
    jump_slack_u: float = JUMP_SLACK_U
    heading_misses: int = HEADING_MISSES
    runon_u: float = RUNON_U
    ramp_moves: int = 8  # gesture.RAMP_MOVES
    ramp_step_s: float = 0.015  # gesture.RAMP_STEP_S
    cap: float | None = None  # the knob's largest radius in ring units (None: the direction's full reach)
    taper_u: float | None = None  # tapered arrival (risk 809): walk from this distance, lift by runon_at; None: off
    walk_cap: float = WALK_CAP
    runon_walk_u: float = RUNON_WALK_U
    runon_run_u: float = RUNON_RUN_U
    walk_speed: float = WALK_SPEED_U_S
    run_speed: float = RUN_SPEED_U_S
    speed_window_s: float = SPEED_WINDOW_S


# ---- pure geometry ----

def bearing(dx: float, dy: float) -> float:
    """move.bearing: 0 = map up (y decreasing), clockwise."""
    return math.degrees(math.atan2(dx, -dy)) % 360


def screen_angle(world_bearing: float, yaw: float) -> float:
    """move.screen_angle: the stick's screen angle (0 right, 90 down) that walks along ``world_bearing``."""
    return (world_bearing - yaw + 270) % 360


def signed_diff(a: float, b: float) -> float:
    """a - b in (-180, 180]."""
    d = (a - b) % 360
    return d - 360 if d > 180 else d


def cross_track(start, target, here) -> float:
    """Distance of ``here`` from the straight line start -> target (map units)."""
    sx, sy = start
    tx, ty = target
    length = math.hypot(tx - sx, ty - sy)
    if length < 1e-9:
        return math.hypot(here[0] - sx, here[1] - sy)
    return abs((tx - sx) * (sy - here[1]) - (sx - here[0]) * (ty - sy)) / length


def stick_point(angle_deg: float, scale: float = 1.0, *, reach_of=None, centre=(212, 572), ring=73, cap=None):
    """The joystick contact's point for ``angle_deg`` at ``scale`` (0..1) of the push's full reach (move.joystick_reach
    by default: the walker's over-travel, never below the ring), the reach never above ``cap`` (ring units) if given."""
    reach = reach_of(angle_deg) if reach_of is not None else 1.0
    if cap is not None:
        reach = min(reach, cap)
    radius = scale * reach * ring
    a = math.radians(angle_deg)
    return (round(centre[0] + radius * math.cos(a)), round(centre[1] + radius * math.sin(a)))


def runon_at(speed, params) -> float:
    """The fix's run-on after a lift at ``speed`` (u/s; None: not known yet, taken as running), linear between the
    measured walk and run (clamped)."""
    p = params
    if speed is None:
        return p.runon_run_u
    k = (speed - p.walk_speed) / (p.run_speed - p.walk_speed)
    return p.runon_walk_u + (p.runon_run_u - p.runon_walk_u) * max(0.0, min(1.0, k))


def recent_speed(history, now, window):
    """The fix's speed (u/s) over the last ``window`` seconds of ``history`` [(t, (x, y), remaining)], or None."""
    back = _at_or_before(history, now - window)
    if back is None or now - back[0] <= 0:
        return None
    here = history[-1][1]
    return math.hypot(here[0] - back[1][0], here[1] - back[1][1]) / (now - back[0])


# ---- the loop ----

@dataclass
class Outcome:
    reason: str  # arrived, passed, time, blocked, not_converging, lost, jump, heading, hud, screen, focus, fetch,
    # stale, move_failed, move_overrun, aborted, ticks
    ticks: list = field(default_factory=list)
    final: tuple | None = None  # the last trusted fix (x, y)
    clean: bool = True  # False: a move failed or overran (the input is not confirmed)


class _Knob:
    """Where contact 0 is held: its angle and scale; moves go through ``io.move`` (False: failed, None: overran)."""

    def __init__(self, io, params, reach_of):
        self.io, self.params, self.reach_of = io, params, reach_of
        self.angle, self.scale, self.point, self.last_move = None, 0.0, None, None
        self.moves = 0
        self.cap = params.cap

    def _send(self, angle, scale):
        point = stick_point(angle, scale, reach_of=self.reach_of, cap=self.cap)
        result = self.io.move(point)
        if result is not True:
            return result
        self.angle, self.scale, self.point, self.last_move = angle, scale, point, self.io.now()
        self.moves += 1
        return True

    def ramp(self, angle, start_scale=0.0):
        """Out from ``start_scale`` to full reach at ``angle`` in the walker's slow ramp (no instant jump)."""
        p = self.params
        begin = self.io.now()
        for k in range(1, p.ramp_moves + 1):
            self.io.wait_until(begin + k * p.ramp_step_s)
            result = self._send(angle, start_scale + (1.0 - start_scale) * k / p.ramp_moves)
            if result is not True:
                return result
        return True

    def through_centre(self, angle):
        """Back to the centre in a ramp's moves, then out at ``angle`` in another (no instant reversal)."""
        p = self.params
        half = p.ramp_moves
        begin, old, scale = self.io.now(), self.angle, self.scale
        for k in range(1, half + 1):
            self.io.wait_until(begin + k * p.ramp_step_s)
            result = self._send(old, scale * (1 - k / half))
            if result is not True:
                return result
        return self.ramp(angle)

    def slow(self, cap):
        """From a run to a walk: back to the centre in SLOW_MOVES moves at the knob's angle, then out to ``cap`` (ring
        units) in a ramp. Lowering the radius while running did not walk (12-11 22:29-22:31: at 0.4 ring the run went
        on, at 0.25-0.35 the character sometimes stopped dead); a walk from near rest did."""
        p = self.params
        begin, scale = self.io.now(), self.scale
        for k in range(1, SLOW_MOVES + 1):
            self.io.wait_until(begin + k * p.ramp_step_s)
            result = self._send(self.angle, scale * (1 - k / SLOW_MOVES))
            if result is not True:
                return result
        self.cap = cap if self.cap is None else min(self.cap, cap)
        return self.ramp(self.angle)

    def reassert(self):
        """The held point said again: 1 px off and back (gesture.with_reassert's pair)."""
        x, y = self.point
        for point in ((x + 1, y), (x, y)):
            result = self.io.move(point)
            if result is not True:
                return result
        self.last_move = self.io.now()
        return True


def steer_push(io, start, target, radius, initial_angle, params: Params = Params(), *, reach_of=None) -> Outcome:
    """One steered push: contact 0 is already down at the joystick's centre (the caller's io.down); ramp out to
    ``initial_angle`` and steer toward ``target`` (map units) until within ``radius`` + params.runon_u, or a check
    fails. Never lifts: the caller lifts in ``finally`` whatever this returns or raises. ``start``: the deciding
    controller frame's fix (x, y)."""
    p = params
    out = Outcome("ticks")
    knob = _Knob(io, p, reach_of)
    t0 = io.now()
    out.began = t0  # the held time (the walker's step seconds) runs from here to lifted_at
    tapered = p.taper_u is not None and math.hypot(target[0] - start[0], target[1] - start[1]) <= p.taper_u
    if tapered:  # begun inside the taper: a walk from the start
        knob.cap = p.walk_cap if knob.cap is None else min(knob.cap, p.walk_cap)
    moved = knob.ramp(initial_angle)
    if moved is not True:
        out.reason, out.clean = ("move_failed" if moved is False else "move_overrun"), False
        return out
    last_focus = last_text = t0  # the deciding frame's checks stand for the push's start
    prev = (float(start[0]), float(start[1]))
    prev_t = t0
    history = [(t0, prev, math.hypot(target[0] - prev[0], target[1] - prev[1]))]
    best = history[0][2]
    misses = 0
    out.final = prev
    for _ in range(MAX_TICKS):
        tick = {}
        now = io.now()
        tick["t"] = round(now - t0, 3)
        if io.abort():
            out.reason = "aborted"
            return _end(out, tick)
        if now - t0 >= p.max_s:
            out.reason = "time"
            return _end(out, tick)
        if now - last_focus >= p.focus_every_s:
            began = io.now()
            focused = io.focus()
            tick["focus_ms"] = round((io.now() - began) * 1000, 1)
            last_focus = io.now()
            if not focused:
                out.reason = "focus"
                return _end(out, tick)
        requested = io.now()
        frame = io.grab()
        tick["fetch_ms"] = round((io.now() - requested) * 1000, 1)
        if frame is None:
            out.reason = "fetch"
            return _end(out, tick)
        began = io.now()
        if not io.hud(frame):
            out.reason = "hud"
            return _end(out, tick)
        tick["hud_ms"] = round((io.now() - began) * 1000, 1)
        began = io.now()
        fix = io.fix(frame, prev)
        tick["fix_ms"] = round((io.now() - began) * 1000, 1)
        tick["fix"] = [round(fix.x, 2), round(fix.y, 2)]
        tick["yaw"] = None if fix.heading is None else round(fix.heading, 1)
        # the fast fix's own numbers (12-11 21:23: untrusted on fast frames by route 2's point 38 while the controller
        # frames' fixes there were trusted; an open item): score, method, trust, the matcher's candidate when kept
        tick["score"], tick["method"], tick["ok"] = round(float(fix.score), 3), fix.method, bool(fix.reliable)
        if getattr(fix, "candidate", None) is not None:
            tick["candidate"] = [round(float(v), 2) for v in fix.candidate]
        if getattr(fix, "ridge", None) is not None:  # a ridge reading: never trusted here (the walker's _on_ridge
            tick["ridge"] = True  # resolves it against its prediction; the steered tick has none: the push lifts)
        if not fix.reliable:
            out.reason = "lost"
            return _end(out, tick)
        here = (float(fix.x), float(fix.y))
        now = io.now()
        step = math.hypot(here[0] - prev[0], here[1] - prev[1])
        if step > p.jump_speed_u_s * max(0.0, now - prev_t) + p.jump_slack_u:
            out.reason = "jump"
            tick["step_u"] = round(step, 2)
            return _end(out, tick)
        prev, prev_t, out.final = here, now, here
        remaining = math.hypot(target[0] - here[0], target[1] - here[1])
        best = min(best, remaining)
        history.append((now, here, remaining))
        tick["remaining"] = round(remaining, 2)
        tick["xtrack"] = round(cross_track(start, target, here), 2)
        if p.taper_u is None:
            lift_u = radius + p.runon_u
        else:  # aimed at the target itself: the lift where the run-on ends there (walking: the walk's; before the
            # taper: the current speed's; at the taper, a run's run-on and a walk's left: lift rather than slow down)
            speed = recent_speed(history, now, p.speed_window_s)
            tick["v"] = None if speed is None else round(speed, 2)
            if tapered:
                lift_u = p.runon_walk_u
            elif remaining <= p.taper_u:
                lift_u = max(runon_at(speed, p), p.runon_run_u + p.runon_walk_u)
            else:
                lift_u = runon_at(speed, p)
            tick["lift_u"] = round(lift_u, 2)
        if remaining <= lift_u:
            out.reason = "arrived"
            return _end(out, tick)
        if remaining < PASSED_NEAR_U + radius and remaining > best + (PASSED_WALK_U if tapered else PASSED_U):
            out.reason = "passed"
            return _end(out, tick)
        if now - t0 >= p.stall_grace_s + p.stall_window_s:
            back = _at_or_before(history, now - p.stall_window_s)
            if back is not None and math.hypot(here[0] - back[1][0], here[1] - back[1][1]) < p.stall_min_u:
                out.reason = "blocked"
                return _end(out, tick)
        if now - t0 >= p.stall_grace_s + p.converge_window_s:
            back = _at_or_before(history, now - p.converge_window_s)
            if back is not None and back[2] - remaining < p.converge_min_u:
                out.reason = "not_converging"
                return _end(out, tick)
        if p.taper_u is not None and not tapered and remaining <= p.taper_u:
            tapered = True  # slowing down is decided on any trusted fix (it only ever lowers the speed)
            tick["act"] = "taper"
            result = knob.slow(p.walk_cap)
        elif fix.heading is None:
            misses += 1
            tick["heading_miss"] = misses
            if misses >= p.heading_misses:
                out.reason = "heading"
                return _end(out, tick)
            result = True
        else:
            misses = 0
            wanted = screen_angle(bearing(target[0] - here[0], target[1] - here[1]), fix.heading)
            diff = signed_diff(wanted, knob.angle)
            tick["want"] = round(wanted, 1)
            age = io.now() - requested
            tick["age_ms"] = round(age * 1000, 1)
            if age > p.frame_max_age_s:
                out.reason = "stale"
                return _end(out, tick)
            result = True
            if abs(diff) >= p.through_centre_deg:
                tick["act"] = "recentre"
                result = knob.through_centre(wanted)
            elif abs(diff) >= p.dead_band_deg:
                dt = max(io.now() - (knob.last_move or t0), 0.02)
                limit = p.max_turn_deg_s * dt
                turn = max(-limit, min(limit, diff))
                tick["act"] = "turn"
                result = knob._send((knob.angle + turn) % 360, 1.0)
            elif io.now() - knob.last_move >= p.reassert_beat_s:
                tick["act"] = "reassert"
                result = knob.reassert()
        tick["stick"] = round(knob.angle, 1)
        if result is not True:
            out.reason, out.clean = ("move_failed" if result is False else "move_overrun"), False
            return _end(out, tick)
        if io.now() - last_text >= p.text_every_s:  # after the move: its cost never ages the frame a move is decided on
            began = io.now()
            ok, kind = io.text_ok(frame)
            tick["text"] = kind
            tick["text_ms"] = round((io.now() - began) * 1000, 1)
            last_text = io.now()
            if not ok:
                out.reason = "screen"
                return _end(out, tick)
        out.ticks.append(tick)
    out.reason = "ticks"
    return out


def _end(out, tick):
    out.ticks.append(tick)
    return out


def _at_or_before(history, when):
    found = None
    for entry in history:
        if entry[0] <= when:
            found = entry
        else:
            break
    return found


# ---- the device ----

class DeviceIo:
    """steer_push's io on the device, inside AndroidRuntime.steered's hold (the input reserved, contact 0 down). It
    never talks to the controller: ``move`` is the hold's callback (android.gesture.perform_steered posts it). Fast
    frames only through the source's grab() (HTTP, never adb); the focus read is the runtime's own."""

    def __init__(self, rt, source, reader, move, clock=time.monotonic):
        from android.device import device_input
        from android.move import TRACK_SEARCH
        self.rt, self.source, self.reader, self._move, self.clock = rt, source, reader, move, clock
        self.state = device_input()
        self.radius = TRACK_SEARCH

    def now(self):
        return self.clock()

    def wait_until(self, due):
        while self.clock() < due:
            time.sleep(min(0.002, max(0.0, due - self.clock())))

    def abort(self):
        state = self.state
        return bool(state.halted or self.rt.navigation_halted or state.stop_requested() or state.parent_exited)

    def grab(self):
        """A fast frame, or None (the push lifts as a failed fetch) when there is none or it is not a whole game frame:
        12-11 22:18 one came with black bottom and right edges (game_view.is_clipped_game_frame), and the fix's frame check raised through the hold
        (risk 809)."""
        return game_frame_or_none(self.source.grab())

    def hud(self, frame):
        from android.actions import HUD_DUCK
        result = self.rt._recognizer_on(frame)(HUD_DUCK)
        return bool(result is not None and getattr(result, "hit", False))

    def text_ok(self, frame):
        from android import actions
        from android.move import classify
        recognize = self.rt._recognizer_on(frame)
        verdict = classify(actions.read_screen(recognize), recognize, frame)
        return verdict.kind == "hud", verdict.kind

    def focus(self):
        return bool(self.rt._device_focus_now())

    def fix(self, frame, hint):
        return self.reader.fix(frame, hint, self.radius)

    def move(self, point):
        return self._move((int(point[0]), int(point[1])))


def game_frame_or_none(frame):
    """``frame`` if it passes game_view.require_game_frame (the size and the clipped-window check every recognition
    applies), else None."""
    from game_view import require_game_frame
    from navigation.models import NavigationError  # GameFrameSizeError is one
    if frame is None:
        return None
    try:
        require_game_frame(frame)
    except NavigationError:
        return None
    return frame


def ready(rt, obs_frame, params=Params()):
    """The fast channel's source when a steered push may be decided on the controller frame ``obs_frame``; else
    UnsupportedInput (nothing sent). Refereed against ``obs_frame`` when its check would fall due within the push."""
    from android.fast_frames import REFEREE_SECONDS, is_fast, source_for
    from android.target import UnsupportedInput
    if obs_frame is None or is_fast(obs_frame):
        raise UnsupportedInput("转向推动必须依据控制器截图（不是快速帧），没有发送。")
    source = source_for(rt.controller)
    if source is None or not source.running or source.orientation is None:
        raise UnsupportedInput("快速截图没有在运行，转向推动没有发送。")
    if source.referee_due or source.clock() - source.last_referee >= REFEREE_SECONDS - params.max_s - 2.0:
        source.reference(obs_frame)  # the channel's own check against the deciding controller frame, before the push
        if source.referee_due or not source.running:
            raise UnsupportedInput("快速截图和控制器截图核对没有通过，转向推动没有发送。")
    return source


def send_push(rt, obs_frame, start, target, radius, initial_angle, not_after, reader, params=Params()):
    """One steered push decided on the controller frame ``obs_frame`` (fix ``start``), sent by
    AndroidRuntime.steered. Returns (sent: bool, Outcome or None). Raises what the runtime raises."""
    from android.move import joystick_reach
    source = ready(rt, obs_frame, params)
    fields = {"gesture": "steer", "target": [round(target[0], 2), round(target[1], 2)], "radius": radius,
              "angle": round(initial_angle, 1), "max_s": params.max_s}

    def drive(move):
        out = steer_push(DeviceIo(rt, source, reader, move), start, target, radius, initial_angle, params,
                         reach_of=joystick_reach)
        out.lifted_at = time.monotonic()  # the lift follows at once (perform_steered's finally)
        return out

    sent, out = rt.steered(drive, source_frame=obs_frame, not_after=not_after, fields=fields)
    return bool(sent), out


# ---- the walker's chain (risk 807) ----
# The walker's ground legs as steered pushes (the orchestrator 12-11 21:00, lead 82; dev only): crystal_walk's
# steer=chain (with walk= and --fast-frames) gives the walk's io a ``steer`` (android.walk_probe.chain_steer, the one
# dev door: no product module imports this one). move.Walker calls it in place of its own joystick step where that step
# would be a plain ground step toward a plain waypoint (Walker._steerable): every push is begun on the walker's
# controller frame after all of its checks, and the walker judges the next controller frame after the lift by its own
# rules (its position gate counts the push's held seconds, never a wider gate).
CHAIN_RUNON_U = 1.2  # lead 81's measured run-on at the hub: 1.2-1.9 u after the lift (inertia + the minimap's lag)


def chain(rt, reader, write, params=None):
    """push(frame, start, target, radius, angle, max_s, not_after) for move.Walker: None when the fast channel is not
    ready (ready() refused: nothing sent, the walker sends its own step); else a dict with sent, reason, held_s (the
    contact's hold, down to the lift), final (the last trusted fast fix or None), clean, ticks, rate."""
    from android.target import UnsupportedInput
    base = params or replace(Params(), runon_u=CHAIN_RUNON_U)

    def push(frame, start, target, radius, angle, max_s, not_after):
        p = replace(base, max_s=max(0.0, min(base.max_s, float(max_s))))
        try:
            ready(rt, frame, p)
        except UnsupportedInput as error:
            write("chain_refused", why=str(error), target=[round(v, 2) for v in target])
            return None
        sent, out = send_push(rt, frame, start, target, radius, angle, not_after, reader, p)
        info = chain_summary(sent, out)
        write("chain_push", start=[round(v, 2) for v in start], target=[round(v, 2) for v in target], radius=radius,
              angle=round(angle, 1), max_s=round(p.max_s, 3), **info, tick_log=out.ticks if out else [])
        return info
    return push


def chain_summary(sent, out) -> dict:
    """The walker's record of one chain push (numbers only)."""
    if out is None:
        return {"sent": bool(sent), "reason": None, "held_s": None, "final": None, "clean": False, "ticks": 0,
                "rate": None}
    began, lifted = getattr(out, "began", None), getattr(out, "lifted_at", None)
    held = round(lifted - began, 3) if began is not None and lifted is not None else None
    return {"sent": bool(sent), "reason": out.reason, "held_s": held,
            "final": [round(v, 2) for v in out.final] if out.final else None, "clean": out.clean,
            "ticks": len(out.ticks), "rate": round(len(out.ticks) / held, 1) if held else None}


# ---- the dev entry ----

def _writer(folder):
    out = open(folder / "steer.jsonl", "a", encoding="utf-8")

    def write(kind, **record):
        out.write(json.dumps({"kind": kind, "wall": round(time.time(), 3), **record}, ensure_ascii=False) + "\n")
        out.flush()
    return out, write


def noise(rt, reader, hint, count, write):
    """Capture only: ``count`` fast frames back to back, each with its fix, yaw and the HUD landmark, timed."""
    from android.actions import HUD_DUCK
    from android.fast_frames import is_fast, source_for
    first = rt.look_frame()  # through the runtime: starts and calibrates the channel (every read kept)
    source = source_for(rt.controller)
    if first is None or source is None or not is_fast(rt.look_frame()):
        write("noise_refused", why="fast frames not running")
        return False
    position = hint
    for index in range(count):
        if rt.stopped:
            return False
        t = time.monotonic()
        frame = source.grab()
        fetched = time.monotonic()
        if frame is None:
            write("noise", i=index, frame=None)
            source.reference(rt.capture())  # a referee (controller capture; no input)
            continue
        hud = rt._recognizer_on(frame)(HUD_DUCK)
        hudded = time.monotonic()
        fix = reader.fix(frame, position, 12)
        done = time.monotonic()
        if fix.reliable:
            position = (fix.x, fix.y)
        write("noise", i=index, fetch_ms=round((fetched - t) * 1000, 1), hud=bool(getattr(hud, "hit", False)),
              hud_ms=round((hudded - fetched) * 1000, 1), fix_ms=round((done - hudded) * 1000, 1),
              tick_ms=round((done - t) * 1000, 1), fix=fix.log())
    return True


def text_shape(text) -> str:
    """A dropped group's text with nothing of the account in it (risk 550's reading was not recorded): every digit as
    9, every ASCII letter as a, every CJK character as C, other ASCII signs as themselves, anything else as ?."""
    return "".join("9" if "0" <= ch <= "9" else "a" if ch.isascii() and ch.isalpha() else
                   "C" if "\u4e00" <= ch <= "\u9fff" else ch if "!" <= ch <= "~" else "?" for ch in text)


def _look(io, reader, hint):
    """The walker's look before a push: (obs, fix, why) on a fresh controller frame."""
    from android.move import contacts_clear, controls_clear
    obs = io.observe()
    if obs is None or obs.frame is None:
        return obs, None, "no frame"
    if obs.kind != "hud":
        return obs, None, f"screen {obs.kind}"
    if obs.prompts and not all(controls_clear(extent) for extent in obs.prompts):
        return obs, None, "prompt on a control " + json.dumps([list(extent) for extent in obs.prompts])
    if not contacts_clear(obs):  # the extents and the texts' shapes only (never the text: it may be the account's)
        return obs, None, "text on a control " + json.dumps([[*extent, text_shape(text)]
                                                              for extent, text in (obs.fragments or [])])
    if not reader.present(obs.frame):
        return obs, None, "no minimap"
    fix = reader.fix(obs.frame, hint, 12)
    if not fix.reliable or fix.heading is None:
        return obs, fix, "fix not trusted or no yaw"
    return obs, fix, None


def leg(rt, reader, io, start_hint, target, radius, params, start_off, write, tail_source, tail_s=TAIL_S):
    """Pushes toward ``target`` until arrived (at most MAX_PUSHES); each decided on a controller look. Returns
    (arrived, last fix position or None, why)."""
    from android.move import MAX_DECISION_AGE_S
    from android.device import decision_deadline
    hint = start_hint
    began = time.monotonic()
    for push in range(MAX_PUSHES):
        obs, fix, why = _look(io, reader, hint)
        if why is not None and why.startswith(("text on a control", "prompt on a control", "screen")):
            write("look", push=push, why=why, again=True)  # one more look, nothing sent in between
            time.sleep(0.5)
            obs, fix, why = _look(io, reader, hint)
        if why is not None:
            write("look", push=push, why=why, fix=fix.log() if fix is not None else None)
            return False, hint, why
        here = (fix.x, fix.y)
        remaining = math.hypot(target[0] - here[0], target[1] - here[1])
        write("look", push=push, fix=fix.log(), remaining=round(remaining, 2))
        if remaining <= radius:
            write("leg_end", arrived=True, pushes=push, seconds=round(time.monotonic() - began, 2),
                  remaining=round(remaining, 2))
            return True, here, None
        world = bearing(target[0] - here[0], target[1] - here[1])
        angle = screen_angle(world + (start_off if push == 0 else 0.0), fix.heading)
        not_after = decision_deadline(obs.frame, MAX_DECISION_AGE_S)
        sent, out = send_push(rt, obs.frame, here, target, radius, angle, not_after, reader, params)
        lifted = getattr(out, "lifted_at", None)
        write("push", push=push, sent=sent, reason=out.reason if out else None, cap=params.cap, taper=params.taper_u, walk_cap=params.walk_cap,
              target=list(target),
              final=list(out.final) if out and out.final else None, ticks=out.ticks if out else [],
              )
        if not sent or out is None:
            return False, here, "push not sent or not confirmed"
        tail = []
        while lifted is not None and time.monotonic() - lifted < tail_s:
            frame = tail_source.grab()
            if frame is None:
                break
            f = reader.fix(frame, out.final or here, 12)
            tail.append([round(time.monotonic() - lifted, 3), round(f.x, 2), round(f.y, 2), f.reliable])
        write("tail", push=push, fixes=tail)
        if out.reason not in ("arrived", "passed", "time"):
            return False, out.final or here, out.reason
        hint = out.final or here
    return False, hint, "pushes"


def run(rt, options: dict) -> bool:
    """The dev entry: steer=noise (count=N) or steer=leg (target, back, legs, radius, start_off, runon)."""
    from android.fast_frames import source_for
    from android.minimap import MinimapReader
    from android.move import RuntimeIo
    from android.paths import android_output_dir
    try:
        mode = str(options.get("steer"))
        hint = options.get("hint") or options.get("target")
        hint = (float(hint[0]), float(hint[1]))
        map_id = str(options.get("map") or "starsea")
        count = int(options.get("count") or 100)
        target = tuple(float(v) for v in options.get("target"))
        back = options.get("back")
        back = tuple(float(v) for v in back) if back else None
        legs = int(options.get("legs") or 1)
        radius = float(options.get("radius") or 1.0)
        start_off = float(options.get("start_off") or 0.0)
        cap = float(options["cap"]) if options.get("cap") is not None else None
        taper = float(options["taper"]) if options.get("taper") is not None else None
        walk_cap = float(options.get("walk_cap") or WALK_CAP)
        tail_s = float(options.get("tail") or TAIL_S)
        params = replace(Params(), runon_u=float(options.get("runon") if options.get("runon") is not None
                                                 else RUNON_U), cap=cap, taper_u=taper, walk_cap=walk_cap)
    except (TypeError, ValueError, IndexError):
        rt.log("steer 的参数不对，没有执行。")
        return False
    if mode not in ("noise", "leg") or not 1 <= count <= NOISE_MAX or not 1 <= legs <= MAX_LEGS \
            or not 0.3 <= radius <= 3.0 or not 0 <= params.runon_u <= 3.0 or not -180 <= start_off <= 180 \
            or (cap is not None and not 0.2 <= cap <= 2.0) or not 0.3 <= tail_s <= 3.0 \
            or (taper is not None and not 1.0 <= taper <= 6.0) or not 0.15 <= walk_cap <= 0.45:
        rt.log("steer 的参数不对，没有执行。")
        return False
    if source_for(rt.controller) is None:
        rt.log("steer 需要快速截图（--fast-frames），没有执行。")
        return False
    reader = MinimapReader(map_id)
    folder = android_output_dir("android_steer", datetime.now().strftime("%Y%m%d-%H%M%S"))
    folder.mkdir(parents=True, exist_ok=True)
    out, write = _writer(folder)
    try:
        write("start", mode=mode, target=list(target), back=list(back) if back else None, legs=legs, radius=radius,
              start_off=start_off, params=params.__dict__)
        if mode == "noise":
            return noise(rt, reader, hint, count, write)
        first = rt.look_frame()  # starts and calibrates the fast channel (a look; every read kept)
        source = source_for(rt.controller)
        if first is None or source is None or not source.running:
            write("refused", why="fast frames not running")
            return False
        io = RuntimeIo(rt)
        position = hint
        for index in range(legs):
            goal = target if index % 2 == 0 or back is None else back
            started = time.monotonic()
            arrived, position, why = leg(rt, reader, io, position, goal, radius, params,
                                         start_off, write, source, tail_s)
            write("leg", i=index, goal=list(goal), arrived=arrived, why=why,
                  seconds=round(time.monotonic() - started, 2))
            if not arrived:
                return False
        return True
    finally:
        out.close()
