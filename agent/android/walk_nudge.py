"""The short step off a take-off stand whose camera yaw cannot be used (walking risks 526 and 563).

Risk 526 (12-10): the minimap cone finder's low-prominence fallback (move.HEADING_WEAK_STRENGTH) is tied to the exact
spot, not to time; a short step (the alignment step's duration, ~0.62 u) along the float line, or towards the take-off
point when that would leave its radius, and a fresh reading. Risk 563 (the orchestrator 2026-12-14 18:5x): at a float
take-off stand a missing yaw, and the weak fallback where an aim step (alignment, back to the take-off point, advance,
the way out of the terrain) would be decided on it, count as unread; two unread frames in a row take the same step
under the same conditions, from ONE budget per float point (WEAK_NUDGES, for weak and missing readings together, never
reset within the float point); otherwise the walk stops (TAKEOFF_YAW_STOP).

The step is steered by the yaw the last gesture was decided on (walk_position.LookPosition.walked_yaw: a walking step,
decided on a strong reading, pushed within WEAK_PUSH_DEG of straight up on screen; a nudge steered by such a carried
yaw counts as one), never by the frame's own reading. It is only taken from inside the take-off radius and never while
the way out of the terrain is under way. Pure: the walker passes the facts and sends the step itself. Leaf: imports
only walk_model and the stdlib."""
from __future__ import annotations

import math

from android.walk_model import _distance, expected_distance

WEAK_NUDGE_AFTER = 2  # weak frames since one gesture before the step (risk 526, Walker._camera_align)
WEAK_NUDGES = 2  # steps per float point, weak and missing readings together (risk 563)
WEAK_PUSH_DEG = 30.0  # the last walking step's push at most this far from straight up on screen
WATER_STEP_HI_U = 1.4  # a step's upper spread before a float whose miss is water (move.WATER_FLOATS)
TAKEOFF_YAW_STOP = "在起跳点读不出可靠的镜头朝向（没有读数，或只有不可靠的读数），挪一小步也没能读出，没有起跳，已停止"
JUMP_YAW_STOP = "跳跃前读出的镜头朝向不可靠（小地图视野的弱读数），没有起跳，已停止"
HEADING_STOP = "读不出镜头朝向，已停止"  # the walk's stop for a missing yaw away from a float point (unchanged)


def _bearing(dx: float, dy: float) -> float:
    return math.degrees(math.atan2(dx, -dy)) % 360  # move.bearing (a leaf may not import move)


def _end(here, world, reach):
    return here[0] + reach * math.sin(math.radians(world)), here[1] - reach * math.cos(math.radians(world))


def nudge(here, takeoff, goal, yaw, used, seconds, step_seconds, stuck=False):
    """The short step off ``here`` before the float to ``goal`` from the take-off point ``takeoff`` (both with
    ``x``, ``y``, ``radius``; ``goal.water``): ``(bearing, seconds)``, or None (no step: no take-off point, no usable
    carried ``yaw``, ``used`` >= WEAK_NUDGES, ``here`` outside the take-off radius, the way out of the terrain under way
    (``stuck``), or a water float whose step could leave the radius at its upper spread). ``seconds``: the alignment
    step's duration; ``step_seconds``: the walker's duration for a distance (move.step_seconds), for the step back."""
    if takeoff is None or yaw is None or used >= WEAK_NUDGES or stuck:
        return None
    centre = (takeoff.x, takeoff.y)
    if _distance(here, centre) > takeoff.radius:
        return None
    reach = expected_distance(seconds)
    world = _bearing(goal.x - here[0], goal.y - here[1])
    if _distance(_end(here, world, reach), centre) > takeoff.radius:  # the other way: towards the take-off point
        world, seconds = _bearing(centre[0] - here[0], centre[1] - here[1]), step_seconds(_distance(here, centre))
    if goal.water and _distance(_end(here, world, WATER_STEP_HI_U * expected_distance(seconds) / reach),
                                centre) > takeoff.radius:
        return None
    return world, seconds


def nudge_note(read, world, yaw, n) -> str:
    """The detailed log's line for the ``n``-th short step (``read``: the frame's own yaw, None when none was read)."""
    what = "no yaw read here" if read is None else f"the yaw reads weak here ({read:.1f})"
    return (f"float: {what}: a short step at {world:.1f} first, steered by the last step's yaw {yaw:.1f} "
            f"({n} of {WEAK_NUDGES})")


def unread_note(read) -> str:
    """The detailed log's line for an unread frame captured once more (``read``: its weak yaw, or None)."""
    if read is None:
        return "no camera yaw read on this frame: no step, captured once more"
    return f"the yaw reads weak ({read:.1f}) for a jump or an aim step: no step, captured once more"


def unread_stop(index, read) -> str:
    """The stop's text after the unread frames: at float point ``index`` (not None) TAKEOFF_YAW_STOP; elsewhere
    JUMP_YAW_STOP for a weak yaw under a jump, HEADING_STOP for none."""
    if index is not None:
        return TAKEOFF_YAW_STOP
    return HEADING_STOP if read is None else JUMP_YAW_STOP
