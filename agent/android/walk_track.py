"""Continuous position tracking from minimap fixes (the walker's perception rebuild, step one; risk 1000).

A pure model: no I/O, no clock of its own (every call carries its time ``t``, seconds on any monotonic scale), no
walker state, no input. It is fed observations (a minimap fix with the locator's own trust and score, a yaw, or
nothing) and input events (a push begins: its speed class and the stick's screen angle; the finger lifts; the
walker's own anchor) and keeps one estimate: a position, a velocity, an uncertainty radius, the age of the last
fix it believed, and a state.

Terms. The *reach* R(t0, t1) is the integral of the commanded motion's speed bound (run, walk, float, standing;
a run-on or a float's landing after a lift) over [t0, t1]. A fix shows where the character was up to FIX_LAG_S
earlier; two readings of one place differ by up to FIX_NOISE_U. The *anchor* A is the walker's ``anchor()`` (or
the first trusted reading); it never moves by itself. A *new* trusted fix is a trusted reading that differs from
the last believed one.

Invariants (the tests check each over generated sequences; the code obeys them):
  I1  Bounded by the motion. Every believed fix f lies within R(A.t - FIX_LAG_S, f.t) + FIX_NOISE_U of the anchor
      (the lag and noise granted once per anchor, however long the walk) and within R(g.t - FIX_LAG_S, f.t) +
      FIX_NOISE_U of every kept believed fix g (the short-term bound; a pair allowance, never chained), and inside
      the corridor of a push the walker modelled. The estimate's position at t lies within R(L.t, t) of the last
      believed fix L, hence within the anchor's bound: the velocity is clamped to the largest speed bound and a
      model's end point to the reach of the push itself (from its start through its run-on).
  I2  Only a new trusted fix that passes I1 is believed or resets the age; only ``anchor()`` moves A. A candidate (a
      reading the locator does not trust, e.g. on a ridge) must pass I1 too and lie within CANDIDATE_GATE_U of a
      trusted estimate; it refines the position inside the reach, never extends it, and at most CANDIDATE_RUN in
      a row are taken. In a declared candidate zone (``candidate_zone``, risk 1007) a candidate is judged as a trusted
      reading is and must keep to one track besides (walk_zone's header restates I2 there); nowhere else.
  I3  Freshness is new information. A reading identical to the last believed fix is "repeated": it neither renews
      the age nor clears the rejection run (it still constrains: the next fix must be consistent with it as seen at
      its own time), whatever the locator's trust. The same reading for FROZEN_S of one continuously held push:
      lost, "frozen". Likewise a reading identical to one rejected since the last believed fix is "rejected_again",
      whatever the locator's trust: it changes nothing of the position's bookkeeping (a yaw it carries is read as
      any reading's), so time alone never turns a refused place into a believed one, nor counts it twice towards
      loss (risk 1003: a one-update spike read 1-3 times; a far place read unchanged for ever: lost at STALE_S).
      A named stretch judges its readings by its own rules (below), a reading rejected before it included.
  I4  Lost is reachable from every anchored state in bounded time: STALE_S after the last new trusted fix (">="),
      whatever arrives meanwhile; sooner by LOST_REJECTIONS rejections in a row or ELSEWHERE_FIXES that agree with
      each other (a respawn, a teleport, a wrong anchor). Lost is sticky until ``anchor()``; the tracker never
      re-anchors itself to a far place. What then happens (look, re-anchor, stop) is the walker's decision.
  I5  Non-finite input is refused before any state changes: a time (also a reader's), an anchor or a push
      argument raises ValueError; a reading's fix, score or yaw makes the observation "invalid" (only the count
      changes).

A named stretch (``stretch(t, start, end)``, risk 1001): a piece of the way, the line ``start`` -> ``end``, on which
the minimap's match is known to give coherent wrong tracks (12-11, route 2 between points 37 and 38: two parallel
tracks 2.3-4.2 u apart, equally high scores, flips every 0.2-2.0 s, all flagged as ridge readings). On it:
  - the estimate is dead reckoning along the line from the estimate when it was named, at STRETCH_SPEED_U_S of the
    held push (a lift carries it RUNON_CARRY_S on), never past ``end``; I1's clamp to the reach still applies;
  - every reading that does not lie past ``end`` along the line is "stretch": no belief, no refinement, no rejection,
    no repeat (so no frozen), the age keeps growing;
  - re-anchoring (I2 restated): only readings past ``end`` (strictly), trusted or candidate, each passing I1 (the
    reach from the anchor and every kept fix, the corridor), pairwise within the reach of each other, smooth (each new
    position within REANCHOR_SIDE_U of the run's direction and turning at most REANCHOR_TURN_DEG from it; the
    direction from the latest position at least FIX_NOISE_U back), an unread frame not breaking it,
    spanning REANCHOR_RUN_S with more than REANCHOR_CHANGES positions and REANCHOR_PROGRESS_U of progress along the
    line, ending REANCHOR_PROGRESS_U past the last believed fix along it (I3: no place read again), move the anchor, to the run's last reading (the push's corridor stays); nothing else does but ``anchor()``.
    A reading past ``end`` that fails I1 is refused (not a rejection); it, a reading not past ``end`` and one that is
    not smooth after the run start the run again;
  - loss (I4 restated): STALE_S still counts from the last believed fix through the stretch; besides, when the dead
    reckoning has reached ``end`` and REANCHOR_WITHIN_S passes without a re-anchor: lost, "stretch".
A stretch longer than STRETCH_MAX_U is refused (ValueError), and so is one named while another is open, without a
tracking estimate, or with the estimate already at or past its end. Coordinates are map units (hundreds to a few
thousand): far beyond, floating-point rounding can exceed I1's clamp (review note). The caller decides where stretches are (the tracker knows no route) and the hints it reads with.

Heading: the camera yaw read off the minimap and, beside it, the yaw implied by the motion itself (the bearing of
the believed fixes over a straight chord of at least HEADING_SPAN_U while one push held the stick at one screen
angle); the minimap's when fresh, otherwise the motion's.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math

from android.walk_zone import Zones, off_line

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
MAX_SPEED_U_S = max(RUN_MAX_U_S, WALK_MAX_U_S, FLOAT_MAX_U_S)
_EPS = 1e-9  # time comparisons at a deadline (15.0 - 1.4 + 1.4 is not 15.0 in floating point)

# ---- the corridor: a push with the walker's model (its bearing and expected distance) ----
# 12-11 route 2, 401 ordinary steps: the after-fix lay within 3.91 u of the model's end point; along the bearing
# from 3.91 u short (a blocked step: did not move) to 2.72 u over; sideways at most 3.34 u (p99 1.48)
CORRIDOR_OVER_U = 3.5  # past the model's end point (the floats' own tolerance: max(2.0 u, 20 %), see the fraction)
CORRIDOR_OVER_FRACTION = 0.2
CORRIDOR_SIDE_U = 4.0  # either side of the push's line
CORRIDOR_BACK_U = FIX_NOISE_U  # behind the push's start

# ---- belief and loss ----
CANDIDATE_GATE_U = 1.5  # an untrusted reading's candidate is taken within this of a trusted estimate's prediction
CANDIDATE_RUN = 6  # candidates in a row without a new trusted fix (about 0.45 s of fast frames at 13 Hz)
TRUST_AGE_S = 0.5  # the estimate is "trusted" while its last believed fix is at most this old (6 fast-frame ticks)
TRUST_RADIUS_U = 3.0  # ... or while the reach since that fix is at most this (standing: the reach grows slowly)
STALE_S = 15.0  # no new believed fix for this long: lost (the longest float episode with its landing wait is ~12 s)
FROZEN_S = 3.0  # one reading repeated this long under a held push: lost, "frozen" (a run covers ~19 u in 3 s; the
# repeat at a push's start is 3-4 ticks, 0.3 s): a frozen locator or a stall, the walker looks
LOST_REJECTIONS = 6  # rejected fixes in a row: lost (about 0.45 s of fast frames at 13 Hz)
ELSEWHERE_FIXES = 3  # rejected fixes in a row pairwise within ELSEWHERE_SPREAD_U: lost, "elsewhere"
ELSEWHERE_SPREAD_U = 1.5
VELOCITY_WINDOW_S = 0.6  # the velocity is the believed fixes' displacement over this window
PREDICT_MAX_S = 0.5  # the prediction carries the velocity at most this far
RUNON_CARRY_S = {"run": 0.29, "walk": 0.35, "float": 0.0}  # after a lift the velocity carries on this long: the
# run-on from the lift tick's fix to rest, median 1.87 u at 6.5 u/s (82 arrivals, 12-11); walk 0.5-0.67 u at 1.5 u/s
HISTORY = 64  # believed fixes kept besides the anchor (about 5 s of fast frames)

# ---- heading ----
HEADING_SPAN_U = 2.0  # the motion's bearing is taken over a chord at least this long (fix noise ~0.6 u: <= 17 deg)
HEADING_WINDOW_S = 1.5  # ... of the fixes within this time
HEADING_DEVIATION_U = 1.0  # every fix between within this of the chord (a curve or a turn gives no bearing)
YAW_FRESH_S = 0.5  # the minimap's yaw is trusted while read within this
HEADING_AGREE_DEG = 25.0

RUN, WALK, FLOAT = "run", "walk", "float"
_SPEED = {RUN: RUN_MAX_U_S, WALK: WALK_MAX_U_S, FLOAT: FLOAT_MAX_U_S}
_RUNON = {RUN: RUNON_RUN_U / RUN_MAX_U_S, WALK: RUNON_WALK_U / WALK_MAX_U_S, FLOAT: FLOAT_LANDING_S}

# ---- a named stretch (risk 1001; the evidence is the 12-11 ridge measurement, perception handover) ----
STRETCH_MAX_U = 16.0  # the ridge as crossed on 12-11: the last trusted fix (x ~861) to the smooth track at 38 (876,
# 955) is ~15.8 u; dead reckoning is measured only up to ~15 u (after steered pushes p90 1.29 / max 1.77 u, n=144).
# I1 over it at run speed: ~2.3 s at 6.8 u/s, a reach of 8 u/s x 2.3 s + FIX_NOISE_U = ~20 u around the last fix
STRETCH_SPEED_U_S = {RUN: 6.8, WALK: 1.55, FLOAT: 4.4}  # the nominal speed of a held push: full ring 6.5-7.2 u/s, half
# ring 1.46-1.67 u/s (speed handover, route 2 hub 12-11); a float 4.41 u per held second (the walker's float model)
REANCHOR_RUN_S = 1.0  # the smooth track for this long after the stretch (the orchestrator's rule, 12-13)
REANCHOR_CHANGES = 2  # ... with at least this many new positions in it (the minimap moves ~5 times a second running)
REANCHOR_SIDE_U = 1.5  # smooth: each new position within this of the line through the run's last two (the wrong
# tracks lie 2.3-4.2 u beside the right one; a fix's noise is up to FIX_NOISE_U)
REANCHOR_TURN_DEG = 60.0  # ... and, both steps at least FIX_NOISE_U long, turning at most this from the step before
# (running at ~6.8 u/s a 5 Hz minimap step is ~1.4 u with noise ~0.3 u, ~12 deg; route 2's 38 -> 39 bends 37 deg;
# a flip between tracks 2.3-4.2 u apart turns 60-160 deg)
REANCHOR_PROGRESS_U = 2 * FIX_NOISE_U  # the run's first to last position along the stretch: new places, not one
# place read again or two flickering (I3)
REANCHOR_WITHIN_S = 6.0  # after the dead reckoning reached the end: the 12-11 arrivals spent 3.3 s and 5.0 s on the
# ridge (21:17, 23:12; x 868-875) where the full-ring model needs ~1 s, so the character reached 38 up to ~3.8 s after
# the model; plus REANCHOR_RUN_S and a second for the ~5 Hz minimap. The first device run measures the crossing

TRUSTED, COASTING, LOST, NONE = "trusted", "coasting", "lost", "none"
_TRACKING = "tracking"  # the internal state between an anchor and LOST (estimate() says TRUSTED or COASTING)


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
    age_s: float | None  # since the last new believed fix
    why: str = ""  # LOST's reason: "stale", "frozen", "rejections", "elsewhere", "stretch"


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


def _finite(*values) -> bool:
    for value in values:
        if value is None:
            continue
        try:
            if not math.isfinite(value):
                return False
        except TypeError:
            return False
    return True


def _need_finite(*values):
    if not _finite(*values):
        raise ValueError(f"non-finite input: {values}")


class _Stretch:
    """A named stretch's line and its dead reckoning: pieces (from t, speed u/s) in time order since it was named."""

    def __init__(self, t, start, end, origin, speed):
        self.start, self.end, self.length = start, end, _dist(start, end)
        self.unit = ((end[0] - start[0]) / self.length, (end[1] - start[1]) / self.length)
        self.origin, self.along0 = origin, self.along(origin)
        self.pieces, self.run = [(t, speed)], []  # run: the re-anchor run (t, x, y)

    def along(self, p) -> float:
        return (p[0] - self.start[0]) * self.unit[0] + (p[1] - self.start[1]) * self.unit[1]

    def beyond(self, p) -> float:
        """``p``'s signed distance past ``end`` along the line, measured from ``end`` itself (0.0 exactly at it)."""
        return (p[0] - self.end[0]) * self.unit[0] + (p[1] - self.end[1]) * self.unit[1]

    def move(self, t, speed, until=None):
        """From ``t`` on the speed is ``speed`` (until ``until``, then 0); a queued stop after ``t`` is dropped."""
        while len(self.pieces) > 1 and self.pieces[-1][0] > t:
            self.pieces.pop()
        self.pieces.append((t, speed))
        if until is not None:
            self.pieces.append((until, 0.0))

    def _travel(self, t) -> tuple:
        """(dead-reckoned distance at ``t`` before the end's cut, speed at ``t``)."""
        done, speed = 0.0, 0.0
        for i, (start, speed) in enumerate(self.pieces):
            stop = self.pieces[i + 1][0] if i + 1 < len(self.pieces) else math.inf
            done += speed * max(0.0, min(t, stop) - start)
            if t < stop:
                return done, speed
        return done, speed

    def points(self):
        """The run's distinct positions in order (a repeat of the last one is no new position)."""
        points = []
        for _t, x, y in self.run:
            if not points or points[-1] != (x, y):
                points.append((x, y))
        return points

    def off_line(self, here) -> bool:
        """``here`` is not smooth after the run (walk_zone.off_line: the chord from the latest position at least
        FIX_NOISE_U before the run's last, REANCHOR_SIDE_U beside it, REANCHOR_TURN_DEG)."""
        return off_line(self.points(), here, FIX_NOISE_U, REANCHOR_SIDE_U, REANCHOR_TURN_DEG)

    def room(self) -> float:
        return max(0.0, -self.beyond(self.origin))

    def position(self, t):
        done, speed = self._travel(t)
        d = min(done, self.room())
        velocity = (0.0, 0.0) if done >= self.room() else (self.unit[0] * speed, self.unit[1] * speed)
        return (self.origin[0] + d * self.unit[0], self.origin[1] + d * self.unit[1]), velocity

    def reached(self):
        """The time the dead reckoning reaches the end, or None (not yet by the pieces known)."""
        done, need = 0.0, self.room()  # > 0: a stretch is named before its end (Tracker.stretch)
        for i, (start, speed) in enumerate(self.pieces):
            stop = self.pieces[i + 1][0] if i + 1 < len(self.pieces) else math.inf
            if speed > 0 and done + speed * (stop - start) >= need:
                return start + (need - done) / speed
            done += speed * (stop - start) if stop < math.inf else 0.0
        return None


class Tracker:
    """See the module docstring. Times must not go backwards (ValueError). ``zones``: a walk_zone.Zones to own."""

    def __init__(self, zones=None):
        self._t = -math.inf
        self._segments = [(0.0, STAND_U_S, 0.0)]  # (from t, speed bound u/s, D at from t), in time order; D(t) is
        # the cumulative reach (the first segment's bound also reaches back before its start)
        self._anchor_d = 0.0  # D(A.t - FIX_LAG_S)
        self._held_since = None  # the start of the continuously held push
        self._push = None  # (kind, screen angle or None, angle since t) while a push is held
        self._lift = None  # (t, kind) of the last lift that ended a push
        self._corridor = None  # ((x, y) start, bearing deg, length u, expected u, push t) of a modelled push
        self._corridor_fixed = False  # a new fix was believed since the modelled push began
        self._anchor = None  # (t, x, y): I1's reference
        self._fixes = deque(maxlen=HISTORY)  # believed new trusted fixes (t, x, y), the last anchor() first
        self._refined = None  # (t, x, y): the last candidate taken since the last believed fix
        self._candidate_run = 0
        self._repeats = 0  # readings identical to the last believed fix since it
        self._seen = None  # (t, x, y): the last believed fix as last seen (its own time or its latest repeat's)
        self._yaw = None  # (t, yaw)
        self._rejected = []  # the current run of rejected fixes
        self._stretch = None  # the named stretch being crossed (_Stretch)
        self._zones = Zones() if zones is None else zones  # declared candidate zones (walk_zone, risks 1007, 1011)
        self.state, self.why = NONE, ""
        self.counts = {"accepted": 0, "rejected": 0, "rejected_again": 0, "unread": 0, "candidates": 0,
                       "candidates_refused": 0, "repeated": 0, "duplicate": 0, "invalid": 0, "stretch": 0,
                       "pending": 0, "reanchored": 0}

    # ---- inputs ----
    def _clock(self, t: float):
        _need_finite(t)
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
        _need_finite(t, screen_angle, bearing, expect_u)
        if expect_u is not None and expect_u < 0:
            raise ValueError(f"negative expected distance {expect_u}")
        self._clock(t)
        self._check_stale(t)
        self._corridor = None
        if bearing is not None and expect_u is not None and self._fixes:
            over = max(CORRIDOR_OVER_U, CORRIDOR_OVER_FRACTION * float(expect_u))
            last = self._fixes[-1]
            self._corridor = (last[1:], float(bearing), float(expect_u) + over, float(expect_u), t)
            self._corridor_fixed = False
        held = self._push
        if held is None:
            self._held_since = t
        since = held[2] if held and held[0] == kind and held[1] == screen_angle else t
        self._push = (kind, screen_angle, since)
        self._set_speed(t, _SPEED[kind])
        if self._stretch is not None:
            self._stretch.move(t, STRETCH_SPEED_U_S[kind])

    def lifted(self, t: float):
        """The finger lifts: the speed bound stays for the run-on (a float's landing), then the character stands.
        A lift without a held push changes nothing (it must not cut a pending run-on or landing short)."""
        self._clock(t)
        self._check_stale(t)
        if self._push is None:
            return
        kind = self._push[0]
        self._push, self._lift, self._held_since = None, (t, kind), None
        self._set_speed(t + _RUNON[kind], STAND_U_S, now=t)
        if self._stretch is not None:
            self._stretch.move(t, STRETCH_SPEED_U_S[kind], until=t + RUNON_CARRY_S[kind])

    def _set_speed(self, start: float, speed: float, now: float | None = None):
        """From ``start`` on the bound is ``speed``; a bound queued for after ``now`` (a run-on's end) is dropped.
        Equal neighbours merge (nothing else does: the reach is exact)."""
        now = start if now is None else now
        while len(self._segments) > 1 and self._segments[-1][0] > now:
            self._segments.pop()
        if self._segments[-1][1] != speed:
            self._segments.append((start, speed, self._d(start)))
        if self.state != _TRACKING:
            self._prune()

    def anchor(self, t: float, position):
        """The walker's decision: the character is at ``position`` (a start, a respawn, a teleport). Clears LOST."""
        _need_finite(t, *position)
        self._clock(t)
        self._anchor = (t, float(position[0]), float(position[1]))
        self._anchor_d = self._d(t - FIX_LAG_S)
        self._fixes.clear()
        self._fixes.append(self._anchor)
        self._seen = self._anchor
        self._rejected.clear()
        self._corridor, self._refined, self._candidate_run, self._repeats = None, None, 0, 0
        self.state, self.why, self._stretch = _TRACKING, "", None
        self._prune()

    def stretch(self, t: float, start, end):
        """The caller names the stretch ``start`` -> ``end`` (map positions) being crossed from now (module docstring:
        dead reckoning on it, re-anchoring after it)."""
        _need_finite(t, *start, *end)
        start, end = (float(start[0]), float(start[1])), (float(end[0]), float(end[1]))
        if not 0.0 < _dist(start, end) <= STRETCH_MAX_U:
            raise ValueError(f"a stretch of {_dist(start, end):.2f} u (at most {STRETCH_MAX_U})")
        if self._stretch is not None or self.estimate(t).state not in (TRUSTED, COASTING) or self._zones.crosses(
                start, end):
            raise ValueError("a stretch needs a tracking estimate, no other stretch open and no candidate zone on it")
        speed = STRETCH_SPEED_U_S[self._push[0]] if self._push is not None else 0.0
        stretch = _Stretch(t, start, end, self.estimate(t).position, speed)
        if stretch.room() <= 0.0:
            raise ValueError("the estimate is already at or past the stretch's end")
        self._clock(t)
        self._stretch = stretch

    def candidate_zone(self, points):
        """Declares a candidate zone along ``points`` (walk_zone: its I2, its refusals, ValueError)."""
        self._zones.declare(points, None if self._stretch is None else (self._stretch.start, self._stretch.end))

    # ---- the reach ----
    def _d(self, t: float) -> float:
        for start, speed, d in reversed(self._segments):
            if start <= t:
                return d + speed * (t - start)
        start, speed, d = self._segments[0]
        return d + speed * (t - start)

    def reach(self, t0: float, t1: float) -> float:
        """The largest distance the character can cover between ``t0`` and ``t1`` by the speed bounds (exact from
        the oldest kept fix's time minus FIX_LAG_S on; the anchor's own reach is kept as a number)."""
        _need_finite(t0, t1)
        return max(0.0, self._d(t1) - self._d(t0))

    def _anchor_reach(self, t: float) -> float:
        return max(0.0, self._d(t) - self._anchor_d)

    def _radius(self, t: float) -> float:
        return FIX_NOISE_U + self.reach(self._fixes[-1][0] - FIX_LAG_S, t)

    def _prune(self):
        """Segments are kept from the oldest kept fix's time minus FIX_LAG_S (without an anchor or when lost: the
        last FIX_LAG_S), so they stay bounded by the inputs of one STALE_S."""
        tracking = self.state == _TRACKING and self._fixes
        keep_from = (self._fixes[0][0] if tracking else self._t) - FIX_LAG_S
        while len(self._segments) > 1 and self._segments[1][0] <= keep_from:
            self._segments.pop(0)

    def _consistent(self, here, t: float) -> bool:
        """I1 for a reading at ``t``: within the reach plus the pair allowance of the anchor, of every kept
        believed fix and of the last one as last seen (I3), and inside a modelled push's corridor."""
        if _dist(here, self._anchor[1:]) > self._anchor_reach(t) + FIX_NOISE_U:
            return False
        for ft, fx, fy in (*self._fixes, self._seen):
            if _dist(here, (fx, fy)) > self.reach(ft - FIX_LAG_S, t) + FIX_NOISE_U:
                return False
        return self._in_corridor(here)

    # ---- observations ----
    def observe(self, obs: Observation) -> str:
        """Feed one reading; returns "accepted", "repeated" (identical to the last believed fix: no new
        information), "candidate", "rejected", "rejected_again" (identical to a reading rejected since that fix),
        "refused" (an untrusted reading not taken), "unread" (no position), "duplicate" (a second fix at the last
        believed fix's time), "invalid" (a non-finite fix, score or yaw; nothing changes but the count) or "lost"
        (the tracker is lost; nothing is taken)."""
        _need_finite(obs.t)
        fix = obs.fix
        if not _finite(obs.score, obs.yaw) or (fix is not None and not _finite(*fix)):
            self.counts["invalid"] += 1
            return "invalid"
        self._clock(obs.t)
        if obs.yaw is not None:
            self._yaw = (obs.t, float(obs.yaw))
        self._check_stale(obs.t)
        if fix is None:
            self.counts["unread"] += 1
            return "unread"
        here = (float(fix[0]), float(fix[1]))
        if self.state == LOST:
            return "lost"
        if self._anchor is None:  # the first trusted reading anchors (the walker's start look already stands there)
            if not obs.trusted:
                self.counts["candidates_refused"] += 1
                return "refused"
            self.anchor(obs.t, here)
            self.counts["accepted"] += 1
            return "accepted"
        if self._stretch is not None:
            return self._on_stretch(obs.t, here)
        last = self._fixes[-1]
        if here == last[1:]:
            return self._repeat(obs.t)
        if here in self._rejected:  # I3: not new information, whatever the time since (risk 1003)
            self.counts["rejected_again"] += 1
            return "rejected_again"
        zoned = not obs.trusted and self._zones.covers(here)  # judged as trusted, on one track (walk_zone's I2)
        if not obs.trusted and not zoned:
            return self._candidate(obs.t, here)
        if obs.t == last[0]:
            self.counts["duplicate"] += 1
            return "duplicate"
        if self._consistent(here, obs.t) and not (zoned and self._zones.off_track(self._fixes, here, obs.t)):
            self._believe(obs.t, here)
            self.counts["accepted"] += 1
            return "accepted"
        self.counts["rejected"] += 1
        self._rejected.append(here)
        self._check_rejections()
        return "rejected"

    def _on_stretch(self, t: float, here) -> str:
        """A reading while a stretch is open: "stretch" (not past its end), "refused" (past it, failing I1),
        "pending" (joins the re-anchor run) or "reanchored" (the run is complete: the anchor moves to it)."""
        st = self._stretch
        if st.beyond(here) <= 0.0:  # not past the end: no information; a run it interrupts starts again
            st.run = []
            self.counts["stretch"] += 1
            return "stretch"
        if not self._consistent(here, t):
            st.run = []
            self.counts["candidates_refused"] += 1
            return "refused"
        if st.off_line(here) or any(_dist(here, (x, y)) > self.reach(rt - FIX_LAG_S, t) + FIX_NOISE_U
                                    for rt, x, y in st.run):
            st.run = []
        st.run.append((t, *here))
        points = st.points()
        if t - st.run[0][0] >= REANCHOR_RUN_S - _EPS and len(points) > REANCHOR_CHANGES \
                and st.along(points[-1]) - st.along(points[0]) >= REANCHOR_PROGRESS_U \
                and st.along(here) - st.along(self._fixes[-1][1:]) >= REANCHOR_PROGRESS_U:  # new, not the last (I3)
            corridor = self._corridor  # the walker's model of the held push still bounds what follows (I1)
            self.anchor(t, here)
            self._corridor, self._corridor_fixed = corridor, True
            self.counts["reanchored"] += 1
            return "reanchored"
        self.counts["pending"] += 1
        return "pending"

    def _candidate(self, t: float, here) -> str:
        est = self.estimate(t)
        if (est.state == TRUSTED and self._candidate_run < CANDIDATE_RUN
                and _dist(here, est.position) <= CANDIDATE_GATE_U and self._consistent(here, t)):
            self._refined = (t, here[0], here[1])
            self._candidate_run += 1
            self.counts["candidates"] += 1
            return "candidate"
        self.counts["candidates_refused"] += 1
        return "refused"

    def _repeat(self, t: float) -> str:
        self._repeats += 1
        self.counts["repeated"] += 1
        self._seen = (t, *self._fixes[-1][1:])
        if self._push is not None and t - max(self._fixes[-1][0], self._held_since) >= FROZEN_S - _EPS:
            self.state, self.why = LOST, "frozen"
        return "repeated"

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
        self._seen = self._fixes[-1]
        self._rejected.clear()
        self._corridor_fixed = True
        self._refined, self._candidate_run, self._repeats = None, 0, 0
        self._prune()

    def _stale_why(self, t: float) -> str:
        if self.state != _TRACKING:
            return ""
        if t - self._fixes[-1][0] >= STALE_S - _EPS:
            return "frozen" if self._repeats else "stale"
        reached = self._stretch.reached() if self._stretch is not None else None
        return "stretch" if reached is not None and t - reached >= REANCHOR_WITHIN_S - _EPS else ""

    def _check_stale(self, t: float):
        why = self._stale_why(t)
        if why:
            self.state, self.why = LOST, why

    def _check_rejections(self):
        run = self._rejected
        if len(run) >= ELSEWHERE_FIXES:
            last = run[-ELSEWHERE_FIXES:]
            if all(_dist(p, q) <= ELSEWHERE_SPREAD_U for p in last for q in last):
                self.state, self.why = LOST, "elsewhere"
                return
        if len(run) >= LOST_REJECTIONS:
            self.state, self.why = LOST, "rejections"

    # ---- outputs (read-only: they change nothing, not even the clock) ----
    def velocity(self) -> tuple:
        """The believed fixes' displacement over VELOCITY_WINDOW_S up to the last one as last seen (repeats of a
        standing place slow it down), clamped to the largest speed bound."""
        if len(self._fixes) < 2:
            return (0.0, 0.0)
        t1, x1, y1 = self._seen
        t0, x0, y0 = next((f for f in self._fixes if t1 - f[0] <= VELOCITY_WINDOW_S), self._fixes[-1])
        if t1 - t0 <= 1e-6:
            return (0.0, 0.0)
        vx, vy = (x1 - x0) / (t1 - t0), (y1 - y0) / (t1 - t0)
        speed = math.hypot(vx, vy)
        scale = min(1.0, MAX_SPEED_U_S / speed) if speed > 0 else 0.0
        return (vx * scale, vy * scale)

    def _predicted(self, t: float):
        """The prediction at ``t`` before I1's clamp: a modelled push's end point (no fix since it began, lifted),
        the velocity carried from the last candidate or fix (held), or the run-on after a lift."""
        last_t, x, y = self._fixes[-1]
        corridor = self._corridor
        if corridor is not None and not self._corridor_fixed and self._push is None:
            (x0, y0), bearing, _, expected, since = corridor
            lifted, kind = self._lift  # the push and its run-on, not the standing slack after them
            b, along = math.radians(bearing), min(expected, self.reach(since, min(t, lifted + _RUNON[kind])))
            return (x0 + along * math.sin(b), y0 - along * math.cos(b)), (0.0, 0.0)
        if self._refined is not None:
            last_t, x, y = self._refined
        vx, vy = self.velocity()
        if self._push is not None:
            ahead = min(max(0.0, t - last_t), PREDICT_MAX_S)
        elif self._lift is not None and self._lift[0] >= self._fixes[-1][0]:
            lifted, kind = self._lift  # the run-on: the velocity before the lift, carried RUNON_CARRY_S past it
            ahead = min(max(0.0, lifted - last_t), PREDICT_MAX_S) + min(max(0.0, t - lifted), RUNON_CARRY_S[kind])
        else:
            ahead, vx, vy = 0.0, 0.0, 0.0
        return (x + vx * ahead, y + vy * ahead), (vx, vy)

    def zoned(self, p) -> bool:
        """``p`` lies in a declared candidate zone (walk_zone)."""
        return self._zones.covers(p)

    @property
    def stretching(self) -> bool:
        """A named stretch is open: from ``stretch`` to the re-anchor after it (or the next ``anchor``)."""
        return self._stretch is not None

    def estimate(self, t: float) -> Estimate:
        """The estimate at ``t`` (not before the last input). Read-only: a stale deadline passed at ``t`` is
        reported here and recorded by the next input."""
        if not _finite(t) or t < self._t:
            raise ValueError(f"estimate at {t} before the last input {self._t}")
        if self._anchor is None:
            return Estimate(NONE, None, (0.0, 0.0), math.inf, None)
        last_t, lx, ly = self._fixes[-1]
        radius, age = self._radius(t), t - last_t
        why = self.why if self.state == LOST else self._stale_why(t)
        if why:
            return Estimate(LOST, (lx, ly), (0.0, 0.0), radius, age, why)
        (px, py), velocity = self._predicted(t) if self._stretch is None else self._stretch.position(t)
        room, off = self.reach(last_t, t), math.hypot(px - lx, py - ly)
        if off > room:  # I1: never past the reach since the last believed fix
            px, py = lx + (px - lx) * room / off, ly + (py - ly) * room / off
        state = TRUSTED if age <= TRUST_AGE_S or radius <= TRUST_RADIUS_U else COASTING
        return Estimate(state, (px, py), velocity, radius, age)

    def motion_bearing(self, t: float, since: float = -math.inf) -> float | None:
        """The bearing from the oldest to the newest believed fix within HEADING_WINDOW_S up to ``t`` (and not
        before ``since``) when they are at least HEADING_SPAN_U apart and every fix between lies within
        HEADING_DEVIATION_U of that line (a curve gives no bearing); else None."""
        _need_finite(t)
        if math.isnan(since):
            raise ValueError("since is NaN")
        fixes = [f for f in self._fixes if 0 <= t - f[0] <= HEADING_WINDOW_S and f[0] >= since]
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
        _need_finite(t)
        minimap = self._yaw[1] if self._yaw and 0 <= t - self._yaw[0] <= YAW_FRESH_S else None
        motion = None
        held = self._push
        if held and held[1] is not None:  # only fixes that show this angle's motion (FIX_LAG_S after it was set)
            bearing = self.motion_bearing(t, since=held[2] + FIX_LAG_S)
            if bearing is not None:
                motion = (bearing - held[1] + 270.0) % 360.0  # move.screen_angle solved for the yaw
        agree = None if minimap is None or motion is None else _turn(minimap, motion) <= HEADING_AGREE_DEG
        source = "minimap" if minimap is not None else "motion" if motion is not None else ""
        return Heading(minimap, motion, source, agree)

    @property
    def anchor_fix(self):
        """I1's reference (t, x, y), or None before the first anchor."""
        return self._anchor
