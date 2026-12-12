"""Where the walker is and how sure: the one seam between the walker's perception (minimap readings) and its gestures.

``LookPosition`` is the stop-and-look walker's (move.Walker before the rebuild, unchanged): a position exists only as
the last accepted minimap fix, a new fix is believed when it is plausible for the last gesture's modelled motion and,
without input since the anchor (the first fix after the last input), within REFIX_SHIFT_U of it. ``move.Walker``
reads and writes this state only through these methods; the tracked implementation on ``walk_track.Tracker`` (the
rebuild) offers the same ones. Mapping to the tracker: ``released`` ~ ``Tracker.lift``, ``step`` ~ ``Tracker.push``
(the motion of the gesture just lifted), ``observe`` + ``plausible`` + ``accept`` ~ ``Tracker.observe``, ``anchor`` ~
``Tracker.anchor``, ``expect`` ~ ``Tracker.estimate``, ``yaw_before``/``walked_yaw`` ~ ``Tracker.heading``. (No
``.lift(`` call may appear outside the runtime: test_android_isolation, hence ``released``.)
Pure: no clock (every time is passed in), no I/O, no input."""
from __future__ import annotations

import math
from typing import NamedTuple

from android.walk_model import (MATCH_SPREAD_U, PLAUSIBLE_FACTOR, PLAUSIBLE_SLACK_U, REFIX_SHIFT_U, SETTLE_S,
                                _distance, expected_distance, plausible_distance, ridge_gate)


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

    def observe(self, frame, fix):
        """The minimap reading ``fix`` of ``frame`` (believed or not): its yaw joins the last two since a gesture."""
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

    def walked_yaw(self):
        """The yaw the last gesture, a walking step, was steered by when it is usable (push_yaw); else None."""
        last = self.push_yaw
        return None if last is None or last[0] != self.lift_at or not last[2] else last[1]
