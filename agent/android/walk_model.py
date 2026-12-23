"""The walk's motion model on the minimap (units u): how far a held push goes, how far a fix may lie from it, how long
the walker waits after a lift before a fix counts as settled, the plane geometry of bearings, and how a ridge reading's
candidate is taken (resolve_ridge). A leaf: move and walk_position read it; move re-exports every name (callers and
tests read them through move)."""
from __future__ import annotations

import math
from dataclasses import replace

# ---- the measured model ----
# Displacement at full deflection (m2-fb10, m2-rl10b): 0.5 s -> ~1.2 u, 1.0 s -> 4.2-4.8 u, 1.5 s -> 6.6-7.9 u. A
# least-squares line through the three means is d = 6.2 * (T - 0.3): 0.3 s of every step is ramp and acceleration.
SPEED_U_S = 6.2
DEAD_S = 0.3

# After the lift the minimap is still catching up: settled 0.6-0.9 s after it (m2-settle). A frame captured right
# after the lift confirmation (~0.3 s) was short of the settled position by 0.95 u (median) and 2.8 u (max) over 74
# full-deflection steps (scripts/android/move_frames.py).
SETTLE_S = 0.9
LAG_U = 3.0

# ---- trust ----
PLAUSIBLE_FACTOR = 1.3  # the farthest measured step was ~1.1x the model
PLAUSIBLE_SLACK_U = 3.0  # the previous step's lag plus the match spread
REFIX_SHIFT_U = LAG_U + 0.5  # without input in between, a new fix moves at most the lag plus the match spread
# A step whose origin fix was taken before the minimap settled (the walk does not wait far from a precise goal) may
# show the previous step's unshown travel on top of its own: up to CARRY = PLAUSIBLE_FACTOR x the previous step's
# expected distance less what its fix showed. The bound's slack is then max(PLAUSIBLE_SLACK_U, CARRY + MATCH_SPREAD_U)
# (walk_position.LookPosition.plausible). Device 12-10 00:02 (route 2, steps 0-1): step 0 (1.3 s) showed 3.78 u on an unsettled frame, step 1
# (0.805 s, bound 7.07 u) then showed 8.0 u and the walk stopped as lost; both fixes were right (the character had run
# 11.6 u, 1.24x the model). With the carry (4.28 u) the bound is 8.85 u. Risk 500.
MATCH_SPREAD_U = 0.5
# A reading on a ridge (android.minimap.Fix.ridge) is accepted at its outside-cone candidate only within RIDGE_GATE of
# the predicted position: the origin fix plus the step's modelled displacement (a float's: the model's landing), or,
# without input since the anchor, the anchor itself (REFIX_SHIFT_U). The gate: the lag a frame right after a lift can
# show (LAG_U) and the match spread, plus RIDGE_MODEL_FRACTION of the modelled displacement (the steps' spread around
# the model, PLAUSIBLE_FACTOR) and the carried lag. Walking lead 48 on the 12-10 beach frames (route 2, points 37-42):
# the candidate lay -0.4..+1.4 u along and at most 0.9 u across the commanded step on all twelve ridge steps; the
# full-ring top 5-13 u off on six of them. Nothing else on a ridge is trusted: no candidate, a candidate below its
# floor or outside the gate, and the reading gets the walker's one wider retry, then the walk stops.
RIDGE_MODEL_FRACTION = PLAUSIBLE_FACTOR - 1.0
RIDGE_SLACK_U = LAG_U + MATCH_SPREAD_U
RIDGE_METHOD = "ridge_outside_camera_cone"  # a ridge reading resolved by its outside-cone candidate (resolve_ridge)


def expected_distance(seconds: float) -> float:
    return SPEED_U_S * max(0.0, seconds - DEAD_S)


def plausible_distance(seconds: float) -> float:
    """The largest believable displacement between the fixes before and after a step of ``seconds``."""
    return PLAUSIBLE_FACTOR * expected_distance(seconds) + PLAUSIBLE_SLACK_U


def ridge_gate(ahead: float, carry: float = 0.0) -> float:
    """The gate around a predicted position within which a ridge reading's candidate is taken (RIDGE_GATE's note):
    ``ahead``, the modelled displacement since the predicting fix; ``carry``, the lag carried."""
    return RIDGE_SLACK_U + RIDGE_MODEL_FRACTION * ahead + carry


def resolve_ridge(fix, prediction):
    """``(fix, why)``: a ridge reading's outside-cone candidate as a trusted fix when it lies within the gate of the
    predicted position (``prediction`` = ((x, y), gate)), ``why`` None; otherwise the reading as it came, not
    reliable, and ``why`` the refusal (numbers only). move.Walker._on_ridge, the steered tick (android.steer, risk
    808) and the route's end (walk_position.LookPosition.confirm_end, risk 564)."""
    candidate = getattr(fix, "ridge_candidate", None)
    if prediction is None or candidate is None:
        return replace(fix, reliable=False), f"ridge reading not resolved: {fix.log()}"
    (px, py), gate = prediction
    off = _distance(candidate[:2], (px, py))
    if off > gate:
        return replace(fix, reliable=False), (f"ridge candidate {off:.2f} u from the prediction ({px:.2f}, {py:.2f}), "
                                              f"gate {gate:.2f} u")
    return replace(fix, x=candidate[0], y=candidate[1], score=candidate[2], reliable=True, method=RIDGE_METHOD), None


def _distance(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def turn_angle(a: float, b: float) -> float:
    """The unsigned angle between two bearings, 0-180 degrees."""
    return abs((a - b + 180.0) % 360.0 - 180.0)


def flight_offsets(origin, world, here) -> tuple[float, float]:
    """``(along, side)``: ``here`` relative to ``origin`` along the bearing ``world`` and sideways from that line."""
    dx, dy = here[0] - origin[0], here[1] - origin[1]
    ux, uy = math.sin(math.radians(world)), -math.cos(math.radians(world))
    return dx * ux + dy * uy, abs(dx * uy - dy * ux)
