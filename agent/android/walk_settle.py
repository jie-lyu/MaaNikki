"""The standing candidate (risk 1016): a ridge reading taken while the character stands, believed against a coasting
estimate. A leaf: walk_track.Tracker owns one ``StandingLooks`` and asks it before its ordinary candidate rule.

Standing does not age the estimate. Once the character has settled after a lift (nothing held, past the lift's
run-on + FIX_LAG_S + MINIMAP_UPDATE_S: the definition the settled repeat of risk 1014 uses), the estimate's error no
longer grows with time; what bounds it is how far it was dead-reckoned since the last believed fix, which the
tracker's radius states (FIX_NOISE_U + the reach since that fix). A ridge reading the walker resolved to its
outside-cone candidate (walk_position.TrackedPosition tells ``ridge``) is believed as a new fix ("settled") when all
of these hold, and refused as before otherwise (the failure is lost, never a guess):

  1. it is a resolved ridge reading (any other untrusted reading is not this rule's: no evidence for them);
  2. it is settled after the last lift, and that lift came after the last believed fix (one per lift: a standing
     character with ridge readings cannot renew the stale deadline without moving, I4);
  3. the estimate is COASTING (a TRUSTED one takes candidates by the ordinary rule; LOST, a stretch and the declared
     zones never reach here);
  4. it lies within CANDIDATE_GATE_U of the estimate (the gate is not widened);
  5. the radius as of the moment the character settled (not the look's: waiting adds STAND_U_S to it, and waiting
     is not what makes the estimate worse) is at most SETTLED_RADIUS_U;
  6. the reading before it since that lift, with nothing believed, rejected or repeated between, was a resolved ridge
     reading within AGREE_U of it, captured earlier (two looks agree; the first need not be settled; one look fed
     twice is not two);
  7. it passes I1 (the tracker's ``consistent``);
  8. the last believed fix is a real one (a locator-trusted reading, a tick's or a standing look's, or an anchor; a
     reading believed in a declared zone is not one, nor is a standing candidate): no two without a real fix between,
     the radius of clause 5 is always measured from a real fix (``owed``: set here, and by the tracker on a zoned
     fix; cleared by the tracker on a real one).

Such a fix tells the position across the ridge; along it, it is only as good as the dead-reckoned estimate it was
resolved against (the walker resolves a ridge by that prediction), and the reading may lie up to the gate from that
estimate on the far side. So the tracker keeps SETTLED_ALONG_U (ESTIMATE_ERROR_U + GATE_U) on each such fix: its
radius is FIX_NOISE_U + SETTLED_ALONG_U + the reach since it (never TRUSTED by its age alone: COASTING until a real
fix, so a push from it starts blind, steer_tracked), and I1's pair allowance for it is widened by the same amount.

Evidence (lead 129, numbers in docs/android-handover-perception.md): on 12-14 both device runs stopped at route 2's
point 19 on exactly this reading (look 1 at 0.17-0.19 s after the lift, look 2 at 1.06 s; COASTING, radius 19.9 and
20.5 u, 0.60 and 1.05 u from the estimate, the two looks 0.00 and 0.04 u apart). Trusted standing looks against a
COASTING estimate on the 12-11 steered runs (n=463): radius < 22 u, error med 0.78 u, p95 3.20 u, max 4.00 u (n=417);
radius >= 22 u (two or more blind pushes), med 9.6 u, max 19.9 u (n=46).
"""
from __future__ import annotations

import math

SETTLED_RADIUS_U = 22.0  # the radius past which a dead-reckoned estimate was off by 8-20 u (two or more blind pushes)
ESTIMATE_ERROR_U = 4.0  # the largest error of those estimates under SETTLED_RADIUS_U (n=417; observed, no proof: 1018)
GATE_U = 1.5  # walk_track.CANDIDATE_GATE_U (a leaf may not import it): how far the reading may lie from the estimate
SETTLED_ALONG_U = ESTIMATE_ERROR_U + GATE_U  # a standing candidate's own uncertainty along its ridge (review 12-14)
AGREE_U = 1.2  # two looks of one standing place: FIX_NOISE_U (walk_track; a leaf may not import it)


class StandingLooks:
    """Remembers the last resolved ridge reading (with the caller's ``key``: what must not have changed between two
    looks) and judges the module docstring's clauses from what the caller measured."""

    def __init__(self):
        self._last = None  # (key, (x, y), t) of the last resolved ridge reading judged
        self.owed = False  # clause 8: a standing candidate believed and no real fix since (the tracker clears it)

    def __eq__(self, other):  # state comparisons (the tests' "nothing changed")
        return isinstance(other, StandingLooks) and (self._last, self.owed) == (other._last, other.owed)

    def __repr__(self):
        return f"StandingLooks({self._last!r}, owed={self.owed})"

    def vouch(self, t, here, ridge, key, settled, coasting, off_u, radius_u, gate_u, consistent) -> bool:
        """``here`` read at ``t`` may be believed by the clauses: ``ridge`` (clause 1), ``key`` (the lift and the
        tracker's state since the last believed fix, clauses 2 and 6), ``settled`` (clause 2, the caller's),
        ``coasting`` (3), ``off_u`` from the estimate within ``gate_u`` (4), ``radius_u`` (5), ``consistent`` (7),
        ``owed`` (8). Every call forgets the previous reading unless this one is a resolved ridge reading; a True
        answer sets ``owed``."""
        last, self._last = self._last, ((key, (float(here[0]), float(here[1])), t) if ridge else None)
        vouched = bool(ridge and settled and consistent and coasting and off_u <= gate_u
                       and radius_u <= SETTLED_RADIUS_U and not self.owed and last is not None and last[0] == key
                       and last[2] < t and math.dist(last[1], here) <= AGREE_U)
        self.owed = self.owed or vouched
        return vouched
