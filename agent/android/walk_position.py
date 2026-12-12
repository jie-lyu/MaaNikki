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
                                _distance, expected_distance, plausible_distance, ridge_gate)
from android.walk_track import (CANDIDATE_GATE_U, COASTING, FIX_NOISE_U, FLOAT, LOST, RUN, TRUSTED, WALK, Observation,
                                Tracker)

KINDS = (RUN, WALK, FLOAT)  # a push's speed class (walk_track)
TRUSTED_READING, CANDIDATE_READING, NO_READING = "trusted", "candidate", "none"  # a reading's reliability (observe)
LOST_TEXT = "小地图定位不可信（匹配分数太低或位置跳变），已停止"
# the tracker's LOST reasons (walk_track.Estimate.why) in TrackedPosition's stop message (risk 1004)
LOST_WHY = {"stale": "太久没有新的可信定位", "frozen": "推着走时读数一直没变", "rejections": "连续多个读数被拒",
            "elsewhere": "连续几个读数一致指向别处", "stretch": "命名段走完后没能重新定位"}
BELIEVED = ("accepted", "reanchored")  # the tracker's verdicts that let the walker act on the reading (plausible)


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

    # -- gestures --

    def begin(self, clock, hold, motion=None):
        """A gesture of ``hold`` s is about to be sent now (``clock()``, called only by the tracked implementation: the
        walker's clock readings stay what they were); ``motion`` (kind, screen angle, world bearing or None[, a float's
        reach]) when it moves the character. The stop-and-look walker needs nothing before the lift."""

    def tick(self, t, kind, angle, bearing=None, expect_u=None):
        """A steered push's stick at ``t`` (a changed kind or angle is a new push). Nothing here (one step, one look)."""

    def released(self, t, walked=None):
        """A gesture returned at ``t`` (its lift confirmed): the next accepted fix becomes the anchor. ``walked``: a
        walking step's (yaw, usable), kept for a nudge (push_yaw); any other gesture carries no lag."""
        self.lift_at = t
        if walked is None:
            self._carry = 0.0  # not a walking step: nothing carried (MATCH_SPREAD_U)
        else:
            self.push_yaw = (t, *walked)
        self._anchor = None

    def step(self, origin, seconds, bearing, reach=None) -> float:
        """The motion of the gesture just lifted (Step); returns the lag it took over (the next one starts at 0)."""
        carry, self._carry = self._carry, 0.0
        self.last_step = Step(origin, seconds, bearing, reach, carry)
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
        if world is None:
            predicted, ahead = origin, 0.0
        else:
            ahead = expected_distance(seconds) if reach is None else reach  # a float: the model's landing distance
            predicted = (origin[0] + ahead * math.sin(math.radians(world)),
                         origin[1] - ahead * math.cos(math.radians(world)))
        gate = ridge_gate(ahead, carry)
        if anchor is not None:
            predicted, gate = anchor, REFIX_SHIFT_U
        return anchor, predicted, gate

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
    a new fix ("accepted", "reanchored"), or a trusted repeat of the believed fix that the estimate still stands on; a
    candidate the tracker took only refines its estimate and is never acted on (review round 1)."""

    def __init__(self):
        super().__init__()
        self.tracker = Tracker()
        self.now = None  # the latest time told (a begin's, a tick's, a lift's, an anchor's or a reading's)
        self.verdict = (None, None, False)  # (fix, the tracker's verdict, the reading trusted) of the last reading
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
        super().released(t, walked)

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
        verdict = self.tracker.observe(Observation(at, where, trusted, getattr(fix, "score", None),
                                                   getattr(fix, "heading", None)))
        if verdict != "invalid":
            self._pending = None
        self.now, self.verdict = at, (fix, verdict, trusted)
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
        super().anchor(here)

    # -- what the walker asks --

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
        return verdict == "repeated" and trusted and _distance(estimate.position, (fix.x, fix.y)) <= FIX_NOISE_U

    def lost_text(self) -> str:
        """LookPosition's message, or the tracker's reason when it is LOST (risk 1004)."""
        estimate = self.tracker.estimate(self.now) if self.now is not None else None
        if estimate is None or estimate.state != LOST:
            return LOST_TEXT
        return f"小地图定位丢失（{LOST_WHY.get(estimate.why, estimate.why)}），已停止"

    def stretch(self, start, end, t=None):
        t = self._time(t)
        saved = copy.deepcopy((self.tracker, self._pending, self._held))
        try:  # all or nothing: a refused stretch tells no pending motion (follow-up review)
            self._commit()
            self.tracker.stretch(t, start, end)
        except ValueError:
            self.tracker, self._pending, self._held = saved
            raise
        self.now, self.verdict = t, (None, None, False)

    def estimate(self, t=None):
        return self.tracker.estimate(self._time(t))

    def heading(self, t=None):
        return self.tracker.heading(self._time(t))
