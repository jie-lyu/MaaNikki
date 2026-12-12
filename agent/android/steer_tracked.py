"""The steered push's ticks read through the tracker (the walker's perception rebuild, risk 1004). Dev only: android
.walk_probe.chain_steer gives android.steer.chain a ``judge`` from here when crystal_walk runs with steer=chain
pos=tracked (the walker then holds a walk_position.TrackedPosition); no product module imports this one.

steer.FixJudge (today's rule) lifts on the first untrusted or jumping fast fix. Here every tick's fix goes through the
walker's own position object instead (``tick`` with the stick's angle, then ``observe`` at the frame's request time),
and the tracker's estimate decides:

- LOST (stale, frozen, rejections, elsewhere, stretch): the push lifts as "lost" with the reason in the tick
  (``lost_why``); the walker then looks on a controller frame, finds nothing plausible and stops with the tracker's
  reason (TrackedPosition.lost_text). Nothing else about the position lifts: a rejected, repeated or candidate reading
  does not.
- TRUSTED: the push steers toward the target from the estimate and judges arrival and passing from it.
- A tick whose reading the tracker did not take as evidence (rejected, rejected_again, refused, unread, invalid,
  duplicate): blind as below and unjudged (no arrival, stall or convergence check on an estimate that stopped behind
  rejected readings); the tracker's own counts end a run of them (LOST_REJECTIONS, ELSEWHERE_FIXES, STALE_S).
- COASTING (the normal state between two minimap updates is TRUSTED: TRUST_AGE_S 0.5 s; coasting means no believed fix
  for longer and a reach past TRUST_RADIUS_U): blind. The knob is held at its angle (said again on the beat), no
  arrival is judged; the stall and convergence checks still run on the estimate. Blind keeps the knob's world aim
  (the last trusted bearing to the target) and corrects it from each tick's yaw, so a camera turn of TURN_LIFT_DEG or
  more still lifts as "reversal" (review round 1). What ends it: the tracker's own bounds
  (STALE_S, FROZEN_S under the held push) and every check of steer_push, PUSH_MAX_S included. No timer of its own.
- On a named stretch (walk_routes.STRETCHES, named here when the push's target is the stretch's end point, the push
  began before its start (along the line < 0, across <= STRETCH_ACROSS_U) and the TRUSTED estimate has come onto it): blind as above and without the stall and convergence checks (the dead
  reckoning stops at the end while the character runs on to the re-anchor); its bounds are the tracker's
  (REANCHOR_WITHIN_S after the end, STALE_S) and PUSH_MAX_S. The next fix's hint is the estimate (dead reckoning on the
  stretch: within the caller's 5 u by construction); the search radius is the push's usual one, never a wide one.
  The tracker re-anchors only past the end, so its re-anchor ends the push as "passed" (the walker then looks on a
  controller frame, which a TrackedPosition believes again).

Every safety check of steer_push (the fetch, the frame's age, the HUD landmark, the focus, the text pass, the move's
limit, PUSH_MAX_S, a stop request, the yaw misses, the reversal) is steer_push's own and untouched by the judge."""
from __future__ import annotations

import math

from android.walk_track import COASTING, LOST, RUN, TRUSTED

# the tracker's verdicts that are evidence of where the character is (a repeat is: it stands or the minimap has not
# updated); on any other tick the estimate is not judged (a stalled estimate behind rejected readings is no stall)
EVIDENCE = ("accepted", "reanchored", "candidate", "repeated")
STRETCH_ACROSS_U = 4.0  # the estimate this close to a stretch's line when it is named (walk_track.CORRIDOR_SIDE_U)


def judge_for(position, stretches=()):
    """A steer_push ``judge`` factory reading each tick through ``position`` (the walker's TrackedPosition);
    ``stretches``: ((start (x, y), end (x, y)), ...), each named on a push whose target is its end."""
    lines = tuple(((float(a[0]), float(a[1])), (float(b[0]), float(b[1]))) for a, b in stretches)

    def make(start, target, t0, params):
        mine = [line for line in lines if line[1] == (float(target[0]), float(target[1]))
                and _along_across(line, start)[0] < 0.0 and _along_across(line, start)[1] <= STRETCH_ACROSS_U]
        return TrackedJudge(position, start, mine)
    return make


def _along_across(line, point):
    """``point``'s distance along ``line`` (start, end) from its start and its distance across it."""
    (sx, sy), (ex, ey) = line
    length = math.hypot(ex - sx, ey - sy)
    ux, uy, dx, dy = (ex - sx) / length, (ey - sy) / length, point[0] - sx, point[1] - sy
    return dx * ux + dy * uy, abs(dx * uy - dy * ux)


class TrackedJudge:
    """steer.FixJudge's interface on a TrackedPosition (module docstring)."""

    def __init__(self, position, start, stretches):
        self.pos, self.stretches, self.named = position, stretches, False
        self.hinted = (float(start[0]), float(start[1]))

    def hint(self):
        return self.hinted

    def _name(self, t):
        """The push's stretch named once, when the TRUSTED estimate lies on its line before its end."""
        if self.named or not self.stretches or self.pos.tracker.stretching:
            return
        estimate = self.pos.estimate(t)
        if estimate.state != TRUSTED:
            return
        (sx, sy), (ex, ey) = line = self.stretches[0]
        along, across = _along_across(line, estimate.position)
        if 0.0 <= along < math.hypot(ex - sx, ey - sy) and across <= STRETCH_ACROSS_U:
            self.pos.stretch((sx, sy), (ex, ey), t)
            self.named = True

    def judge(self, io, tick, fix, requested, angle):
        """steer_push's ``judge``: the reason the push ends ("lost", "passed"), or (here or None on a stretch, now,
        sure: the estimate TRUSTED)."""
        self.pos.tick(requested, RUN, angle)
        self._name(requested)
        tick["fix"] = [round(fix.x, 2), round(fix.y, 2)]
        tick["yaw"] = None if fix.heading is None else round(fix.heading, 1)
        tick["score"], tick["method"], tick["ok"] = round(float(fix.score), 3), fix.method, bool(fix.reliable)
        if getattr(fix, "ridge", None) is not None:
            tick["ridge"] = True
        tick["verdict"] = self.pos.observe(None, fix, requested)
        now = io.now()
        estimate = self.pos.estimate(now)
        tick["track"] = estimate.state
        if estimate.state not in (TRUSTED, COASTING):
            tick["lost_why"] = estimate.why or estimate.state
            return "lost"
        self.hinted = estimate.position
        tick["estimate"] = [round(estimate.position[0], 2), round(estimate.position[1], 2)]
        if self.named and tick["verdict"] == "reanchored" and estimate.state == TRUSTED:  # only past the end: passed
            return "passed"
        if self.pos.tracker.stretching:
            tick["stretch"] = True
            return None, now, False
        if tick["verdict"] not in EVIDENCE:  # a rejected, refused or unread reading tells nothing: blind, unjudged
            return None, now, False
        return estimate.position, now, estimate.state == TRUSTED
