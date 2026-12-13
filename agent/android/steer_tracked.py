"""The steered push's ticks read through the tracker (the walker's perception rebuild, risks 1004-1005). Dev only: android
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
  (STALE_S, FROZEN_S under the held push) and every check of steer_push, PUSH_MAX_S included. No timer of its own
  but one: an unnamed crossing's PUSH_MAX_S (below).
- A stretch crossing (risk 1005; walk_position.Crossing, route data walk_routes.STRETCHES): only the push the walker's
  position granted one to (TrackedPosition.hold_for: from the stop point toward the goal after the stretch, the
  estimate TRUSTED; ``take`` hands it to this push's judge once). Its bound is the crossing's computed one (the walker's
  hold, steer.chain's max_s up to CROSSING_MAX_S; the gesture's limit that + 0.5 s). The crossing is one planned
  action (risk 1009): the grant arms it for this push only, and the stretch is named (entered) when the estimate comes
  onto its line (along >= 0, across <= STRETCH_ACROSS_U, before its end) with no reading refused since the last
  believed one and the estimate no farther from that reading than the stop point from the line's start
  (TrackedPosition.may_enter: a tick gap that ages the estimate past TRUST_AGE_S no longer matters); until then the
  push aims at the stretch's end and is judged as any; a tick requested at PUSH_MAX_S or later with the stretch not
  named ends it ("time", before any naming), and coming onto the line otherwise lifts ("lost", why "unnamed"): past
  PUSH_MAX_S a push holds only with its stretch named (to the tick: steer_push's own checks). On it:
  blind, unjudged (the dead reckoning stops at the end while the character runs on), aimed along the line, from
  END_TURN_U before the end along the end -> goal bearing (the yaw still corrects it every tick); its bounds are the
  tracker's (REANCHOR_WITHIN_S, STALE_S) and the push's. The tracker re-anchors only past the end; from then on the
  push is an ordinary one toward its goal (arrival, passing, stall, convergence, the same bound). The next fix's hint
  is the estimate (the dead reckoning on the stretch, which stops at its end while the character runs on: no bound on
  its error past the end), the search radius the push's usual one. Known bound (risk 1006): a coherent parallel track
  strictly past the end can re-anchor the tracker (walk_track's smoothness is the run's own, not the route's); the
  push then steers on it. No rule before device evidence: the first crossings log where they re-anchored.

Every safety check of steer_push (the fetch, the frame's age, the HUD landmark, the focus, the text pass, the move's
limit, PUSH_MAX_S, a stop request, the yaw misses, the reversal) is steer_push's own and untouched by the judge."""
from __future__ import annotations

import math

from android.steer import PUSH_MAX_S, bearing
from android.walk_track import COASTING, RUN, TRUSTED

# the tracker's verdicts that are evidence of where the character is (a repeat is: it stands or the minimap has not
# updated); on any other tick the estimate is not judged (a stalled estimate behind rejected readings is no stall)
EVIDENCE = ("accepted", "reanchored", "candidate", "repeated")
STRETCH_ACROSS_U = 4.0  # the estimate this close to a stretch's line when it is named (walk_track.CORRIDOR_SIDE_U)
END_TURN_U = 1.0  # the dead reckoning this close to the stretch's end: aim on toward the goal (route 2: a 12 deg turn)


def judge_for(position):
    """A steer_push ``judge`` factory reading each tick through ``position`` (the walker's TrackedPosition); a push it
    granted a crossing (TrackedPosition.hold_for) gets that crossing, and only that push its longer bound (``bound``,
    read by steer.chain and steer.send_push before the push begins)."""
    return _Judges(position)


class _Judges:
    def __init__(self, position):
        self.position = position

    def __call__(self, start, target, t0, params):
        return TrackedJudge(self.position, start, self.position.take(start, target), t0)

    def bound(self, start, target, ordinary):
        """The bound hold_for granted to the push from ``start`` toward ``target``, else ``ordinary``."""
        granted = self.position.granted
        return granted[3] if granted is not None and granted[:2] == (
            (float(start[0]), float(start[1])), (float(target[0]), float(target[1]))) else ordinary


class TrackedJudge:
    """steer.FixJudge's interface on a TrackedPosition (module docstring)."""

    def __init__(self, position, start, crossing, t0):
        self.pos, self.crossing, self.t0 = position, crossing, t0
        self.lifts = position.lifts  # armed for this push only: a lift told since ends the arming
        self.named = self.crossed = self.entered = False
        self.why = ""  # why the armed stretch was not entered (the tick's record)
        self.hinted = (float(start[0]), float(start[1]))

    def hint(self):
        return self.hinted

    def _name(self, t):
        """The armed crossing's stretch entered once, when the estimate lies on its line before its end and the
        position lets it in (TrackedPosition.may_enter, risk 1009); "unnamed" when the estimate came onto the line
        otherwise (the arming is then spent: the push lifts)."""
        if self.crossing is None or self.named or self.crossed or self.pos.lifts != self.lifts:
            return None
        estimate = self.pos.estimate(t)
        along, across = self.crossing.along_across(estimate.position)
        if along < 0.0 or across > STRETCH_ACROSS_U:
            return None
        if along >= math.dist(self.crossing.start, self.crossing.end) or not self.pos.may_enter(self.crossing, t):
            try:  # for the tick's record only (read-only; never a reason of its own)
                self.why = "past the line's end" if along >= math.dist(self.crossing.start, self.crossing.end) \
                    else self.pos.enter_why(self.crossing, t)
            except Exception:  # noqa: BLE001
                self.why = "?"
            return "unnamed"
        self.pos.stretch(self.crossing.start, self.crossing.end, t)
        self.named = self.entered = True
        return None

    def aim(self, aim, here, sure, target):
        """steer_push's world aim: toward ``target`` from a sure ``here``, else held; a crossing's own until it is over."""
        crossing = self.crossing
        if crossing is None or self.crossed:
            return bearing(target[0] - here[0], target[1] - here[1]) if sure else aim
        if not self.named:
            return bearing(crossing.end[0] - here[0], crossing.end[1] - here[1]) if sure else aim
        along = crossing.along_across(self.hinted)[0]
        (sx, sy), (ex, ey), (gx, gy) = crossing.start, crossing.end, crossing.goal
        if along >= math.dist((sx, sy), (ex, ey)) - END_TURN_U:
            return bearing(gx - ex, gy - ey)
        return bearing(ex - sx, ey - sy)

    def judge(self, io, tick, fix, requested, angle):
        """steer_push's ``judge``: the reason the push ends ("lost", "time"), or (here or None on a stretch, now,
        sure: the estimate TRUSTED)."""
        self.pos.tick(requested, RUN, angle)
        if self.crossing is not None and not self.named and requested - self.t0 >= PUSH_MAX_S:
            return "time"  # a crossing not named by PUSH_MAX_S holds no longer than an ordinary push (before naming)
        unnamed = self._name(requested)
        if self.entered:  # the tick the armed stretch was entered on (the record)
            tick["entered"], self.entered = True, False
        tick["fix"] = [round(fix.x, 2), round(fix.y, 2)]
        tick["yaw"] = None if fix.heading is None else round(fix.heading, 1)
        tick["score"], tick["method"], tick["ok"] = round(float(fix.score), 3), fix.method, bool(fix.reliable)
        if getattr(fix, "candidate", None) is not None:  # the record's: the match's other place, as FixJudge's
            tick["candidate"] = [round(float(v), 2) for v in fix.candidate]
        if getattr(fix, "ridge", None) is not None:
            tick["ridge"] = True
        tick["verdict"] = self.pos.observe(None, fix, requested)
        now = io.now()
        estimate = self.pos.estimate(now)
        tick["track"] = estimate.state
        tick["age"] = None if estimate.age_s is None or not math.isfinite(estimate.age_s) else round(estimate.age_s, 3)
        tick["reach"] = round(estimate.radius_u, 2) if math.isfinite(estimate.radius_u) else None
        if estimate.state not in (TRUSTED, COASTING) or unnamed:
            tick["lost_why"] = unnamed or estimate.why or estimate.state
            if unnamed:
                tick["unnamed_why"] = self.why
            return "lost"
        self.hinted = estimate.position
        tick["estimate"] = [round(estimate.position[0], 2), round(estimate.position[1], 2)]
        if self.named and tick["verdict"] == "reanchored":  # only past the end: an ordinary push from here
            self.crossed, tick["crossed"] = True, True
        if self.pos.tracker.stretching:
            tick["stretch"] = True
            return None, now, False
        if tick["verdict"] not in EVIDENCE:  # a rejected, refused or unread reading tells nothing: blind, unjudged
            return None, now, False
        return estimate.position, now, estimate.state == TRUSTED
