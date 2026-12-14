"""Where the walker is and how sure: the one seam between the walker's perception (minimap readings) and its gestures.

``LookPosition`` is the stop-and-look walker's (move.Walker before the rebuild, unchanged): a position exists only as
the last accepted minimap fix, a new fix is believed when it is plausible for the last gesture's modelled motion and,
without input since the anchor (the first fix after the last input), within REFIX_SHIFT_U of it. ``move.Walker``
reads and writes this state only through these methods; the tracked implementation on ``walk_track.Tracker`` (the
rebuild), ``TrackedPosition``, offers the same ones and answers from a ``walk_track.Tracker``: ``begin`` + ``released``
~ ``Tracker.push`` + ``Tracker.lifted``, ``tick`` ~ ``Tracker.push`` (a steered push's angle), ``observe`` ~
``Tracker.observe`` (its verdict decides ``plausible``), ``anchor`` ~ ``Tracker.anchor``, ``expect`` ~
``Tracker.estimate``. (No ``.lift(`` call may appear outside the runtime: test_android_isolation, hence ``released``
and ``Tracker.lifted``.) The walker chooses one at construction (``move.Walker(position=...)``; LookPosition unless a
dev caller says otherwise). Pure: no clock (every time is passed in), no I/O, no input."""
from __future__ import annotations

import copy
import math
from typing import NamedTuple

from android.walk_model import (MATCH_SPREAD_U, PLAUSIBLE_FACTOR, PLAUSIBLE_SLACK_U, REFIX_SHIFT_U, SETTLE_S,
                                _distance, expected_distance, plausible_distance, resolve_ridge, ridge_gate)
from android.walk_stretch import REANCHOR_RUN_S
from android.walk_track import (CANDIDATE_GATE_U, COASTING, FIX_LAG_S, FIX_NOISE_U, FLOAT, LOST, MINIMAP_UPDATE_S, RUN,
                                TRUSTED, WALK, Observation, Tracker)
from android.walk_zone import Zone, Zones

KINDS = (RUN, WALK, FLOAT)  # a push's speed class (walk_track)
END_METHODS = ("luma", "outside_camera_cone")  # plain matches that may confirm the route's end (confirm_end, risk 564)
TRUSTED_READING, CANDIDATE_READING, NO_READING = "trusted", "candidate", "none"  # a reading's reliability (observe)
LOST_TEXT = "小地图定位不可信（匹配分数太低或位置跳变），已停止"
# the tracker's LOST reasons (walk_track.Estimate.why) in TrackedPosition's stop message (risk 1004)
LOST_WHY = {"stale": "太久没有新的可信定位", "frozen": "推着走时读数一直没变", "rejections": "连续多个读数被拒",
            "elsewhere": "连续几个读数一致指向别处", "stretch": "命名段走完后没能重新定位"}
# the tracker's verdicts that let the walker act on the reading (plausible; "settled": walk_settle, risk 1016)
BELIEVED = ("accepted", "reanchored", "settled")
REFUSED = ("rejected", "rejected_again", "refused", "invalid")  # a reading the tracker would not take (risk 1009)
CROSSING_TEXT = "穿过命名段的推动结束时段还开着，段终点之后还没重新定位（{}），已停止"

# ---- a named stretch crossed by one steered push (risk 1005; route data walk_routes.STRETCHES) ----
# The push begins at the stop point before the stretch (within CROSSING_FROM_U of it, before the line's start, the
# estimate TRUSTED), aims along the stretch, past its end toward the next goal, and is bounded by
#   (its start's straight distance to the line's start + the stretch's length) / RUN_SLOWEST_U_S + REANCHOR_WINDOW_S,
# never above CROSSING_CAP_S: the character's run to the end at the slowest full-ring speed, then the re-anchor
# (walk_track: the first reading past the end shows up at most FIX_LAG_S + one minimap update after the character
# passes it; the smooth run then spans REANCHOR_RUN_S), plus two of the steered loop's gaps between readings
# (CROSSING_TICK_GAP_S: the run's first reading and its last each come up to one gap late; risk 1020, device
# 12-14: the first reading past the end 3.69 s into the push against the model's 3.72, the run 0.91 s long when a
# 0.23 s text check carried the loop past the bound). Route 2 from its stop point: (4.4 + 15.4) / 6.5 + 1.55 + 0.64
# = 5.24 s.
CROSSING_FROM_U = 2.0  # the stop point's arrival radius (1.35 u) and the look's noise
RUN_SLOWEST_U_S = 6.5  # full ring 6.5-7.2 u/s (route 2's hub, 12-11): the input the first device crossings check
REANCHOR_WINDOW_S = FIX_LAG_S + MINIMAP_UPDATE_S + REANCHOR_RUN_S
CROSSING_TICK_GAP_S = 0.32  # the steered loop's gap between two readings: p99 of n = 1,091 (12-11 and 12-14 device
# pushes; median 0.058, p99.9 0.39, max 0.42); a text check every ~1.2 s costs 0.21-0.33 s
RECORDS_MAX = 4000  # a TrackedPosition's unwritten records (a sink): past this each is dropped and counted (a lift writes)
CROSSING_CAP_S = 5.5  # steer.CROSSING_MAX_S: gesture.STEER_STRETCH_MAX_S (6.0) less the 0.5 s margin (a test holds it)


class Crossing(NamedTuple):
    """One crossing: the stop point, the stretch's line (start, end) and the push's goal after it (map x, y)."""
    stop: tuple
    start: tuple
    end: tuple
    goal: tuple

    def along_across(self, point):
        """``point``'s distance along the line from its start and across it."""
        (sx, sy), (ex, ey) = self.start, self.end
        length = math.hypot(ex - sx, ey - sy)
        ux, uy, dx, dy = (ex - sx) / length, (ey - sy) / length, point[0] - sx, point[1] - sy
        return dx * ux + dy * uy, abs(dx * uy - dy * ux)

    def bound(self, start) -> float:
        """The push's computed bound from ``start`` (the comment above)."""
        path = _distance(start, self.start) + _distance(self.start, self.end)
        return min(CROSSING_CAP_S, path / RUN_SLOWEST_U_S + REANCHOR_WINDOW_S + 2 * CROSSING_TICK_GAP_S)


class Step(NamedTuple):
    """The last gesture's motion: from ``origin`` for ``seconds`` along ``bearing`` (None: no walking motion, a point
    action), a float's predicted ``reach`` (None: a walking step's model), the unshown lag ``carry`` it took over."""
    origin: tuple
    seconds: float
    bearing: float | None
    reach: float | None
    carry: float = 0.0


class LookPosition:
    def __init__(self):
        self.position = None  # the last accepted fix (x, y)
        self.lift_at = None  # the clock when the last gesture returned (its lift confirmed)
        self.last_step = None  # Step of the last gesture (a float's with its reach), None before the first
        self.fixed = (None, None)  # (frame, fix) of the last minimap reading: a step's yaw must be that frame's own
        self.yaws = []  # (last lift, frame, yaw) of the last two minimap readings with a yaw (Walker._camera_align)
        self.push_yaw = None  # (its lift, yaw, usable) of the last walking step: the yaw a nudge may carry
        self._anchor = None  # the first fix after the last input: no-input rechecks stay within REFIX_SHIFT_U of it
        self._carry = 0.0  # the last walking step's unshown travel when its fix was unsettled (MATCH_SPREAD_U)
        self._stepped = False  # the last gesture's Step was told (step() after its released())
        self.looks = []  # every reading since the last lift, in order, as the walker resolved it (confirm_end)

    # -- gestures --

    def begin(self, clock, hold, motion=None):
        """A gesture of ``hold`` s is about to be sent now (``clock()``, called only by the tracked implementation: the
        walker's clock readings stay what they were); ``motion`` (kind, screen angle, world bearing or None[, a float's
        reach]) when it moves the character. The stop-and-look walker needs nothing before the lift."""

    def tick(self, t, kind, angle, bearing=None, expect_u=None):
        """A steered push's stick at ``t`` (a changed kind or angle is a new push). Nothing here (one step, one look)."""

    def hold_for(self, start, goal, ordinary):
        """A steered push's bound from ``start`` toward ``goal``: ``ordinary`` (the stop-and-look walker crosses nothing)."""
        return ordinary

    def passed(self, goal) -> bool:
        """The last push went on past ``goal`` (pass=on, risk 1015): never here (nothing passes a point on)."""
        return False

    def firm(self) -> bool:
        """The believed position may carry a take-off (a float or a jump; risk 1019): always here."""
        return True

    def released(self, t, walked=None):
        """A gesture returned at ``t`` (its lift confirmed): the next accepted fix becomes the anchor. ``walked``: a
        walking step's (yaw, usable), kept for a nudge (push_yaw); any other gesture carries no lag."""
        self.lift_at, self._stepped, self.looks = t, False, []
        if walked is None:
            self._carry = 0.0  # not a walking step: nothing carried (MATCH_SPREAD_U)
        else:
            self.push_yaw = (t, *walked)
        self._anchor = None

    def step(self, origin, seconds, bearing, reach=None) -> float:
        """The motion of the gesture just lifted (Step); returns the lag it took over (the next one starts at 0)."""
        carry, self._carry = self._carry, 0.0
        self.last_step = Step(origin, seconds, bearing, reach, carry)
        self._stepped = True
        return carry

    def carry_over(self, carry: float):
        """The lag a walking step's unsettled fix did not show yet (MATCH_SPREAD_U): taken over by the next step."""
        self._carry = carry

    # -- readings --

    def forget(self):
        """A reading starts: until it returns, no frame has a reading (a step's yaw must be its frame's own)."""
        self.fixed = (None, None)

    def observe(self, frame, fix, at=None, kind=None):
        """The minimap reading ``fix`` of ``frame`` (believed or not): its yaw joins the last two since a gesture.
        ``at`` (the frame's capture request) and ``kind`` (reading_kind) are the tracked implementation's."""
        self.fixed = (frame, fix)
        self.looks.append(fix)
        if getattr(fix, "heading", None) is not None:  # the last two yaws read since a gesture (CAMERA_STEADY_DEG)
            self.yaws = (self.yaws + [(self.lift_at, frame, fix.heading)])[-2:]

    def anchor(self, here):
        """The trusted hinted first fix: the anchor before any input."""
        self._anchor = here

    def accept(self, here):
        """A believed fix: the position, and the anchor when it is the first since the last input."""
        self.position = here
        if self._anchor is None:
            self._anchor = here

    # -- what the walker asks --

    def stood(self):
        """Where the character stands once the walk stopped (risk 561, route_resume): the last accepted fix; when the
        last gesture was a step and no fix was accepted since its lift (a stop on its look, e.g. a HUD wait that ran
        out), that step's modelled end (LookPosition.expect without an anchor) instead of the fix before the step: the
        model the walker itself accepts that step's fix on (plausible), so a step blocked and the character then moved
        to about its modelled end cannot be told from a step walked in full."""
        step = self.last_step
        if self._anchor is not None or step is None or not self._stepped:
            return self.position
        return LookPosition.expect(self, step.origin, step.seconds, step.bearing, step.reach, step.carry)[1]

    def settled(self, at) -> bool:
        """A frame captured at ``at`` shows the minimap settled after the last lift (SETTLE_S)."""
        return self.lift_at is None or at - self.lift_at >= SETTLE_S

    def settle_wait(self, now) -> float:
        """Seconds from ``now`` until SETTLE_S after the last lift (negative: already settled)."""
        return SETTLE_S - (now - self.lift_at)

    def expect(self, origin, seconds, world, reach=None, carry=0.0):
        """(anchor, predicted, gate) for the next fix: after a step of ``seconds`` along ``world`` from ``origin`` (a
        float's: its ``reach``), its modelled end and the ridge gate around it; without input since the anchor, the
        anchor and REFIX_SHIFT_U."""
        anchor = self._anchor
        if anchor is not None:
            return anchor, anchor, REFIX_SHIFT_U
        return (None, *modelled_end(origin, seconds, world, reach, carry))

    def plausible(self, fix, origin, seconds, anchor, reach=None, carry=0.0) -> bool:
        """Trusted, plausible for the last step (a float's: within PLAUSIBLE_FACTOR x its predicted ``reach`` plus the
        slack), and without input since the anchor: within REFIX_SHIFT_U of both the anchor and the preceding accepted
        fix (two false peaks on either side of the anchor cannot add up)."""
        here = (fix.x, fix.y)
        limit = plausible_distance(seconds) + max(0.0, carry + MATCH_SPREAD_U - PLAUSIBLE_SLACK_U) \
            if reach is None else PLAUSIBLE_FACTOR * reach + PLAUSIBLE_SLACK_U
        return fix.reliable and _distance(here, origin) <= limit and (
            anchor is None or (_distance(here, anchor) <= REFIX_SHIFT_U
                               and _distance(here, self.position) <= REFIX_SHIFT_U))

    def confirm_end(self, goal):
        """Risk 564 (the orchestrator 12-14 20:02, 20:44): nothing was sent since the final step's lift, so the looks of
        this stand describe one position; when accepted looks disagree, a reliable reading (a plain match) outranks an
        unreliable one (a ridge reading's candidate: its place along the ridge is not read), and within the same class
        the latest decides. A look is accepted as the first look after a step would be, against the step's modelled
        end -- a plain match (END_METHODS) by the step's plausibility; a ridge reading by its candidate within the ridge
        gate of the modelled end (resolve_ridge), then the same plausibility -- never against a fix an earlier look of
        this stand made the anchor. The deciding look within ``goal``'s radius (a point without an action) confirms the
        end and becomes the anchor and the position (Walker._accept); None otherwise (END_UNCONFIRMED)."""
        step = self.last_step
        if goal.action or step is None or not self._stepped:
            return None
        predicted, gate = modelled_end(*step)
        latest = {}  # reliable (True: a plain match) or not (False: a ridge candidate) -> the latest look accepted
        for fix in reversed(self.looks):
            reliable = getattr(fix, "ridge", None) is None
            if not reliable:
                fix = resolve_ridge(fix, (predicted, gate))[0]
            elif fix is None or fix.method not in END_METHODS:
                continue
            if LookPosition.plausible(self, fix, step.origin, step.seconds, None, step.reach, step.carry):
                latest.setdefault(reliable, fix)
        decided = latest.get(True, latest.get(False))
        if decided is None or _distance((decided.x, decided.y), (goal.x, goal.y)) > goal.radius:
            return None
        self._anchor = None
        return decided

    def read_on(self, frame, fix) -> bool:
        """The last reading was made on ``frame`` and returned this ``fix`` (a step's yaw is that frame's own)."""
        last_frame, last = self.fixed
        return last_frame is not None and last_frame is frame and last is fix

    def decided(self, frame):
        """The fix last read on ``frame``, None when the last reading was another frame's (risk 546)."""
        last_frame, fix = self.fixed
        return fix if last_frame is not None and last_frame is frame else None

    def yaw_before(self, frame):
        """When the last yaw was read on ``frame``: (the yaw read before it, whether that one was read since the last
        lift); else None."""
        if len(self.yaws) < 2 or self.yaws[-1][1] is not frame:
            return None
        lift, _frame, yaw = self.yaws[-2]
        return yaw, lift == self.lift_at

    def lost_text(self) -> str:
        """The walker's stop message when no fix was plausible after its retry (Walker._track)."""
        return LOST_TEXT

    def walked_yaw(self):
        """The yaw the last gesture, a walking step, was steered by when it is usable (push_yaw); else None."""
        last = self.push_yaw
        return None if last is None or last[0] != self.lift_at or not last[2] else last[1]


def modelled_end(origin, seconds, world, reach=None, carry=0.0):
    """(predicted, gate): a step's modelled end -- ``seconds`` along ``world`` from ``origin`` (a float's: its
    ``reach``) -- and the ridge gate around it (ridge_gate); without a bearing, ``origin`` itself."""
    if world is None:
        return origin, ridge_gate(0.0, carry)
    ahead = expected_distance(seconds) if reach is None else reach  # a float: the model's landing distance
    return (origin[0] + ahead * math.sin(math.radians(world)),
            origin[1] - ahead * math.cos(math.radians(world))), ridge_gate(ahead, carry)


def reading_kind(fix) -> str:
    """TRUSTED_READING; CANDIDATE_READING for a fix not reliable or a ridge reading (one the walker resolved stays a
    candidate: Fix.ridge is kept); NO_READING without a fix."""
    if fix is None:
        return NO_READING
    if getattr(fix, "ridge", None) is not None or not fix.reliable:
        return CANDIDATE_READING
    return TRUSTED_READING


def _finite(*values):
    if not all(v is None or math.isfinite(v) for v in values):
        raise ValueError(f"not finite: {values}")


class TrackedPosition(LookPosition):
    """The rebuild's position (risk 1002): LookPosition's bookkeeping for the walker's own questions (the lift, the
    last step, the yaws, the frame of the last reading) and a walk_track.Tracker that decides what is believed.

    Every time reaches the tracker in order; a time before the latest told (``now``), one not finite, or any argument
    the tracker would refuse raises ValueError before anything changes here or in the tracker. A ``begin`` motion is
    told to the tracker as a push at its own time when its gesture's lift is ``released`` (then the lift), at the
    push's first ``tick``, or before an ``anchor``/``stretch``; a reading before any of those means the gesture never
    went out (move.DecisionExpired): the motion is dropped. A gesture without motion (a bell) ends any held push at its
    lift. ``plausible`` (what the walker may act on): the very last reading, while the tracker is not LOST, believed as
    a new fix ("accepted", "reanchored", "settled"), or a trusted repeat of the believed fix that the estimate still
    stands on; a candidate the tracker took only refines its estimate and is never acted on (review round 1). ``zones``: the route's
    candidate zones (walk_routes.ZONES: polylines, or walk_zone.Zone with the legs they serve), declared on the tracker
    (walk_zone: there its candidates are judged as trusted readings, their repeats too); one a crossing's stretch line
    runs through is refused (ValueError). The walker's leg (risk 1011) is the goal of its last ``hold_for``, told to the
    zones: it only narrows where a zone acts (walk_zone's header). A crossing's stretch is entered (``may_enter``, risk
    1009) only by the push granted it, when no reading was refused since the last believed one and the estimate has
    coasted from that reading no farther than the crossing's stop point lies from its start.

    ``sink`` (dev: crystal_walk.tracked's walk_diagnostics.TrackLog): what the position saw, for the device runs' logs
    (nothing decided on it): every reading (time, position, trusted, the tracker's verdict, held or standing, the leg;
    a standing look also the estimate before and after it), every anchor and every grant asked for a crossing's goal
    (``hold_for``: the estimate, granted or why not), appended to memory only (at most RECORDS_MAX, the rest counted in
    ``dropped``) and handed to ``sink`` at each lift (``released``) and on ``flush``; a sink that raises is counted
    (``record_errors``), never passed on."""

    def __init__(self, crossings=(), zones=(), sink=None):
        super().__init__()
        self.sink, self.records, self.dropped, self.record_errors = sink, [], 0, 0
        self.lifted_at = None  # the last lift's time (the records' "since the lift")
        self.zones = Zones()  # the tracker's own (its leg is told here: hold_for)
        self.tracker = Tracker(self.zones)
        self.crossings = tuple(Crossing(*map(_point, entry)) for entry in crossings)
        for points in zones:
            zone = points if isinstance(points, Zone) else Zone(points)
            if any(zone.crosses(crossing.start, crossing.end) for crossing in self.crossings):
                raise ValueError("a candidate zone may not overlap a crossing's stretch")
            self.tracker.candidate_zone(zone)
        self.believed, self.refused = None, False  # the last believed reading (or anchor), a refusal since (risk 1009)
        self.granted = None  # (start, goal, Crossing, bound) of the push hold_for granted, until its judge takes it
        self._passed = set()  # the points the last push passed on (pass_on), until the next hold_for
        self.now = None  # the latest time told (a begin's, a tick's, a lift's, an anchor's or a reading's)
        self.verdict = (None, None, False)  # (fix, the tracker's verdict, trusted or in a zone acting then) of the last
        self.lifts = 0  # lifts told (a judge's arming ends at the next: steer_tracked, risk 1009)
        self._pending = None  # (t, kind, angle, bearing, expect u) of a motion begun, not yet told to the tracker
        self._held = None  # (kind, angle) of the push the tracker holds from ticks

    def _time(self, t):
        if t is None:
            if self.now is None:
                raise ValueError("no time told yet")
            return self.now
        _finite(t)
        if self.now is not None and t < self.now:
            raise ValueError(f"time went back: {t} < {self.now}")
        return t

    def _commit(self):
        """The pending motion told to the tracker at its own time (nothing reached the tracker since its begin)."""
        if self._pending is not None:
            begun, self._pending = self._pending, None
            self.tracker.push(*begun)
            self._held = begun[1:3]

    # -- gestures --

    def begin(self, clock, hold, motion=None):
        t = self._time(clock())
        _finite(hold)
        pending = None
        if motion is not None:
            kind, angle, bearing, reach = (tuple(motion) + (None,))[:4]
            if kind not in KINDS:
                raise ValueError(f"unknown push kind {kind!r}")
            _finite(angle, bearing, reach)
            if reach is not None and reach < 0:
                raise ValueError(f"negative reach {reach}")
            expect_u = None if bearing is None else reach if reach is not None else \
                max(0.0, expected_distance(hold)) if kind == RUN else None
            pending = (t, kind, angle, bearing, expect_u)
        self._pending, self.now, self.verdict = pending, t, (None, None, False)

    def tick(self, t, kind, angle, bearing=None, expect_u=None):
        t = self._time(t)
        if kind not in KINDS:
            raise ValueError(f"unknown push kind {kind!r}")
        _finite(angle, bearing, expect_u)
        if expect_u is not None and expect_u < 0:
            raise ValueError(f"negative expected distance {expect_u}")
        self._commit()
        if self._held != (kind, angle):
            self.tracker.push(t, kind, angle, bearing, expect_u)
            self._held = (kind, angle)
        self.now, self.verdict = t, (None, None, False)

    def released(self, t, walked=None):
        t = self._time(t)
        self._commit()
        self.tracker.lifted(t)
        self._held, self.now, self.verdict = None, t, (None, None, False)
        self.granted = None  # a grant no push took by a lift is void (risk 1009: arming never outlives its push)
        self.lifts += 1
        super().released(t, walked)
        self.lifted_at = t
        self.flush()

    # -- records (``sink``: nothing here is read back) --

    def _note(self, entry):
        if len(self.records) < RECORDS_MAX:
            self.records.append(entry)
        else:
            self.dropped += 1

    def _seen_now(self, t):
        """(state, position, radius, age) of the estimate at ``t`` for a record; None when it cannot be told."""
        try:
            e = self.tracker.estimate(t)
        except Exception:  # noqa: BLE001 (read-only; a record never stops a walk)
            return None
        return e.state, e.position, e.radius_u, e.age_s

    def flush(self):
        """The records so far to ``sink`` (with the dropped count; a sink that raises is counted, never passed on)."""
        if self.sink is None or not (self.records or self.dropped):
            return
        entries, dropped, self.records, self.dropped = self.records, self.dropped, [], 0  # dropped since the last write
        try:
            self.sink(entries, dropped)
        except Exception:  # noqa: BLE001 (a log is never a reason to stop or change a walk)
            self.record_errors += 1

    # -- readings --

    def forget(self):
        super().forget()
        self.verdict = (None, None, False)

    def observe(self, frame, fix, at=None, kind=None):
        """Feeds the tracker (``at`` required; ``kind`` may only demote what reading_kind says); returns its verdict,
        kept for ``plausible``."""
        if at is None:
            raise ValueError("a tracked reading needs its time")
        at = self._time(at)
        order = (TRUSTED_READING, CANDIDATE_READING, NO_READING)
        if kind is not None and kind not in order:
            raise ValueError(f"unknown reading kind {kind!r}")
        kind = max(reading_kind(fix), kind or TRUSTED_READING, key=order.index)
        where, trusted = (None if kind == NO_READING else (fix.x, fix.y)), kind == TRUSTED_READING
        standing = self.sink is not None and self._held is None  # a standing look: the estimate before it, recorded
        before = self._seen_now(at) if standing else None
        ridge = kind == CANDIDATE_READING and getattr(fix, "ridge", None) is not None and fix.reliable  # resolved
        verdict = self.tracker.observe(Observation(at, where, trusted, getattr(fix, "score", None),
                                                   getattr(fix, "heading", None), ridge))
        if verdict != "invalid":
            self._pending = None
        if verdict in BELIEVED:
            self.believed, self.refused = where, False
        elif verdict in REFUSED:
            self.refused = True
        as_trusted = trusted or (verdict == "repeated" and self.tracker.zoned(where))  # its leg (reviews 1, 2)
        self.now, self.verdict = at, (fix, verdict, as_trusted)
        if self.sink is not None:  # memory only; a standing look's estimate after it too
            self._note(("read", at, where, trusted, verdict, self._held is not None, self.zones.leg, self.lifted_at,
                        before, self._seen_now(at) if standing else None))
        if verdict == "invalid":  # a non-finite yaw never joins the yaws (follow-up review)
            self.fixed = (frame, fix)
        else:
            super().observe(frame, fix)
        return verdict

    def anchor(self, here, t=None):
        """The walker's decision (its trusted hinted first fix): the tracker's anchor at ``t`` (the last time told)."""
        t = self._time(t)
        _finite(*here)
        self._commit()
        self.tracker.anchor(t, here)
        self.now, self.verdict = t, (None, None, False)
        self.believed, self.refused = _point(here), False
        super().anchor(here)
        if self.sink is not None:
            self._note(("anchor", t, _point(here)))

    # -- what the walker asks --

    def confirm_end(self, goal):
        """Not applicable: the tracker decides what is believed, at the end as anywhere (risk 564 is LookPosition's)."""
        return None

    def expect(self, origin, seconds, world, reach=None, carry=0.0, at=None):
        """LookPosition's anchor; the tracker's estimate at ``at`` (the last time told) and CANDIDATE_GATE_U as the
        prediction and gate while it tracks; LookPosition's model otherwise (lost: nothing will be plausible)."""
        anchor, predicted, gate = super().expect(origin, seconds, world, reach, carry)
        estimate = self.tracker.estimate(self._time(at)) if self.now is not None or at is not None else None
        if estimate is not None and estimate.state in (TRUSTED, COASTING):
            predicted, gate = estimate.position, CANDIDATE_GATE_U
        return anchor, predicted, gate

    def plausible(self, fix, origin, seconds, anchor, reach=None, carry=0.0) -> bool:
        """See the class docstring; the step's numbers are not consulted."""
        last, verdict, trusted = self.verdict
        if fix is None or last is not fix or self.now is None:
            return False
        estimate = self.tracker.estimate(self.now)
        if estimate.state == LOST:
            return False
        if verdict in BELIEVED:
            return True
        return verdict == "repeated" and trusted \
            and _distance(estimate.position, (fix.x, fix.y)) <= FIX_NOISE_U

    def hold_for(self, start, goal, ordinary):
        """A crossing's computed bound when the push from ``start`` toward ``goal`` is one (its goal; ``start`` within
        CROSSING_FROM_U of its stop point and before its line's start; the estimate TRUSTED at the last time told; no
        stretch open), granted to that push only (``take``); else ``ordinary``."""
        self.granted, self._passed = None, set()
        start, target = _point(start), (float(goal.x), float(goal.y))
        self.zones.on_leg(target)  # the walker's leg: the zones that name it act (risk 1011)
        try:
            if self.now is None or self.tracker.stretching or self.tracker.estimate(self.now).state != TRUSTED:
                return ordinary
            for crossing in self.crossings:
                if target == crossing.goal and _distance(start, crossing.stop) <= CROSSING_FROM_U \
                        and crossing.along_across(start)[0] < 0.0:
                    self.granted = (start, target, crossing, crossing.bound(start))
                    return self.granted[3]
            return ordinary
        finally:
            if self.sink is not None:  # the record of a grant asked for a crossing's goal (read-only)
                self._grant_note(start, target, ordinary)

    def _grant_note(self, start, target, ordinary):
        """A grant asked for a crossing's goal, recorded: the estimate, the bound, granted or the first reason not."""
        crossing = next((c for c in self.crossings if c.goal == target), None)
        if crossing is None:
            return
        try:
            seen = None if self.now is None else self._seen_now(self.now)
            why = "granted" if self.granted is not None else "no_time" if seen is None else \
                "stretch_open" if self.tracker.stretching else "not_trusted" if seen[0] != TRUSTED else \
                "far_from_stop" if _distance(start, crossing.stop) > CROSSING_FROM_U else "past_line_start"
            self._note(("grant", self.now, start, target, seen,
                        self.granted[3] if self.granted is not None else ordinary, why))
        except Exception:  # noqa: BLE001 (a record never changes the grant)
            self.record_errors += 1

    def pass_on(self, goal, after, t, here, side):
        """A held push passed ``goal`` on toward ``after`` at ``t`` (steer_tracked.TrackedJudge, pass=on, risk 1015;
        the estimate ``here``, ``side`` u beside the leg it came along): the walker's leg is ``after``'s from now (the
        zones as hold_for tells them; no grant: only hold_for grants), and ``goal`` counts as passed for the walker
        (``passed``) until the next hold_for. Recorded ("pass") with the estimate."""
        point, target = (float(goal.x), float(goal.y)), (float(after.x), float(after.y))
        self.zones.on_leg(target)
        self._passed.add(point)
        if self.sink is not None:
            self._note(("pass", t, point, target, goal.number, after.number, here, side, self._seen_now(t)))

    def passed(self, goal) -> bool:
        return (float(goal.x), float(goal.y)) in self._passed

    def firm(self) -> bool:
        """Not while the position rests on standing candidates, no real fix since (walk_settle, risk 1019)."""
        return self.tracker.firm

    def take(self, start, target):
        """The Crossing granted to the push from ``start`` toward ``target`` (once), else None."""
        granted, self.granted = self.granted, None
        return granted[2] if granted is not None and granted[:2] == (_point(start), _point(target)) else None

    def may_enter(self, crossing, t=None) -> bool:
        """A granted crossing's stretch may be entered at ``t`` (risk 1009): the estimate TRUSTED or COASTING, no
        reading refused since the last believed one, and the estimate no farther from that reading than ``crossing``'s
        stop point from its start (no dependence on a reading within TRUST_AGE_S)."""
        estimate = self.tracker.estimate(self._time(t))
        return estimate.state in (TRUSTED, COASTING) and not self.refused and self.believed is not None \
            and _distance(estimate.position, self.believed) <= _distance(crossing.stop, crossing.start)

    def enter_why(self, crossing, t=None) -> str:
        """For a record: the first reason ``may_enter`` refuses at ``t`` ("" when it would not)."""
        estimate = self.tracker.estimate(self._time(t))
        if estimate.state not in (TRUSTED, COASTING):
            return f"state {estimate.state}"
        if self.refused or self.believed is None:
            return "refused since the last believed reading" if self.refused else "nothing believed"
        far = _distance(estimate.position, self.believed)
        return f"coasted {far:.2f} u" if far > _distance(crossing.stop, crossing.start) else ""

    def lost_text(self) -> str:
        """LookPosition's message, the crossing's when a stretch is still open, or the tracker's reason when it is LOST
        (risks 1004, 1005)."""
        estimate = self.tracker.estimate(self.now) if self.now is not None else None
        if estimate is not None and estimate.state != LOST and self.tracker.stretching:
            return CROSSING_TEXT.format(f"估计 {estimate.state}，上一个可信定位在 {estimate.age_s:.1f} s 前")
        if estimate is None or estimate.state != LOST:
            return LOST_TEXT
        return f"小地图定位丢失（{LOST_WHY.get(estimate.why, estimate.why)}），已停止"

    def stretch(self, start, end, t=None):
        t = self._time(t)
        saved = copy.deepcopy((self.tracker, self.zones, self._pending, self._held))  # one copy: the zones stay shared
        try:  # all or nothing: a refused stretch tells no pending motion (follow-up review)
            self._commit()
            self.tracker.stretch(t, start, end)
        except ValueError:
            self.tracker, self.zones, self._pending, self._held = saved
            raise
        self.now, self.verdict = t, (None, None, False)

    def estimate(self, t=None):
        return self.tracker.estimate(self._time(t))

    def heading(self, t=None):
        return self.tracker.heading(self._time(t))


def _point(p) -> tuple:
    return float(p[0]), float(p[1])
