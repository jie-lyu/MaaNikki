"""Route policy for the Android walker (moved verbatim from android.move, refactor stage 2): ``Goal``, the hand-marked
per-route tables and ``route_goals``, which turns a navigation.models.Route into the walker's goals and refuses a
malformed table before anything is sent; ``float_jumps``. android.move re-exports every name here (the same objects:
tests patch the tables through move with patch.dict). No input, no frames, no time."""
from __future__ import annotations

from dataclasses import dataclass, field, replace

ARRIVAL_U = 1.8  # the default arrival radius for a single point (the route points carry their own)

# Named stretches (risks 1004-1005; walk_track.Tracker.stretch): a piece of a route on which the minimap's match gives
# coherent wrong tracks, crossed by one steered push reading a TrackedPosition (dev: crystal_walk's steer=chain
# pos=tracked; walk_position.Crossing, android.steer_tracked). Per route: (the stop point the walker arrives at and looks
# from before it, the line's start (map x, y), the index of the point it ends at, the points passed on it); the stop
# point replaces the passed points among the goals, the end point is left out too: the push aims along the line and
# on past the end toward the point after it. Route 2 (12-11 recordings, perception lead 97, n = 5, along 36 -> 37):
# trusted fixes up to 7.1-8.8 u from 36 (x 860.7-862.5), the first ridge candidate at 7.4-10.0 u (x 860.8-863.6); the
# stop point at 5.4 u (x 859.1), where all 5 read trusted, 1.7 u before the earliest candidate. Between 37 and 38 two
# parallel map-match tracks 2.3-4.2 u apart, every reading a ridge reading; the line from x 863 on 36 -> 37 to 38,
# 15.4 u (walk_track.STRETCH_MAX_U 16); 4.4 u from the stop point to its start. Point 37 lies on it.
STRETCHES = {"xinghai_crystal_2": (((859.1, 964.8), (863.0, 962.81), 38, (37,)),)}

# Candidate zones (risk 1007; walk_track.Tracker.candidate_zone, walk_zone): pieces of a route where the minimap reads
# one smooth track of ridge candidates, judged there as trusted readings are (and smooth besides). Per route: (the
# first and last route point index the zone lies between, the legs it serves (risk 1011: each named by the index of
# the point the walker runs toward; the zone acts only on those legs), its polyline in map x, y). Route 2 (lead 97's
# per-frame fixes, perception lead 104): (a) the stop point -> the stretch's start, n = 5: one track, -0.94 .. +0.24 u
# beside 36 -> 37, steps 1.10-1.39 u, candidates from x 860.8-862.8 (one run trusted throughout); it serves the leg from
# the stop point (the crossing toward 39); (b) 38 -> 41, n = 2 (the others end before 38): one smooth candidate track
# from 38 on (x 876.4-876.6), no trusted reading before 41, -1.27 .. +0.71 u beside the line, steps <= 2.10 u, one
# single-update spike (6.1 u) by 41; it ends one arrival radius (1.35 u) past 41 along 40 -> 41, where the arrival look
# stands (the readings go on 0.8 u past it, n = 1), and serves the legs up to 41 (a look standing at 41 is judged by
# it until the walker's goal is 42); (c) 41 -> 42 -> 6.5 u past 42 along 42 -> 43, serving 41 -> 42 and 42 -> 43
# (perception lead 105: the route folds back at 41, 41 -> 40 and 41 -> 42 differ by 16.5 deg, so (b)'s band covers
# the first ~5.8 u of 41 -> 42 and measures against the wrong line; the legs keep it to its own). 41 -> 42 (31.6 u):
# standing looks n = 10 runs, 61 readings, 0 trusted, -0.47 .. +1.36 u beside the line; per frame n = 1 for its first
# 11 u (26 readings, two single-update spikes 6.45 and 5.70 u, the rest -0.68 .. +0.29 u, a 1 s spread <= 0.90 u,
# steps <= 1.50 u); 42 -> +6.5 u: standing looks only (candidates up to <= 1.0 u past 42 in 7/10, trusted from
# 5.9-7.3 u past it in 9/10). No per-frame evidence from 11 u past 41 to the zone's end (the device plan's log list).
# No zone for the isolated candidates ~6 u before 43 (3/10) nor past 49 (risk 1010).
ZONES = {"xinghai_crystal_2": ((36, 37, (39,), ((859.1, 964.8), (863.0, 962.81))),
                               (38, 41, (39, 40, 41), ((876.6, 955.65), (889.3, 946.1), (899.5, 938.4),
                                                       (904.1, 935.25), (905.21, 934.49))),
                               (41, 43, (42, 43), ((904.1, 935.25), (874.0, 945.0), (867.77, 946.84))))}

# Stop points (risk 1010; pos=tracked only, crystal_walk.tracked): plain waypoints the tracked walker arrives at and
# looks from before a route point, so that a push of the leg ends by arriving, not by its 4 s bound inside a band of
# isolated ridge candidates that no zone covers. Per route: (the stop point (map x, y), the index of the point it is
# put before). Route 2's 42 -> 43 (34.2 u; perception lead 105's ten runner logs, standing looks): every run that
# looked 19.7-21.2 u past 42 read trusted (n = 9 runs, 9 readings, within 1.10 u of the stop point, 1.2-2.4 u beside
# the line); isolated candidates at 26.9-28.2 u (3 of 10 runs), the nearest 6.16 u past the stop point. 42 -> stop
# 20.8 u, stop -> 43 13.5 u (2.1 s at the slowest run speed 6.5 u/s, the bound 4 s).
STOP_POINTS = {"xinghai_crystal_2": (((854.52, 952.27), 43),)}

# Passing route points inside a push (risk 1015; dev only: crystal_walk's pass=on with steer=chain pos=tracked,
# android.steer_tracked.Passes): a steered push toward a plain waypoint goes on toward the next one when the turn there
# is at most PASS_TURN_MAX_DEG. The device's only evidence of a turn without a lift (the 12-11 steered pushes, n = 164,
# 7 runs): the motion turned within one held push by at most 24 deg (n = 121 with two moving windows; median 7, 95 %
# 19.5); the commanded direction changed by 15-20 deg within 1 s and was held >= 0.8 s after it 3 times, the motion
# then within 5 deg of it. Larger turns are the device plan's to measure. NO_PASS: route points never passed (route
# data, by route number). Route 2's 42: the push reaching it is the second of 41 -> 42 (31.6 u) and would end by its
# 4 s bound 7-19 u past 42 toward the stop point, where no reading was ever taken (standing looks trusted 5.9-7.3 u
# past 42 and 19.7-21.2 u past it, at the stop point).
PASS_TURN_MAX_DEG = 20.0
NO_PASS = {"xinghai_crystal_2": (42,)}

# Floats whose miss is ground: hand-marked by the profile rule (the comment above move.FLOAT_GROUND_HOLD_S).
GROUND_FLOATS = {"xinghai_crystal_1": (37,)}
# The least distance is per point (the orchestrator 14:2x): the larger of SHORT_GROUND_MIN_U and the end of the last
# stretch of the line at or below the sea (-2.2) plus SHORT_GROUND_MIN_U (both 1.0 u then, raised for the jitter below), so a fix inside or just behind a water band
# (or the respawn at the take-off after a fall) stays the old stop. Hand-marked from the terrain's top layer (the
# highest of navigation.overlay's query_layers, 0.01 u steps along the line from the take-off point): route 1's
# 36 -> 37 is at or below -2.2 from 0.71 to 2.05 u. Every GROUND_FLOATS point needs its entry (route_goals).
# The least distance and the margin past the band are 1.0 u plus MINIMAP_JITTER_U (14:5x: a reading may be off by one
# pixel in both axes, so 1.0 alone could be a respawn read one pixel off, or a fix still inside the band).
SHORT_GROUND_MIN_U = 2.0
GROUND_SHORT_FROM_U = {"xinghai_crystal_1": {37: 2.05 + SHORT_GROUND_MIN_U}}
# Floats whose miss is water (risk 531, walking lead 61, the orchestrator 12-10 12:3x, after route 5's 17 -> 18 fell
# into the sea at 11:56): marked by hand, found by the height profile (at least half of the line's top surface at or
# below -2.2, the sea; upstream's terrain layers): route 5's 14 -> 15 (53 %) and 17 -> 18 (81 %), route 6's 13 -> 14
# (56 %) and 16 -> 17 (81 %); no other float of routes 1-8. Before such a float every small step (alignment, back into
# the take-off radius, the step forward, the weak-yaw nudge) must end inside the take-off radius at WATER_STEP_HI_U, the
# upper spread of a 0.4-0.5 s step (12-10: 0.55-1.39 u for the model's 0.62), not at the model's length; a step that
# would not is not taken and the walk stops (WATER_STEP_STOP), so the float goes only from where the character stands
# when that already satisfies the rules.
# Route 1's 34 -> 35 (risk 548, the orchestrator 12-10 22:0x, walking lead 71): marked from the device, not the profile
# (42 % of its line at or below -2.2): on 12-10 21:55 the walker's second alignment step from point 34 (the edge of
# the pink star-shaped platform, radius 0.95) towards 195 deg took the character off the platform into the sea (the
# screen recording shows the fall, the dark fade and the respawn on the platform); the float was never sent.
WATER_FLOATS = {"xinghai_crystal_1": (35,), "xinghai_crystal_5": (15, 18), "xinghai_crystal_6": (14, 17)}
# Take-off positions overridden on the Android side (the orchestrator's decision of 2026-12-10 14:5x, walking lead 64):
# (route, point) -> (x, y, radius) the walker stands at instead of the copied route point; the float line from it, its
# distance and its profile are computed from the override (route_goals applies it, nothing else changes). Route 1's
# point 6 (1587.2, 1154.8, r 1.2), before the float 6 -> 7: the character stood at its south end (1587.2, 1155.7) in
# the shallows beside the pink pier's corner, and every alignment step east moved 0.0-0.16 u on 12-10 14:27-14:53
# (four walks) while steps north and west moved; the pier is not in the terrain data. 1.6 u north of the point, the
# line to point 7 is 12.67 u at 101.8 deg (hold 2.79 s) over rising sand by the terrain (-1.8 to +0.3). Looked at before
# its first float. Removed again 12-10 15:4x (risk 537): the step to it moved 0.05 u (15:23), the raised star-shaped
# platform's edge blocks north as well; the route means the hop at point 5 to mount the platform (HOP_LEADS).
TAKEOFF_OVERRIDES: dict = {}
# Single hops pressed later in the push on the Android side (the orchestrator 12-10 15:3x, risk 537): (route, point) ->
# the model's distance before the point at which the hop is pressed (Goal.hop_lead; hop_at), instead of JUMP_AT_S
# after the ramp. Route 1's point 5 (1586.5, 1155.3) is the hop onto the raised star-shaped platform (not in the
# terrain data) that point 6 stands on; four walks on 12-10 (14:26, 14:50, 15:05, 15:23) pressed the hop 0.35 s into
# a 0.95-1.08 s push, about 0.3 u after the start and 4 u before the point, and the push ended at the platform's edge
# (y 1155.7-1156.5) in the wet sand. 1.6 u: about 1 u before the edge, the push going on past it.
HOP_LEADS = {("xinghai_crystal_1", 5): 1.6}
# Steps down a dune slope taken with a single hop on the Android side (risk 539; the orchestrator 12-10 16:2x, walking
# lead 67): (route, point) -> (EDGE_HOP_U, EDGE_HOP_STEPS): every plain step towards the point that starts within
# EDGE_HOP_U of it (and outside its radius) carries the walker's single jump (JUMP_AT_S, as the unstuck jump), at most
# EDGE_HOP_STEPS such steps per point; then the ordinary rules. Route 3's point 12 (1378.1, 1048.8) is the float 12 -> 13's
# take-off point at the foot of a dune slope: twice on 12-10 (11:02, 16:02) the push from the top (1380.53, 1046.33)
# left the character at the slope's edge (1379.33, 1047.58), and the next short push from the edge put it into the
# game's air layout for 10 s while it slid 2.5 u onto the point, caught in a seam there (every later push showed the
# air layout again and moved nothing; the probe back and the jump in place did not free it: risk 529's stop). The
# four walks that passed went down in one push or, at 15:50, by the unstuck jump pressed at JUMP_AT_S from the top,
# which landed at (1378.12, 1048.12) without the long air layout.
# 16:25-16:31 (walk=3:10-14 three times at 3.5 u): the hop from the top at 3.01 u landed at (1378.72, 1049.33) with only
# the jump's own air frame; a push without it from (1379.92, 1045.12), 4.1 u, slid down cleanly once and once into the
# seam (air layout 6.8 s, then (1377.53, 1049.33)): widened to 5.0 u (the orchestrator 16:4x), past point 11's 4.5 u.
EDGE_HOPS = {("xinghai_crystal_3", 12): (5.0, 3)}


@dataclass(frozen=True)
class Goal:
    x: float
    y: float
    radius: float = ARRIVAL_U
    jump: bool = False
    action: str = ""  # "" (pass through), "wait" (params.seconds, no input) or "bell"
    params: dict = field(default_factory=dict)
    # navigation.models.Point.jump_mode for a jump point: "single" (one hop) or "float" (upstream presses twice, or
    # three times on some 3.0 outfits, to glide; a route point's default since game 3.0's jump cushions, upstream
    # ed0bb0b2). A single hop is one tap of contact 1 inside the joystick gesture (gesture.joystick_step); a "float"
    # point is reached by one float step (Walker._float, allow_float) or, without allow_float, refused before any
    # input (see Walker._walk). "" (a goal built without a route): a single hop, as before.
    jump_mode: str = ""
    # a float point whose miss is water (WATER_FLOATS): the small steps before it are bounded by WATER_STEP_HI_U
    water: bool = False
    # a float point whose miss is ground (GROUND_FLOATS): planned with a hold up to FLOAT_GROUND_HOLD_S (longest_hold)
    ground: bool = False
    # a ground float's least distance along its line for a short landing to be walked on (GROUND_SHORT_FROM_U)
    short_from: float = 0.0
    # a single hop pressed this far (model units) before the point instead of JUMP_AT_S after the ramp (HOP_LEADS)
    hop_lead: float = 0.0
    # steps starting within this distance (model units) of the point carry a single hop (EDGE_HOPS), at most
    # edge_hop_steps of them
    edge_hop_u: float = 0.0
    edge_hop_steps: int = 0
    # the route's number of this goal (crystal_walk.goals_for, route_resume.walk; None: unnumbered, its list index then);
    # ``after``: a stop point the tracked walker puts after route point ``number`` (crystal_walk.tracked, risks 1005/1010)
    number: int | None = field(default=None, compare=False, repr=False)
    after: bool = field(default=False, compare=False, repr=False)


def point_no(goal, index: int) -> int:
    """The route's number of ``goal`` (Goal.number), else ``index``."""
    return index if goal.number is None else goal.number


def point_text(number, after=False) -> str:
    """A route point for the user (Chinese): 第 N 个点, or the stop point after it."""
    return f"第 {number} 个点之后的停靠点" if after else f"第 {number} 个点"


def float_jumps(goals) -> int:
    """How many of ``goals`` are jump points asking for a float jump (Goal.jump_mode): only a walker with
    allow_float takes them (one float step each, Walker._float); with allow_jump alone they are refused."""
    return sum(1 for goal in goals if goal.jump and goal.jump_mode == "float")


def route_goals(route) -> list[Goal]:
    """navigation.models.Route points as goals (radius, jump, action, params and jump_mode kept)."""
    water = WATER_FLOATS.get(getattr(route, "id", None), ())
    ground = GROUND_FLOATS.get(getattr(route, "id", None), ())
    if set(water) & set(ground):  # never both (a hand-marking slip): neither list may decide
        raise ValueError(f"{route.id}: a float point is listed in both WATER_FLOATS and GROUND_FLOATS")
    short = GROUND_SHORT_FROM_U.get(getattr(route, "id", None), {})
    if set(short) != set(ground):  # every ground float's short-landing bound marked by hand, nothing else
        raise ValueError(f"{route.id}: GROUND_SHORT_FROM_U does not name exactly the GROUND_FLOATS points")
    goals = [Goal(p.x, p.y, p.radius, p.jump, p.action or "", dict(p.params or {}), getattr(p, "jump_mode", "") or "",
                  index in water, index in ground,
                  max(SHORT_GROUND_MIN_U, short[index]) if index in ground else 0.0)
             for index, p in enumerate(route.points)]
    for (route_id, index), (x, y, radius) in TAKEOFF_OVERRIDES.items():  # the standing position, the float line's start
        if route_id == getattr(route, "id", None):
            if index + 1 >= len(goals) or goals[index + 1].jump_mode != "float" or goals[index].jump:
                raise ValueError(f"{route_id}: TAKEOFF_OVERRIDES names point {index}, not a plain float take-off point")
            goals[index] = replace(goals[index], x=x, y=y, radius=radius)
    for (route_id, index), lead in HOP_LEADS.items():  # the hop later in the push
        if route_id == getattr(route, "id", None):
            if index >= len(goals) or not goals[index].jump or goals[index].jump_mode != "single" or lead <= 0:
                raise ValueError(f"{route_id}: HOP_LEADS names point {index}, not a single-hop point")
            goals[index] = replace(goals[index], hop_lead=float(lead))
    for (route_id, index), (within, steps) in EDGE_HOPS.items():  # the steps down a slope with a hop
        if route_id == getattr(route, "id", None):
            if index >= len(goals) or goals[index].jump or goals[index].action or within <= goals[index].radius \
                    or steps < 1:
                raise ValueError(f"{route_id}: EDGE_HOPS names point {index}, not a plain point")
            goals[index] = replace(goals[index], edge_hop_u=float(within), edge_hop_steps=int(steps))
    return goals


def stretches_for(route_id, first: int, last: int) -> tuple:
    """Route ``route_id``'s named stretches wholly inside a walk of its points ``first``..``last`` that starts before
    each of them (its passed points and the point before them in the walk) and goes on past the point after its end
    (the crossing's goal; a walk's last point is never steered): ((stop, start, end point index, passed indices), ...)."""
    return tuple(entry for entry in STRETCHES.get(route_id, ())
                 if first < min(entry[3], default=entry[2]) and entry[2] + 1 < last)


def zones_for(route_id, first: int, last: int) -> tuple:
    """Route ``route_id``'s candidate zones between points of a walk ``first``..``last`` whose legs all lie in it:
    ((polyline, the legs' point indices), ...)."""
    return tuple((points, legs) for low, high, legs, points in ZONES.get(route_id, ())
                 if first <= low and high <= last and all(first <= leg <= last for leg in legs))


def stops_for(route_id, first: int, last: int) -> tuple:
    """Route ``route_id``'s stop points on the legs of a walk ``first``..``last``: ((stop, the index of the point it
    precedes), ...)."""
    return tuple(entry for entry in STOP_POINTS.get(route_id, ()) if first < entry[1] <= last)


def chain_leg(goals, index: int) -> bool:
    """The route's part of move.Walker._steerable: ``goals[index]`` may be a steered push's goal (not the walk's last
    point, no jump, action or edge hop there; the next point neither a jump nor an edge hop, the one after it no float:
    move.STEER_APPROACH). test_android_steer_pass compares the two on generated tables."""
    if index < 0 or index >= len(goals) - 1:
        return False
    goal, following = goals[index], goals[index + 1]
    if goal.jump or goal.action or goal.edge_hop_u > 0 or following.jump or following.edge_hop_u > 0:
        return False
    return not (index + 2 < len(goals) and goals[index + 2].jump and goals[index + 2].jump_mode == "float")
