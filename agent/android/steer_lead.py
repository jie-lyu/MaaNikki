"""The yaw a steered push sets its stick from (the tracked path only: steer_tracked.TrackedJudge): led (risk 1025),
and a misread heading not steered on (risk 1017).

The lead. The stick's screen angle for a wanted world direction is ``world - yaw + 270`` (steer.screen_angle). A stick
set from a frame's yaw acts on the motion RESPONSE_S later (the 12-14 records: the readings' travel matches
yaw + stick - 270 best with the stick 0.30 s late, or equally the yaw 0.28 s late), and on a sideways or steered push
the camera turns by itself meanwhile (13.7 deg/s median through route 2's stretch); the knob then holds its angle until
the correction reaches steer's dead band. Both bias the walked direction the same way (+7.4 deg on average through the
stretch). Here the yaw is predicted for the middle of the interval until the next turn:
``yaw + rate * (RESPONSE_S + min(dead band / (2 |rate|), HALF_TURN_MAX_S))``, the rate the least-squares slope of
this push's own used readings (at least RATE_READINGS over RATE_SPAN_MIN_S within RATE_WINDOW_S), clamped to
RATE_MAX_DEG_S, the lead to LEAD_MAX_DEG. No usable rate (the first ticks, a gap): no lead (the behaviour before).

The step filter (1017). A reading whose step from the last used one implies more than STEP_MAX_DEG_S is rejected:
not used for the rate, and the knob is set from the last used yaw (plus the lead) instead; the next reading that
agrees with the rejected one (a step within the bound from it) is a real jump (a camera snap): the history starts
again from the two and steering follows it, one tick late (checked before the last used reading's allowance). More than YAW_REJECTED_MAX rejected readings in a row:
the push ends (steer_tracked: reason "yaw"; the walker goes on with a standing look) -- the knob is never set from a
stale yaw for longer. The first reading of a push has nothing to be checked against and is used as is (a bad one is
found by the next two). Only the angle the knob is set to changes: nothing is sent, timed or shaped differently.
No device, no input; pure arithmetic on (time, yaw) pairs.
"""
from __future__ import annotations

import math

RESPONSE_S = 0.3  # a frame's yaw to the stick's effect: pooled lag 0.28 +- 0.04 s (n 85 trusted moves, 6 runs, per
# run 0.20-0.44); the joint fit stick delay 0.30 / yaw lag 0.00, their sum sd 0.03 (lead 132)
HALF_TURN_MAX_S = 0.25  # half the interval to the next turn at most (device turns every 0.35-0.55 s in the stretch)
RATE_WINDOW_S = 0.6  # the readings the rate is fitted to
RATE_READINGS, RATE_SPAN_MIN_S = 3, 0.25
RATE_MAX_DEG_S = 20.0  # the stretch's camera turn: 0.5 s windows p99 = max 19.7 deg/s (n 86; outside p99 40.2, where a
# larger rate is mostly the stick's own turn and a cap costs nothing measurable: sensitivity 15-30 within 0.4 deg)
LEAD_MAX_DEG = 10.0  # a backstop: with RATE_MAX_DEG_S the lead is at most 20 x 0.3 + dead band / 2 = 9 deg
STEP_MAX_DEG_S = 120.0  # reading to reading: genuine steps p99 58.9, max 76 deg/s (n 1115); the one misread 905
YAW_REJECTED_MAX = 2  # rejected readings in a row the knob is held through (the third ends the push)


def _diff(a: float, b: float) -> float:
    """a - b in degrees, in [-180, 180)."""
    return (a - b + 180.0) % 360.0 - 180.0


class YawLead:
    """One push's yaw readings, the lead they give and the step filter (module docstring). ``dead_band``: steer's
    DEAD_BAND_DEG."""

    def __init__(self, dead_band: float):
        self.dead_band = float(dead_band)
        self.history = []  # (t, unwrapped yaw) of the used readings, in time order
        self.held = None  # (t, unwrapped yaw) of the last rejected reading
        self.rejected = 0  # rejected readings in a row

    def read(self, t: float, yaw: float) -> str:
        """Take the reading ``yaw`` (degrees) of a frame requested at ``t``: "used", "jump" (agrees with the
        rejected one before it: used, the history restarted) or "rejected"."""
        if not self.history:
            self.history.append((t, float(yaw)))
            return "used"
        if self.held is not None:  # first: a reading agreeing with the rejected one confirms the jump, even when the
            # last used reading's (longer) allowance would also take it (review: 0, 0, 0, 15, 15 is a jump to 15)
            again = self.held[1] + _diff(yaw, self.held[1])
            if abs(again - self.held[1]) <= STEP_MAX_DEG_S * max(t - self.held[0], 0.0):
                self.history, self.held, self.rejected = [self.held, (t, again)], None, 0
                return "jump"
        last_t, last = self.history[-1]
        unwrapped = last + _diff(yaw, last)
        if abs(unwrapped - last) <= STEP_MAX_DEG_S * max(t - last_t, 0.0):
            self.history.append((t, unwrapped))
            self.held, self.rejected = None, 0
            return "used"
        self.held, self.rejected = (t, unwrapped), self.rejected + 1
        return "rejected"

    def rate(self, t: float):
        """The fitted rate in deg/s over the used readings within RATE_WINDOW_S before ``t``, or None."""
        points = [(pt, py) for pt, py in self.history if t - pt <= RATE_WINDOW_S]
        if len(points) < RATE_READINGS or points[-1][0] - points[0][0] < RATE_SPAN_MIN_S:
            return None
        mt = sum(pt for pt, _ in points) / len(points)
        my = sum(py for _, py in points) / len(points)
        den = sum((pt - mt) ** 2 for pt, _ in points)
        return sum((pt - mt) * (py - my) for pt, py in points) / den

    def lead(self, t: float) -> float:
        rate = self.rate(t)
        if rate is None or not math.isfinite(rate) or rate == 0.0:
            return 0.0
        rate = max(-RATE_MAX_DEG_S, min(RATE_MAX_DEG_S, rate))
        ahead = RESPONSE_S + min(self.dead_band / (2.0 * abs(rate)), HALF_TURN_MAX_S)
        return max(-LEAD_MAX_DEG, min(LEAD_MAX_DEG, rate * ahead))

    def steer_yaw(self, t: float, tick=None) -> float:
        """The yaw the knob is set from at ``t``: the last used reading's, led (after ``read``)."""
        lead = self.lead(t)
        if tick is not None and lead:
            tick["lead"] = round(lead, 1)
        return (self.history[-1][1] + lead) % 360.0
