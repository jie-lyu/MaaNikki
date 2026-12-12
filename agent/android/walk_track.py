"""Continuous position tracking from minimap fixes (the walker's perception rebuild, step one; risk 1000).

A pure model: no I/O, no clock of its own (every call carries its time ``t``, seconds on any monotonic scale), no
walker state, no input. It is fed observations (a minimap fix with the locator's own trust and score, a yaw, or
nothing) and input events (a push begins: its speed class and the stick's screen angle; the finger lifts) and keeps
one estimate: a position, a velocity, an uncertainty radius, the age of the last fix it believed, and a state.

Gating: a fix is believed only when it lies within what the character can have moved since the last believed fix:
the integral of the motion's speed bound (run, walk, float, standing; the run-on after a lift) over the time since
that fix, widened by the minimap's lag (a fix shows where the character was up to FIX_LAG_S earlier), plus the fix
noise. An inconsistent fix is rejected and counted, never believed. A reading the locator itself does not trust
(a candidate, e.g. on a ridge) is taken only within a tight gate around the prediction of a trusted estimate.

Lost (sticky until the caller re-anchors; the tracker never re-anchors by itself to a far place): no believed fix
for STALE_S; LOST_REJECTIONS rejected fixes in a row; or ELSEWHERE_FIXES rejected fixes in a row that agree with
each other (the character is somewhere the motion cannot explain: a respawn, a teleport, a wrong anchor). What
then happens (look again, re-anchor, stop) is the walker's decision.

Heading: the camera yaw read off the minimap and, beside it, the yaw implied by the motion itself (the bearing of
the believed fixes over a straight chord of at least HEADING_SPAN_U while one push held the stick at one screen
angle); the minimap's when fresh, otherwise the motion's.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math

# ---- motion bounds (map units u, seconds s); the evidence is route 2's hub, 12-11 22:17-22:33 (speed handover) ----
RUN_MAX_U_S = 8.0  # full ring 6.5-7.2 u/s, partial ring (0.52-1.0) 5.3-6.7 u/s: the largest measured +10 %
WALK_MAX_U_S = 2.0  # half ring (0.3-0.45): 1.46-1.67 u/s
FLOAT_MAX_U_S = 5.5  # the walker's float model 4.41 u/s x hold + 0.37 u; landings within max(2.0 u, 20 %) along
FLOAT_LANDING_S = 3.0  # air after a float's lift (route 2 floats 12/21/25 on 12-11: last air frame 1.0-2.1 s)
STAND_U_S = 0.3  # no push: the character stands; slack for a slope's slide and the camera (not measured)
RUNON_RUN_U = 2.6  # after a run push's lift: 1.25-2.55 u including the minimap's lag (82 arrivals 0.70-2.89 u
RUNON_WALK_U = 0.8  # from the lift tick's fix: the lag is also covered by FIX_LAG_S); after a walk: 0.5-0.67 u
FIX_LAG_S = 0.35  # a fix shows the character up to this much earlier (fast frames repeat a fix for 3-4 ticks)
FIX_NOISE_U = 1.2  # two fixes of one standing place differ by up to this (one minimap cell is about 0.6 u)

# ---- the corridor: a push with the walker's model (its bearing and expected distance) ----
# 12-11 route 2, 401 ordinary steps: the after-fix lay within 3.91 u of the model's end point; along the bearing
# from 3.91 u short (a blocked step: did not move) to 2.72 u over; sideways at most 3.34 u (p99 1.48)
CORRIDOR_OVER_U = 3.5  # past the model's end point (the floats' own tolerance: max(2.0 u, 20 %), see the fraction)
CORRIDOR_OVER_FRACTION = 0.2
CORRIDOR_SIDE_U = 4.0  # either side of the push's line
CORRIDOR_BACK_U = FIX_NOISE_U  # behind the push's start

# ---- belief and loss ----
CANDIDATE_GATE_U = 1.5  # an untrusted reading's candidate is taken within this of a trusted estimate's prediction
TRUST_AGE_S = 0.5  # the estimate is "trusted" while its last believed fix is at most this old (6 fast-frame ticks)
TRUST_RADIUS_U = 3.0  # ... or while the reach since that fix is at most this (standing: the reach grows slowly)
STALE_S = 15.0  # no believed fix for this long: lost (the longest float episode with its landing wait is ~12 s)
LOST_REJECTIONS = 6  # rejected fixes in a row: lost (about 0.45 s of fast frames at 13 Hz)
ELSEWHERE_FIXES = 3  # rejected fixes in a row agreeing within ELSEWHERE_SPREAD_U: lost, "elsewhere"
ELSEWHERE_SPREAD_U = 1.5
VELOCITY_WINDOW_S = 0.6  # the velocity is the believed fixes' displacement over this window
PREDICT_MAX_S = 0.5  # the prediction carries the velocity at most this far
RUNON_CARRY_S = {"run": 0.29, "walk": 0.35, "float": 0.0}  # after a lift the velocity carries on this long: the
# run-on from the lift tick's fix to rest, median 1.87 u at 6.5 u/s (82 arrivals, 12-11); walk 0.5-0.67 u at 1.5 u/s
HISTORY = 64  # believed fixes kept (about 5 s of fast frames)

# ---- heading ----
HEADING_SPAN_U = 2.0  # the motion's bearing is taken over a chord at least this long (fix noise ~0.6 u: <= 17 deg)
HEADING_WINDOW_S = 1.5  # ... of the fixes within this time
HEADING_DEVIATION_U = 1.0  # every fix between within this of the chord (a curve or a turn gives no bearing)
YAW_FRESH_S = 0.5  # the minimap's yaw is trusted while read within this
HEADING_AGREE_DEG = 25.0

RUN, WALK, FLOAT = "run", "walk", "float"
_SPEED = {RUN: RUN_MAX_U_S, WALK: WALK_MAX_U_S, FLOAT: FLOAT_MAX_U_S}
_RUNON = {RUN: RUNON_RUN_U / RUN_MAX_U_S, WALK: RUNON_WALK_U / WALK_MAX_U_S, FLOAT: FLOAT_LANDING_S}

TRUSTED, COASTING, LOST, NONE = "trusted", "coasting", "lost", "none"


@dataclass(frozen=True)
class Observation:
    """One frame's minimap reading. ``fix`` (x, y) or None; ``trusted`` the locator's own verdict (a False reading
    with a position is a candidate); ``score`` the locator's score (kept, not used to gate); ``yaw`` or None."""
    t: float
    fix: tuple | None
    trusted: bool = True
    score: float | None = None
    yaw: float | None = None


@dataclass(frozen=True)
class Estimate:
    state: str  # TRUSTED (a recent fix or a small reach), COASTING (neither), LOST, NONE (no anchor yet)
    position: tuple | None
    velocity: tuple  # u/s
    radius_u: float  # where the character can be: FIX_NOISE_U + the reach since the last believed fix
    age_s: float | None  # since the last believed fix
    why: str = ""  # LOST's reason: "stale", "rejections", "elsewhere"


@dataclass(frozen=True)
class Heading:
    minimap: float | None  # the last yaw read, if read within YAW_FRESH_S
    motion: float | None  # the yaw implied by the motion's bearing and the held screen angle
    source: str  # "minimap", "motion" or "" (none trusted)
    agree: bool | None  # both present and within HEADING_AGREE_DEG

    @property
    def yaw(self):
        return self.minimap if self.source == "minimap" else self.motion if self.source == "motion" else None


def _dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _bearing(dx: float, dy: float) -> float:
    """0 = map up (y decreasing), clockwise (move.bearing)."""
    return math.degrees(math.atan2(dx, -dy)) % 360


def _turn(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


class Tracker:
    """See the module docstring. Times must not go backwards (ValueError)."""

    def __init__(self):
        self._t = -math.inf
        self._segments = [(-math.inf, STAND_U_S)]  # (from t, speed bound u/s), in time order
        self._push = None  # (kind, screen angle or None, angle since t) while a push is held
        self._lift = None  # (t, kind) of the last lift
        self._corridor = None  # ((x, y) start, bearing deg, length u, expected u, t) of the push the walker modelled
        self._fixes = deque(maxlen=HISTORY)  # believed (t, x, y)
        self._yaw = None  # (t, yaw)
        self._rejected = []  # the current run of rejected fixes
        self.state, self.why = NONE, ""
        self.counts = {"accepted": 0, "rejected": 0, "unread": 0, "candidates": 0, "candidates_refused": 0}

    # ---- inputs ----
    def _clock(self, t: float):
        if t < self._t:
            raise ValueError(f"time went back: {t} < {self._t}")
        self._t = t

    def push(self, t: float, kind: str, screen_angle: float | None = None, bearing: float | None = None,
             expect_u: float | None = None):
        """A push begins (or the held push changes its class or angle): ``kind`` RUN, WALK or FLOAT. With the
        walker's model of it (``bearing``, world degrees, and ``expect_u``, the modelled distance), the fixes until
        the next push must also lie in the corridor along that line from the last believed fix."""
        if kind not in _SPEED:
            raise ValueError(f"unknown push kind {kind!r}")
        self._clock(t)
        self._corridor = None
        if bearing is not None and expect_u is not None and self._fixes:
            over = max(CORRIDOR_OVER_U, CORRIDOR_OVER_FRACTION * float(expect_u))
            self._corridor = (self._fixes[-1][1:], float(bearing), float(expect_u) + over, float(expect_u), t)
        held = self._push
        since = held[2] if held and held[0] == kind and held[1] == screen_angle else t
        self._push = (kind, screen_angle, since)
        self._set_speed(t, _SPEED[kind])

    def lift(self, t: float):
        """The finger lifts: the speed bound stays for the run-on (a float's landing), then the character stands."""
        self._clock(t)
        kind = self._push[0] if self._push else None
        self._push, self._lift = None, (t, kind)
        self._set_speed(t if kind is None else t + _RUNON[kind], STAND_U_S, now=t)

    def _set_speed(self, start: float, speed: float, now: float | None = None):
        """From ``start`` on the bound is ``speed``; a bound queued for after ``now`` (a run-on's end) is dropped."""
        now = start if now is None else now
        while len(self._segments) > 1 and self._segments[-1][0] > now:
            self._segments.pop()
        self._segments.append((start, speed))

    def anchor(self, t: float, position):
        """The walker's decision: the character is at ``position`` (a start, a respawn, a teleport). Clears LOST."""
        self._clock(t)
        self._fixes.clear()
        self._fixes.append((t, float(position[0]), float(position[1])))
        self._rejected.clear()
        self._corridor = None
        self.state, self.why = TRUSTED, ""

    # ---- the reach ----
    def reach(self, t0: float, t1: float) -> float:
        """The largest distance the character can cover between ``t0`` and ``t1`` by the speed bounds."""
        total = 0.0
        for i, (start, speed) in enumerate(self._segments):
            end = self._segments[i + 1][0] if i + 1 < len(self._segments) else math.inf
            lo, hi = max(start, t0), min(end, t1)
            if hi > lo:
                total += speed * (hi - lo)
        return total

    def _radius(self, t: float) -> float:
        last = self._fixes[-1][0]
        return FIX_NOISE_U + self.reach(last - FIX_LAG_S, t)

    def _prune(self):
        if not self._fixes:
            return
        keep_from = self._fixes[-1][0] - FIX_LAG_S - HEADING_WINDOW_S
        while len(self._segments) > 1 and self._segments[1][0] <= keep_from:
            self._segments.pop(0)

    # ---- observations ----
    def observe(self, obs: Observation) -> str:
        """Feed one reading; returns "accepted", "candidate", "rejected", "refused" (an untrusted reading not taken),
        "unread" (no position) or "lost" (the tracker is lost; nothing is taken)."""
        self._clock(obs.t)
        if obs.yaw is not None:
            self._yaw = (obs.t, float(obs.yaw))
        self._check_stale(obs.t)
        if obs.fix is None:
            self.counts["unread"] += 1
            return "unread"
        here = (float(obs.fix[0]), float(obs.fix[1]))
        if self.state == LOST:
            return "lost"
        if not self._fixes:  # the first trusted reading anchors (the walker's start look already stands there)
            if not obs.trusted:
                self.counts["candidates_refused"] += 1
                return "refused"
            self.anchor(obs.t, here)
            self.counts["accepted"] += 1
            return "accepted"
        if not obs.trusted:
            est = self.estimate(obs.t)
            if est.state == TRUSTED and _dist(here, est.position) <= CANDIDATE_GATE_U:
                self._believe(obs.t, here)
                self.counts["candidates"] += 1
                return "candidate"
            self.counts["candidates_refused"] += 1
            return "refused"
        if _dist(here, self._fixes[-1][1:]) <= self._radius(obs.t) and self._in_corridor(here):
            self._believe(obs.t, here)
            self.counts["accepted"] += 1
            return "accepted"
        self.counts["rejected"] += 1
        self._rejected.append(here)
        self._check_rejections()
        return "rejected"

    def _in_corridor(self, here) -> bool:
        if self._corridor is None:
            return True
        (x0, y0), bearing, length, _, _ = self._corridor
        b = math.radians(bearing)
        dx, dy = here[0] - x0, here[1] - y0
        along = dx * math.sin(b) - dy * math.cos(b)  # map up is y decreasing (_bearing)
        side = abs(dx * math.cos(b) + dy * math.sin(b))
        return -CORRIDOR_BACK_U <= along <= length and side <= CORRIDOR_SIDE_U

    def _believe(self, t: float, here):
        self._fixes.append((t, here[0], here[1]))
        self._rejected.clear()
        self._prune()

    def _check_stale(self, t: float):
        if self.state == TRUSTED and self._fixes and t - self._fixes[-1][0] > STALE_S:
            self.state, self.why = LOST, "stale"

    def _check_rejections(self):
        run = self._rejected
        if len(run) >= ELSEWHERE_FIXES:
            last = run[-ELSEWHERE_FIXES:]
            mx, my = sum(p[0] for p in last) / len(last), sum(p[1] for p in last) / len(last)
            if all(_dist(p, (mx, my)) <= ELSEWHERE_SPREAD_U for p in last):
                self.state, self.why = LOST, "elsewhere"
                return
        if len(run) >= LOST_REJECTIONS:
            self.state, self.why = LOST, "rejections"

    # ---- outputs ----
    def velocity(self) -> tuple:
        if len(self._fixes) < 2:
            return (0.0, 0.0)
        t1, x1, y1 = self._fixes[-1]
        older = [f for f in self._fixes if t1 - f[0] <= VELOCITY_WINDOW_S]
        t0, x0, y0 = older[0]
        if t1 - t0 <= 0:
            return (0.0, 0.0)
        return ((x1 - x0) / (t1 - t0), (y1 - y0) / (t1 - t0))

    def estimate(self, t: float) -> Estimate:
        """The estimate at ``t`` (not before the last input; nothing is changed except the stale check)."""
        self._clock(t)
        self._check_stale(t)
        if not self._fixes:
            return Estimate(NONE, None, (0.0, 0.0), math.inf, None)
        last_t, x, y = self._fixes[-1]
        ahead, (vx, vy) = 0.0, (0.0, 0.0)
        corridor = self._corridor
        if corridor is not None and last_t <= corridor[4] and self._push is None:
            (x0, y0), bearing, _, expected, _ = corridor  # no fix since the modelled push: the model's end point
            b = math.radians(bearing)
            x, y = x0 + expected * math.sin(b), y0 - expected * math.cos(b)
        elif self._push is not None:
            ahead, (vx, vy) = min(max(0.0, t - last_t), PREDICT_MAX_S), self.velocity()
        elif self._lift is not None and self._lift[1] is not None and self._lift[0] >= last_t:
            lifted, kind = self._lift  # the run-on: the velocity before the lift, carried RUNON_CARRY_S past it
            ahead = min(lifted - last_t, PREDICT_MAX_S) + min(max(0.0, t - lifted), RUNON_CARRY_S[kind])
            vx, vy = self.velocity()
        position = (x + vx * ahead, y + vy * ahead)
        radius = self._radius(t)
        if self.state == LOST:
            return Estimate(LOST, position, (vx, vy), radius, t - last_t, self.why)
        state = TRUSTED if t - last_t <= TRUST_AGE_S or radius <= TRUST_RADIUS_U else COASTING
        return Estimate(state, position, (vx, vy), radius, t - last_t)

    def motion_bearing(self, t: float, since: float = -math.inf) -> float | None:
        """The bearing from the oldest to the newest believed fix within HEADING_WINDOW_S of ``t`` (and not before
        ``since``) when they are at least HEADING_SPAN_U apart and every fix between lies within HEADING_DEVIATION_U
        of that line (a curve gives no bearing); else None."""
        fixes = [f for f in self._fixes if t - f[0] <= HEADING_WINDOW_S and f[0] >= since]
        if len(fixes) < 2:
            return None
        (_, x0, y0), (_, x1, y1) = fixes[0], fixes[-1]
        chord = math.hypot(x1 - x0, y1 - y0)
        if chord < HEADING_SPAN_U:
            return None
        for _, x, y in fixes[1:-1]:
            if abs((x - x0) * (y1 - y0) - (y - y0) * (x1 - x0)) / chord > HEADING_DEVIATION_U:
                return None
        return _bearing(x1 - x0, y1 - y0)

    def heading(self, t: float) -> Heading:
        minimap = self._yaw[1] if self._yaw and t - self._yaw[0] <= YAW_FRESH_S else None
        motion = None
        held = self._push
        if held and held[1] is not None:  # only fixes that show this angle's motion (FIX_LAG_S after it was set)
            bearing = self.motion_bearing(t, since=held[2] + FIX_LAG_S)
            if bearing is not None:
                motion = (bearing - held[1] + 270.0) % 360.0  # move.screen_angle solved for the yaw
        agree = None if minimap is None or motion is None else _turn(minimap, motion) <= HEADING_AGREE_DEG
        source = "minimap" if minimap is not None else "motion" if motion is not None else ""
        return Heading(minimap, motion, source, agree)
