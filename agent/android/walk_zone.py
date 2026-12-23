"""Candidate zones (risk 1007): pieces of a route on which the minimap's match is known to read one smooth track that
the locator does not trust (ridge candidates), declared from route data and owned by the tracker (walk_track.Tracker
.candidate_zone). A pure leaf: geometry only, no clock, no I/O, no import from the walker.

A zone is a polyline (map positions, at least two, each piece longer than zero) with a band ZONE_HALF_WIDTH_U either
side of it. A position is in the zone when, for some piece a -> b, its projection lies on the piece itself (0 .. |ab|,
no caps beyond the declared ends) and it lies at most ZONE_HALF_WIDTH_U beside it. Declaring refuses (ValueError) a
non-finite or degenerate polyline, and a zone whose band a named stretch's line passes through other than at a single
point (``crosses``): a zone may end exactly where a stretch begins and begin exactly where one ends, never overlap one.

I2 restated for a zone (walk_track's module docstring keeps I1-I5; this is the only change they get): a reading the
locator does not trust that lies in a declared zone, while no stretch is open, is judged by the tracker exactly as a
trusted reading is -- I1 against the commanded motion (the anchor's and every kept fix's reach, the push's corridor),
I3 (repeated, rejected_again), I4 (rejections, elsewhere, stale) -- and, besides, it must keep to one track
(``Zones.off_track``): its offset beside the zone's line and those of the last believed fix and of every believed fix
of the last ZONE_WINDOW_S (the anchor included) span at most ZONE_SPREAD_U. One that passes both is believed (it moves
the estimate, renews the age, keeps the estimate TRUSTED); one that does not is a rejection. Nothing is weaker than for
a trusted reading: no wider gate, no longer reach. Outside every zone nothing changes. The zone is the tracker's: no
caller passes trust in, and a reading's own trust is never raised outside a declared zone's band. A standing look in
a zone is judged by the same rule (its repeat counts as a trusted repeat: TrackedPosition).

Legs (risk 1011): a zone may name the route legs it serves (``Zone(points, legs)``, each leg named by the goal the
walker runs toward; walk_position.TrackedPosition tells ``Zones.leg`` from its hold_for). Such a zone acts on a reading
only when the reading lies in its band (position bounds first) and the walker's current leg is one it names (the leg
second): the leg can only narrow where a zone acts, never widen it, so a caller choosing or changing the leg still
cannot raise a reading's trust outside a declared band, nor loosen I1, I3, I4 or the one track. A zone naming no legs
serves every leg (as before); one naming legs serves none while no leg is told. Declaration order does not matter: a
reading is zoned when some acting zone holds it, and off its track when it leaves the track beside any acting zone
that holds it (each zone measures beside its own first piece holding the reading). On a change of leg the believed
fixes of the last ZONE_WINDOW_S are measured beside the new zone's line (route 2 folds back at 41: 41 -> 40 and 41 -> 42
differ by 16.5 deg, so a fix d u before 41 on the old leg lies 0.28 d u beside the new line). The leg is the goal of the
walker's last steered push (hold_for); a step the walker takes without steering keeps it. Known bound (risk 1012): the
last believed fix stays in the one track across a change of leg, measured beside the new zone's line, so at the fold
an arrival fix on one side of C's line followed by readings 1.6 u across it on the other is rejected into LOST
(synthetic, review round 1; the recorded walk across the fold, n = 1, passed). No transition rule before device
evidence (the device plan logs both offsets at the leg change).

Known bounds: two tracks less than ZONE_SPREAD_U apart across the zone's line (the offsets are all measured beside the
one piece holding the reading) are not told apart, nor is the part of a displacement along the line (I1 bounds that;
the ridge's tracks were 2.2-4.2 u apart in y, ~2 u and more across its line); a wrong track
the last believed fixes already stand on (a stretch re-anchored on it, risk 1006) is followed, and the right one is then
rejected until lost; a lateral move of more than ZONE_SPREAD_U within ZONE_WINDOW_S inside a zone is refused (route 2
turns 0.1 deg at 39 and 2.6 deg at 40). Evidence and the zones themselves: walk_routes.ZONES, the perception handover.
"""
from __future__ import annotations

from fractions import Fraction
import math

ZONE_HALF_WIDTH_U = 2.0  # route 2 (12-11, lead 97's per-frame fixes, n = 5 on the short zone, n = 2 on the long one):
# the readings lay -1.27 .. +0.71 u beside the route's line; the ridge's wrong tracks lie 2.3-4.2 u from the right one
_HALF_WIDTH_SQUARED = Fraction(ZONE_HALF_WIDTH_U) ** 2
END_U = 1e-6  # a stretch's end shared with a zone's: equal to this along the stretch (rounding, not overlap)
ZONE_WINDOW_S = 1.0  # one track: the offsets of the believed fixes this recent and the reading's ...
ZONE_SPREAD_U = 1.5  # ... span at most this (replayed through the tracker, 12-11, 38 -> 41 n = 2: at most 1.21 u in
# 1 s, zone A n = 5: 0.77 u; after the arrival at 41, walking off toward 42, 2.31 u: that is outside the pieces' use)
_SPREAD_SQUARED = Fraction(ZONE_SPREAD_U) ** 2


def _finite(*values):
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
        raise ValueError(f"non-finite zone input: {values}")


class Zone:
    """One declared zone (see the module docstring)."""

    def __init__(self, points, legs=None):
        points = tuple((float(p[0]), float(p[1])) for p in points)
        if len(points) < 2:
            raise ValueError("a zone needs at least two points")
        _finite(*(c for p in points for c in p))
        if any(math.dist(a, b) <= 0.0 for a, b in zip(points, points[1:])):
            raise ValueError("a zone's pieces must be longer than zero")
        if legs is not None:
            legs = frozenset(legs)
            if not legs or None in legs:
                raise ValueError("a zone bound to legs names at least one (None is no leg)")
        self.points, self.legs = points, legs

    def __eq__(self, other):
        return isinstance(other, Zone) and (self.points, self.legs) == (other.points, other.legs)

    def __repr__(self):
        return f"Zone({self.points!r}, {self.legs!r})"

    def serves(self, leg) -> bool:
        """The walker's current ``leg`` is one this zone names (one naming none serves every leg)."""
        return self.legs is None or (leg is not None and leg in self.legs)

    def acts(self, p, leg) -> bool:
        """The zone judges ``p`` on ``leg``: ``p`` in its band first, then the leg (the module docstring)."""
        return self.covers(p) and self.serves(leg)

    def _pieces(self):
        for a, b in zip(self.points, self.points[1:]):
            length = math.dist(a, b)
            yield a, ((b[0] - a[0]) / length, (b[1] - a[1]) / length), length

    def covers(self, p) -> bool:
        """``p`` (finite map position) lies in the zone: the piece a -> b with 0 <= (p - a).(b - a) <= |b - a|^2 and
        |(p - a) x (b - a)| <= ZONE_HALF_WIDTH_U |b - a|, in exact fractions (exact at the band's edges, review
        round 1)."""
        px, py = Fraction(p[0]), Fraction(p[1])  # exact rational arithmetic on the floats themselves
        for (ax, ay), (bx, by) in zip(self.points, self.points[1:]):
            ax, ay = Fraction(ax), Fraction(ay)
            vx, vy, dx, dy = Fraction(bx) - ax, Fraction(by) - ay, px - ax, py - ay
            square, cross = vx * vx + vy * vy, dx * vy - dy * vx
            if 0 <= dx * vx + dy * vy <= square and cross * cross <= _HALF_WIDTH_SQUARED * square:
                return True
        return False

    def piece_of(self, p):
        """The first piece (a, b) whose band holds ``p`` (``covers``)."""
        px, py = Fraction(p[0]), Fraction(p[1])
        for a, b in zip(self.points, self.points[1:]):
            vx, vy = Fraction(b[0]) - Fraction(a[0]), Fraction(b[1]) - Fraction(a[1])
            dx, dy = px - Fraction(a[0]), py - Fraction(a[1])
            square, cross = vx * vx + vy * vy, dx * vy - dy * vx
            if 0 <= dx * vx + dy * vy <= square and cross * cross <= _HALF_WIDTH_SQUARED * square:
                return a, b
        raise ValueError("not in the zone")

    def side(self, p) -> float:
        """``p``'s signed offset beside the piece nearest to it (left of travel positive)."""
        best = None
        for (ax, ay), (ux, uy), length in self._pieces():
            dx, dy = p[0] - ax, p[1] - ay
            along = min(max(dx * ux + dy * uy, 0.0), length)
            gap = math.hypot(dx - ux * along, dy - uy * along)
            if best is None or gap < best[0]:
                best = (gap, dy * ux - dx * uy)
        return best[1]

    def crosses(self, start, end) -> bool:
        """The segment ``start`` -> ``end`` (a stretch) meets the zone's band anywhere but at its own ends (Liang-Barsky
        on each piece's rectangle): a zone may touch a stretch at the stretch's start or end only (review round 1),
        "at" meaning within END_U of it along the stretch (floating-point rounding of a shared end point)."""
        _finite(*start, *end)
        sx, sy, ex, ey = (Fraction(c) for c in (*start, *end))  # exact clipping (follow-up review)
        total = math.dist(start, end)
        if total <= 2 * END_U:
            raise ValueError("a stretch too short to judge")
        margin = Fraction(END_U) / Fraction(total)
        for (ax, ay), (bx, by) in zip(self.points, self.points[1:]):
            ax, ay, vx, vy = Fraction(ax), Fraction(ay), Fraction(bx) - Fraction(ax), Fraction(by) - Fraction(ay)
            square = vx * vx + vy * vy
            limit = _HALF_WIDTH_SQUARED * square  # across^2 * square <= limit: the band (across in square units)
            # along (times |v|^2) and across (times |v|) of the segment's points, linear in s in [0, 1]
            a0, da = (sx - ax) * vx + (sy - ay) * vy, (ex - sx) * vx + (ey - sy) * vy
            c0, dc = (sx - ax) * vy - (sy - ay) * vx, (ex - sx) * vy - (ey - sy) * vx
            lo, hi = margin, 1 - margin  # along: 0 <= a0 + s da <= square
            if da == 0:
                lo, hi = (lo, hi) if 0 <= a0 <= square else (1, 0)
            else:
                s1, s2 = (0 - a0) / da, (square - a0) / da
                lo, hi = max(lo, min(s1, s2)), min(hi, max(s1, s2))
            # across: (c0 + s dc)^2 <= limit somewhere on [lo, hi] (no square root)
            if lo <= hi and _across_meets(c0, dc, limit, lo, hi):
                return True
        return False


def _across_meets(c0, dc, limit, lo, hi) -> bool:
    """Some s in [lo, hi] has (c0 + s dc)^2 <= limit (exact: the minimum of a convex quadratic on an interval)."""
    s = lo if dc == 0 else min(max(-c0 / dc, lo), hi)
    value = c0 + s * dc
    return value * value <= limit


class Zones:
    """The tracker's declared zones."""

    def __init__(self):
        self.zones = []
        self.leg = None  # the walker's current leg (``on_leg``; walk_position.TrackedPosition.hold_for)

    def __eq__(self, other):
        return isinstance(other, Zones) and (self.zones, self.leg) == (other.zones, other.leg)

    def __repr__(self):
        return f"Zones({self.zones!r}, leg={self.leg!r})"

    def declare(self, points, stretch=None):
        """A new zone along ``points`` (a polyline: serving every leg; or a Zone, its legs kept); refused (ValueError)
        when ``stretch`` ((start, end): the open one) crosses it."""
        zone = Zone(points.points, points.legs) if isinstance(points, Zone) else Zone(points)
        if stretch is not None and zone.crosses(*stretch):
            raise ValueError("a candidate zone may not overlap a named stretch")
        self.zones.append(zone)

    def on_leg(self, leg):
        """The walker's current leg (hashable; None: no leg told, only zones naming no legs act)."""
        hash(leg)
        self.leg = leg

    def covers(self, p) -> bool:
        """``p`` lies in a zone acting on the current leg."""
        return any(zone.acts(p, self.leg) for zone in self.zones)

    def crosses(self, start, end) -> bool:
        return any(zone.crosses(start, end) for zone in self.zones)

    def off_track(self, fixes, here, t) -> bool:
        """``here`` (at ``t``, in a zone) leaves the one track of the believed ``fixes`` ((t, x, y) in order, the anchor
        first): with the last one and those since ``t`` - ZONE_WINDOW_S its offsets beside the zone span more than
        ZONE_SPREAD_U -- beside any zone acting on the current leg that holds ``here`` (none: ValueError)."""
        acting = [zone for zone in self.zones if zone.acts(here, self.leg)]
        if not acting:
            raise ValueError("not in an acting zone")
        recent = [f[1:] for f in fixes if f[0] >= t - ZONE_WINDOW_S] + [fixes[-1][1:]]
        return any(_spread_over(zone.piece_of(here), [here] + recent) for zone in acting)


def _spread_over(piece, points) -> bool:
    """The offsets of ``points`` beside ``piece``'s one line (follow-up review: at a bend offsets from different pieces
    hid a jump) span more than ZONE_SPREAD_U, in exact fractions."""
    (ax, ay), (bx, by) = piece
    ax, ay = Fraction(ax), Fraction(ay)
    vx, vy = Fraction(bx) - ax, Fraction(by) - ay
    crosses = [(Fraction(x) - ax) * vy - (Fraction(y) - ay) * vx for x, y in points]
    spread = max(crosses) - min(crosses)  # times |v|
    return spread * spread > _SPREAD_SQUARED * (vx * vx + vy * vy)


def off_line(points, here, noise, side, turn_deg) -> bool:
    """``here`` is not smooth after ``points`` (distinct positions in order): the direction is the chord to the last one
    from the latest one at least ``noise`` before it (a step under the noise never sets the direction); ``here`` more
    than ``side`` beside that line, or (its own step at least ``noise``) turning more than ``turn_deg`` from it."""
    if not points or here == points[-1]:
        return False
    x1, y1 = points[-1]
    ref = next((p for p in reversed(points[:-1]) if math.dist(p, (x1, y1)) >= noise), None)
    if ref is None:
        return False
    dx, dy = x1 - ref[0], y1 - ref[1]
    if abs((here[0] - ref[0]) * dy - (here[1] - ref[1]) * dx) / math.hypot(dx, dy) > side:
        return True
    if math.dist((x1, y1), here) < noise:
        return False
    a = math.degrees(math.atan2(dx, -dy)) % 360  # bearings as walk_track._bearing, the turn as its _turn
    b = math.degrees(math.atan2(here[0] - x1, -(here[1] - y1))) % 360
    return abs((a - b + 180.0) % 360.0 - 180.0) > turn_deg
