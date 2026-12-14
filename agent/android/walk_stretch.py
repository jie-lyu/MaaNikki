"""A named stretch (risk 1001), owned by the tracker (walk_track.Tracker.stretch): its line, its dead reckoning and its
judgement of the readings while it is open. A pure leaf: geometry and arithmetic only, no clock, no I/O, no import from
the walker; the tracker passes in what it knows (I1 as a predicate, the pair allowance, the last believed fix).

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

STRETCH_SPEED_U_S, RUNON_CARRY_S, FIX_NOISE_U and STALE_S are walk_track's; REANCHOR_PROGRESS_U is two of the
tracker's FIX_NOISE_U (``Stretch(..., noise)``).
"""
from __future__ import annotations

import math

from android.walk_zone import off_line

STRETCH_MAX_U = 16.0  # the ridge as crossed on 12-11: the last trusted fix (x ~861) to the smooth track at 38 (876,
# 955) is ~15.8 u; dead reckoning is measured only up to ~15 u (after steered pushes p90 1.29 / max 1.77 u, n=144).
# I1 over it at run speed: ~2.3 s at 6.8 u/s, a reach of 8 u/s x 2.3 s + FIX_NOISE_U = ~20 u around the last fix
REANCHOR_RUN_S = 1.0  # the smooth track for this long after the stretch (the orchestrator's rule, 12-13)
REANCHOR_CHANGES = 2  # ... with at least this many new positions in it (the minimap moves ~5 times a second running)
REANCHOR_SIDE_U = 1.5  # smooth: each new position within this of the line through the run's last two (the wrong
# tracks lie 2.3-4.2 u beside the right one; a fix's noise is up to FIX_NOISE_U)
REANCHOR_TURN_DEG = 60.0  # ... and, both steps at least FIX_NOISE_U long, turning at most this from the step before
# (running at ~6.8 u/s a 5 Hz minimap step is ~1.4 u with noise ~0.3 u, ~12 deg; route 2's 38 -> 39 bends 37 deg;
# a flip between tracks 2.3-4.2 u apart turns 60-160 deg)
REANCHOR_PROGRESS_NOISES = 2  # REANCHOR_PROGRESS_U = this x FIX_NOISE_U: the run's first to last position along the
# stretch: new places, not one place read again or two flickering (I3)
REANCHOR_WITHIN_S = 6.0  # after the dead reckoning reached the end: the 12-11 arrivals spent 3.3 s and 5.0 s on the
# ridge (21:17, 23:12; x 868-875) where the full-ring model needs ~1 s, so the character reached 38 up to ~3.8 s after
# the model; plus REANCHOR_RUN_S and a second for the ~5 Hz minimap. The first device run measures the crossing
_EPS = 1e-9  # time comparisons at a deadline (walk_track's)


def _dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


class Stretch:
    """A named stretch's line and its dead reckoning: pieces (from t, speed u/s) in time order since it was named."""

    def __init__(self, t, start, end, origin, speed, noise):
        self.start, self.end, self.length = start, end, _dist(start, end)
        self.unit = ((end[0] - start[0]) / self.length, (end[1] - start[1]) / self.length)
        self.origin, self.along0 = origin, self.along(origin)
        self.pieces, self.run = [(t, speed)], []  # run: the re-anchor run (t, x, y)
        self.noise, self.progress = noise, REANCHOR_PROGRESS_NOISES * noise  # FIX_NOISE_U, REANCHOR_PROGRESS_U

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
        return off_line(self.points(), here, self.noise, REANCHOR_SIDE_U, REANCHOR_TURN_DEG)

    def room(self) -> float:
        return max(0.0, -self.beyond(self.origin))

    def position(self, t):
        done, speed = self._travel(t)
        d = min(done, self.room())
        velocity = (0.0, 0.0) if done >= self.room() else (self.unit[0] * speed, self.unit[1] * speed)
        return (self.origin[0] + d * self.unit[0], self.origin[1] + d * self.unit[1]), velocity

    def run_velocity(self, cap: float) -> tuple:
        """The re-anchor run's velocity (u/s): its first to its last position over the time between their first
        readings, clamped to ``cap``. The tracker carries it after the re-anchor until a second believed fix (the
        lift's run-on included, risk 1024: without it the estimate stood at the last reading, 2.8 u short)."""
        (t0, x0, y0), t1, last = self.run[0], None, None
        for t, x, y in self.run:
            if (x, y) != last:
                t1, last = t, (x, y)
        if t1 - t0 <= 0.0:
            return (0.0, 0.0)
        vx, vy = (last[0] - x0) / (t1 - t0), (last[1] - y0) / (t1 - t0)
        scale = min(1.0, cap / math.hypot(vx, vy))  # t1 > t0: a later, different position, so the speed is > 0
        return (vx * scale, vy * scale)

    def reached(self):
        """The time the dead reckoning reaches the end, or None (not yet by the pieces known)."""
        done, need = 0.0, self.room()  # > 0: a stretch is named before its end (Tracker.stretch)
        for i, (start, speed) in enumerate(self.pieces):
            stop = self.pieces[i + 1][0] if i + 1 < len(self.pieces) else math.inf
            if speed > 0 and done + speed * (stop - start) >= need:
                return start + (need - done) / speed
            done += speed * (stop - start) if stop < math.inf else 0.0
        return None

    def judge(self, t: float, here, consistent, bound, last) -> str:
        """A reading while the stretch is open: "stretch" (not past its end), "refused" (past it, failing I1:
        ``consistent(here, t)``), "pending" (joins the re-anchor run) or "reanchored" (the run is complete: the
        caller moves the anchor to it). ``bound(rt, t)``: the pair allowance between readings at ``rt`` and ``t``
        (the reach from ``rt`` less FIX_LAG_S, plus FIX_NOISE_U); ``last``: the last believed fix's position."""
        if self.beyond(here) <= 0.0:  # not past the end: no information; a run it interrupts starts again
            self.run = []
            return "stretch"
        if not consistent(here, t):
            self.run = []
            return "refused"
        if self.off_line(here) or any(_dist(here, (x, y)) > bound(rt, t) for rt, x, y in self.run):
            self.run = []
        self.run.append((t, *here))
        points = self.points()
        if t - self.run[0][0] >= REANCHOR_RUN_S - _EPS and len(points) > REANCHOR_CHANGES \
                and self.along(points[-1]) - self.along(points[0]) >= self.progress \
                and self.along(here) - self.along(last) >= self.progress:  # new, not the last (I3)
            return "reanchored"
        return "pending"
