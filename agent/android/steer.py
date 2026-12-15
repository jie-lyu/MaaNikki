"""Dev-only closed-loop steering (speed track, lead 81): one joystick push held while its direction is corrected from
fast frames (android.fast_frames). Off by default: the product walker (android.move, the crystals task) never calls it.

The rule (the orchestrator, 2026-12-11 19:00; it replaces risk 803's restriction only inside one steered push):

- A push BEGINS as a walker step begins: on a controller frame (never a fast one) the walker's observation classified
  "hud" (move.RuntimeIo.observe), its controls clear, the minimap at its pivot and a trusted fix with the frame's own
  yaw, sent through Runtime._dispatch_touch (reservation, intent, focus, not_after, the final lift confirmed).
- WHILE the stick is held, only touch moves of contact 0 (never a lift and a new touch, never a second contact, a key
  or a tap) are decided from fast frames. Kept on every tick: the fast frame fetched and no older than FRAME_MAX_AGE_S
  when its move is posted, the HUD landmark present, the minimap fix trusted and not jumping (FixJudge); about every
  FOCUS_EVERY_S the game's focus; about every TEXT_EVERY_S the walker's text classification ("hud"). Any failing, a move not
  completed within MOVE_LIMIT_S, a stop request, or the push's bound reached (PUSH_MAX_S; a stretch crossing's own,
  risk 1005) -> the finger is lifted at once; the next decision is the caller's, on a controller frame.
- After the opening ramp the knob stays on the full ring or beyond; a correction of TURN_LIFT_DEG or more lifts
  ("reversal") instead of coming back toward the down point (risk 810; gesture.perform_steered refuses it too).

The loop (steer_push) is pure: it talks to an ``io`` (DeviceIo, or scripts/android_test_support/steer_sim.py) and
returns why it ended and one record per tick. The rest is the dev entry's driver (run): ``steer=noise`` (capture only)
and ``steer=leg`` (pushes toward ``target`` and back to ``back``, ``legs`` legs, ``start_off`` degrees off at the
start). Risks 805-806. One JSON line per tick/push/look to DATA_ROOT/logs/android/android_steer/<time>/steer.jsonl.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
import json
import math
import time

PUSH_MAX_S = 4.0  # the orchestrator's bound for one steered push (12-11)
HOLD_MARGIN_S, CROSSING_MAX_S = 0.5, 5.5  # 1005: a longer push asks the gesture for bound + margin (its STEER_MAX_S
# less PUSH_MAX_S); a stretch crossing's bound (walk_position) at most gesture.STEER_STRETCH_MAX_S less the margin
FOCUS_EVERY_S = 0.25
TEXT_EVERY_S = 1.0
FRAME_MAX_AGE_S = 0.25  # a fast frame's request to its move's post
MOVE_LIMIT_S = 0.15  # a posted move must be reported done by then (gesture.OVERRUN_S is 0.3 for scripted steps)
DEAD_BAND_DEG = 6.0  # corrections smaller than this are not sent (the yaw's noise must not wiggle the knob)
MAX_TURN_DEG_S = 240.0  # the knob's angular rate limit along the rim
TURN_LIFT_DEG = 100.0  # a larger correction lifts ("reversal"): never back toward the down point after the ramp (810)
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
    turn_lift_deg: float = TURN_LIFT_DEG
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


def stick_point(angle_deg: float, scale: float = 1.0, *, reach_of=None, centre=(212, 572), ring=73):
    """The joystick contact's point for ``angle_deg`` at ``scale`` (0..1) of the push's full reach (move.joystick_reach
    by default: the walker's over-travel, never below the ring)."""
    reach = reach_of(angle_deg) if reach_of is not None else 1.0
    radius = scale * reach * ring
    a = math.radians(angle_deg)
    return (round(centre[0] + radius * math.cos(a)), round(centre[1] + radius * math.sin(a)))


# ---- the loop ----

@dataclass
class Outcome:
    reason: str  # arrived, passed, time, blocked, not_converging, lost, jump, heading, hud, screen, focus, fetch,
    # stale, move_failed, move_overrun, aborted, ticks
    ticks: list = field(default_factory=list)
    final: tuple | None = None  # the last trusted fix (x, y)
    clean: bool = True  # False: a move failed or overran (the input is not confirmed)
    passes: list = field(default_factory=list)  # the route numbers of the goals passed on inside the push (risk 1015)


class _Knob:
    """Where contact 0 is held: its angle and scale; moves go through ``io.move`` (False: failed, None: overran)."""

    def __init__(self, io, params, reach_of):
        self.io, self.params, self.reach_of = io, params, reach_of
        self.angle, self.scale, self.point, self.last_move = None, 0.0, None, None
        self.moves = 0

    def _send(self, angle, scale):
        point = stick_point(angle, scale, reach_of=self.reach_of)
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

    def reassert(self):
        """The held point said again: 1 px off and back (gesture.with_reassert's pair)."""
        x, y = self.point
        for point in ((x + 1, y), (x, y)):
            result = self.io.move(point)
            if result is not True:
                return result
        self.last_move = self.io.now()
        return True


def steer_push(io, start, target, radius, initial_angle, params: Params = Params(), *, reach_of=None,
               judge=None) -> Outcome:
    """One steered push: contact 0 is already down at the joystick's centre (the caller's io.down); ramp out to
    ``initial_angle`` and steer toward ``target`` (map units) until within ``radius`` + params.runon_u, or a check
    fails. Never lifts: the caller lifts in ``finally`` whatever this returns or raises. ``start``: the deciding
    controller frame's fix (x, y). ``judge(start, target, t0, params)``: what each tick's fix means (FixJudge unless given)."""
    p = params
    out = Outcome("ticks")
    knob = _Knob(io, p, reach_of)
    t0 = io.now()
    out.began = t0  # the held time (the walker's step seconds) runs from here to lifted_at
    moved = knob.ramp(initial_angle)
    if moved is not True:
        out.reason, out.clean = ("move_failed" if moved is False else "move_overrun"), False
        return out
    last_focus = last_text = t0  # the deciding frame's checks stand for the push's start
    judge = (judge or FixJudge)(start, target, t0, p)
    out.final = judge.hint()
    history = [(t0, out.final, math.hypot(target[0] - out.final[0], target[1] - out.final[1]))]
    aim = bearing(target[0] - out.final[0], target[1] - out.final[1])
    best, misses = history[0][2], 0
    for _ in range(MAX_TICKS):
        tick = {}
        now = io.now()
        tick["t"] = round(now - t0, 3)
        if io.abort():
            return _end(out, tick, "aborted")
        if now - t0 >= p.max_s:
            return _end(out, tick, "time")
        if now - last_focus >= p.focus_every_s:
            began = io.now()
            focused = io.focus()
            tick["focus_ms"] = round((io.now() - began) * 1000, 1)
            last_focus = io.now()
            if not focused:
                return _end(out, tick, "focus")
        requested = io.now()
        frame = io.grab()
        tick["fetch_ms"] = round((io.now() - requested) * 1000, 1)
        if frame is None:
            return _end(out, tick, "fetch")
        began = io.now()
        if not io.hud(frame):
            return _end(out, tick, "hud")
        tick["hud_ms"] = round((io.now() - began) * 1000, 1)
        began = io.now()
        fix = io.fix(frame, judge.hint())
        tick["fix_ms"] = round((io.now() - began) * 1000, 1)
        judged = judge.judge(io, tick, fix, requested, knob.angle)
        if isinstance(judged, str):  # the judge ends the push (the position lost, a named stretch passed)
            return _end(out, tick, judged)
        here, now, sure, *leg = judged  # sure: steer, judge arrival from here; else blind (aim held)
        if leg:  # the judge passed the target on to the next goal (pass=on, steer_tracked.Passes, risk 1015): steer on
            (start, target, radius, number), best = leg[0], math.inf  # a new leg: its own nearest approach
            history = [(t, xy, math.hypot(target[0] - xy[0], target[1] - xy[1])) for t, xy, _ in history]  # window kept
            out.passes.append(number)
        if sure:
            out.final = here
        if here is not None:  # None: on a named stretch, whose own bounds rule (android.steer_tracked)
            remaining = math.hypot(target[0] - here[0], target[1] - here[1])
            best = min(best, remaining) if sure else best
            history.append((now, here, remaining))
            tick["remaining"] = round(remaining, 2)
            tick["xtrack"] = round(cross_track(start, target, here), 2)
            if sure and remaining <= radius + p.runon_u and not judge.passing:  # a target to pass: no lift short of it
                return _end(out, tick, "arrived")
            if sure and remaining < PASSED_NEAR_U + radius and remaining > best + PASSED_U:
                return _end(out, tick, "passed")
            if now - t0 >= p.stall_grace_s + p.stall_window_s:
                back = _at_or_before(history, now - p.stall_window_s)
                if back is not None and math.hypot(here[0] - back[1][0], here[1] - back[1][1]) < p.stall_min_u:
                    return _end(out, tick, "blocked")
            if now - t0 >= p.stall_grace_s + p.converge_window_s:
                back = _at_or_before(history, now - p.converge_window_s)
                if back is not None and back[2] - remaining < p.converge_min_u:
                    return _end(out, tick, "not_converging")
        aim = judge.aim(aim, here, sure, target)  # blind: the world aim held (a stretch crossing's: steer_tracked)
        if fix.heading is None:
            misses += 1
            tick["heading_miss"] = misses
            if misses >= p.heading_misses:
                return _end(out, tick, "heading")
            result = True
        else:
            misses = 0
            wanted = screen_angle(aim, judge.heading(requested, fix.heading, tick))  # the yaw steered on (1025, 1017)
            diff = signed_diff(wanted, knob.angle)
            tick["want"] = round(wanted, 1)
            age = io.now() - requested
            tick["age_ms"] = round(age * 1000, 1)
            if age > p.frame_max_age_s:
                return _end(out, tick, "stale")
            result = True
            if abs(diff) >= p.turn_lift_deg:
                return _end(out, tick, "reversal")
            if abs(diff) >= p.dead_band_deg:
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
            out.clean = False
            return _end(out, tick, "move_failed" if result is False else "move_overrun")
        if io.now() - last_text >= p.text_every_s:  # after the move: its cost never ages the frame a move is decided on
            began = io.now()
            ok, kind = io.text_ok(frame)
            tick["text"] = kind
            tick["text_ms"] = round((io.now() - began) * 1000, 1)
            last_text = io.now()
            if not ok:
                return _end(out, tick, "screen")
        out.ticks.append(tick)
    out.reason = "ticks"
    return out


def _bound(judge, start, target, ordinary) -> float:  # a stretch crossing's bound granted to this push (1005)
    return min(CROSSING_MAX_S, judge.bound(start, target, ordinary)) if hasattr(judge, "bound") else ordinary


class FixJudge:
    """Today's tick rule (risks 807-808, moved verbatim from steer_push): a ridge reading resolved (_ridge_resolved),
    the fix trusted and not jumping, else the push lifts ("lost", "jump"); or (here, now, True)."""
    passing = False  # never passes a target on (steer_tracked.TrackedJudge with pass=on, risk 1015)

    def __init__(self, start, target, t0, params):
        self.prev, self.prev_t = (float(start[0]), float(start[1])), t0  # the last trusted fix and its time
        self.target, self.t0, self.params = target, t0, params

    def hint(self):
        return self.prev

    def aim(self, aim, here, sure, target):
        return bearing(target[0] - here[0], target[1] - here[1]) if sure else aim

    def heading(self, t, yaw, tick):  # the reading as is (steer_tracked.TrackedJudge leads and filters it)
        return yaw

    def judge(self, io, tick, fix, requested, angle):
        tick["fix"] = [round(fix.x, 2), round(fix.y, 2)]
        tick["yaw"] = None if fix.heading is None else round(fix.heading, 1)
        # the fast fix's own numbers (12-11 21:23: untrusted fast fixes by route 2's 38): score, method, trust, candidate
        tick["score"], tick["method"], tick["ok"] = round(float(fix.score), 3), fix.method, bool(fix.reliable)
        if getattr(fix, "candidate", None) is not None:
            tick["candidate"] = [round(float(v), 2) for v in fix.candidate]
        if getattr(fix, "ridge", None) is not None:  # a ridge reading (risk 808): resolved as the walker resolves it
            tick["ridge"] = True  # (move.resolve_ridge) against this push's prediction: the last trusted fix moved
            # toward the target by the walker's step model over the time since that fix (move.expected_distance from
            # the push's start), inside move.ridge_gate of it; a candidate outside stays untrusted and the push lifts
            fix, why = _ridge_resolved(fix, self.prev, self.prev_t, requested, self.t0, self.target)
            tick["ridge_ok"] = bool(fix.reliable)
            if fix.reliable:  # the tick's own numbers become the resolved fix's (the reading's position kept)
                tick["ridge_raw"] = tick["fix"]
                tick["fix"] = [round(fix.x, 2), round(fix.y, 2)]
                tick["score"], tick["method"], tick["ok"] = round(float(fix.score), 3), fix.method, True
            if why is not None:
                tick["ridge_why"] = why
        if not fix.reliable:
            return "lost"
        here = (float(fix.x), float(fix.y))
        now = io.now()
        step = math.hypot(here[0] - self.prev[0], here[1] - self.prev[1])
        if step > self.params.jump_speed_u_s * max(0.0, now - self.prev_t) + self.params.jump_slack_u:
            tick["step_u"] = round(step, 2)
            return "jump"
        self.prev, self.prev_t = here, now
        return here, now, True


def _ridge_resolved(fix, prev, prev_t, at, t0, target):
    """move.resolve_ridge with the push's prediction for a frame requested at ``at``: ``prev`` (the last trusted fix,
    taken at ``prev_t``) moved toward ``target`` by move.expected_distance's displacement between those times since
    the push began (``t0``); the gate move.ridge_gate of that displacement."""
    from android.move import expected_distance, resolve_ridge, ridge_gate
    ahead = max(0.0, expected_distance(at - t0) - expected_distance(prev_t - t0))
    world = math.radians(bearing(target[0] - prev[0], target[1] - prev[1]))
    predicted = (prev[0] + ahead * math.sin(world), prev[1] - ahead * math.cos(world))
    return resolve_ridge(fix, (predicted, ridge_gate(ahead)))


def _end(out, tick, reason):
    out.reason = reason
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
        12-11 22:18 one came with black bottom and right edges (game_view.is_clipped_game_frame), and the fix's frame
        check raised through the hold (risk 809)."""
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


def send_push(rt, obs_frame, start, target, radius, initial_angle, not_after, reader, params=Params(), judge=None):
    """One steered push decided on controller frame ``obs_frame`` (fix ``start``) via rt.steered: (sent, Outcome or None)."""
    params = replace(params, max_s=min(_bound(judge, start, target, PUSH_MAX_S), params.max_s))  # a NaN: the bound
    from android.move import joystick_reach
    source = ready(rt, obs_frame, params)
    fields = {"gesture": "steer", "target": [round(target[0], 2), round(target[1], 2)], "radius": radius,
              "angle": round(initial_angle, 1), "max_s": params.max_s}

    def drive(move):
        out = steer_push(DeviceIo(rt, source, reader, move), start, target, radius, initial_angle, params,
                         reach_of=joystick_reach, judge=judge)
        out.lifted_at = time.monotonic()  # the lift follows at once (perform_steered's finally)
        return out

    sent, out = rt.steered(drive, source_frame=obs_frame, not_after=not_after, fields=fields,  # a longer push's limit:
                           **({"limit": params.max_s + HOLD_MARGIN_S} if params.max_s > PUSH_MAX_S else {}))
    return bool(sent), out


# ---- the walker's chain (risk 807) ----
# The walker's ground legs as steered pushes (12-11 21:00, lead 82; dev only): crystal_walk's steer=chain (walk= and
# --fast-frames) gives the walk's io a ``steer`` (walk_probe.chain_steer, the one dev door). move.Walker calls it in
# place of a plain ground step toward a plain waypoint (Walker._steerable): every push begun on the walker's controller
# frame after all of its checks; the walker judges the next controller frame after the lift by its own rules.
CHAIN_RUNON_U = 1.2  # lead 81's measured run-on at the hub: 1.2-1.9 u after the lift (inertia + the minimap's lag)


def chain(rt, reader, write, params=None, judge=None):
    """push(frame, start, target, radius, angle, max_s, not_after) for move.Walker: None when the fast channel is not
    ready (ready() refused: nothing sent, the walker sends its own step); else a dict with sent, reason, held_s (the
    contact's hold, down to the lift), final (the last trusted fast fix or None), clean, ticks, rate. ``judge``: steer_push's
    (steer_tracked; FixJudge when None): a push longer than ``params`` allows only by its ``bound`` (_bound)."""
    from android.target import UnsupportedInput
    base = params or replace(Params(), runon_u=CHAIN_RUNON_U)

    def push(frame, start, target, radius, angle, max_s, not_after):
        p = replace(base, max_s=max(0.0, min(_bound(judge, start, target, base.max_s), float(max_s))))
        try:
            ready(rt, frame, p)
        except UnsupportedInput as error:
            write("chain_refused", why=str(error), target=[round(v, 2) for v in target])
            return None
        sent, out = send_push(rt, frame, start, target, radius, angle, not_after, reader, p,
                              **({"judge": judge} if judge is not None else {}))  # the default call as before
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
            **({"stretch_final": e["estimate"]} if (e := next((x for x in reversed(out.ticks) if "estimate" in x), {})).get("stretch") else {}),
            "ticks": len(out.ticks), "rate": round(len(out.ticks) / held, 1) if held else None,
            **({"passes": list(out.passes)} if out.passes else {})}  # pass=on only (risk 1015)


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
        write("push", push=push, sent=sent, reason=out.reason if out else None, target=list(target),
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
        tail_s = float(options.get("tail") or TAIL_S)
        params = replace(Params(), runon_u=float(options.get("runon") if options.get("runon") is not None
                                                 else RUNON_U))
    except (TypeError, ValueError, IndexError):
        rt.log("steer 的参数不对，没有执行。")
        return False
    if mode not in ("noise", "leg") or not 1 <= count <= NOISE_MAX or not 1 <= legs <= MAX_LEGS \
            or not 0.3 <= radius <= 3.0 or not 0 <= params.runon_u <= 3.0 or not -180 <= start_off <= 180 \
            or not 0.3 <= tail_s <= 3.0:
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
