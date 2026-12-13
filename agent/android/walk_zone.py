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

Known bounds: two tracks closer than ZONE_SPREAD_U are not told apart (the ridge's were 2.3-4.2 u apart); a wrong track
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


def _finite(*values):
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
        raise ValueError(f"non-finite zone input: {values}")


class Zone:
    """One declared zone (see the module docstring)."""

    def __init__(self, points):
        points = tuple((float(p[0]), float(p[1])) for p in points)
        if len(points) < 2:
            raise ValueError("a zone needs at least two points")
        _finite(*(c for p in points for c in p))
        if any(math.dist(a, b) <= 0.0 for a, b in zip(points, points[1:])):
            raise ValueError("a zone's pieces must be longer than zero")
        self.points = points

    def __eq__(self, other):
        return isinstance(other, Zone) and self.points == other.points

    def __repr__(self):
        return f"Zone({self.points!r})"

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
        sx, sy, ex, ey = float(start[0]), float(start[1]), float(end[0]), float(end[1])
        total = math.dist((sx, sy), (ex, ey))
        if total <= 2 * END_U:
            raise ValueError("a stretch too short to judge")
        margin = END_U / total
        for (ax, ay), (ux, uy), length in self._pieces():
            # the segment in the piece's frame: along = a0 + s * da, across = c0 + s * dc, s in [0, 1]
            a0, da = (sx - ax) * ux + (sy - ay) * uy, (ex - sx) * ux + (ey - sy) * uy
            c0, dc = (sx - ax) * uy - (sy - ay) * ux, (ex - sx) * uy - (ey - sy) * ux
            lo, hi = 0.0, 1.0
            for p0, dp, low, high in ((a0, da, 0.0, length), (c0, dc, -ZONE_HALF_WIDTH_U, ZONE_HALF_WIDTH_U)):
                if dp == 0.0:
                    if not low <= p0 <= high:
                        lo, hi = 1.0, 0.0
                    continue
                s1, s2 = (low - p0) / dp, (high - p0) / dp
                lo, hi = max(lo, min(s1, s2)), min(hi, max(s1, s2))
            if max(lo, margin) <= min(hi, 1.0 - margin):
                return True
        return False


class Zones:
    """The tracker's declared zones."""

    def __init__(self):
        self.zones = []

    def __eq__(self, other):
        return isinstance(other, Zones) and self.zones == other.zones

    def __repr__(self):
        return f"Zones({self.zones!r})"

    def declare(self, points, stretch=None):
        """A new zone along ``points``; refused (ValueError) when ``stretch`` ((start, end): the open one) crosses
        it."""
        zone = Zone(points)
        if stretch is not None and zone.crosses(*stretch):
            raise ValueError("a candidate zone may not overlap a named stretch")
        self.zones.append(zone)

    def covers(self, p) -> bool:
        return any(zone.covers(p) for zone in self.zones)

    def crosses(self, start, end) -> bool:
        return any(zone.crosses(start, end) for zone in self.zones)

    def off_track(self, fixes, here, t) -> bool:
        """``here`` (at ``t``, in a zone) leaves the one track of the believed ``fixes`` ((t, x, y) in order, the anchor
        first): with the last one and those since ``t`` - ZONE_WINDOW_S its offsets beside the zone span more than
        ZONE_SPREAD_U."""
        zone = next(zone for zone in self.zones if zone.covers(here))
        recent = [f for f in fixes if f[0] >= t - ZONE_WINDOW_S] + [fixes[-1]]
        offsets = [zone.side(here)] + [zone.side(f[1:]) for f in recent]
        return max(offsets) - min(offsets) > ZONE_SPREAD_U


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
