"""Android movement backend (phase E): walk the character to a point, or along route points, with joystick steps.

Every step is decided on a frame captured just before it and sent as one gesture (android.gesture.joystick_step,
the only touch this module sends; the bell press, off by default, is the one other gesture):

1. Look: capture a frame and classify it (Io.observe, classify). Since 2026-12-07 (the maintainer adopted the
   replacement of the old "any text outside the known HUD stops" rule: "采用"; that rule is classify_text, kept as
   classify's shadow and written into every step record) a step is decided only on a frame where: the open-world HUD
   is positively recognised as present and exposed without OCR (android.actions.read_screen's "hud", the masked pixel
   templates of android.walk_hud, the minimap's cyan chevron at its pivot; a frame failing only those is a
   transition, waited through up to HUD_WAIT_S); no recognised blocking structure shows (read_screen's stop screens,
   quit dialog, popup close mark, back arrow and skip banner; an overlay glyph beyond the HUD; an action word,
   ACTION_WORDS, anywhere but the quest tracker: stop at once); nothing readable lies within the clearance of the
   gesture's contact points (contacts_clear over the one full-frame OCR pass; text by the joystick makes the frame a
   transition); and the quest bar keeps the walk's first frame's shape: first_frame_rule / later_frame_rule, the
   name read by its glyph pixels against the run's reference once the run has one (bar_glyph; the run's start reads
   START_FRAMES frames: settle_start). The first frame must show a quest name and its distance, or (a quest tracked in
   another map, as on 星海) a name alone with the distance row positively empty (on 星海 only, NAME_ONLY_MAPS). World
   text elsewhere (labels, narration, toasts, place banners, pickup notices, interaction prompts) is logged and
   ignored; nothing in this module taps it. Anything else ends the walk on its frame, saved, with nothing sent. Only a
   capture that returned no image is tried again, once; a quest-bar refusal is captured again up to TEXT_RECAPTURES
   times.
2. Fix: the minimap position (android.minimap). The first fix needs a caller-supplied hint inside the map (later
   the teleport point's coordinates); no hint, or a hinted match under the score floor or far from the hint, refuses
   before any input, and so does a fix outside a route's start radius (the first fix and the one that authorises the
   first gesture). Later fixes match around the predicted position and must be plausible for the step just made
   (PLAUSIBLE_FACTOR x the expected distance + PLAUSIBLE_SLACK_U from the step's origin) and within REFIX_SHIFT_U of
   the first fix after the last input (the whole no-input interval); a bad fix gets one wider retry on a fresh, settled
   frame, then the walk stops. A reading on a ridge (android.minimap: a featureless shore tells the position across it,
   not along it) is not trusted by itself: the walker takes its outside-cone candidate only within RIDGE_GATE of the
   position predicted from the origin fix and the step just made (Walker._on_ridge); the first fix is never taken on a
   ridge.
3. Plan: world bearing to the goal (0 = map up, clockwise; map y grows down) and the camera yaw read from the minimap's
   view cone on the same frame give the joystick's screen angle: screen_angle = bearing - yaw + 270 (screen angles: 0
   right, 90 down; the camera looks "up" the screen, 270). A ground step's joystick is at full deflection (only the
   stuck jump's step uses STUCK_JUMP_MAGNITUDE; a float may be a half push, HALF_PUSH_*); the distance is
   set by the duration from the measured model expected_distance(T) = SPEED_U_S * (T - DEAD_S), clamped to
   [MIN_STEP_S, MAX_STEP_S] (MAX_STEP_S: the gesture cap less HOLD_MARGIN_S for dispatch latency) and to the time
   left before the deadline. The camera is not turned for a ground step (before a float far from screen-up the walker
   may turn it with camera drags: Walker._camera_align, FLOAT_CONE_DEG). The yaw is the one read from the deciding
   frame itself (Walker._step_heading: the last minimap reading was made on that frame and is that fix); a frame
   without one sends nothing, one more frame is captured, and a second miss stops with the frame saved. A decision is sent
   with its frame's expiry (screencap dispatched + MAX_DECISION_AGE_S, and early enough that its hold ends before the
   deadline: gesture ``not_after``): Runtime refuses it right before
   contact-down once expired (DecisionExpired) and the walk captures again and replans; the bell follows the same rule
   and starts only when its whole press fits before the deadline.
4. Settle: after a lift the minimap keeps easing for 0.6-0.9 s. A frame captured right after a step therefore shows
   the position up to LAG_U short along the step (2.8 u at most on the device frames). Instead of always waiting, the
   walk waits only when the lag could change the decision: near a goal that must be reached precisely (the last
   point, or one with an action), i.e. when remaining - LAG_U <= REACH_U, it waits until SETTLE_S after the lift and
   decides on a fresh frame. Far from such a goal the next step is a full-length step toward it with or without the
   lag, and an intermediate route point counts as passed when the segment between two fixes comes within its radius
   (navigation.geometry), which a lagging fix cannot hide. Arrival at a precise goal is judged on a settled frame.
5. Stop conditions: STALL_STEPS consecutive steps with almost no displacement (blocked), no progress toward the goal
   in GOAL_STALL_STEPS steps, the deadline (it bounds every step's duration and every wait, and is checked before
   every gesture and point action and after the last write before reporting arrival), leaving the leash, an
   unreadable camera yaw twice in a row, a stop (the gesture returned False, or the run stopped, also right before
   reporting arrival): each returns at once, with no further input; failures save the frame.

Step records (Io.record) are written only after the gesture's lift was confirmed (or when the walk ends), never
between a decision and its gesture.

Measured facts used here are in docs/android-support-plan.md (阶段 E, the 09:10 handover) and
.build/android/phase-e-measure (m2-* tables, m2-settle, m2-goto2: the screen-angle formula moved the character along
the computed bearing within a few degrees on the device).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import json
import math
import re
import time

from android.actions import HUD_LABEL_ROW, UNRECOGNISED
from android.account import UID_DIGITS, UID_PREFIX, in_slot as in_uid_slot
from android import FRAME_SIZE
from android.gesture import (BELL_PRESS_MAX_S, DEFAULT_LAYOUT, FLOAT_AT_S, FLOAT_MAX_S, FLOAT_PRESSES, GESTURE_MAX_S,
                             JUMP_TAP_S, DecisionExpired, GestureMistimed)
from navigation.geometry import segment_distance

# ---- the measured model ----
# Displacement at full deflection (m2-fb10, m2-rl10b): 0.5 s -> ~1.2 u, 1.0 s -> 4.2-4.8 u, 1.5 s -> 6.6-7.9 u. A
# least-squares line through the three means is d = 6.2 * (T - 0.3): 0.3 s of every step is ramp and acceleration.
SPEED_U_S = 6.2
DEAD_S = 0.3
# The longest hold stays HOLD_MARGIN_S under the gesture cap (GESTURE_MAX_S, first down to last up): the lift is
# posted when the poll wakes after its scheduled time, and a lift at the cap itself has only gesture.TIMER_SLACK_S
# (5 ms) before the gesture counts as overrun. On the device (.build/android/phase-e-walk, 2026-11-26) holds of 1385
# and 1126 ms were confirmed and a 1500 ms hold was rejected as "overran its time cap" (sending 11:03:08.717,
# outcome 11:03:10.260). 0.2 s is above the 1385 ms run's 115 ms of headroom and more than ten poll intervals.
HOLD_MARGIN_S = 0.2
MAX_STEP_S = round(GESTURE_MAX_S - HOLD_MARGIN_S, 3)  # 1.3 s
# The shortest step: with 0.3 s of dead time a 0.4 s step still moves predictably (~0.6 u, under the smallest route
# radius in use, 0.95 u, so a final approach can land inside); anything shorter pays the ~0.84 s fixed cost per step
# for almost no movement.
MIN_STEP_S = 0.4
# ---- the steered chain (risk 807; dev only: crystal_walk's steer=chain gives the io a ``steer``, android.steer.chain) ----
# Where the walker would send a plain ground step toward a plain waypoint (Walker._steerable: no jump or float at that
# point, no wait or bell, no edge hop, not the walk's last point, no unstuck/edge/stuck/float-aim step, and the next
# point is not a float, so the leg to a take-off point is always the step walker's: a float starts from the float
# code's own approach and checks, never from a steered lift), the step is one steered push instead, begun on the same
# controller frame after the same checks and with the same initial angle; the next controller frame after its lift is
# judged by the rules below, its step seconds being the push's held time (the position gate is never widened), on a
# settled frame (SETTLE_S after the lift: the character runs on 1.2-1.9 u after a steered lift and the minimap lags;
# judged on the first frame, an intermediate point looked unreached and drew a second push in the simulator). Closer
# than STEER_MIN_U one blind step is as good (lead 81's short legs), so the step walker keeps those.
STEER_MIN_U = 3.0
# A push that ended for anything but these (the fast channel's fix untrusted, a failed fetch, no yaw, the HUD or the
# screen gone, an old frame, a stall inside the push, ...) hands the rest of the way to that point back to the step
# walker (Walker._unsteered): on 12-11 21:23 by route 2's point 38 the fast frames' fix was untrusted on the first tick
# of 13 pushes in a row (the controller frames' stayed trusted), each lifted after 0.18 s, and the walker stopped as
# blocked (lead 82).
STEER_KEEP_REASONS = ("arrived", "passed", "time", "not_converging")
# STEER_APPROACH (the orchestrator 12-11 21:3x): the chain stops one waypoint earlier before any jump, float or edge
# hop approach: the leg to the waypoint before a jump or edge-hop point, and to the waypoint before a take-off point,
# are the step walker's too. 12-11 21:14 (route 2 with the chain): the steered push to point 29 (before take-off point
# 30, float 31) ran on to 0.5 u past it (877.38, 1010.27), the step walker then needed two steps for the 6.93 u to 30,
# the second (0.5 s) ran on 0.8 u past 30 towards 31 and the float rules refused the 2.47 u segment; the step walker
# alone reached 29 from short of it, 0.67 u away (876.23, 1009.77, 21:17), and 30 in one step.
STEER_MAX_S = 4.0  # android.steer.PUSH_MAX_S (the orchestrator's bound for one steered push)
REACH_U = SPEED_U_S * (MAX_STEP_S - DEAD_S)  # the farthest one step goes (6.2 u)
# After the lift the minimap is still catching up: settled 0.6-0.9 s after it (m2-settle). A frame captured right
# after the lift confirmation (~0.3 s) was short of the settled position by 0.95 u (median) and 2.8 u (max) over 74
# full-deflection steps (scripts/android/move_frames.py).
SETTLE_S = 0.9
LAG_U = 3.0
ARRIVAL_U = 1.8  # the default arrival radius for a single point (the route points carry their own)

# ---- trust ----
FIRST_FIX_RADIUS = 40.0  # the first fix must lie this close to the hint (a teleport lands within a few units)
TRACK_SEARCH = 12  # around the predicted position (the Locator's window is never under ~45 u anyway)
WIDE_SEARCH = 75  # the one wider retry, around the last good fix
PLAUSIBLE_FACTOR = 1.3  # the farthest measured step was ~1.1x the model
PLAUSIBLE_SLACK_U = 3.0  # the previous step's lag plus the match spread
REFIX_SHIFT_U = LAG_U + 0.5  # without input in between, a new fix moves at most the lag plus the match spread
# A step whose origin fix was taken before the minimap settled (the walk does not wait far from a precise goal) may
# show the previous step's unshown travel on top of its own: up to CARRY = PLAUSIBLE_FACTOR x the previous step's
# expected distance less what its fix showed. The bound's slack is then max(PLAUSIBLE_SLACK_U, CARRY + MATCH_SPREAD_U)
# (Walker._good). Device 12-10 00:02 (route 2, steps 0-1): step 0 (1.3 s) showed 3.78 u on an unsettled frame, step 1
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
# From a frame's screencap dispatch (Observation.at, android.device.frame_dispatched: after the pre-capture focus and
# touch reads, the orchestrator 2026-12-08; before that, from the capture call) to its gesture's contact-down (a
# joystick step, the bell); older, the screen may have changed unseen. Each step logs its decision age. 1.2 s until 2026-12-05 (set in November from a ~0.25 s night-time capture); under daytime host load
# the same decision measured 1.24-1.43 s (capture call ~0.62 s with the focus reads that must stay, recognition
# ~0.32 s), so the orchestrator set 1.6 s: under the 1.8 s bound the reviews settled for a frame authorising a tap,
# the last widening (risk 278). The map page's inputs, taps, use actions.CONFIRM_DEADLINE_S (android.teleport.MAP_INPUT_AGE_S).
MAX_DECISION_AGE_S = 1.6
STALE_DECISIONS = 3  # consecutive decisions that aged out: the walk stops
RIDGE_METHOD = "ridge_outside_camera_cone"  # a ridge reading resolved by its outside-cone candidate (_on_ridge)
DEADLINE_MARGIN_S = 0.5  # a step ends at least this long before the deadline (lift confirmation, the next capture)
# A gesture must start early enough that its hold plus the same dispatch margin ends before the deadline (not_after).
LIFT_MARGIN_S = HOLD_MARGIN_S
STARTUP_WAIT_S = 5.0  # how long the start waits for a clean HUD frame (an allowed remark going, the distance read)

# ---- stops ----
STALL_STEPS = 3
STALL_MIN_U = 0.4
STALL_FRACTION = 0.15  # a step "barely moved" below max(STALL_MIN_U, this x its expected distance)
GOAL_STALL_STEPS = 8
GOAL_PROGRESS_U = 0.5
# ---- the unstuck jump (allow_jump; upstream navigation.engine.Navigator.follow's "unstuck" recovery) ----
# Upstream counts a step blocked when it moved slower than 0.95 u/s and the point is still beyond its radius + 0.35;
# after 2 blocked steps its next step goes forward with a jump (0.50-1.05 s), the first attempt straight at the point.
# The phone does the same, narrowed (the orchestrator 2026-12-09): a blocked step also brought the character no
# closer than GOAL_PROGRESS_U; the jump step is a single hop (JUMP_AT_S) straight at the point, its hold within
# [UNSTUCK_MIN_S, UNSTUCK_MAX_S] (the minimum leaves room for the hop after the ramp); at most UNSTUCK_JUMPS per point
# (upstream's later sideways detours are not done); not towards a float point. A jump step that moved under
# UNSTUCK_MOVED_U leaves one blocked step counted (upstream), so the second jump follows the next blocked step. The
# jump step does not count towards STALL_STEPS (it restarts that count); GOAL_STALL_STEPS counts it as usual.
# Device 12-08 20:53 (route 2, point 9 -> 10): the walk pushed against a knee-high rock at (813.2, 1060.6) for nine
# steps of 0-0.7 u (0.7 = one minimap pixel of jitter) and stopped (risk 494).
BLOCKED_U_S = 0.95
BLOCKED_MARGIN_U = 0.35
UNSTUCK_AFTER = 2
UNSTUCK_JUMPS = 2
UNSTUCK_MIN_S = 0.6
UNSTUCK_MAX_S = 1.05
UNSTUCK_MOVED_U = 0.8
# A plain intermediate point (no jump, no action, not the route's last) counts as passed when a step stalled (moved
# under the STALL threshold) within its radius + NEAR_PASS_U: inside that margin no step counts as blocked
# (BLOCKED_MARGIN_U, upstream's), so the unstuck jump never comes and STALL_STEPS would stop the walk. Device 12-10
# 09:33 (walking lead 56, route 3): three 0.508 s pushes against a rock ledge on the dunes, each 0.00 u, 1.287 u from
# point 43 (radius 1.25), then the stop.
NEAR_PASS_U = BLOCKED_MARGIN_U
HEADING_MISSES = 2
BLANK_RETRIES = 1  # a capture that returned no image is tried again once; every returned image is judged
NARRATION_MAX_S = 20.0
POLL_S = 0.4
JUMP_AT_S = 0.35  # a jump tap after the ramp, when a route point asks for one (allow_jump)

# ---- the float step (allow_float) ----
# The orchestrator's decision of 2026-12-07 13:35 (the maintainer handed it over: 「漂浮跳的手势上限你来定」): a step
# towards a point upstream's route data marks as a float jump (Goal.jump_mode "float") is ONE float gesture
# (gesture.float_joystick, three presses) under its own cap (gesture.FLOAT_MAX_S, 4.5 s); the walker never chooses a
# float by itself. The hold comes per segment from lead 35's flat-ground model (five clean flights by the walk probe on
# 12-07 13:59-14:08, three presses from FLOAT_AT_S): distance to the landing, the drift after the lift included,
# ~ FLOAT_U_PER_S x hold + FLOAT_OFFSET_U (2 s: 8.78-9.89 u, 3 s: 13.53-13.65 u; sideways up to 1.83 u). A segment
# the model cannot fit (too long for the longest hold, or so short that the shortest float overshoots the point's
# arrival radius) is refused before any input with its numbers; a route is checked whole before anything is sent
# (float_plan). After the gesture, airborne frames are transitions (the jump key's icon changes in the air, risk
# 453) and nothing is sent on them; the landing is a frame a step could be decided on with the jump key's template
# back, within FLOAT_LAND_WAIT_S of the lift; then a fix and the displacement checked against the model (too short:
# blocked or fallen; too long or off the line: stop). The remainder to the point is walked as normal steps: never a
# second float for one point.
FLOAT_U_PER_S = 4.41
FLOAT_OFFSET_U = 0.37
FLOAT_PRESS_COUNT = 3  # the flights the model rests on all pressed three times
FLOAT_MIN_HOLD_S = round(FLOAT_AT_S + FLOAT_PRESSES[FLOAT_PRESS_COUNT][-1][1] + JUMP_TAP_S, 3)  # 1.35 s: the presses fit
# A hold stays within what has been flown clean with the joystick's over-travel (and always HOLD_MARGIN_S under the
# cap). Walking lead 40 (the orchestrator's decision of 12-07 22:05): with over-travel every flight at 1.82-2.0 s
# landed on the model (probe 9.04/8.98/8.84 u at 2 s, model 9.19; the walker's own float step 9.22/9.60/8.35 u against
# 9.08/8.98/8.38, all arrived; lead 39's six at 2 s 9.31-9.88), but the one 3 s flight drifted 4.85 u off its line to
# the left (the 2 s ones 1.2-1.8 u, the same side), growing faster than the distance: longer floats are not
# verified until that drift is understood, so a segment needing more than 2.0 s (about 9.2 u) is refused before
# anything is sent. Lead 35's 3 s flights (13.5-13.7 u, before over-travel) keep the model's slope only.
# The orchestrator's decision of 12-08 19:1x (walking lead 42): floats that go screen-up (the camera aligned, the
# direction within FLOAT_CONE_DEG of straight up on the deciding frame) may hold up to 3.0 s: with the slow ramp,
# over-travel and the alignment, ten of ten screen-up flights on 12-08 landed at 80-110 % of the model on their line
# (2 s 7.40-10.06 u, 3 s 11.05-14.20 u), last night's four 3 s ones 14.10/13.42/14.52 and one slow 8.02. A hold above
# FLOAT_ANY_DIRECTION_HOLD_S is refused unless the deciding frame shows the float inside the cone (Walker._float); the
# alignment step only lets a float go inside it anyway, the guard keeps the bound tied to the condition.
FLOAT_MODEL_HOLD_S = 3.0
FLOAT_ANY_DIRECTION_HOLD_S = 2.0
FLOAT_MAX_HOLD_S = round(min(FLOAT_MAX_S - HOLD_MARGIN_S, FLOAT_MODEL_HOLD_S), 3)
# Floats whose miss is ground (the orchestrator's decision of 2026-12-10 13:3x, walking lead 62's measurement: 25
# screen-up flights on flat ground at the main island, holds 3.0/3.3/3.5/3.7/3.9 s, five each, table in
# scripts/fixtures/android/float-long-holds-2026-12-10.csv): 19 of 25 landed at 94.8-101.2 % of the model, all 25
# at 81.8-113.8 %, direction error -3.5..+0.3 deg, so the model holds up to 3.9 s. Only a float point listed in
# GROUND_FLOATS (hand-marked by the profile rule: top layer above the sea (-2.2) under the whole line within +-10
# deg, from the low end 81.8 % of the segment to a little beyond the high end 113.8 %) may be planned with a hold
# up to FLOAT_GROUND_HOLD_S; the screen-up condition above FLOAT_ANY_DIRECTION_HOLD_S applies as to any float
# (Walker._float). A float whose miss is
# water or a gap keeps FLOAT_MAX_HOLD_S. Nothing above 3.9 s: a normal flight lands 4.25-4.79 s after its first press
# whatever the hold, so a hold beyond about 4.0-4.1 s probably ends the float while the stick is still held
# (inferred, unmeasured). Routes 7 (19 -> 20, 24 -> 25) and 8 (25 -> 26) pass the profile rule on paper (uphill, an
# early touch unmeasured) but are not listed until route 1 has run.
FLOAT_GROUND_HOLD_S = 3.9
GROUND_FLOATS = {"xinghai_crystal_1": (37,)}
# From the lift, a bound on doing nothing (the orchestrator 2026-12-10 00:2x): no input goes out during it, every frame
# in it is still judged by the structural stop conditions, and it ends at the first frame with the landing recognised.
# It exists for a float that never lands (a fall into water or off the map, a scene). The jump key's template came
# back at most 3.2 s after the lift on flat floats (lead 35, 4.5 s until 12-10); the first real float (route 2, 11 ->
# 12, 12-10 00:06, up onto a platform) still hung under the umbrella 3.9-4.4 s after it and was stopped at 4.5 s; the
# routes' other floats go down from a height and hang longer. The upper end is unmeasured (risk 499). 12 s since lead 54
# (12-10): on route 3 the HUD came back 6.7-8.4 s after the lift (05:36:56 +7.9 s with the float icon still showing at
# +6.7 s, 05:44:29 +6.7 s), 8 s left no margin. A landed frame whose joystick clearance fails only for pickup notices
# counts as landed (Walker._look): the pickup wait follows.
FLOAT_LAND_WAIT_S = 12.0
AIR_KEEP_MAX = 12  # airborne frames held per flight for _keep_air (a class other than normal)
FLOAT_ALONG_MIN_U = 2.0  # along the flight line the landing may differ from the model by max(this, the fraction x
FLOAT_ALONG_FRACTION = 0.2  # the predicted distance): the clean flights lay within 0.7 u; the blocked one 7.9 u short
FLOAT_SIDE_U = 3.0  # sideways from the flight line (the clean flights: at most 1.83 u, the drift included)
# A short landing on ground (risk 533, the orchestrator's decision of 2026-12-10 13:5x): about one long ground flight in
# eight stops early (82-89 % of the model, walking lead 62's measurement). For a GROUND_FLOATS point only, a landing
# short of the band (along < predicted - tolerance) is not a stop when the fix is reliable with a yaw that is not the
# weak fallback, sideways within FLOAT_SIDE_U, at least the point's bound along the line (below; a fall into water puts
# the character back at the take-off, along about 0 plus the reading's noise) and the landing frame is the standard HUD
# ("hud"): it is logged as SHORT_GROUND_TEXT and the remainder to the point is walked as normal steps, the stall and
# stuck stops as they are. Once per point: a point is floated only once (Walker._floated). Never for a float whose
# miss is water; a landing beyond the band or off the line stays a stop.
# The least distance is per point (the orchestrator 14:2x): the larger of SHORT_GROUND_MIN_U and the end of the last
# stretch of the line at or below the sea (-2.2) plus SHORT_GROUND_MIN_U (both 1.0 u then, raised for the jitter below), so a fix inside or just behind a water band
# (or the respawn at the take-off after a fall) stays the old stop. Hand-marked from the terrain's top layer (the
# highest of navigation.overlay's query_layers, 0.01 u steps along the line from the take-off point): route 1's
# 36 -> 37 is at or below -2.2 from 0.71 to 2.05 u. Every GROUND_FLOATS point needs its entry (route_goals).
# The least distance and the margin past the band are 1.0 u plus MINIMAP_JITTER_U (14:5x: a reading may be off by one
# pixel in both axes, so 1.0 alone could be a respawn read one pixel off, or a fix still inside the band).
SHORT_GROUND_MIN_U = 2.0
GROUND_SHORT_FROM_U = {"xinghai_crystal_1": {37: 2.05 + SHORT_GROUND_MIN_U}}
SHORT_GROUND_TEXT = "落在地面上、短了"
# A float never turns (the orchestrator's decision of 2026-12-07 18:4x, walking lead 38's device cells: a joystick
# push swallowed by the turn-in-place the game plays when the character turns round from standstill; inside one float
# gesture no frame can tell). The float is decided only when the gesture before it was a step (or a float) whose bearing
# lies within FLOAT_TURN_MAX_DEG of the float's and which went at least FLOAT_LEAD_FRACTION of its expected
# displacement along its own bearing, on the settled deciding frame; otherwise the walker first takes one short
# alignment step towards the float's bearing (about ALIGN_U, ALIGN_STEP_S long, its predicted end inside the take-off
# point's arrival radius) and decides on the next settled frame. A float is never decided outside the take-off point's
# radius (the Goal before the float point): there the walker first steps back into it (Walker._float_aim). Every step
# records its turn against the last gesture's bearing in walk.jsonl ("turn"); a failed start and a blocked step still
# cannot be told apart from the two frames around a step, so STALL_STEPS stays as it is.
FLOAT_TURN_MAX_DEG = 60.0
FLOAT_LEAD_FRACTION = 0.8
ALIGN_U = 0.6
# A float segment a little longer than the model's longest float (orchestrator 2026-12-10, decision 3; 12-10 05:43 on
# route 3: 13.72 u from where the character stood against float_distance(FLOAT_MAX_HOLD_S) = 13.60): the walker steps
# along the float line first, as lead 50 did by hand, with the alignment step's duration (ALIGN_U, ~0.62 u by the model)
# and the take-off point's rule (each step's predicted end inside its arrival radius), when the segment is at most
# FLOAT_ADVANCE_MAX_U over and at most FLOAT_ADVANCE_STEPS such steps per float point; otherwise the float refuses with
# its numbers as before (Walker._float).
FLOAT_ADVANCE_MAX_U = 1.0
FLOAT_ADVANCE_STEPS = 2
ALIGN_STEP_S = (0.4, 0.5)
# Caught in the terrain at a take-off point (risk 529; the orchestrator 12-10 11:1x, walking lead 61): on route 3 at
# 11:02 (point 12, before the float 12 -> 13) and 09:33 (point 43) the character stopped moving on the sand dunes while
# every stick gesture was device-confirmed; during the pushes the jump key showed its in-air icon (the float glyph, the
# ability ring gone) and between them the plain HUD: the game took the input, the character stayed where it was (fell
# back into a hollow or hung on a seam). At a float point, after STUCK_STALLS device-confirmed steps of its own
# (alignment, take-off, advance, weak-yaw nudge) under the STALL threshold, judged on settled frames, no step of the
# same kind goes again: the settled frame's controls are checked (_look's HUD rule, no text on the joystick or the jump
# key), then one probe step (align_seconds) back along the segment the character arrived by (from the take-off point
# towards the point before it: never forward, never sideways; take-off points sit at edges and water); not moved: one
# jump in place (the joystick at STUCK_JUMP_MAGNITUDE pointing the same way back, STUCK_JUMP_S, the jump key at
# JUMP_AT_S), then the same probe step once more; still not moved: the stop STUCK_STOP (final, outcome "blocked": the
# task reads the card and teleports back to the hub, the report names the point and the position). Moved at either
# point: the existing rules from the new position, but the next gesture towards the float point may not turn more than
# STUCK_TURN_MAX_DEG from the probe's bearing (else a stop). Once per float point.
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
HOP_TAIL_S = 0.2  # the push goes on at least this long after the hop is pressed (the gesture needs JUMP_TAP_S)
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
WATER_STEP_HI_U = 1.4
WATER_STEP_STOP = "这个漂浮落空会掉进水里：起跳前要走的小步按短步实走的上限可能走出起跳半径，没有走，已停止"
STUCK_STALLS = 2
STUCK_JUMP_MAGNITUDE = 0.05
# The minimap's jitter against these decisions (the orchestrator 2026-12-10 14:5x, walking lead 64: on route 1 at
# point 6 the same standing spot read 0.0 and then 0.16 after a step that did not move, and a hop that did not get
# past the pier read 0.88 u at 137 deg, one pixel in x and in y, (0.61, 0.66)). One minimap pixel is 0.66-0.7 u, so a
# reading may be off by one pixel in both axes: up to MINIMAP_JITTER_U. A step of the way out counts as "moved" only
# above max(MINIMAP_JITTER_U, STALL_FRACTION x its expected distance) (stuck_threshold) and as "did not move" at or
# below it. The float point's own steps (alignment, take-off, advance, weak-yaw nudge; 0.62-1.24 u by design, never
# measurable alone) count towards STUCK_STALLS below the STALL threshold (under one pixel) as before, reset the count
# only above stuck_threshold, and leave it as it is in between. The probe step back stays the
# alignment step's 0.62 u: so it counts as moved only on a reading above the jitter (a slide), otherwise the way out
# goes on to its stop. A probe long enough to be measured (2 u) leaves the take-off radius, and the step back into it
# turns ~180 deg, which STUCK_TURN_MAX_DEG stops anyway.
MINIMAP_JITTER_U = 1.0
STUCK_JUMP_S = 0.6  # the walker's hop needs JUMP_AT_S + 0.2 < the hold
STUCK_TURN_MAX_DEG = 60.0
STUCK_STOP = "角色卡在地形里，推摇杆位置不变"
STUCK_TURN_STOP = "往回试探时走得动（前面被挡住了），但接着要转的角度太大"
FLOAT_LAND_STOP = (f"漂浮跳之后 {FLOAT_LAND_WAIT_S:.1f} 秒没有认出落地（跳跃键没有回来，或大世界的界面没有完整露出），"
                   "已停止所有输入")
# A float goes screen-up (the orchestrator's decision 1 of 2026-12-07 22:4x, after walking lead 40's minimap crops:
# pushing the joystick sideways makes the camera turn toward the travel, ~-19 deg/s, so a long sideways float bends;
# pushed straight up the camera did not turn on 14 flights). Before a float whose joystick angle lies more than
# FLOAT_CONE_DEG from straight up (270), the walker turns the camera with one camera drag (gesture.camera_drag, its
# contact held still CAMERA_HOLD_S before the lift) so that the float's world bearing comes to the screen's top, waits
# CAMERA_SETTLE_S after the lift, reads the yaw again from the minimap's view cone on a fresh frame and only then
# decides the float (at the angle that frame gives, inside the cone); CAMERA_ATTEMPTS drags per float point at most,
# then it stops. The drag is decided like a step (the frame's own yaw, its age, the deadline, the stop) and its path
# lies on the row CAMERA_ROW_Y inside CAMERA_BAND, clear by CONTROL_CLEAR_PX of every OCR row on the frame (any score),
# of every prompt, world label and dropped fragment, and of the prompt column and the HUD's own text regions (the
# November path at y 300, x 640-900 crossed the prompt column's place, PROMPT_COLUMN). Pixels per degree: November's
# 3.2 on game 2.x (re-measured with the probe's camera option before use; walking lead 41's B1); which way a drag
# turns the camera is CAMERA_DRAG_SIGN (+1: a drag to the right turns the yaw clockwise), likewise to be measured.
# The second drag of a float point uses the turn the first one produced when that is plausible (camera_ratio).
FLOAT_CONE_DEG = 30.0
CAMERA_ATTEMPTS = 2
CAMERA_PX_PER_DEG = 3.1  # device 12-07 23:50-23:53: 96 px -> 30.9 deg, 192 px -> 61.8 deg, both ways
CAMERA_DRAG_SIGN = 1  # the same drags: to the right turns the yaw clockwise
CAMERA_RATIO_RANGE = (1.0, 12.0)  # px per degree a first drag may show and still be used for the second
CAMERA_MIN_TURN_DEG = 5.0  # a first drag that turned less than this tells nothing about the ratio
CAMERA_ROW_Y = 230
CAMERA_BAND = (400, 200, 920, 260)  # x0, y0, x1, y1: the whole path inside
CAMERA_DRAG_MAX_PX = CAMERA_BAND[2] - CAMERA_BAND[0] - 40
CAMERA_DRAG_MIN_PX = 12
CAMERA_DRAG_S = 0.4
CAMERA_HOLD_S = 0.3
CAMERA_SETTLE_S = 0.9  # SETTLE_S: with the 0.3 s end hold the yaw read final 0.01 s after the lift (12-07 23:50)
# A float segment too short for the shortest full float (FLOAT_MIN_HOLD_S lands beyond the point's radius) is flown as
# a half push (the orchestrator's provisional rule of 2026-12-07 23:1x, after lead 36's approved plan of 14:3x: "if a
# half push shortens the float predictably, short segments use it"; the cancel press is the other candidate, measured
# tomorrow before the choice): hold HALF_PUSH_HOLD_S, the joystick deflected to a magnitude interpolated between the
# measured points HALF_PUSH_POINTS (walking lead 37, 12-07 16:xx, 2 s holds, three presses, at the ring (reach 1):
# 0.3 -> 2.96/3.03/2.96 u, 0.5 -> 5.21 u clean (the 5.27 one had the NPC's badge in front), and the full push's model
# at 2.0 s), only for segments in HALF_PUSH_RANGE; never past the ring (reach 1, as measured; over-travel at a half
# magnitude would come near a full push). Re-measured by walking lead 44 (12-08, screen-up, line 13, the joystick
# crops showing the drawn knob): 0.37 -> 3.15/3.40 (knob as sent), and with the re-assertion pairs (gesture.REASSERT_*)
# 0.52 -> 4.95/5.00/4.60/5.00/4.45/5.07 (knob as sent on every held frame); the means are the points.
HALF_PUSH_HOLD_S = 2.0
HALF_PUSH_POINTS = ((0.37, 3.28), (0.52, 4.85), (1.0, round(FLOAT_U_PER_S * 2.0 + FLOAT_OFFSET_U, 2)))
HALF_PUSH_RANGE = (2.96, 6.3)
# The yaw a camera drag is planned from must hold (device 12-10 07:05-07:06, route 2 the float from point 20 to 21:
# after a sideways step the camera kept turning by itself, 82.9 -> 22.9 deg between two steps; the first drag asked
# +55.9 and the yaw then read +114.7, the second drag planned from that ratio, and the float stopped 56 deg off after
# CAMERA_ATTEMPTS): two minimap readings since the last gesture within CAMERA_STEADY_DEG of each other, the later one
# the deciding frame's own; otherwise nothing is sent and a frame is captured again, at most CAMERA_STEADY_FRAMES
# times per float point and gesture, then a stop before the float. After a drag the float is decided only on such a
# frame too (its confirmation), inside the cone or not.
# A yaw from navigation.camera's low-prominence fallback (the cone signal's prominence <= 0.3: the product of three
# profiles, strengths ~1e11-1e12 against 1e3-1e4 otherwise; 12-10: 8 of 3506 readings, 3 of them ~59 deg off, the two
# at route 2's point 20 at 07:05 and 07:30 among them) is never what a camera drag or a float is decided on: the frame
# is captured again within the same CAMERA_STEADY_FRAMES.
HEADING_WEAK_STRENGTH = 1e7
CAMERA_STEADY_DEG = 5.0  # 12-10's walks: 23 of 24 pairs of readings with no input between within 3.6 deg, one 58.3
CAMERA_STEADY_FRAMES = 6
CAMERA_TURNING_STOP = "镜头朝向一直读不稳（镜头可能在自己转，或小地图上的视野看不清），没有转镜头也没有起跳，已停止"
CAMERA_ALIGN_STOP = ("转了 {n} 次镜头，漂浮的方向在屏幕上仍偏离正上方 {off:.0f} 度（要在 {cone:.0f} 度以内），没有起跳，已停止")
# The fallback reading is tied to the exact spot, not to time (risk 526; route 2's point 20 on 12-10: weak at
# (852.73, 1038.92) and (852.88, 1038.92) at 07:05, 07:30 and 10:05, six re-captures alike each time; strong at four
# other stands 0.3-0.9 u away). So after WEAK_NUDGE_AFTER weak frames since one gesture the walker takes a short step
# (the alignment step's duration, ~0.62 u) along the float line, or towards the take-off point when that would leave
# its radius, and reads again: at most WEAK_NUDGES per float point; then the re-captures run out as before (the stop).
# The step is steered by the yaw the last gesture was decided on, never by the weak one: only when that gesture was a
# walking step (no camera drag, no float since, nothing else sent: its own lift is the last), decided on a strong
# reading and pushed within WEAK_PUSH_DEG of straight up on screen (a sideways push turns the camera by itself). No
# drag and no float ever follow on that carried yaw: both still wait for two steady strong readings after the step.
WEAK_NUDGE_AFTER = 2
WEAK_NUDGES = 2
WEAK_PUSH_DEG = 30.0


class Halt(Exception):
    """Ends the walk with ``result``; raised inside the loop only."""

    def __init__(self, result):
        super().__init__(result.message)
        self.result = result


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


@dataclass
class Observation:
    """One classified frame. ``kind``: "hud" (move), "hud_prompt" (move: the HUD with an interaction prompt in its
    column, never tapped; ``prompts``: each prompt's extent, x0, y0, x1, y1), "narration" (pause), "misread" (one
    recapture), "blank" (the capture returned no image: tried again once) or "other" (stop; ``reason`` says what, a
    fixed Chinese text). ``at``: the clock when its screencap was
    dispatched (android.device.frame_dispatched; for a "blank", when its capture call started; the decision's age
    counts from there, MAX_DECISION_AGE_S); ``captured``: when the capture call ended (``at`` when not given).
    ``regions``:
    Verdict.regions, compared with the walk's first frame."""
    frame: object
    kind: str
    at: float
    reason: str = ""
    captured: float | None = None
    regions: tuple = ()
    blocks: tuple = ()  # Verdict.blocks
    name_only: bool = False  # Verdict.name_only
    prompts: tuple = ()  # Verdict.prompts
    fragments: tuple = ()  # Verdict.fragments
    quest_distance: int | None = None  # Verdict.quest_distance
    world_labels: tuple = ()  # Verdict.world_labels
    text: tuple | None = None  # Verdict.text
    misread_rows: tuple = ()  # Verdict.misread_rows
    shadow: dict | None = None  # Verdict.shadow: the old rule's verdict on the same OCR pass
    world: tuple = ()  # Verdict.world: world text beyond the HUD, logged and ignored
    tracker_rows: tuple = ()  # Verdict.tracker_rows
    raw: tuple = ()  # Verdict.raw
    glyph: dict | None = None  # bar_glyph's reading of the quest bar's name pixels (diagnostics)
    bar_refused: str | None = None  # bar_ledger refused it ("other"): the kind before (map inputs ignore the bar)

    def __post_init__(self):
        if self.captured is None:
            self.captured = self.at


# The route's final step taken and the fix after it not trusted (a ridge reading, a low score, a jump), with no input
# since: the walk ends there, no further step (the orchestrator 12-10 08:4x; 12-10 08:23 the ridge reading after route
# 2's last step lay 4.28 u past point 49 while the frame captured again put the character 0.79 u from it, inside its
# radius, refused only as 3.70 u from the misread). Not a stop: the crystals task reads the card, which decides.
END_UNCONFIRMED = "end_unconfirmed"
END_UNCONFIRMED_TEXT = "走完最后一步后小地图定位不可信，终点位置未确认"


@dataclass
class WalkResult:
    outcome: str  # arrived, end_unconfirmed, stopped, refused, blocked, timeout, lost, screen, leash
    message: str  # for the user (Chinese, no OCR text)
    position: tuple[float, float] | None = None
    steps: list = field(default_factory=list)  # every attempted step's record ("confirmed": the gesture completed)
    saved: object = None  # what Io.save returned for the frame kept with a failure
    # The resume rule (orchestrator 2026-12-10, decision 2; android.route_resume): the class of a stop the task may
    # resume after (TRANSIENT_STOPS key; "" for every other stop: final), the goal index walked to when it stopped, the
    # float goals a float gesture went out for, and after a landing that was not recognised the flight's numbers
    # {"index", "takeoff", "bearing", "predicted"} (the resume needs a fix on the far side within the landing band).
    transient: str = ""
    goal: int | None = None
    floated: tuple = ()
    flight: dict | None = None
    # A stale stop (risk 546): the minimap fix read on its last decision frame (None when that frame had none); the
    # resume may accept a ridge reading that agrees with it (android.route_resume.stale_ridge_fix).
    decided_fix: object = None

    @property
    def ok(self) -> bool:
        return self.outcome == "arrived"

    @property
    def attempted(self) -> int:
        return len(self.steps)

    @property
    def confirmed(self) -> int:
        return sum(1 for step in self.steps if step.get("confirmed"))


# ---- pure geometry ----

def bearing(dx: float, dy: float) -> float:
    """World bearing of a map displacement: 0 = map up (y decreasing), 90 = map right, clockwise, in [0, 360)."""
    return math.degrees(math.atan2(dx, -dy)) % 360


def screen_angle(world_bearing: float, camera_yaw: float) -> float:
    """The joystick's screen angle (0 right, 90 down) that walks along ``world_bearing`` when the camera looks along
    ``camera_yaw`` (same convention as bearing). Pushing the stick up (270) walks where the camera looks."""
    return (world_bearing - camera_yaw + 270) % 360


def step_seconds(distance: float) -> float:
    """The full-deflection duration expected to cover ``distance`` map units, clamped to the step limits."""
    return min(MAX_STEP_S, max(MIN_STEP_S, DEAD_S + max(0.0, distance) / SPEED_U_S))


def stuck_threshold(seconds: float) -> float:
    """At or below: a step of ``seconds`` at a take-off point did not move; above: it moved (MINIMAP_JITTER_U)."""
    return max(MINIMAP_JITTER_U, STALL_FRACTION * expected_distance(seconds))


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
    reliable, and ``why`` the refusal (numbers only). Walker._on_ridge and the steered tick (android.steer, risk 808)."""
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


def _weak(fix) -> bool:
    """The fix's yaw came from the cone finder's low-prominence fallback (HEADING_WEAK_STRENGTH)."""
    return (getattr(fix, "heading_strength", None) or 0.0) > HEADING_WEAK_STRENGTH


def turn_angle(a: float, b: float) -> float:
    """The unsigned angle between two bearings, 0-180 degrees."""
    return abs((a - b + 180.0) % 360.0 - 180.0)


def align_seconds() -> float:
    """The alignment step's duration (see FLOAT_TURN_MAX_DEG): the model's time for ALIGN_U within ALIGN_STEP_S."""
    return round(min(ALIGN_STEP_S[1], max(ALIGN_STEP_S[0], DEAD_S + ALIGN_U / SPEED_U_S)), 3)


def float_distance(hold: float) -> float:
    """Where the float model puts the landing, in map units from the take-off, after a hold of ``hold`` seconds."""
    return FLOAT_U_PER_S * hold + FLOAT_OFFSET_U


def longest_hold(goal) -> float:
    """The longest hold a float to ``goal`` may be planned with: FLOAT_GROUND_HOLD_S for a ground float
    (GROUND_FLOATS), never above the cap's margin, and never above a lowered FLOAT_MAX_HOLD_S (crystal_walk's
    float_cap); FLOAT_MAX_HOLD_S otherwise."""
    if getattr(goal, "ground", False) and FLOAT_MAX_HOLD_S >= FLOAT_MODEL_HOLD_S:
        return round(min(FLOAT_MAX_S - HOLD_MARGIN_S, FLOAT_GROUND_HOLD_S), 3)
    return FLOAT_MAX_HOLD_S


def float_hold(distance: float, radius: float, longest: float | None = None):
    """``(hold, predicted, None)`` for a float covering ``distance`` to a point of arrival radius ``radius``: the
    model's hold, at least FLOAT_MIN_HOLD_S, and the landing distance it predicts; ``(None, predicted, reason)`` when
    the segment does not fit: longer than the longest hold flies, or so short that the shortest float lands beyond the
    point's radius (the reason in Chinese, with the numbers)."""
    longest = FLOAT_MAX_HOLD_S if longest is None else longest  # the point's longest_hold
    needed = (distance - FLOAT_OFFSET_U) / FLOAT_U_PER_S
    if needed > longest:
        far = float_distance(longest)
        return None, far, (f"这一段 {distance:.2f} 单位，漂浮跳最长按住 {longest} 秒（更长的漂浮还没有验证），"
                           f"按模型只飞约 {far:.2f} 单位（差 {distance - far:.2f} 单位）")
    hold = max(FLOAT_MIN_HOLD_S, needed)
    predicted = float_distance(hold)
    if predicted - distance > radius:
        return None, predicted, (f"这一段 {distance:.2f} 单位，漂浮跳最短按住 {FLOAT_MIN_HOLD_S} 秒，按模型也要飞约 "
                                 f"{predicted:.2f} 单位，会冲过这个点 {predicted - distance:.2f} 单位（到达半径 {radius} 单位）")
    return round(hold, 3), predicted, None


def half_push_magnitude(distance: float):
    """The joystick magnitude whose HALF_PUSH_HOLD_S float lands ``distance`` away (piecewise linear between
    HALF_PUSH_POINTS, the lowest point's magnitude below it); None outside HALF_PUSH_RANGE."""
    if not HALF_PUSH_RANGE[0] <= distance <= HALF_PUSH_RANGE[1]:
        return None
    points = HALF_PUSH_POINTS
    if distance <= points[0][1]:
        return points[0][0]
    for (m0, d0), (m1, d1) in zip(points, points[1:]):
        if distance <= d1:
            return round(m0 + (m1 - m0) * (distance - d0) / (d1 - d0), 3)
    return None


def half_push_distance(magnitude: float) -> float:
    """Where a HALF_PUSH_HOLD_S float at ``magnitude`` lands by HALF_PUSH_POINTS (piecewise linear)."""
    points = HALF_PUSH_POINTS
    if magnitude <= points[0][0]:
        return points[0][1]
    for (m0, d0), (m1, d1) in zip(points, points[1:]):
        if magnitude <= m1:
            return d0 + (d1 - d0) * (magnitude - m0) / (m1 - m0)
    return points[-1][1]


def float_push(distance: float, radius: float, longest: float | None = None):
    """``(hold, magnitude, predicted, None)`` for a float covering ``distance`` to a point of radius ``radius``: the
    full push's float_hold when it fits; a segment too short for it but inside HALF_PUSH_RANGE as a half push
    (HALF_PUSH_HOLD_S at half_push_magnitude); otherwise ``(None, 1.0, predicted, reason)`` with float_hold's reason
    (a short one outside the range says so)."""
    hold, predicted, why = float_hold(distance, radius, longest)
    if why is None:
        return hold, 1.0, predicted, None
    if predicted > distance:  # too short for the shortest full float
        magnitude = half_push_magnitude(distance)
        if magnitude is not None:
            return HALF_PUSH_HOLD_S, magnitude, half_push_distance(magnitude), None
        why += f"；推一半的漂浮只用在 {HALF_PUSH_RANGE[0]}–{HALF_PUSH_RANGE[1]} 单位的段上"
    return None, 1.0, predicted, why


def float_plan(goals) -> str | None:
    """None when every float point of ``goals`` (Goal.jump_mode "float") fits the model from the point before it;
    otherwise the refusal (Chinese, the point and the numbers), given before anything is sent."""
    for index, goal in enumerate(goals):
        if not (goal.jump and goal.jump_mode == "float"):
            continue
        if index == 0:
            return "路线的第一个点就是漂浮点（没有起跳的那一段），没有开始移动。"
        before = goals[index - 1]
        length = _distance((before.x, before.y), (goal.x, goal.y))
        _hold, _magnitude, _predicted, why = float_push(length, goal.radius, longest_hold(goal))
        if why and not advance_fits(length, before.radius, longest_hold(goal)):
            return f"路线上第 {index} 个点（从 0 数）是漂浮点：{why}，没有开始移动。"
    return None


def advance_fits(length, takeoff_radius, longest: float | None = None) -> bool:
    """A float segment of ``length`` from its take-off point is longer than the longest float by no more than the
    steps along its line can make up inside the take-off radius (Walker._float_aim's "advance"): at most
    FLOAT_ADVANCE_MAX_U and at most the take-off radius over (walking lead 56, the orchestrator 12-10 09:5x opening
    route 5, whose float 17 -> 18 is 14.20 u: 0.60 u over, take-off radius 0.95)."""
    over = length - float_distance(FLOAT_MAX_HOLD_S if longest is None else longest)
    return 0 < over <= min(FLOAT_ADVANCE_MAX_U, takeoff_radius)


def flight_offsets(origin, world, here) -> tuple[float, float]:
    """``(along, side)``: ``here`` relative to ``origin`` along the bearing ``world`` and sideways from that line."""
    dx, dy = here[0] - origin[0], here[1] - origin[1]
    ux, uy = math.sin(math.radians(world)), -math.cos(math.radians(world))
    return dx * ux + dy * uy, abs(dx * uy - dy * ux)


def signed_turn(from_yaw: float, to_yaw: float) -> float:
    """The turn from ``from_yaw`` to ``to_yaw`` in degrees, clockwise positive, in (-180, 180]."""
    turn = (to_yaw - from_yaw) % 360
    return turn - 360 if turn > 180 else turn


def camera_off(world: float, yaw: float) -> float:
    """How far (degrees) a float along ``world`` lies from straight up on the screen with the camera at ``yaw``."""
    return turn_angle(screen_angle(world, yaw), 270)


def camera_plan(turn_deg: float, px_per_deg: float = CAMERA_PX_PER_DEG, sign: int = CAMERA_DRAG_SIGN):
    """``(begin, end, px)`` of the camera drag for a yaw turn of ``turn_deg`` (clockwise positive): horizontal on
    CAMERA_ROW_Y, centred in CAMERA_BAND, ``px`` = turn x px_per_deg x sign capped at CAMERA_DRAG_MAX_PX (a longer turn
    takes the second attempt); None when shorter than CAMERA_DRAG_MIN_PX."""
    px = turn_deg * px_per_deg * sign
    px = max(-CAMERA_DRAG_MAX_PX, min(CAMERA_DRAG_MAX_PX, px))
    if abs(px) < CAMERA_DRAG_MIN_PX:
        return None
    middle = (CAMERA_BAND[0] + CAMERA_BAND[2]) / 2
    begin = (round(middle - px / 2), CAMERA_ROW_Y)
    end = (round(middle + px / 2), CAMERA_ROW_Y)
    return begin, end, round(px)


def camera_ratio(px: float, before: float, after: float):
    """Pixels per degree (signed as CAMERA_DRAG_SIGN is) a drag of ``px`` showed from yaw ``before`` to ``after``;
    None when it turned less than CAMERA_MIN_TURN_DEG or the ratio lies outside CAMERA_RATIO_RANGE."""
    turned = signed_turn(before, after)
    if abs(turned) < CAMERA_MIN_TURN_DEG:
        return None
    ratio = px / turned
    return ratio if CAMERA_RATIO_RANGE[0] <= abs(ratio) <= CAMERA_RATIO_RANGE[1] else None


def _segment_rect_distance(begin, end, extent) -> float:
    """The least distance between the horizontal segment ``begin``-``end`` and the rectangle ``extent``."""
    x0, x1 = sorted((begin[0], end[0]))
    y = begin[1]
    dx = max(extent[0] - x1, 0, x0 - extent[2])
    dy = max(extent[1] - y, 0, y - extent[3])
    return math.hypot(dx, dy)


def camera_path_clear(obs, begin, end) -> str | None:
    """None when the camera drag's path lies inside CAMERA_BAND and keeps CONTROL_CLEAR_PX from every text on
    ``obs`` (every OCR row at any score, the prompts, the world labels, the dropped fragments), from the prompt
    column and from the HUD's own text regions; otherwise why not (Chinese, no OCR text)."""
    if begin[1] != end[1] or not all(CAMERA_BAND[0] <= p[0] <= CAMERA_BAND[2] and CAMERA_BAND[1] <= p[1] <= CAMERA_BAND[3]
                                     for p in (begin, end)):
        return "转镜头的滑动不在规定的那一条带子里"
    fixed = [PROMPT_COLUMN, TOP_NOTICE_ZONE, *(box for _name, box in HUD_REGIONS)]
    if any(_segment_rect_distance(begin, end, extent) <= CONTROL_CLEAR_PX for extent in fixed):
        return "转镜头的滑动离交互提示的位置或界面自己的文字太近"
    texts = [*obs.prompts, *getattr(obs, "world_labels", ()), *(extent for extent, _text in getattr(obs, "fragments", ()))]
    for row in getattr(obs, "raw", ()):
        box = row[1] if len(row) > 1 else None
        if box is not None and len(box) == 4:
            texts.append((box[0], box[1], box[0] + box[2], box[1] + box[3]))
    if any(_segment_rect_distance(begin, end, extent) <= CONTROL_CLEAR_PX for extent in texts):
        return "转镜头的滑动经过或挨着画面上的文字"
    return None


class _P:  # what navigation.geometry expects: .x and .y
    __slots__ = ("x", "y")

    def __init__(self, xy):
        self.x, self.y = float(xy[0]), float(xy[1])


STOPPED = "已停止。"


# ---- the walk ----

class Walker:
    """One walk on one map. ``io`` is the device binding (RuntimeIo; walk_probe.DiagnosticIo for the dev walk);
    ``reader`` a minimap.MinimapReader (or anything with ``present(frame)``, ``within(x, y)`` and
    ``fix(frame, hint, search_radius)``)."""

    def __init__(self, io, reader, *, clock=time.monotonic, allow_bell: bool = False, allow_jump: bool = False,
                 allow_float: bool = False, leash=None, map_id=None):
        self.io, self.reader, self.clock = io, reader, clock
        # the map walked on (a name-only tracker is accepted only on NAME_ONLY_MAPS): given, else the reader's
        self.map_id = map_id if map_id is not None else getattr(reader, "map_id", None)
        self.allow_bell, self.allow_jump = allow_bell, allow_jump
        self.allow_float = allow_float  # a float point gets one float step (see FLOAT_U_PER_S); else it is refused
        self._floated = set()  # the goals a float gesture went out for: never a second one
        self._camera = {}  # float goal -> [(px, yaw before), ...] of the camera drags sent for it (CAMERA_ATTEMPTS)
        self._advances = {}  # float goal -> steps along its line taken for a segment over the model (FLOAT_ADVANCE_STEPS)
        self.leash = leash  # (x, y, radius): every fix must stay inside, the dev walk's safety fence
        self.steps: list[dict] = []
        self.position = None
        self.deadline = None
        self._lift_at = None  # the clock when the last gesture returned (its lift confirmed)
        self._end_step = False  # the last input was the route's final step (END_UNCONFIRMED)
        self._last_step = None  # (origin fix, seconds, bearing, reach or None) of the last step (reach: a float's)
        self._pending = []  # (kind, record, frame) to write once no decision is waiting for its gesture
        self._anchor = None  # the first fix after the last input: no-input rechecks stay within REFIX_SHIFT_U of it
        self._gestured = False  # any gesture (step or bell) sent yet
        self._start = (None, None)  # (first goal, start radius) for the guard before the first gesture
        self._regions = None  # the first frame's quest name (Verdict.regions)
        self._name_only = False  # the first frame's tracker showed that name without a distance row
        self._bar_distance = None  # Shape.distance: the name passed only as a far quest bar's (read on every step)
        self._lines = ()  # Shape.lines: a linked wrapped name-only bar's two rows
        self._last_distance = None  # the quest bar's distance on the last frame that showed one
        self._blocks = None  # the first frame's permanent-HUD text block layout (Verdict.blocks)
        self._after_misread = False  # the frame just returned follows a misread one: its fix must hold, no retry
        self._recaptures = []  # the text-class re-captures before the next step (its record's "recaptures")
        self._fixed = (None, None)  # (frame, fix) of the last minimap reading: a step's yaw must be that frame's own
        self._unstuck = {}  # goal index -> unstuck jump steps sent towards it (UNSTUCK_JUMPS)
        self._edge_hops = {}  # goal index -> edge hop steps sent towards it (EDGE_HOPS)
        self._carry = 0.0  # the last walking step's unshown travel when its fix was unsettled (MATCH_SPREAD_U)
        self._goal = None  # the goal index walked to (WalkResult.goal)
        self._unsteered = set()  # goal indices whose steered push ended outside STEER_KEEP_REASONS (dev chain only)
        self._flight = None  # the float in the air: WalkResult.flight when its landing is not recognised
        self._air = None  # the landing loop's frames in the air {"frames", "last_s"} (float_class)
        self.float_classes = []  # one entry per landed float of this walker (float_class)
        self.silent_passes = []  # risk 545: one entry per row of silent passes, {"step", "reads", "resolved"}
        self._silent = 0  # silent passes in the current row (PASS_SILENT_READS)
        self._yaws = []  # (last lift, frame, yaw) of the last two minimap readings with a yaw (_camera_align)
        self._yaw_waits = {}  # (float goal, last lift) -> frames captured again for a yaw still turning
        self._nudges = {}  # float goal -> short steps taken off a spot where the yaw reads weak (WEAK_NUDGES)
        self._push_yaw = None  # (its lift, yaw, usable) of the last walking step: the yaw a nudge may carry
        self._stuck = {}  # float goal -> [state, probe bearing] of the way out of the terrain (STUCK_STALLS)
        self._float_stalls = {}  # float goal -> its own steps under the STALL threshold in a row (STUCK_STALLS)
        # the route point before goals[0] (a cut or resumed walk): the segment the take-off point goals[0] was reached
        # by, for the probe step back (STUCK_STALLS); set by the caller before walk()
        self.arrival_from = None

    # -- entry --

    def walk(self, goals, hint, timeout: float, *, start_radius: float | None = None) -> WalkResult:
        """Walk through ``goals`` from the position near ``hint`` within ``timeout`` seconds. ``start_radius`` (a
        route's): the first trusted fix must lie this close to the first goal, else nothing is sent."""
        goals = [goal if isinstance(goal, Goal) else Goal(*goal) for goal in goals]
        rt = getattr(self.io, "rt", None)
        if rt is not None:
            rt.android_walk_map = self.map_id  # the map the sticky name-only rule counts on (bar_glyph)
        try:
            if not goals:
                raise Halt(WalkResult("refused", "没有要去的位置，不开始移动。"))
            result = self._walk(goals, hint, timeout, start_radius)
        except Halt as halt:
            result = halt.result
        finally:
            self._flush()
            if rt is not None:
                from android import name_only_note
                name_only_note.write(rt)  # the restart note, when the run established name-only on clean frames
                rt.android_walk_map = None
        result.position = result.position or self.position
        result.steps = list(self.steps)
        result.goal = self._goal
        result.floated = tuple(sorted(self._floated))
        return result

    def _walk(self, goals, hint, timeout, start_radius):
        if hint is None:
            raise Halt(WalkResult("refused", "没有起点位置的提示，不从猜测的位置开始移动。"))
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (*hint, *(c for g in goals
                                                                                       for c in (g.x, g.y)))):
            raise Halt(WalkResult("refused", "起点或目标的坐标无效，没有开始移动。"))
        if not self.reader.within(*hint) or not all(self.reader.within(g.x, g.y) for g in goals):
            raise Halt(WalkResult("refused", "起点或目标的坐标在地图之外，没有开始移动。"))
        if float_jumps(goals) and self.allow_float:
            problem = float_plan(goals)
            if problem:
                raise Halt(WalkResult("refused", problem))
        elif self.allow_jump and float_jumps(goals):
            raise Halt(WalkResult("refused", FLOAT_REFUSAL))
        if any(goal.action == "bell" for goal in goals) and not self.allow_bell:
            raise Halt(WalkResult("refused", "路线上有按铃的点，按铃在安卓模拟器上还没有开放，没有开始移动。"))
        if self.leash is not None and any(_distance((g.x, g.y), self.leash[:2]) > self.leash[2] for g in goals):
            raise Halt(WalkResult("refused", "目标超出了允许的范围，没有开始移动。"))
        self.deadline = self.clock() + timeout
        obs = self._first_look()
        obs, fix = self._first_fix(obs, hint)
        self._start = (goals[0], start_radius)
        self._check_start(obs, fix, goals[0], start_radius)
        index = 0
        stalls, best, since_best, heading_misses, stale = 0, math.inf, 0, 0, 0
        pip_waits = 0  # frames captured again in a row for the item button's pips alone (ITEM_PIPS)
        blocked = 0  # blocked steps since the last progress (a new point: best = inf) (UNSTUCK_AFTER)
        previous = None  # the fix before the last step, for passing intermediate points
        while True:
            self._check_stop()
            goal = goals[index]
            self._goal = index
            here = (fix.x, fix.y)
            last = index == len(goals) - 1
            precise = last or bool(goal.action)
            # An intermediate point is passed when this fix, or the way from the previous one, comes within its radius.
            if not precise and (_distance(here, (goal.x, goal.y)) <= goal.radius or (
                    previous is not None and segment_distance(_P((goal.x, goal.y)), _P(previous), _P(here))
                    <= goal.radius)):
                self._detail(f"passed point {index}")
                index, best, since_best = index + 1, math.inf, 0
                continue
            remaining = _distance(here, (goal.x, goal.y))
            if precise and remaining - LAG_U <= REACH_U and not self._settled(obs):
                obs, fix = self._settle(obs, fix)
                continue
            if precise and remaining <= goal.radius:
                self._detail(f"arrived at point {index} ({remaining:.2f} u)")
                if not goal.action:
                    return self._arrived(obs, here)
                self._check_deadline(obs)
                obs, fix, done = self._point_action(goal, obs, fix)
                if not done:  # a decision that aged out: judged again on the fresh frame
                    continue
                if last:  # judged again on the fresh frame the action ended with (the action is not repeated)
                    goals[index] = replace(goal, action="")
                else:
                    index, best, since_best, previous = index + 1, math.inf, 0, None
                continue
            self._check_deadline(obs)
            if remaining < best - GOAL_PROGRESS_U:
                best, since_best, blocked = remaining, 0, 0
            elif since_best >= GOAL_STALL_STEPS:
                self._fail("blocked", "连续多步没有靠近目标（可能被挡住了），已停止", obs)
            floating = self.allow_float and goal.jump and goal.jump_mode == "float" and index not in self._floated
            if floating and not self._settled(obs):  # a float is decided on a settled fix only
                obs, fix = self._settle(obs, fix)
                continue
            heading = self._step_heading(obs, fix)  # read from this very frame, or None
            if heading is None:  # no yaw on the deciding frame: nothing sent; one more frame, then stop
                heading_misses += 1
                if heading_misses >= HEADING_MISSES:
                    self._fail("lost", "读不出镜头朝向，已停止", obs)
                self._detail("no camera yaw read on this frame: no step, captured once more")
                self._pause(POLL_S)
                obs, fix = self._refix(self._look(), fix)
                continue
            heading_misses = 0
            aim = None  # before a float: (kind, bearing, seconds) of the normal step it needs first (_float_aim)
            stuck = self._stuck_aim(index) if floating else None  # the way out of the terrain (STUCK_STALLS)
            if stuck is not None:
                aim = stuck
            elif floating:
                aim = self._float_aim(goals[index - 1], goal, here, index)
                if aim is not None and aim[0] == "stop":  # before a float whose miss is water (WATER_FLOATS)
                    self._fail("blocked", aim[1], obs, details={"point": index, "fix": fix.log()})
            if floating and aim is None:
                turned = self._camera_align(index, goal, obs, fix, heading, goals[index - 1])
                if turned is not None and isinstance(turned[0], str):  # a step off a weak-yaw spot (WEAK_NUDGES)
                    aim = turned
                elif turned is not None:  # a camera drag went out (or its decision aged out): decided again after it
                    obs, fix = turned
                    continue
            if floating and stuck is None and self._stuck.get(index, [None])[0] == "freed":
                self._stuck_turn(index, goal, here, aim, obs)
            if floating and aim is None:
                landed = self._float(index, goal, obs, fix, here, remaining, heading, start_radius, goals[0])
                if landed is PIPS_WAIT:  # as a jumping step's pips wait below: nothing sent, captured again
                    pip_waits += 1
                    if pip_waits > PIP_RECAPTURES:
                        self._fail("screen", PIP_STOP, obs,
                                   details={"fragments": [list(extent) for extent, _text in obs.fragments]})
                    self._detail(f"the item button's pips read as text next to the jump key before a float: "
                                 f"captured again ({pip_waits})")
                    self._pause(POLL_S, obs)
                    obs, fix = self._refix(self._look(), fix)
                    continue
                if landed is None:  # the decision aged out: nothing sent; decided again on a fresh frame
                    stale = self._stale(stale, self.clock() - obs.at, obs)
                    obs, fix = self._refix(self._look(), fix)
                    continue
                pip_waits = 0
                obs, fix = landed
                stale, stalls, previous = 0, 0, here
                since_best += 1
                continue
            # Plan on this frame; send only while the frame is recent enough to stand for the screen.
            if aim is None:
                world = bearing(goal.x - fix.x, goal.y - fix.y)
                seconds = step_seconds(remaining)
            else:
                world, seconds = aim[1], aim[2]
            own = heading  # this frame's own reading (_step_heading); a nudge steers by the carried yaw instead
            if aim is not None and aim[0] == "weak":
                heading = aim[3]
            angle = screen_angle(world, heading)
            jump_at = None
            # the unstuck jump (see BLOCKED_U_S): straight at the point, a plain step's goal only
            unstuck = (self.allow_jump and blocked >= UNSTUCK_AFTER and goal.jump_mode != "float"
                       and self._unstuck.get(index, 0) < UNSTUCK_JUMPS)
            if unstuck:
                seconds = min(UNSTUCK_MAX_S, max(UNSTUCK_MIN_S, seconds))
            # a single hop only at a "single" point (or one built without a route): never at a float point, whose
            # correction after its one float is a plain step (Codex l36-r1 finding 2)
            if goal.jump and goal.jump_mode != "float" and self.allow_jump \
                    and expected_distance(seconds) >= remaining - goal.radius \
                    and seconds > JUMP_AT_S + 0.2:
                jump_at = hop_at(seconds, remaining, goal.hop_lead)
            if unstuck:
                jump_at = JUMP_AT_S
            # a step down the slope towards an EDGE_HOPS point: the single hop at JUMP_AT_S
            edge = (aim is None and stuck is None and self.allow_jump and goal.edge_hop_u > 0
                    and remaining <= goal.edge_hop_u and self._edge_hops.get(index, 0) < goal.edge_hop_steps)
            if edge:
                seconds = max(UNSTUCK_MIN_S, seconds)
                jump_at = JUMP_AT_S
            if stuck is not None and stuck[0] == "jump":  # the jump in place (STUCK_JUMP_MAGNITUDE)
                jump_at = JUMP_AT_S
            if not self._gestured:  # the fix that authorises the first gesture, whichever frame it came from
                self._check_start(obs, fix, goals[0], start_radius)
            # The deadline bounds the step itself: it ends DEADLINE_MARGIN_S before it, or is not made.
            self._check_deadline(obs)
            seconds = min(seconds, self.deadline - self.clock() - DEADLINE_MARGIN_S)
            if seconds < MIN_STEP_S:
                self._fail("timeout", "移动超时（剩下的时间不够走一步），没有到达目标位置，已停止", obs)
            if jump_at is not None and not ((unstuck or edge or stuck is not None
                                             or expected_distance(seconds) >= remaining - goal.radius)
                                            and seconds > JUMP_AT_S + 0.2):
                jump_at = None  # the shortened step no longer reaches the jump point (or fits the hop)
                unstuck = edge = False
            if jump_at is not None and jump_at > JUMP_AT_S:  # a hop lead's time, within a step shortened since
                jump_at = round(max(JUMP_AT_S, min(jump_at, seconds - HOP_TAIL_S)), 3)
            age = self.clock() - obs.at
            if age > MAX_DECISION_AGE_S:
                stale = self._stale(stale, age, obs)
                obs, fix = self._refix(self._look(), fix)
                continue
            if jump_at is not None and pips_only(obs):  # a recognised wait: nothing sent, captured again
                pip_waits += 1
                if pip_waits > PIP_RECAPTURES:
                    self._fail("screen", PIP_STOP, obs,
                               details={"fragments": [list(extent) for extent, _text in obs.fragments]})
                self._detail(f"the item button's pips read as text next to the jump key: captured again ({pip_waits})")
                self._pause(POLL_S, obs)
                obs, fix = self._refix(self._look(), fix)
                continue
            pip_waits = 0
            self._check_controls(obs, jump=jump_at is not None or stuck is not None)
            if self._step_heading(obs, fix) != own:  # the yaw read is still this frame's own reading
                self._fail("lost", "这一步要用的镜头朝向不是从当前这张图读出的，已停止", obs)
            self._check_stop()
            record = {"step": len(self.steps), "goal": index, "screen": obs.kind, "fix": fix.log(),
                      "remaining": round(remaining, 2), "bearing": round(world, 1), "heading": round(heading, 1),
                      "angle": round(angle, 1), "seconds": round(seconds, 3), "jump_at": jump_at,
                      "expected": round(expected_distance(seconds), 2), "decision_age": round(age, 3),
                      "turn": self._turn(world), "reach": joystick_reach(angle), "confirmed": False,
                      "recaptures": list(self._recaptures),
                      "old": obs.shadow}
            if aim is not None:
                record["aim"] = aim[0]
            if stuck is not None and stuck[0] == "jump":
                record["magnitude"] = STUCK_JUMP_MAGNITUDE
            if heading != own:
                record["read"] = round(own, 1)  # the weak reading the carried yaw stood in for
            if unstuck:
                record["unstuck"] = self._unstuck.get(index, 0) + 1
                self._detail(f"unstuck jump {record['unstuck']} of {UNSTUCK_JUMPS} towards point {index} "
                             f"after {blocked} blocked steps")
            if edge:
                record["edge_hop"] = self._edge_hops.get(index, 0) + 1
                self._detail(f"edge hop {record['edge_hop']} of {goal.edge_hop_steps} towards point {index} "
                             f"({remaining:.2f} u away)")
            if obs.world:
                record["world"] = [list(row) for row in obs.world]  # world text, logged and ignored
            if obs.glyph:
                record["glyph"] = obs.glyph
            self._recaptures = []
            if obs.prompts:
                record["prompts"] = [list(extent) for extent in obs.prompts]
            steer = self._steerable(goals, index, remaining, aim, jump_at, unstuck, edge, stuck, floating)
            try:  # the frame's expiry travels to the last check before contact-down (Runtime._dispatch_touch)
                pushed = None
                if steer is not None:  # dev only (STEER_MIN_U): None back = nothing sent, the walker's own step
                    hold = min(STEER_MAX_S, self.deadline - self.clock() - DEADLINE_MARGIN_S)
                    pushed = steer(obs.frame, here, (goal.x, goal.y), goal.radius, angle, hold,
                                   self._not_after(obs, hold)) if hold >= MIN_STEP_S else None
                if pushed is None:
                    extra = {"magnitude": STUCK_JUMP_MAGNITUDE} if stuck is not None and stuck[0] == "jump" else {}
                    sent = self.io.step(obs.frame, angle, seconds, jump_at, not_after=self._not_after(obs, seconds),
                                        **extra)
                else:
                    sent = pushed["sent"]
                    seconds = pushed["held_s"] if pushed["held_s"] is not None else hold  # the push's own hold
                    record.update(seconds=round(seconds, 3), expected=round(expected_distance(seconds), 2),
                                  steered={key: pushed[key] for key in ("reason", "held_s", "final", "clean",
                                                                         "ticks", "rate")})
                    if pushed["reason"] not in STEER_KEEP_REASONS:  # the rest of the way: the step walker's
                        self._unsteered.add(index)
            except DecisionExpired:
                stale = self._stale(stale, self.clock() - obs.at, obs)
                obs, fix = self._refix(self._look(), fix)
                continue
            stale = 0
            self._lift_at = self.clock()
            self._push_yaw = (self._lift_at, heading, turn_angle(angle, 270.0) <= WEAK_PUSH_DEG
                              and (heading != own or not _weak(fix)))
            self._anchor, self._gestured = None, True
            self._end_step = index == len(goals) - 1 and expected_distance(seconds) >= remaining - goal.radius
            record["confirmed"] = bool(sent)
            self.steps.append(record)
            self._pending.append(("step", record, obs.frame))
            self._flush()
            if not sent:
                raise Halt(WalkResult("stopped", STOPPED))
            if edge:
                self._edge_hops[index] = self._edge_hops.get(index, 0) + 1
            self._check_stop()
            origin = here
            carry, self._carry = self._carry, 0.0
            self._last_step = (origin, seconds, world, None, carry)
            obs, fix = self._track(self._look(), origin, seconds, world, carry=carry)
            if pushed is not None and not self._settled(obs):  # a steered lift: judged on a settled frame (STEER_MIN_U)
                obs, fix = self._settle(obs, fix)
            moved = _distance(origin, (fix.x, fix.y))
            self._pending.append(("moved", {"step": record["step"], "moved": round(moved, 2), "after": fix.log(),
                                            "settled": self._settled(obs)}, None))
            record.update(moved=round(moved, 2), after=fix.log())
            left = _distance((fix.x, fix.y), (goal.x, goal.y))  # to the point after the step
            threshold = max(STALL_MIN_U, STALL_FRACTION * expected_distance(seconds))
            if stuck is not None:  # a step of the way out: judged on a settled frame, not counted as an approach
                obs, fix, moved = self._judged(obs, fix, origin, record, moved)
                self._stuck_after(index, stuck, moved, origin, obs, fix)
                stalls, previous, self._carry = 0, origin, 0.0
                continue
            if floating and aim is not None and index not in self._stuck:
                # at or below the STALL threshold (under one pixel): did not move; above the jitter: moved; between:
                # the reading cannot tell, the count stays (MINIMAP_JITTER_U)
                before = self._float_stalls.get(index, 0)
                count = before + 1 if moved < threshold else 0 if moved > stuck_threshold(seconds) else before
                self._float_stalls[index] = count
                if count >= STUCK_STALLS and moved < threshold:
                    obs, fix, moved = self._judged(obs, fix, origin, record, moved)
                    if moved < threshold:
                        self._stuck_begin(index, goals, obs, fix)
                        stalls, previous, self._carry = 0, origin, 0.0
                        since_best += 1
                        continue
                    self._float_stalls[index] = 0
            if unstuck:  # upstream: one blocked step still counted when the jump step barely moved
                self._unstuck[index] = self._unstuck.get(index, 0) + 1
                blocked = 1 if moved < UNSTUCK_MOVED_U else 0
                stalls = 0
            else:
                if moved < BLOCKED_U_S * seconds and left > remaining - GOAL_PROGRESS_U \
                        and left > goal.radius + BLOCKED_MARGIN_U:
                    blocked += 1
                stalls = stalls + 1 if moved < max(STALL_MIN_U, STALL_FRACTION * expected_distance(seconds)) else 0
            since_best += 1
            if stalls and near_pass(goal, left, last=index == len(goals) - 1):
                # stalled just outside a plain intermediate point (NEAR_PASS_U): passed; the next point is walked to
                self._detail(f"passed point {index}: the step stalled {left:.2f} u from it (radius {goal.radius:g})")
                self._carry = 0.0 if self._settled(obs) else max(0.0, PLAUSIBLE_FACTOR * expected_distance(seconds)
                                                                 - moved)
                index, best, since_best, stalls, previous = index + 1, math.inf, 0, 0, origin
                continue
            if stalls >= STALL_STEPS:
                if not self._settled(obs):  # judge "blocked" on a settled frame only
                    obs, fix = self._settle(obs, fix)
                    moved = _distance(origin, (fix.x, fix.y))
                    self._pending.append(("moved", {"step": record["step"], "moved": round(moved, 2),
                                                    "after": fix.log(), "settled": True}, None))
                    record.update(moved=round(moved, 2), after=fix.log())
                if moved < max(STALL_MIN_U, STALL_FRACTION * expected_distance(seconds)):
                    self._fail("blocked", f"连续 {STALL_STEPS} 步几乎没有移动（可能被挡住了），已停止", obs)
                stalls = 0
            # what this step may still show on the next fix (unsettled frames only; the stall path settles first)
            self._carry = 0.0 if self._settled(obs) else max(0.0, PLAUSIBLE_FACTOR * expected_distance(seconds) - moved)
            previous = origin

    def _float(self, index, goal, obs, fix, here, remaining, heading, start_radius, first):
        """One float step towards float point ``index`` decided on ``obs`` (a settled fix, its yaw ``heading``): the
        hold from the model for ``remaining`` (a segment that does not fit stops with its numbers, nothing sent), the
        normal step's checks plus the jump key's clearance and its own template, ONE float gesture; then the landing
        (Walker._look with ``landing``), a fix and the displacement against the model. Returns ``(obs, fix)`` after a
        plausible landing, None when the decision aged out (nothing sent); otherwise the walk stops."""
        from android import walk_hud
        hold, magnitude, predicted, why = float_push(remaining, goal.radius, longest_hold(goal))
        if why:
            self._fail("refused", f"第 {index} 个点是漂浮点：{why}，没有起跳，已停止", obs,
                       details={"fix": fix.log(), "remaining": round(remaining, 2)})
        world = bearing(goal.x - fix.x, goal.y - fix.y)
        angle = screen_angle(world, heading)
        if hold > FLOAT_ANY_DIRECTION_HOLD_S and camera_off(world, heading) > FLOAT_CONE_DEG:
            self._fail("refused", f"第 {index} 个点是漂浮点：要按住 {hold:.2f} 秒，超过 {FLOAT_ANY_DIRECTION_HOLD_S} 秒的漂浮只朝屏幕"
                                  f"正上方（{FLOAT_CONE_DEG:.0f} 度以内）飞，这张图上偏了 {camera_off(world, heading):.0f} 度，"
                                  "没有起跳，已停止", obs, details={"fix": fix.log(), "remaining": round(remaining, 2)})
        if not self._gestured:
            self._check_start(obs, fix, first, start_radius)
        self._check_deadline(obs)
        if self.deadline - self.clock() < hold + FLOAT_LAND_WAIT_S + DEADLINE_MARGIN_S:
            self._fail("timeout", "移动超时（剩下的时间不够一次漂浮跳和落地），没有起跳，已停止", obs)
        age = self.clock() - obs.at
        if age > MAX_DECISION_AGE_S:
            return None
        obs, pip_box, pip_out = pips_mask(obs)  # risk 543: the item key's own pips and marks, by their pixels
        if pip_out:
            self._detail(f"the item key's pips recognised, box {list(pip_box)}: left out "
                         f"{[[list(extent), text] for extent, text in pip_out]}")
        if pips_only(obs):  # the item button's pips alone next to the jump key: the caller's recognised wait
            return PIPS_WAIT
        self._check_controls(obs, jump=True)
        if "jump" in walk_hud.missing(obs.frame):  # the jump key's own template, positively, on the deciding frame
            self._fail("screen", "跳跃键没有完整露出，没有起跳，已停止所有输入", obs)
        if self._step_heading(obs, fix) != heading:
            self._fail("lost", "这一步要用的镜头朝向不是从当前这张图读出的，已停止", obs)
        self._check_stop()
        record = {"step": len(self.steps), "goal": index, "screen": obs.kind, "fix": fix.log(), "float": True,
                  "remaining": round(remaining, 2), "bearing": round(world, 1), "heading": round(heading, 1),
                  "angle": round(angle, 1), "seconds": hold, "magnitude": magnitude, "presses": FLOAT_PRESS_COUNT,
                  "expected": round(predicted, 2), "decision_age": round(age, 3), "turn": self._turn(world),
                  "reach": joystick_reach(angle) if magnitude == 1.0 else 1.0,
                  "confirmed": False,
                  "recaptures": list(self._recaptures), "old": obs.shadow}
        if pip_out:
            record["pips_masked"] = {"box": list(pip_box), "left_out": [[list(extent), text] for extent, text in pip_out]}
        self._recaptures = []
        try:
            sent = self.io.float_step(obs.frame, angle, hold, not_after=self._not_after(obs, hold), magnitude=magnitude)
        except DecisionExpired:
            return None
        except GestureMistimed as error:  # every contact lifted early, confirmed: the character may be in the air
            self._floated.add(index)
            self._lift_at = self.clock()
            self._end_step = False
            self._carry = 0.0  # not a walking step: nothing carried (MATCH_SPREAD_U)
            self._anchor, self._gestured = None, True
            record.update(confirmed=True, mistimed=str(error))
            self.steps.append(record)
            self._pending.append(("step", record, obs.frame))
            self._flush()
            self._fail("stopped", "漂浮跳有一次按键没按准时间（已提前抬起所有触点，设备确认），已停止", obs)
        self._floated.add(index)
        self._lift_at = self.clock()
        self._end_step = False
        self._carry = 0.0  # not a walking step: nothing carried (MATCH_SPREAD_U)
        self._anchor, self._gestured = None, True
        record["confirmed"] = bool(sent)
        self.steps.append(record)
        self._pending.append(("step", record, obs.frame))
        self._flush()
        if not sent:
            raise Halt(WalkResult("stopped", STOPPED))
        self._check_stop()
        self._flight = {"index": index, "takeoff": [round(here[0], 2), round(here[1], 2)], "bearing": round(world, 1),
                        "predicted": round(predicted, 2)}
        obs, fix = self._track(self._look(landing=True), here, hold, world, predicted)
        self._flight = None
        along, side = flight_offsets(here, world, (fix.x, fix.y))
        moved = _distance(here, (fix.x, fix.y))
        air = dict(self._air or {"frames": 0, "last_s": None})
        kind = float_class(air["frames"], along, predicted)
        if kind != "normal":
            self._keep_air(index, kind, hold, round(100.0 * along / predicted, 1), air.get("kept") or ())
        if self._air is not None:
            self._air["kept"] = []
        self.float_classes.append({"point": index, "class": kind, "along_pct": round(100.0 * along / predicted, 1),
                                   "hold": hold, "air_frames": air["frames"], "last_air_s": air["last_s"]})
        record.update(moved=round(moved, 2), along=round(along, 2), side=round(side, 2), after=fix.log(),
                      float_class=kind, air_frames=air["frames"], last_air_s=air["last_s"])
        self._pending.append(("moved", {"step": record["step"], "moved": round(moved, 2), "along": round(along, 2),
                                        "side": round(side, 2), "after": fix.log(), "landed": True,
                                        "float_class": kind, "air_frames": air["frames"],
                                        "last_air_s": air["last_s"]}, None))
        self._last_step = (here, hold, world, predicted)
        tolerance = max(FLOAT_ALONG_MIN_U, FLOAT_ALONG_FRACTION * predicted)
        numbers = {"predicted": round(predicted, 2), "along": round(along, 2), "side": round(side, 2),
                   "hold": hold, "fix": fix.log()}
        if along < predicted - tolerance:
            if self._short_on_ground(index, goal, obs, fix, along, side):
                record["short_ground"] = True
                self._pending.append(("short_landing", {"step": record["step"], "goal": index, **numbers}, None))
                self.io.log(f"第 {index} 个点的漂浮跳{SHORT_GROUND_TEXT}（约 {along:.1f} 单位，按模型应约 {predicted:.1f} 单位），"
                            "按普通步接着走向这个点")
                return obs, fix
            self._fail("blocked", f"漂浮跳只飞了约 {along:.1f} 单位，按模型应约 {predicted:.1f} 单位（可能被挡住或掉下去了），已停止",
                       obs, details=numbers)
        if along > predicted + tolerance:
            self._fail("lost", f"漂浮跳飞了约 {along:.1f} 单位，比模型的约 {predicted:.1f} 单位远得多，已停止", obs,
                       details=numbers)
        if side > FLOAT_SIDE_U:
            self._fail("lost", f"漂浮跳的落点偏离起跳方向约 {side:.1f} 单位（超过 {FLOAT_SIDE_U:.0f} 单位），已停止", obs,
                       details=numbers)
        return obs, fix

    def _short_on_ground(self, index, goal, obs, fix, along, side):
        """A landing short of the model's band (Walker._float) that may be walked on (SHORT_GROUND_MIN_U): a ground
        float (never a water one), a reliable fix whose yaw is not the weak fallback, sideways within FLOAT_SIDE_U,
        at least the point's short_from along the line, the landing frame the standard HUD."""
        if not goal.ground or goal.water:
            return False
        bound = max(SHORT_GROUND_MIN_U, goal.short_from)
        checks = {"reliable": bool(fix.reliable), "yaw": not _weak(fix), "side": side <= FLOAT_SIDE_U,
                  "along": along >= bound, "hud": obs.kind == "hud"}
        if not all(checks.values()):
            self._detail(f"short landing at point {index} not walked on: "
                         + ", ".join(name for name, ok in checks.items() if not ok) + f" (bound {bound:.2f} u)")
        return all(checks.values())

    def _camera_align(self, index, goal, obs, fix, heading, takeoff=None):
        """Before the float to point ``index`` decided on ``obs`` (its own yaw ``heading``): None when the float's
        joystick angle lies within FLOAT_CONE_DEG of straight up (the float may be decided on this frame); otherwise
        one camera drag toward it (see FLOAT_CONE_DEG), then a settled fresh frame and fix returned ``(obs, fix)``
        (also when the decision aged out, nothing sent). After CAMERA_ATTEMPTS drags still outside the cone: stop."""
        world = bearing(goal.x - fix.x, goal.y - fix.y)
        if float_push(_distance((fix.x, fix.y), (goal.x, goal.y)), goal.radius, longest_hold(goal))[3]:
            return None  # the float itself would be refused (_float says why): no drag for it
        off = camera_off(world, heading)
        sent = self._camera.setdefault(index, [])
        if sent:  # the confirmation on this fresh frame, from the minimap's view cone
            self._detail(f"camera: after drag {len(sent)} the yaw reads {heading:.1f}, the float {off:.1f} deg from up")
        weak = _weak(fix)
        if off <= FLOAT_CONE_DEG and not sent and not weak:
            return None
        prev = self._yaws[-2] if len(self._yaws) >= 2 and self._yaws[-1][1] is obs.frame else None
        if weak or prev is None or prev[0] != self._lift_at \
                or abs(signed_turn(prev[2], heading)) > CAMERA_STEADY_DEG:
            # the yaw still turning by itself, not yet read twice since the last gesture, or read from the cone
            # finder's low-prominence fallback (HEADING_WEAK_STRENGTH): no drag and no float on it
            key = (index, self._lift_at)
            waits = self._yaw_waits[key] = self._yaw_waits.get(key, 0) + 1
            nudge = self._weak_nudge(index, takeoff, goal, fix) if weak and waits > WEAK_NUDGE_AFTER else None
            if nudge is not None:
                return nudge
            if waits > CAMERA_STEADY_FRAMES:
                self._fail("refused", CAMERA_TURNING_STOP, obs,
                           details={"fix": fix.log(), "heading": round(heading, 1),
                                    "before": None if prev is None else round(prev[2], 1)})
            self._detail(f"camera: the yaw reads {heading:.1f}" + (" (weak cone reading)" if weak else "")
                         + ("" if prev is None or prev[0] != self._lift_at else f" after {prev[2]:.1f}")
                         + f": no drag before it holds, captured again ({waits})")
            self._pause(POLL_S, obs)
            return self._refix(self._look(), fix)
        if off <= FLOAT_CONE_DEG:  # a drag's confirmation, on a yaw that holds
            return None
        if len(sent) >= CAMERA_ATTEMPTS:
            self._fail("refused", CAMERA_ALIGN_STOP.format(n=len(sent), off=off, cone=FLOAT_CONE_DEG), obs,
                       details={"fix": fix.log(), "heading": round(heading, 1), "bearing": round(world, 1)})
        turn = signed_turn(heading, world)  # the yaw that puts the float straight up is its own bearing
        ratio = camera_ratio(sent[-1][0], sent[-1][1], heading) if sent else None
        plan = camera_plan(turn, abs(ratio), 1 if ratio > 0 else -1) if ratio is not None else camera_plan(turn)
        if plan is None:
            return None
        begin, end, px = plan
        # (no start-radius check here: the float's lead step, _float_lead, always comes first, so the walk's first
        # gesture is never this drag)
        self._check_deadline(obs)
        if self.deadline - self.clock() < CAMERA_DRAG_S + CAMERA_HOLD_S + CAMERA_SETTLE_S + DEADLINE_MARGIN_S:
            self._fail("timeout", "移动超时（剩下的时间不够转一次镜头），没有起跳，已停止", obs)
        age = self.clock() - obs.at
        if age > MAX_DECISION_AGE_S:
            return self._refix(self._look(), fix)
        why = camera_path_clear(obs, begin, end)
        if why:
            self._fail("screen", f"{why}，没有转镜头，已停止所有输入", obs,
                       details={"begin": list(begin), "end": list(end)})
        if self._step_heading(obs, fix) != heading:
            self._fail("lost", "这一步要用的镜头朝向不是从当前这张图读出的，已停止", obs)
        self._check_stop()
        record = {"step": len(self.steps), "goal": index, "screen": obs.kind, "fix": fix.log(), "camera": True,
                  "attempt": len(sent) + 1, "bearing": round(world, 1), "heading": round(heading, 1),
                  "off": round(off, 1), "turn": round(turn, 1), "px": px, "ratio": None if ratio is None else round(ratio, 2),
                  "begin": list(begin), "end": list(end), "seconds": CAMERA_DRAG_S, "hold": CAMERA_HOLD_S,
                  "decision_age": round(age, 3), "confirmed": False, "recaptures": list(self._recaptures),
                  "old": obs.shadow}
        self._recaptures = []
        try:
            done = self.io.camera_drag(obs.frame, begin, end, CAMERA_DRAG_S, end_hold_s=CAMERA_HOLD_S,
                                       not_after=min(obs.at + MAX_DECISION_AGE_S,
                                                     self.deadline - CAMERA_DRAG_S - CAMERA_HOLD_S - LIFT_MARGIN_S))
        except DecisionExpired:
            return self._refix(self._look(), fix)
        sent.append((px, heading))
        self._lift_at = self.clock()
        self._end_step = False
        self._carry = 0.0  # not a walking step: nothing carried (MATCH_SPREAD_U)
        self._anchor, self._gestured = None, True
        record["confirmed"] = bool(done)
        self.steps.append(record)
        self._pending.append(("step", record, obs.frame))
        self._flush()
        if not done:
            raise Halt(WalkResult("stopped", STOPPED))
        self._check_stop()
        self._pause(CAMERA_SETTLE_S - (self.clock() - self._lift_at), obs)
        return self._refix(self._look(), fix)

    def _weak_nudge(self, index, takeoff, goal, fix):
        """The short step off a spot where the yaw reads weak before the float to point ``index`` (WEAK_NUDGES):
        ``("weak", bearing, seconds, yaw)`` with the carried yaw it is steered by, or None (no such step: the last
        gesture was no usable walking step, the nudges are used up, or no take-off point is known)."""
        last = self._push_yaw
        if takeoff is None or last is None or last[0] != self._lift_at or not last[2] \
                or self._nudges.get(index, 0) >= WEAK_NUDGES:
            return None
        here, centre = (fix.x, fix.y), (takeoff.x, takeoff.y)
        seconds = align_seconds()
        reach = expected_distance(seconds)
        world = bearing(goal.x - here[0], goal.y - here[1])
        end = (here[0] + reach * math.sin(math.radians(world)), here[1] - reach * math.cos(math.radians(world)))
        if _distance(end, centre) > takeoff.radius:  # along the line the other way: towards the take-off point
            world = bearing(centre[0] - here[0], centre[1] - here[1])
            seconds = step_seconds(_distance(here, centre))
        if goal.water:  # its end at the upper spread inside the take-off radius, else no nudge (WATER_FLOATS)
            hi = WATER_STEP_HI_U * expected_distance(seconds) / reach
            if _distance((here[0] + hi * math.sin(math.radians(world)), here[1] - hi * math.cos(math.radians(world))),
                         centre) > takeoff.radius:
                return None
        self._nudges[index] = self._nudges.get(index, 0) + 1
        self._detail(f"float: the yaw reads weak here ({fix.heading:.1f}): a short step at {world:.1f} first, steered "
                     f"by the last step's yaw {last[1]:.1f} ({self._nudges[index]} of {WEAK_NUDGES})")
        return "weak", world, seconds, last[1]

    def _steerable(self, goals, index, remaining, aim, jump_at, unstuck, edge, stuck, floating):
        """The io's steered push (STEER_MIN_U) when this step may be one, else None."""
        steer = getattr(self.io, "steer", None)
        if steer is None or aim is not None or jump_at is not None or unstuck or edge or stuck is not None \
                or floating:
            return None
        goal = goals[index]
        if index == len(goals) - 1 or goal.jump or goal.action or goal.edge_hop_u > 0 or remaining < STEER_MIN_U \
                or index in self._unsteered:
            return None
        following = goals[index + 1]
        # a take-off point (the next point is a float), and the waypoint the step walker's approach to a jump, a
        # take-off or an edge hop starts from, are reached as the step walker reaches them (STEER_APPROACH)
        if following.jump or following.edge_hop_u > 0 or (index + 2 < len(goals) and goals[index + 2].jump
                                                           and goals[index + 2].jump_mode == "float"):
            return None
        return steer

    def _turn(self, world):
        """The step's turn against the last gesture's bearing (walk.jsonl "turn"), None after none or a point action."""
        last = self._last_step
        return None if last is None or last[2] is None else round(turn_angle(last[2], world), 1)

    def _float_aim(self, takeoff, goal, here, index=None):
        """None when the float towards ``goal`` may be decided from ``here`` (the settled fix); otherwise the normal
        step to take first, ``(kind, bearing, seconds)`` (logged). "align": towards the float's bearing, when the
        gesture before was no step within FLOAT_TURN_MAX_DEG of it that went FLOAT_LEAD_FRACTION of its expected
        displacement (_float_lead) and the alignment step's predicted end stays inside the arrival radius of
        ``takeoff``, the point before the float point. "takeoff": back into that radius, while ``here`` lies outside it
        (never a float from there) or the alignment step would leave it; the step aims at a point on the float line
        half an alignment step behind the take-off point (at most half its radius), so that the alignment step from
        there ends inside the radius (aiming at the point itself, a character standing past it would go to and fro).
        "advance": along the float line, an alignment step's length, when the float from ``here`` would be at most
        FLOAT_ADVANCE_MAX_U longer than the longest float and the step ends inside the take-off radius (at most
        FLOAT_ADVANCE_STEPS for float point ``index``)."""
        centre = (takeoff.x, takeoff.y)
        seconds = align_seconds()
        reach = expected_distance(seconds)
        # before a float whose miss is water a step counts at its upper spread (WATER_FLOATS); a step that would leave
        # the take-off radius there is ("stop", why) instead
        reach_hi = WATER_STEP_HI_U if goal.water else reach
        line = math.radians(bearing(goal.x - centre[0], goal.y - centre[1]))
        behind_u = min(0.5 * reach, 0.5 * takeoff.radius)
        behind = (centre[0] - behind_u * math.sin(line), centre[1] + behind_u * math.cos(line))
        back = ("takeoff", bearing(behind[0] - here[0], behind[1] - here[1]), step_seconds(_distance(here, behind)))
        if _distance(here, centre) > takeoff.radius:
            if goal.water:
                return "stop", WATER_STEP_STOP
            self._detail(f"float: {_distance(here, centre):.2f} u from the take-off point (radius {takeoff.radius}):"
                         " a step back into it first")
            return back
        world = bearing(goal.x - here[0], goal.y - here[1])
        end = (here[0] + reach_hi * math.sin(math.radians(world)), here[1] - reach_hi * math.cos(math.radians(world)))
        over = _distance(here, (goal.x, goal.y)) - float_distance(longest_hold(goal))
        if 0 < over <= FLOAT_ADVANCE_MAX_U and self._advances.get(index, 0) < FLOAT_ADVANCE_STEPS \
                and _distance(end, centre) <= takeoff.radius:
            self._advances[index] = self._advances.get(index, 0) + 1
            self._detail(f"float: the segment is {over:.2f} u over the longest float: a step along its line first "
                         f"({self._advances[index]} of {FLOAT_ADVANCE_STEPS})")
            return "advance", world, seconds
        why = self._float_lead(here, world)
        if why is None:
            return None
        if _distance(end, centre) > takeoff.radius:
            if goal.water:
                return "stop", WATER_STEP_STOP
            self._detail(f"float: {why}; an alignment step would leave the take-off radius: a step back first")
            return back
        self._detail(f"float: {why}: an alignment step first")
        return "align", world, seconds

    def _judged(self, obs, fix, origin, record, moved):
        """The last step's displacement judged on a settled frame (as the STALL stop judges it)."""
        if self._settled(obs):
            return obs, fix, moved
        obs, fix = self._settle(obs, fix)
        moved = _distance(origin, (fix.x, fix.y))
        self._pending.append(("moved", {"step": record["step"], "moved": round(moved, 2), "after": fix.log(),
                                        "settled": True}, None))
        record.update(moved=round(moved, 2), after=fix.log())
        return obs, fix, moved

    def _arrival_back(self, goals, index):
        """The bearing back along the segment the take-off point goals[index - 1] was reached by (from it towards the
        point before it: goals[index - 2], or arrival_from for a walk that starts at the take-off point), or None."""
        if index < 1:
            return None
        takeoff = goals[index - 1]
        before = goals[index - 2] if index >= 2 else self.arrival_from
        if before is None or _distance((before.x, before.y), (takeoff.x, takeoff.y)) < 0.1:
            return None
        return bearing(before.x - takeoff.x, before.y - takeoff.y)

    def _stuck_begin(self, index, goals, obs, fix):
        """STUCK_STALLS steps of float point ``index``'s own stalled (settled ``obs``): the probe step back queued
        (_stuck_aim; each step of the way out is decided on a frame _look accepted as the HUD, with the joystick and
        the jump key clear: _check_controls); no arrival segment known: the stop."""
        back = self._arrival_back(goals, index)
        details = {"point": index, "fix": fix.log()}
        if back is None:
            self._fail("blocked", f"{STUCK_STOP}（不知道到起跳点的来路，没有往回试探），已停止", obs, details=details)
        self._stuck[index] = ["probe1", back]
        self._detail(f"stuck before float point {index}: {STUCK_STALLS} of its steps did not move; a probe step back "
                     f"along the arrival segment ({back:.1f}) first")

    def _stuck_aim(self, index):
        """The next gesture of the way out for float point ``index``: ("probe", bearing, seconds), ("jump", bearing,
        seconds) or None."""
        state = self._stuck.get(index)
        if state is None or state[0] not in ("probe1", "jump", "probe2"):
            return None
        if state[0] == "jump":
            return "jump", state[1], STUCK_JUMP_S
        return "probe", state[1], align_seconds()

    def _stuck_after(self, index, stuck, moved, origin, obs, fix):
        """The way out after one of its gestures (``moved``: judged on settled ``obs``): moved -> "freed"; a probe
        that did not move -> the jump; the jump -> the second probe; the second probe not moved -> the stop."""
        state = self._stuck[index]
        threshold = stuck_threshold(stuck[2])
        went = moved > threshold
        if stuck[0] == "jump":
            self._detail(f"stuck: the jump in place (stick {STUCK_JUMP_MAGNITUDE:g} towards {stuck[1]:.1f}) moved "
                         f"{moved:.2f} u; the probe step back once more")
            state[0] = "probe2"
            return
        if went:
            self._detail(f"stuck: the probe step back moved {moved:.2f} u: something ahead; decided from here")
            state[0] = "freed"
            return
        if state[0] == "probe1":
            self._detail(f"stuck: the probe step back moved {moved:.2f} u: one jump in place")
            state[0] = "jump"
            return
        state[0] = "stopped"
        self._fail("blocked", f"{STUCK_STOP}（往回试探 2 次、原地跳 1 次都没有移动），已停止", obs,
                   details={"point": index, "fix": fix.log(), "origin": [round(v, 2) for v in origin]})

    def _stuck_turn(self, index, goal, here, aim, obs):
        """After a probe step that moved: the next gesture towards float point ``index`` (``aim``, or the float
        itself) may turn at most STUCK_TURN_MAX_DEG from the probe's bearing, else the stop."""
        state = self._stuck[index]
        world = aim[1] if aim is not None else bearing(goal.x - here[0], goal.y - here[1])
        turn = turn_angle(state[1], world)
        if turn > STUCK_TURN_MAX_DEG:
            state[0] = "stopped"
            self._fail("blocked", f"{STUCK_TURN_STOP}（{turn:.0f} 度，超过 {STUCK_TURN_MAX_DEG:.0f} 度），已停止", obs,
                       details={"point": index, "turn": round(turn, 1), "position": [round(v, 2) for v in here]})
        state[0] = "done"

    def _float_lead(self, here, world):
        """None when the last gesture leads into a float along ``world`` without a turn: a step (or a float) whose
        bearing lies within FLOAT_TURN_MAX_DEG of it and which went at least FLOAT_LEAD_FRACTION of its expected
        displacement along its own bearing, measured from its origin to ``here``; else why not (a log text)."""
        last = self._last_step
        if last is None or last[2] is None:
            return "no step before it"
        origin, seconds, previous, reach = last[:4]
        turn = turn_angle(previous, world)
        if turn > FLOAT_TURN_MAX_DEG:
            return f"the step before turned {turn:.0f} degrees from it"
        expected = reach if reach is not None else expected_distance(seconds)
        along, _side = flight_offsets(origin, previous, here)
        if along < FLOAT_LEAD_FRACTION * expected:
            return f"the step before went {along:.2f} of {expected:.2f} u"
        return None

    def _arrived(self, obs, here):
        self._flush()  # the last writes first: the deadline and the stop are checked after them
        self._check_deadline(obs)
        self._check_stop()
        return WalkResult("arrived", "已到达目标位置。", position=here)

    def _check_start(self, obs, fix, first, start_radius):
        if start_radius is not None and first is not None \
                and _distance((fix.x, fix.y), (first.x, first.y)) > start_radius:
            self._fail("refused", "起点离路线的第一个点太远（超出路线规定的起点范围），没有开始移动", obs,
                       details={"fix": fix.log(), "start_radius": start_radius})

    def _step_heading(self, obs, fix):
        """The camera yaw a step decided on ``obs`` may use: ``fix.heading``, only when the walk's last minimap
        reading was made on ``obs.frame`` and returned this ``fix`` (the deciding frame's own reading, never one
        carried over from an earlier frame); anything else stops with the frame saved. None: no yaw on this frame."""
        frame, last = self._fixed
        if frame is None or frame is not obs.frame or last is not fix:
            self._fail("lost", "这一步要用的镜头朝向不是从当前这张图读出的，已停止", obs)
        return fix.heading

    def _check_controls(self, obs, *, jump=False, bell=None):
        """No interaction prompt and no other text on ``obs`` lies on or next to a control the gesture touches (the
        joystick ring, the jump button when the step jumps, the bell point; contacts_clear): else stop, frame saved,
        nothing sent."""
        if obs.prompts and not all(controls_clear(extent, jump=jump, bell=bell) for extent in obs.prompts):
            self._fail("screen", "交互提示挨着或盖住了移动要用的按键，已停止所有输入", obs,
                       details={"prompts": [list(extent) for extent in obs.prompts]})
        if not contacts_clear(obs, jump=jump, bell=bell):
            self._fail("screen", "移动要用的按键上或旁边有文字（可能是弹窗或按钮），已停止所有输入", obs,
                       details={"fragments": [list(extent) for extent, _text in obs.fragments]})

    def _not_after(self, obs, hold) -> float:
        """The latest contact-down for a gesture of ``hold`` seconds decided on ``obs``: within the frame's age limit
        (from before its capture was requested) and early enough that the hold ends LIFT_MARGIN_S before the
        deadline."""
        return min(obs.at + MAX_DECISION_AGE_S, self.deadline - hold - LIFT_MARGIN_S)

    def _stale(self, stale, age, obs) -> int:
        stale += 1
        self._detail(f"decision {age:.2f} s after its capture: captured again ({stale})")
        if stale >= STALE_DECISIONS:  # nothing sent since: the character stands where this frame's fix put it (546)
            frame, fixed = self._fixed
            decided = fixed if frame is not None and frame is obs.frame else None
            self._fail("screen", "连续几次判断用的时间太长，截图已经不能代表当前画面，已停止", obs, transient="stale",
                       details={"decided_fix": decided.log() if hasattr(decided, "log") else None}, decided=decided)
        return stale

    # -- looking --

    def _check_stop(self):
        if self.io.stopped():
            raise Halt(WalkResult("stopped", STOPPED))

    def _check_deadline(self, obs):
        if self.deadline is not None and self.clock() >= self.deadline:
            self._fail("timeout", "移动超时，没有到达目标位置，已停止", obs)

    def _pause(self, seconds, obs=None):
        """Wait without input, never past the deadline (then the walk times out with ``obs`` saved)."""
        if self.deadline is not None:
            seconds = min(seconds, max(0.0, self.deadline - self.clock()))
        if seconds > 0 and not self.io.pause(seconds):
            raise Halt(WalkResult("stopped", STOPPED))
        self._check_stop()
        if obs is not None:
            self._check_deadline(obs)

    def _first_look(self) -> Observation:
        """The walk's first frame: the open-world HUD and nothing else, with the minimap chevron and the quest tracker
        showing one quest name and its distance, or one name of at least TRACKER_NAME_MIN_CJK characters whose
        distance row is positively empty (Observation.name_only: a quest tracked in another map) on NAME_ONLY_MAPS (星海,
        the map this was observed on; self.map_id, else the reader's); first_frame_rule decides. That
        shape and name are what later frames must keep showing. While an allowed ambient remark is on screen, or the
        tracker's distance is neither read nor shown to be absent, or the HUD is not fully exposed yet (a transition),
        the walk waits (STARTUP_WAIT_S, within the deadline) for such a frame; anything else, or no clean frame in
        time, refuses with nothing sent. While the run has no glyph reference of the quest bar yet, the start reads
        START_FRAMES open-world frames and settles on them (settle_start: at least START_EXACT exact reads, or the
        account's stored glyph); its last frame, judged again with the name read by pixels, is the one decided on."""
        since, blanks, logged, notice_since = self.clock(), 0, False, None
        rt = getattr(self.io, "rt", None)
        burst = []
        while True:
            self._check_stop()
            obs = self.io.observe()
            if obs is None:
                raise Halt(WalkResult("stopped", STOPPED))
            obs = joystick_wait(obs)
            if obs.kind == "blank":
                blanks += 1
                if blanks > BLANK_RETRIES:
                    self._fail("refused", "连续两次没有拿到可用的截图，没有开始移动", obs)
                self._pause(POLL_S, obs)
                continue
            if obs.kind == NOTICE:  # waited through on its own bound; the start's own wait begins again after it
                if notice_since is None:
                    notice_since = obs.at
                    self.io.log(f"开始时有{NOTICE_REASON}，最多等 {NOTICE_WAIT_S:.0f} 秒再走。")
                elif self.clock() - notice_since >= NOTICE_WAIT_S:
                    self._fail("refused", NOTICE_STOP.replace("已停止所有输入", "没有开始移动"), obs,
                               transient="tree_notice")
                since = self.clock()
                self._pause(POLL_S, obs)
                continue

            if self._silent_again(obs):
                continue

            def rule(seen):
                return first_frame_rule(seen, self.reader, self.map_id, linked=linked_bar(rt, self.map_id))
            obs, unconfirmed = start_read(rt, obs)
            if unconfirmed:
                obs = joystick_wait(obs)  # the restored kind answers to the joystick's clearance too (r2)
            judged = unconfirmed or rule(obs)
            if rt is not None and getattr(rt, "android_bar_glyph", None) is None and obs.kind in MOVE_KINDS:
                burst.append((obs, judged))
                if len(burst) < START_FRAMES:
                    self._pause(POLL_S, obs)
                    continue
                expected = start_expected(rt, self.map_id, linked=linked_bar(rt, self.map_id))
                obs, judged = settle_start(rt, burst, rule, expected)
                burst = []
            verdict, reason, shape = judged
            if verdict == "stop":
                self._fail("refused", reason, obs, details={"glyph": obs.glyph} if obs.glyph else None)
            if verdict == "ok":
                self._regions, self._blocks, self._name_only = shape.name, shape.blocks, shape.name_only
                self._lines = shape.lines
                self._bar_distance = self._last_distance = shape.distance
                if shape.distance is not None:
                    self.io.log(f"任务栏追踪的任务是「{shape.name}」，距离 {shape.distance} 米，远于 {QUEST_MIN_DISTANCE_M} 米，"
                                "所以照常移动；每一步都要重新读到这个距离，不到 "
                                f"{QUEST_MIN_DISTANCE_M} 米、读不到或数字跳变就停。")
                if shape.name_only:
                    self.io.log(NAME_ONLY_START.format(name=shape.name))
                return self._moving_on(obs)
            if obs.kind == TRANSITION and not logged:
                logged = True
                self.io.log("开始时大世界的界面还没有完整露出，等一下再走。")
            if self.clock() - since >= STARTUP_WAIT_S:
                self._fail("refused", NO_QUEST_TRACKED if reason == NO_QUEST_TRACKED else
                           "开始时一直没有等到干净的大世界画面（界面没有完整露出，或任务栏没有显示任务名和距离），没有开始移动", obs)
            self._pause(POLL_S, obs)

    def _silent_again(self, obs) -> bool:
        """Risk 545: whether ``obs`` is a silent pass (PASS_SILENT) to be read again on a fresh capture: saved, nothing
        decided or sent, PASS_REREAD_S paused, "silent" in the next step's recaptures, then the caller captures again.
        False for any other frame (a row in progress then ends resolved; a blank capture neither counts nor ends it)
        and for the PASS_SILENT_READS-th silent pass in a row (the caller stops on it as before; recorded
        unresolved)."""
        if obs.kind == "blank":
            return False  # no pass ran on it: neither counted nor ending a row (the blank retries bound it)
        if obs.kind != "other" or obs.reason != PASS_SILENT:
            if self._silent:
                self.silent_passes.append({"step": len(self.steps), "reads": self._silent, "resolved": True})
                self._detail(f"silent passes ended after {self._silent}: the next frame is {obs.kind} "
                             f"({obs.reason or 'no reason'}), judged by its own verdict")
                self._silent = 0
            return False
        self._silent += 1
        if self._silent >= PASS_SILENT_READS:
            self.silent_passes.append({"step": len(self.steps), "reads": self._silent, "resolved": False})
            return False
        self._recaptures.append("silent")  # in the next step's record
        self.io.save("android_move_silent", f"{PASS_SILENT}；第 {self._silent} 次，不在这张图上做决定，重新截一张",
                     obs.frame, {"position": self.position, "steps": len(self.steps), "silent": self._silent})
        self._detail(f"silent pass {self._silent} of {PASS_SILENT_READS}: frame saved, nothing decided, "
                     f"captured again in {PASS_REREAD_S} s")
        self._pause(PASS_REREAD_S, obs)
        return True

    def _silent_details(self) -> dict:
        """The stop's details when it ends a row of silent passes (risk 545)."""
        last = self.silent_passes[-1] if self.silent_passes else None
        return {"silent": last["reads"]} if last and not last["resolved"] and self._silent else {}

    def _moving_on(self, obs):
        if obs.kind == "hud_prompt":
            self._detail(f"interaction prompt on the frame (hud_prompt, {[list(e) for e in obs.prompts]}): moving on, "
                         "nothing tapped")
        return obs

    def _look(self, *, landing: bool = False) -> Observation:
        """A frame a step may be decided on (classify: the HUD positively recognised and exposed, no blocking
        structure, the joystick clear; the quest bar kept: later_frame_rule); a transition is waited through up to
        HUD_WAIT_S from its first frame in a row; any other screen ends the walk on its first frame, saved. A failed
        or blank capture is tried again once; a text-class refusal (the quest bar) is captured again up to
        TEXT_RECAPTURES times. ``landing`` (after a float gesture): the frames in the air are transitions waited
        through up to FLOAT_LAND_WAIT_S from the lift (not HUD_WAIT_S from the first of them), and a frame counts as
        landed only with the jump key's template back (walk_hud), whatever its class says."""
        from android import walk_hud
        transition_since, blanks, retries, distance_missed, notice_since = None, 0, 0, False, None
        wait, stop = (FLOAT_LAND_WAIT_S, FLOAT_LAND_STOP) if landing else (HUD_WAIT_S, HUD_WAIT_STOP)
        pickup_since = other_since = None  # the current run of pickup-notice / other transitions in the row
        landed_by = None
        if landing:
            # One absolute deadline from the float's confirmed lift (the reference of lead 35's measurements: the jump
            # key back at most 3.2 s, on nine saved flights 1.8-3.7 s, after the gesture returned), checked before every
            # capture and on the frame that would count as landed (Codex l36-r1 finding 1): a frame captured after it
            # never authorises the next step, whatever it shows.
            transition_since = other_since = self._lift_at
            self._air = {"frames": 0, "last_s": None, "kept": []}
            landed_by = self._lift_at + FLOAT_LAND_WAIT_S
        while True:
            self._check_stop()
            if landed_by is not None and self.clock() >= landed_by:
                self._fail("screen", stop, None, details={"landing": True},  # no frame of its own to keep
                           transient="landing")
            obs = self.io.observe()
            if obs is None:
                raise Halt(WalkResult("stopped", STOPPED))
            obs = joystick_wait(obs)
            if landing and airborne(obs):  # counted for the flight's class (float_class), nothing decided on it
                self._air["frames"] += 1
                self._air["last_s"] = round(obs.at - self._lift_at, 3)
                if len(self._air["kept"]) < AIR_KEEP_MAX:  # saved when the class is not normal (_keep_air)
                    self._air["kept"].append((self._air["last_s"], obs.frame))
            if landing and obs.kind == TRANSITION and obs.reason == PICKUP_TEXT and obs.at < landed_by \
                    and not walk_hud.missing(obs.frame):
                # landed under pickup notices (12-10 05:35 and 05:47, route 3: every HUD template there, the jump key's
                # included, the joystick clearance failing only for 星光结晶×1 / 星光微尘×1): the landing is recognised;
                # from here the pickup wait applies, nothing is sent, and the fix and the model check run on the first
                # frame a step could be decided on
                landing, landed_by = False, None
                wait, stop = HUD_WAIT_S, HUD_WAIT_STOP
                transition_since = other_since = None
                self._detail("landed under pickup notices: waiting for them, nothing decided")
            if landing and obs.kind in MOVE_KINDS and "jump" in walk_hud.missing(obs.frame):
                obs = replace(obs, kind=TRANSITION, reason=f"{HUD_HIDDEN}（jump）")  # still in the air
            elif landing and obs.kind == "other" and obs.reason == AIRBORNE_UNRECOGNISED:
                obs = replace(obs, kind=TRANSITION, reason=AIRBORNE_UNRECOGNISED)  # still in the air (gliding)
            if self._silent_again(obs):  # risk 545: captured again, nothing decided
                continue
            shape = Shape(self._regions, self._blocks, self._name_only, self._bar_distance, self._lines) \
                if self._regions is not None else None
            verdict, reason = later_frame_rule(obs, self.reader, shape, self._last_distance, distance_recapture=True)
            if verdict == "stop":  # before any exception; what the frame read, for the diagnosis (no OCR text shown)
                read = {"kind": obs.kind, "tracker": list(obs.regions), "name_only": obs.name_only,
                        "first_tracker": shape.name if shape is not None else None,
                        "first_name_only": shape.name_only if shape is not None else None, "glyph": obs.glyph}
                if reason in TEXT_CLASS_LATER and retries < TEXT_RECAPTURES:  # text class: never decided on
                    retries += self._text_recapture(obs, reason, TEXT_CLASS_LATER.index(reason), read)
                    continue
                self._fail("screen", reason, obs, details={**read, "recaptured": retries},
                           transient="text" if reason in TEXT_CLASS_LATER else "")
            # After a re-capture every frame goes by its own verdict below (Codex p7-float-u3-r1 finding 2); the
            # step's fix must still be trustworthy (self._after_misread).
            if self._bar_distance is not None and obs.kind in MOVE_KINDS and obs.quest_distance is None:
                # The far quest bar's distance must be read on the frame of every step: one recapture, then stop.
                if distance_missed:
                    self._fail("screen", "连续两张图都没有读到追踪任务的距离，已停止所有输入", obs)
                distance_missed = True
                self._detail("no quest distance read on a frame a step would be decided on: captured once more")
                self._check_deadline(obs)
                self._pause(POLL_S, obs)
                continue
            if obs.quest_distance is not None and self._bar_distance is not None:
                self._last_distance = obs.quest_distance
            if obs.kind in MOVE_KINDS:
                if landed_by is not None and obs.at >= landed_by:  # captured past the landing wait: never decided on
                    self._fail("screen", stop, obs, details={"landing": True, "late": round(obs.at - landed_by, 3)},
                               transient="landing")
                if transition_since is not None:
                    self._detail("the HUD is exposed again: moving on")
                self._after_misread = retries > 0 or distance_missed
                return self._moving_on(obs)
            if obs.kind == "blank":
                blanks += 1
                if blanks > BLANK_RETRIES:
                    self._fail("screen", "连续两次没有拿到可用的截图，已停止所有输入", obs)
            elif obs.kind == NOTICE:
                if notice_since is None:
                    notice_since = obs.at
                    self._detail(f"{NOTICE_REASON}: waiting up to {NOTICE_WAIT_S:.0f} s, nothing decided")
                elif self.clock() - notice_since >= NOTICE_WAIT_S:
                    self._fail("screen", NOTICE_STOP, obs, transient="tree_notice")
            elif obs.kind == TRANSITION:
                # each run bounded by its own wait (a pickup notice's PICKUP_WAIT_S from its first frame, anything
                # else's from its run's first frame), the whole row by both together (risk 507)
                pickup = not landing and obs.reason == PICKUP_TEXT
                if pickup:
                    pickup_since, other_since = obs.at if pickup_since is None else pickup_since, None
                else:
                    other_since = obs.at if other_since is None else other_since
                if transition_since is None:
                    transition_since = obs.at  # from the first transition frame's capture (Codex u4-r1 finding 7)
                    self._detail(f"transition ({obs.reason}): waiting up to "
                                 f"{PICKUP_WAIT_S if pickup else wait:.0f} s, nothing decided")
                now = self.clock()
                waited = "landing" if landing else "hud_wait"
                if pickup and now - pickup_since >= PICKUP_WAIT_S:
                    self._fail("screen", PICKUP_STOP, obs, details={"reason": obs.reason}, transient="pickup")
                elif not pickup and now - other_since >= wait:
                    self._fail("screen", stop, obs, details={"reason": obs.reason}, transient=waited)
                elif now - transition_since >= wait + (PICKUP_WAIT_S if pickup_since is not None else 0):
                    self._fail("screen", PICKUP_STOP if pickup else stop, obs, details={"reason": obs.reason},
                               transient="pickup" if pickup else waited)
            else:
                self._fail("screen", f"移动时出现了{obs.reason or '认不出的画面'}，已停止所有输入", obs,
                           details={"recaptured": retries, **self._silent_details()} if retries
                           else self._silent_details() or None)
            self._check_deadline(obs)
            self._pause(POLL_S, obs)

    def _keep_air(self, index, kind, hold, along_pct, kept):
        """Log only (the orchestrator 12-10 20:0x): a float whose class is not normal keeps every airborne frame its
        landing loop captured (at most AIR_KEEP_MAX), UID-masked like every saved frame, so an odd flight can be looked
        at; nothing is decided on them."""
        for number, (at_s, frame) in enumerate(kept, 1):
            self.io.save("android_move_float_air", f"漂浮落地类别「{kind}」：空中第 {number} 张图（只记录）", frame,
                         {"point": index, "float_class": kind, "hold": hold, "along_pct": along_pct,
                          "air_index": number, "air_frames": len(kept), "after_lift_s": at_s})

    def _text_recapture(self, obs, reason, kind, read) -> bool:
        """A deciding frame stopped only for a text-class reason (orchestrator 12-06 19:4x): nothing is decided on it;
        it is saved with what it read, counted for the next step's record, and one more frame is captured (the
        caller's loop judges it whole; after TEXT_RECAPTURES of them the next text-class frame stops). Returns 1."""
        names = {0: "tracker", 1: "name_only"}
        self._recaptures.append(names.get(kind, kind))
        saved = self.io.save("android_move_text_recapture", f"{reason}；不在这张图上做决定，重新截一张", obs.frame,
                             {"position": self.position, "steps": len(self.steps), **read})
        self._check_stop()
        if not saved:
            self._fail("screen", f"{reason}，截图也没能保存，已停止所有输入", obs)
        self._detail(f"a text-class reason ({names.get(kind, kind)}): frame saved, captured once more")
        self._check_deadline(obs)
        self._pause(POLL_S, obs)
        return 1

    def _settled(self, obs) -> bool:
        return self._lift_at is None or obs.at - self._lift_at >= SETTLE_S

    def _settle(self, obs, fix):
        """Wait until SETTLE_S after the last lift and fix on a fresh frame."""
        self._check_deadline(obs)
        wait = SETTLE_S - (self.clock() - self._lift_at)
        self._detail(f"settle wait {max(0.0, wait):.2f} s")
        self._pause(wait, obs)
        return self._refix(self._look(), fix)

    def _refix(self, obs, fix):
        """A fix on a new frame without input since the last one (a settle, a retry, a point action): plausible for
        the last step when there was one, and within REFIX_SHIFT_U of the first fix after the last input (the whole
        no-input interval, not only the fix before)."""
        if self._last_step is not None:
            return self._track(obs, *self._last_step)
        return self._track(obs, (fix.x, fix.y), 0.0, None, None)

    # -- fixing --

    def _first_fix(self, obs, hint):
        hint = (float(hint[0]), float(hint[1]))
        if not self.reader.present(obs.frame):
            self._fail("refused", "没有在默认位置认出小地图（界面布局可能改过），没有开始移动", obs)
        fix = self._fix_on(obs, hint, FIRST_FIX_RADIUS)
        if getattr(fix, "ridge", None) is not None:
            self._fail("refused", "起点处的小地图只认得出横向位置、认不出前后位置（例如平直的海岸），不从这里开始移动", obs,
                       details={"hint": list(hint), "fix": fix.log()})
        if not fix.reliable or _distance((fix.x, fix.y), hint) > FIRST_FIX_RADIUS:
            self._fail("refused", "在提示的起点附近认不出小地图上的位置，不从猜测的位置开始移动", obs,
                       details={"hint": list(hint), "fix": fix.log()})
        self._pending.append(("first_fix", {"hint": list(hint), "fix": fix.log()}, obs.frame))
        self._anchor = (fix.x, fix.y)
        rt = getattr(self.io, "rt", None)
        if rt is not None and getattr(self.reader, "map_id", None):  # a trusted hinted fix: the map is known
            from android import far_bar
            far_bar.note_map(rt, self.reader.map_id)
        return self._accept(obs, fix)

    def _good(self, fix, origin, seconds, anchor, reach=None, carry=0.0) -> bool:
        """Trusted, plausible for the last step (a float's: within PLAUSIBLE_FACTOR x its predicted ``reach`` plus the
        slack), and without input since the anchor: within REFIX_SHIFT_U of both the anchor and the preceding accepted
        fix (two false peaks on either side of the anchor cannot add up)."""
        here = (fix.x, fix.y)
        limit = plausible_distance(seconds) + max(0.0, carry + MATCH_SPREAD_U - PLAUSIBLE_SLACK_U) \
            if reach is None else PLAUSIBLE_FACTOR * reach + PLAUSIBLE_SLACK_U
        return fix.reliable and _distance(here, origin) <= limit and (
            anchor is None or (_distance(here, anchor) <= REFIX_SHIFT_U
                               and _distance(here, self.position) <= REFIX_SHIFT_U))

    def _track(self, obs, origin, seconds, world, reach=None, carry=0.0):
        """Fix ``obs`` after a step of ``seconds`` along ``world`` from ``origin``, and within REFIX_SHIFT_U of the
        first fix after the last input (self._anchor; set by the first fix accepted after an input). A frame without
        the minimap's player chevron stops the walk (something covers the HUD: no position retry); a bad fix gets one
        wider retry on a fresh settled frame, then the walk stops. Returns (obs, fix): the frame it used."""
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
        self._require_minimap(obs)
        fix = self._fix_on(obs, predicted, TRACK_SEARCH, (predicted, gate))
        after_misread, self._after_misread = self._after_misread, False
        if self._good(fix, origin, seconds, anchor, reach, carry):
            return self._accept(obs, fix)
        if after_misread:  # the recapture after a misread must pass fully: no second chance for its fix either
            self._end_unconfirmed(obs, fix)
            self._fail("lost", "重新截的图上小地图定位不可信，已停止", obs, details={"fix": fix.log()})
        self._detail(f"bad fix {fix.log()} near {predicted}; one wider retry")
        if self._lift_at is not None:
            self._pause(SETTLE_S - (self.clock() - self._lift_at), obs)
        obs = self._look()
        self._require_minimap(obs)
        fix = self._fix_on(obs, anchor or origin, WIDE_SEARCH, (predicted, gate))
        if self._good(fix, origin, seconds, anchor, reach, carry):
            return self._accept(obs, fix)
        self._end_unconfirmed(obs, fix)
        self._fail("lost", "小地图定位不可信（匹配分数太低或位置跳变），已停止", obs,
                   details={"origin": list(origin), "anchor": list(anchor) if anchor else None,
                            "fix": fix.log() if fix else None})

    def _fix_on(self, obs, hint, radius, prediction=None):
        """The minimap reading of ``obs.frame`` (a ridge reading resolved against ``prediction``, (position, gate):
        _on_ridge); remembered with that frame (Walker._step_heading)."""
        self._fixed = (None, None)
        fix = self.reader.fix(obs.frame, hint, radius)
        if getattr(fix, "ridge", None) is not None:
            fix = self._on_ridge(fix, prediction)
        self._fixed = (obs.frame, fix)
        if getattr(fix, "heading", None) is not None:  # the last two yaws read since a gesture (CAMERA_STEADY_DEG)
            self._yaws = (self._yaws + [(self._lift_at, obs.frame, fix.heading)])[-2:]
        return fix

    def _on_ridge(self, fix, prediction):
        """A reading on a ridge (RIDGE_GATE): resolve_ridge, its refusal logged."""
        fix, why = resolve_ridge(fix, prediction)
        if why is not None:
            self._detail(why)
        return fix

    def _require_minimap(self, obs):
        if not self.reader.present(obs.frame):
            self._fail("screen", "小地图上的位置标记不见了（可能有东西挡住了大世界），已停止所有输入", obs)

    def _accept(self, obs, fix):
        if self.leash is not None and _distance((fix.x, fix.y), self.leash[:2]) > self.leash[2]:
            self._fail("leash", "位置超出了允许的范围，已停止", obs, details={"fix": fix.log()})
        self.position = (fix.x, fix.y)
        if self._anchor is None:
            self._anchor = (fix.x, fix.y)
        return obs, fix

    # -- point actions --

    def _point_action(self, goal, obs, fix):
        if goal.action == "wait":
            seconds = float((goal.params or {}).get("seconds", 0) or 0)
            self._pause(min(max(seconds, 0.0), 10.0), obs)
            return (*self._refix(self._look(), fix), True)
        if goal.action == "bell":
            if not self.allow_bell:
                self._fail("refused", "这一步要按铃，按铃在安卓模拟器上还没有开放，已停止", obs)
            press = float(getattr(self.io, "BELL_S", 4.0))
            if not 0 < press <= BELL_PRESS_MAX_S - HOLD_MARGIN_S:  # the same dispatch margin under the bell's cap
                self._fail("refused", "按铃的时长超出手势上限（没有留出发送余量），已停止", obs)
            if self.deadline - self.clock() < press + DEADLINE_MARGIN_S:  # the whole press must fit
                self._fail("timeout", "移动超时（剩下的时间不够按完铃），已停止", obs)
            if not self._gestured:  # a bell as the first gesture takes the route's start guard too
                self._check_start(obs, fix, *self._start)
            if self.clock() - obs.at > MAX_DECISION_AGE_S:  # the same age rule as a step: decide again
                return (*self._refix(self._look(), fix), False)
            from android import walk_hud  # the 2026-12-07 rule: the bell itself positively present and exposed
            if walk_hud.BELL in walk_hud.missing(obs.frame, bell=True):
                self._fail("screen", "铃铛按钮没有完整露出，没有按铃", obs)
            self._check_controls(obs, bell=getattr(self.io, "BELL_POINT", None))
            self._check_stop()
            try:
                sent = self.io.bell(obs.frame, not_after=self._not_after(obs, press))
            except DecisionExpired:
                return (*self._refix(self._look(), fix), False)
            self._lift_at = self.clock()
            self._end_step = False
            self._carry = 0.0  # not a walking step: nothing carried (MATCH_SPREAD_U)
            self._anchor, self._gestured = None, True
            self._pending.append(("bell", {"fix": fix.log(), "confirmed": bool(sent)}, obs.frame))
            self._flush()
            if not sent:
                raise Halt(WalkResult("stopped", STOPPED))
            self._last_step = ((fix.x, fix.y), 0.0, None, None)
            return (*self._refix(self._look(), fix), True)
        self._detail(f"point action {goal.action!r} not supported on Android; skipped")
        return obs, fix, True

    # -- reporting --

    def _flush(self):
        """Write the queued records (frames included): called right after a lift is confirmed and when the walk ends,
        so no write ever sits between a decision and its gesture. A failing write is logged, never raised."""
        pending, self._pending = self._pending, []
        for kind, record, frame in pending:
            try:
                path = self.io.record(kind, record, frame)
            except Exception as error:  # noqa: BLE001 - the record is diagnostics only
                self._detail(f"record {kind} not written: {type(error).__name__}: {error}")
                continue
            if frame is not None and path is not None:
                record["frame"] = path

    def _detail(self, text):
        self.io.log(text, detail=True)

    def _end_unconfirmed(self, obs, fix):
        """An untrusted fix with no input since the route's final step (the step to the last point whose plan reached
        it): not a stop of the task but the end point not confirmed (the orchestrator 12-10 08:4x). The walk ends with
        END_UNCONFIRMED and no further step; the task reads the card, which decides. Anywhere else: nothing here."""
        if not self._end_step:
            return
        saved = self.io.save(f"android_move_{END_UNCONFIRMED}", END_UNCONFIRMED_TEXT,
                             obs.frame if obs is not None else None,
                             {"position": self.position, "steps": len(self.steps),
                              "fix": fix.log() if fix is not None else None})
        raise Halt(WalkResult(END_UNCONFIRMED, f"{END_UNCONFIRMED_TEXT}，画面已保存。" if saved
                              else f"{END_UNCONFIRMED_TEXT}。", position=self.position, saved=saved))

    def _fail(self, outcome, message, obs, details=None, transient="", decided=None):
        """Stop the walk with ``message``, the frame saved. ``transient``: the TRANSIENT_STOPS class of a stop the
        task may resume after (a wait that ran out; android.route_resume), "" for a final one. ``decided``: a stale
        stop's last decision fix (WalkResult.decided_fix)."""
        if transient and transient not in TRANSIENT_STOPS:
            raise ValueError(transient)
        if transient and self._flight is not None:
            transient = "landing"  # its landing not checked against the model yet: the resume needs the landing band
        flight = self._flight if transient == "landing" else None
        saved = self.io.save(f"android_move_{outcome}", message, obs.frame if obs is not None else None,
                             {"position": self.position, "steps": len(self.steps), **(details or {}),
                              **({"transient": transient} if transient else {})})
        raise Halt(WalkResult(outcome, f"{message}，画面已保存。" if saved else f"{message}。",
                              saved=saved, transient=transient, flight=flight,
                              decided_fix=decided if transient == "stale" else None))


# The stops of a wait that ran out, which the task may resume after (orchestrator 2026-12-10, decision 2;
# android.route_resume): the class and how it is reported to the user. Every other stop is final.
TRANSIENT_STOPS = {
    "pickup": "拾取提示一直没有消失",
    "tree_notice": "星忆晶树的通知一直没有过去",
    "landing": "漂浮之后没有及时认出落地",
    "hud_wait": "大世界的界面一段时间没有完整露出",
    "text": "任务栏连续几张图没有读对",
    "stale": "连续几次判断用时太长",
}


# ---- what may move: the screen classes ----

SCREEN_TEXT = "MaaNikki_Android_ScreenText"  # full-frame OCR (android_move.json)
# OCR rows read below these are ignored. On the 492 saved open-world frames (threshold 0.5): rows with CJK or a glyph
# outside the HUD's regions under 0.6 were single characters; ASCII-only rows outside them all read under 0.8 (the
# jump button as 2A1 at 0.79), real text at 0.9-1.0.
TEXT_SCORE = 0.6
ASCII_SCORE = 0.8
# A tap or continue marker, an arrow: never part of the plain HUD. Checked on the raw OCR text, before anything is
# normalised. (◆ is not one: the quest tracker's marker icon reads as ◆ before its distance, 「◆1048米」.)
OVERLAY_GLYPHS = "▼▽▶▷►▲△◀◁★☆→←↑↓…"


def _cjk(text: str) -> int:
    return sum("一" <= ch <= "鿿" for ch in text)


def _alnum(text: str) -> int:
    return sum(ch.isascii() and ch.isalnum() for ch in text)


def _glyph(text: str) -> bool:
    return any(ch in OVERLAY_GLYPHS for ch in text)


def counts_as_text(text: str) -> bool:
    """A row worth judging: an overlay glyph, two CJK characters, or three CJK and ASCII letters/digits together
    (``Lv. 40``); single characters (口, G, K on icons; 2A, 41 on textures) are icon or texture noise."""
    return _glyph(text) or _cjk(text) >= 2 or _cjk(text) + _alnum(text) >= 3


# The label row's labels and their x centres on the 1280x720 frame: android.actions.HUD_LABEL_ROW, the one place
# the HUD label set is kept (account-specific; extend it there).
LABEL_CENTRES = HUD_LABEL_ROW
LABEL_HALF_CHAR_PX = 9  # half a label character's width: a run spans its labels' centres +- this x their length
LABEL_EDGE_PX = 40  # box edges vs. that span (saved rows: within -33..+30 px)
MIN_LABELS = 7  # labels the full-frame pass must read in place (saved frames: 7-9 of 9, 466 of 492 all 9)


def label_span(text: str, box):
    """``(i, j)``: the indices into LABEL_CENTRES of the first and last label when ``text`` is exactly a contiguous
    run of the fixed labels (spaces aside) whose box lies where those labels are; None otherwise."""
    row = re.sub(r"\s", "", text)
    for i in range(len(LABEL_CENTRES)):
        for j in range(i, len(LABEL_CENTRES)):
            if "".join(label for label, _x in LABEL_CENTRES[i:j + 1]) == row:
                first, last = LABEL_CENTRES[i], LABEL_CENTRES[j]
                lo, hi = first[1] - len(first[0]) * LABEL_HALF_CHAR_PX, last[1] + len(last[0]) * LABEL_HALF_CHAR_PX
                if abs(box[0] - lo) <= LABEL_EDGE_PX and abs(box[0] + box[2] - hi) <= LABEL_EDGE_PX:
                    return i, j
    return None


# The other HUD text regions' exact observed forms (every form read there on the saved frames, threshold 0.5):
# 心誓5 / 心誓5×1 and its hearts (❤ ♡ や ゃ ～, or 3s with an occasional 0 or 8: 33333×1, 心誓530333, 38333);
# the UID by its shape, for any account (android.account.UID_PREFIX: 「UID 」, 「UID-」, misread 「LID」 or 「D」,
# then its digits, also cut short to as few as 3: the walker only judges the layout here, while the account reader
# needs all UID_DIGITS), accepted only in the left-anchored UID slot (android.account.in_slot) and only once
# (account review round 2, finding 7: another UID-shaped block in the corner is foreign text, Rows.foreign_uid), and
# the ping (46ms, 46m, 45mm: PING_FORM, accepted only at PING_PLACE).
HEARTS_FORM = re.compile(r"(?:心?誓5?)?[308❤♡やゃ～]*(?:[×x]1?)?")
UID_FORM = re.compile(rf"{UID_PREFIX}\d{{3,{UID_DIGITS[1]}}}")
TRACKER_DISTANCE_FORM = re.compile(r"◆?\d{1,5}米?")  # 1049米, ◆1048米, 1046 (without 米)


def tracker_name(text: str) -> str:
    """A quest name row as compared between frames: its CJK characters and letters/digits (the leading · and spaces
    dropped), with OCR's one observed flip 呜 → 鸣."""
    return "".join(ch for ch in text if _cjk(ch) or (ch.isascii() and ch.isalnum())).replace("呜", "鸣")


TRACKER_DISTANCE = "#"  # how a distance row appears in Verdict.regions

# The quest bar's own structure (quest_bar), positively recognised: one name line, or a name wrapped onto a second line,
# at the bar's place, and right under the last name line one distance line in the bar's format (digits then 米). Seen
# on game 3.0.1 (12-05, account 2, 「·前往银岸沙滩了解大喵的神秘」 over 「计划」 over 「8791米」..「8943米」, 49 frames):
# first line x0 132-142, y0 228-234, right edge 373-376 (the bar's wrap width); second line x0 130-142, y0 250-251, its
# top 1-4 px above the first line's bottom; distance x0 128-140, its top 0-1 px above the last name line's bottom. On
# 2.11 (one line): name x0 ~140, y0 ~231; distance x0 129-146, its top ~1 px below the name's bottom.
BAR_NAME_X0 = (120, 152)
# A one-row name-only bar's left edge (name_only_tracker): the name's OCR box starts later on a bright, busy
# background (12-06 17:56 by 无界枢纽 in daylight: 153 on the walk's second frame, where the walk had started on
# 144-146; 129 with the bar's icon read in). Wider than BAR_NAME_X0 for this evidence only; the far bar's
# structure (quest_bar, whose name skips the deny list) keeps BAR_NAME_X0.
NAME_ONLY_X0 = (120, 158)
BAR_NAME_Y0 = (222, 242)
BAR_WRAP_RIGHT = (360, 392)  # a wrapped name's first line ends within this (seen 373-376)
BAR_WRAP_X0 = 14  # the second line's left edge within this of the first's
BAR_LINE_GAP = (-8, 6)  # a line's top minus the line above's bottom (seen: wrap -4..-1, distance -1..+1)
BAR_DISTANCE_X0 = (-18, 14)  # the distance line's left edge minus the first name line's (seen -14..+6)
BAR_DISTANCE_FORM = re.compile(r"◆?(\d{1,5})米")
BAR_DISTANCE_RIGHT_MAX = 260  # the distance line's right edge (seen 208-226)
# Every line's height (name lines seen 19-27, distance lines 18-25 over the saved frames' recognised bars; lead 21's
# pass, 2026-12-05): with the left edge, the top, the right edges and the line gaps above, each line is bounded on
# all four sides.
BAR_LINE_H = (14, 32)
# Move review round 1, item 1 (text in the tracker region that is no quest name stops) is narrowed deliberately, and
# only here (the fourth and final form, orchestrator 2026-12-05 21:45; it replaces the 「前往」-only exception): the
# name of a quest bar recognised by its own structure exactly as fitted (quest_bar: the name line or lines at the
# bar's place, directly under them the distance line in the bar's format, every line bounded on all four sides by
# BAR_LINE_H and the places above, and no other OCR row at any score over the bar's box) whose distance is at least
# QUEST_MIN_DISTANCE_M is quest text, not prompt text: its words are not judged at all (tracker_name_denied). NARRATION_DENY
# holds single characters (找, 去, 请), so most quest names hold one; the guard exists for narration or an instruction
# appearing where the bar is, and such text breaks the structure. The guard's purpose, never walking into a quest's
# trigger, is kept by the distance: for a name with such a word it is read on the deciding frame of every step, never
# under QUEST_MIN_DISTANCE_M, and never changing by more than a step explains (QUEST_DISTANCE_STEP_M; bar_ledger). A
# nearer bar, a bar not of this structure, text at the bar's place outside a recognised bar and anything outside the
# bar are judged by the words as before.
QUEST_MIN_DISTANCE_M = 200
# The most the distance may change between two readings of one run: at most one step lies between them, so the
# walker's own bound for a step's displacement (plausible_distance(MAX_STEP_S), ~11.1 u) at the top of the measured
# metres-per-unit band (12-05, 22 settled fixes over 7 u: 0.68 m/u, 0.48-0.93 across the 1 m rounding), plus that
# rounding: 13 m (25 m until the measurement). The largest change between two readings on the device was 3 m.
QUEST_DISTANCE_STEP_M = 13


# The HUD's own text regions (box centres; x0, y0, x1, y1), from full-frame OCR over the saved open-world frames, each
# with what it may show there; text anywhere else (the icon badges' corner included: nothing was ever read there) is
# judged as overlay text.
HUD_REGIONS = (
    ("labels", (540, 0, 1280, 100)),
    ("tracker", (0, 180, 340, 300)),
    ("hearts", (420, 630, 780, 720)),
    ("uid", (0, 660, 260, 720)),
)
TRACKER_AREA = dict(HUD_REGIONS)["tracker"]
# Ambient narration on the saved frames (「暖暖」 over 「起风了——大喵小心，别被吹跑啦。」, m2-goto1; 「大喵」 over
# 「暖暖，星之铃似乎在闪烁呢！摇动它试试吧？」, phase0/hud-1280x720.png): a known companion's label centred around
# (638, 521) and one line centred around y 570, split by OCR at most into adjacent pieces.
AMBIENT_SPEAKERS = frozenset({"暖暖", "大喵"})
SUBTITLE_BAND = (240, 495, 1040, 600)
LINE_Y = (545, 600)
LABEL_ZONE = (540, 495, 740, 548)
LINE_MERGE_PX = 10
LINE_GAP_PX = 24  # pieces of one line touch or overlap (the saved split: -8 px); choices stand apart
LINE_MAX_CHARS = 26
# A line with any of these is no ambient remark: a tap prompt, dialogue, a quest, an interaction, a reward, combat,
# or an instruction to go somewhere or do something.
NARRATION_DENY = ("点击", "点按", "继续", "跳过", "任务", "对话", "选择", "前往", "交互", "领取", "战斗", "开始", "完成",
                  "获得", "奖励", "解锁", "挑战", "拾取", "查看", "采集", "确认", "取消", "按住", "长按", "滑动",
                  "触摸", "提交", "传送", "进入", "打开", "失败", "胜利", "击败", "教程", "提示", "去", "找", "跟上",
                  "跟着", "过来", "快来", "帮我", "帮忙", "请", "交谈")


MOVE_KINDS = ("hud", "hud_prompt")  # the classes a step may be decided on

# A world label (a deliberate exception to "text outside the HUD stops", orchestrator 2026-12-06 00:45, fitted on that
# night's frames only): game 3.0 draws a small 「点亮」 over something in the scene on 星海, what it labels not
# established (by 无界枢纽 at (585,271) 31x16 px, read on some frames only; by 星梦群屿·主岛 at (957,209) 29x17 px,
# steady). Exactly that text, one block of at most WORLD_LABEL_MAX px, outside the HUD regions and the prompt column:
# never tapped, it may appear, vanish and move; a gesture or tap whose control lies within the clearance of it does
# not go out (contacts_clear, android.teleport.prompt_clear); two of them, or one with any other text beyond the HUD
# but one ambient remark (classify: that pauses as the remark alone does), stop.
WORLD_LABEL = "点亮"
# Its readings taken as the label: the text and the OCR misreading seen on the device (12-06 18:33 by the 星忆晶树:
# 「直亮」 [941,135,27,14] on one capture of three, 「点亮」 or nothing on the others); same size and place rules.
WORLD_LABEL_READINGS = (WORLD_LABEL, "直亮")
WORLD_LABEL_MAX = (40, 24)  # w, h
# Up to this many world labels on one frame (orchestrator 12-06 18:4x, A: around 无界枢纽 and the 星忆晶树 several
# crystal figures carry one each); every one within the size rule and kept for the contact clearances; more stops.
WORLD_LABELS_MAX = 3


# A pickup notice (12-06 00:56, walking the 星忆晶树 approach: 「星光结晶×1」 [66,508,99,22] at the bottom left, the
# joystick's clearance reaching it): an item's name and its count, in its place, up to PICKUP_MAX rows (stacked). It
# fades by itself; walking pauses while it shows (classify calls such a frame "narration": no gesture goes out with
# text near the joystick), never taps it, and goes on when it is gone; with anything else beyond the HUD but one
# ambient remark or one world label, the frame stops.
# 12-10 05:25 (route 3): three stacked rows at y 508, 543 and 577, the third's bottom at 603 (risk 507)
PICKUP_ZONE = (20, 380, 380, 610)  # x0, y0, x1, y1: the notice row inside entirely
PICKUP_FORM = re.compile(r"[\u4e00-\u9fff·]{2,10}[×xX]\d{1,3}")
PICKUP_MAX = 3
PICKUP_NAME = re.compile(r"[\u4e00-\u9fff·]{2,10}")
PICKUP_COLUMN_PX = 4
PICKUP_PITCH_PX = 34.5  # 12-10: stacked rows at y 508, 543, 577
# Two more rows of the pickup stack (walking lead 54, route 3's frames of 12-10; orchestrator 12-10, decision 2), each
# only at a stack slot (its left edge PICKUP_LEFT, its top within PICKUP_SLOT_PX of PICKUP_SLOTS_Y):
# - the count-change notice 「[icon] 28 → 3」 (05:44:42, read '283' [64,506,78,23], its arrow read as an overlay glyph on
#   the device, which stopped the walk as a tap marker; 05:49 「26 → 1」 read '26' [69,509,24,17]): digits with at most
#   one arrow between two digit groups (COUNT_CHANGE_FORM), COUNT_CHANGE_H high, its right edge at most
#   COUNT_CHANGE_RIGHT; a glyph anywhere else, next to CJK or alone is no such row;
# - the day's cap notice 「今日星光微尘已达上限：100」 (05:49:15, [69,546,208,19], beside a 星光微尘×1 row over the faded
#   HUD): CAP_FORM, its right edge at most CAP_RIGHT.
PICKUP_SLOTS_Y = (508.0, 542.5, 577.0)
PICKUP_SLOT_PX = 4
PICKUP_LEFT = (62, 72)
COUNT_CHANGE_FORM = re.compile(r"\d{1,4}(?:[→►▶>]\d{1,4})?")
COUNT_CHANGE_H = (15, 26)
COUNT_CHANGE_RIGHT = 170
CAP_FORM = re.compile(r"今日[\u4e00-\u9fff]{2,6}已达上限[:：]\d{1,4}")
CAP_RIGHT = 290


def _stack_slot(box, right) -> bool:
    x, y, w, _h = box
    return PICKUP_LEFT[0] <= x <= PICKUP_LEFT[1] and x + w <= right \
        and any(abs(y - slot) <= PICKUP_SLOT_PX for slot in PICKUP_SLOTS_Y)


def pickup_notice(squashed: str, box) -> bool:
    """A row of the pickup stack in the lower left: an item's name and count in PICKUP_ZONE, or at a stack slot the
    count-change notice or the day's cap notice (see PICKUP_SLOTS_Y)."""
    x, y, w, h = box
    if PICKUP_FORM.fullmatch(squashed) and PICKUP_ZONE[0] <= x and PICKUP_ZONE[1] <= y \
            and x + w <= PICKUP_ZONE[2] and y + h <= PICKUP_ZONE[3]:
        return True
    if COUNT_CHANGE_FORM.fullmatch(squashed) and COUNT_CHANGE_H[0] <= h <= COUNT_CHANGE_H[1]:
        return _stack_slot(box, COUNT_CHANGE_RIGHT)
    return bool(CAP_FORM.fullmatch(squashed)) and _stack_slot(box, CAP_RIGHT)


def world_label(squashed: str, box) -> bool:
    return squashed in WORLD_LABEL_READINGS and box[2] <= WORLD_LABEL_MAX[0] and box[3] <= WORLD_LABEL_MAX[1]

# ---- the interaction-prompt column ----
# The game's interaction prompt (查看, 拾取; an NPC's name and other labels appear in the same place) on the 11 saved
# frames that show one (phase-e-measure m2-rl10 t00-b-hud, t00-b, t01-a, t04-b-hud, t04-b, t05-a; m2-rl10b t14-b-hud,
# t14-b; m4-jump4 t00-b-hud, t00-b; phase-e-walk2's stop frame on_error/...-3bdb0f67.jpg) is always one row at the
# same place: a thin gold line on row 323-324 from x 747-748 to x 995-1023 (one warm run with gaps of up to 6 px
# bridged; it fades out to the right), a white hexagon icon under it (bright low-saturation blob, box x 767-768,
# y 337-338, 23-24 x 19-20 px, 322-343 px, fill 0.70-0.78) and the label right of the icon (full-frame OCR box x0
# 790-794, y0 326-329, height 31-35, right edge 849-852). The column is judged like the HUD's other fixed text
# regions, by position and shape only, never by its words. Every count below has margin around those measurements;
# anything else in the column stops. Over the 630 saved 1280x720 frames (.build/android, without the walk runs) the
# icon and the line are found together on exactly the 10 prompt frames; the line alone on 6 others (sandy paving and
# settings pages), the icon alone on none. OCR's box for the label is stable on the full device frames but depends on
# the surroundings: with the same prompt pasted into other frames (the test composites) the detector also boxed the
# icon and the bar with it (x0 737-793, y0 308-329, height 31-74, right edge up to 984). So the block is judged by
# where it lies (inside the prompt's row, starting no later than the label, centred on the row), the shape by the
# icon and the line on the pixels.
PROMPT_COLUMN = (735, 305, 1030, 385)  # x0, y0, x1, y1: the prompt's row; an OCR row centred here must lie inside it
PROMPT_TEXT_X0_MAX = 800  # the block starts no later than the label (saved: 790-794; with the icon boxed: 737-764)
PROMPT_TEXT_CY = (335, 355)  # its centre y (saved: 343.5-344.5; composites 340-348)
PROMPT_ICON_AREA = (752, 326, 793, 366)  # where the icon is looked for (x0, y0, x1, y1)
PROMPT_ICON_X0, PROMPT_ICON_Y0 = (763, 773), (333, 343)
PROMPT_ICON_W, PROMPT_ICON_H = (22, 25), (18, 21)  # saved: 23-24 x 19-20
PROMPT_ICON_SOLIDITY = 0.92  # contour area / its convex hull's (saved hexagons 0.951-0.971; an L or a ring far less)
PROMPT_ICON_VERTICES = (5, 7)  # corners of its contour simplified to 4 % of its perimeter (saved: 6 on all 11)
PROMPT_ICON_PIXELS = (260, 400)
PROMPT_ICON_FILL = (0.6, 0.9)  # pixels / box area (a hexagon is ~0.75)
PROMPT_LINE_ROWS = (320, 329)  # the gold line's rows (y0, y1)
PROMPT_LINE_X = (740, 1040)
PROMPT_LINE_SPAN = (756, 940)  # one warm run (gaps up to PROMPT_LINE_GAP px bridged) covers at least these x
PROMPT_LINE_GAP = 6
PROMPT_LINE_WARMTH, PROMPT_LINE_RED = 35, 140  # a gold pixel: red - blue above the first, red above the second
# The line is thin: averaged over PROMPT_LINE_SPAN, the brightness (max channel) peaks on its rows in
# PROMPT_LINE_ROWS and stands at least PROMPT_LINE_CONTRAST above the rows 5 px above and below it, and at most
# PROMPT_LINE_MAX_ROWS rows lie within half that contrast of the peak (saved prompts: rows 323-324, 2-3 rows,
# contrast 11.6-107 above and 75-122 below; a 29 px panel header is flat: route review round 3, finding 2).
PROMPT_LINE_MAX_ROWS = 3
PROMPT_LINE_CONTRAST = 6.0
# A gesture contact stays this far from any prompt's extent (on top of the control's own radius).
CONTROL_CLEAR_PX = 40
JUMP_RADIUS_PX = 60  # the jump button's drawn radius around Layout.jump (~55 px on the saved frames)
BELL_RADIUS_PX = 30


def _rect_disk_distance(extent, centre) -> float:
    x0, y0, x1, y1 = extent
    dx, dy = max(x0 - centre[0], 0, centre[0] - x1), max(y0 - centre[1], 0, centre[1] - y1)
    return math.hypot(dx, dy)


def clear_of(extent, centre, radius) -> bool:
    """Whether a prompt's ``extent`` (x0, y0, x1, y1) keeps CONTROL_CLEAR_PX away from a control drawn as a disc of
    ``radius`` around ``centre`` (the same rule as controls_clear; android.teleport's minimap tap and bell)."""
    return _rect_disk_distance(extent, centre) > radius + CONTROL_CLEAR_PX


def controls_clear(extent, *, jump=False, bell=None, layout=DEFAULT_LAYOUT) -> bool:
    """Whether a prompt's ``extent`` (x0, y0, x1, y1) keeps CONTROL_CLEAR_PX away from every control a gesture
    touches: the joystick's whole travel (its centre and every pushed point lie within joystick_travel_px of it), the
    jump button when the step jumps, the bell point when it is pressed."""
    controls = [(layout.joystick, joystick_travel_px(layout))]
    if jump:
        controls.append((layout.jump, JUMP_RADIUS_PX))
    if bell is not None:
        controls.append((tuple(bell), BELL_RADIUS_PX))
    return all(clear_of(extent, centre, radius) for centre, radius in controls)


def merge_fragments(rows) -> tuple:
    """OCR rows [(text, [x, y, w, h])] as ((x0, y0, x1, y1), text) groups, adjacent ones judged together: rows on one
    line (their boxes' rows overlap) with at most LINE_GAP_PX between them merge into one extent, their texts joined
    left to right (确 + 认 over a button: one group reading 确认)."""
    pieces = sorted(((b[0], b[1], b[0] + b[2], b[1] + b[3]), re.sub(r"\s", "", text))
                    for text, b in rows if len(b) == 4)
    merged = []
    for extent, text in pieces:
        for index, (other, joined) in enumerate(merged):
            if extent[1] < other[3] and other[1] < extent[3] and extent[0] - other[2] <= LINE_GAP_PX \
                    and other[0] - extent[2] <= LINE_GAP_PX:
                merged[index] = ((min(other[0], extent[0]), min(other[1], extent[1]), max(other[2], extent[2]),
                                  max(other[3], extent[3])), joined + text)
                break
        else:
            merged.append((extent, text))
    return tuple(merged)


# The HUD's control icons, where full-frame OCR reads noise on the saved frames (dropped by the noise filters): on the
# jump button's figure 2, 2A1, 245, 2AF, 7, L, 口, 以, 之 and on the gold diamond badge on its rim (m2-fb05) L, 7, 口; on
# the bell Q, A, +, X, 口; on the sprint button's shoe right of the jump button K (move_frames.py --all-frames,
# text_by_a_contact: 175 of the 483 hud/hud_prompt frames before these). A dropped group lying inside one of these
# boxes with at most ICON_NOISE_MAX_CJK CJK character is taken for the icon's own reading; two or more (确认: a button
# over the control) stop, and so does anything elsewhere in a contact's clearance. x0, y0, x1, y1.
HUD_ICONS = {"jump": ((925, 478, 1005, 597), (893, 481, 937, 525)), "bell": ((586, 582, 647, 643),),
             # sprint: the gold ring and figure read '華' [1045,565,1118,643] / '茶' [1026,550,1137,653] (12-10 05:37,
             # route 3, an unstuck jump's clearance): widened from (1050, 565, 1125, 650) by lead 54
             "sprint": ((1020, 545, 1150, 665),),
             # inside the joystick's over-travel clearance (walking lead 39, 149 unmasked pre-flight frames of
             # leads 31-38): the bottom-left strip with the UID row and the ping readout (read as G, Hms, the UID),
             # and the red notification badge above it (read as Q)
             "corner": ((0, 688, 300, 720),), "badge": ((36, 615, 90, 690),),
             # the day/night widget left of the minimap: its sun read as 「O」 [50,157,69,178] at the hub, which refused
             # the minimap tap (12-10 09:12, walking lead 56; the disc spans about x 37-80, y 145-188)
             "daynight": ((36, 144, 84, 192),)}
ICON_NOISE_MAX_CJK = 1
# The corner's and the badge's readings were only ever Latin letters and digits (G, Hms, Q, the UID row): there a
# reading counts as the HUD's only when it is nothing else (ICON_LATIN, no CJK character, no punctuation but the UID
# row's colon), so a dropped CJK glyph a dialogue, a prompt or a notice puts in that corner (a 「跳」, 「继续」's piece)
# still stops (walking lead 40). The day/night widget's likewise (its sun reads 「O」; walking lead 56).
ICON_LATIN_ONLY = ("corner", "badge", "daynight")
ICON_LATIN = re.compile(r"[0-9A-Za-z:：]+")
# Risk 550 (the orchestrator 12-11 21:0x; walking lead 81's record, lead 82's fix): on the controller frames after two
# steered pushes at the hub (12-11 19:12, 19:13) OCR dropped one group, [120,697,170,717], inside the UID line's known
# box, x0, y0, x1, y1 ([0,678,210,42] as x, y, w, h), whose text the corner's Latin-only rule refused (the text is not
# recorded: the logs keep extents only), and contacts_clear refused the next push. A dropped group lying wholly inside
# this box whose text is a piece of a UID line is the HUD's own: non-empty, ASCII only, made of digits, the letters of
# "UID", colons and spaces, with at most UID_LINE_STRAYS other ASCII character (the loading screen's LOADING_UID rule
# of risk 549 is the model). A CJK character, an empty reading, anything else there, or a group reaching out of the
# box is judged as before (the corner's Latin-only rule, then the clearance); prompts, world labels and the
# classifier's rows there are not affected.
UID_LINE_BOX = (0, 678, 210, 720)
UID_LINE_CHARS = "UID:："
UID_LINE_STRAYS = 1

# ---- the joystick's reach ----
# Over-travel (the orchestrator's decision of 2026-12-07 21:1x after walking lead 39's experiment O): the S ramp ends
# at JOYSTICK_REACH x the ring's radius, not at the ring, for walking and floating, so that an origin the game takes
# somewhere along the ramp still leaves full deflection (six floats at 1.8 x landed 9.31-9.88 u, the eleven at the ring
# 6.96-9.88 u, five under 8.5). A direction whose end point would leave the screen (REACH_EDGE_PX inside it) or come
# within CONTROL_CLEAR_PX of another control (the jump button's disc, the bell's and the sprint button's boxes, the
# minimap) uses the largest reach (in REACH_STEP steps) that does not, never less than the ring itself; every step
# logs its reach. With the default layout every direction gets the full reach: the end points lie on x 81-343,
# y 441-703, open ground except the bottom-left corner's text (the UID row, y 640-720), on which a held contact's
# move lands for pushes downwards as the ring's own edge already did (a move of a held contact is the joystick's,
# never a tap). The clearance rule's joystick disc is the whole travel (joystick_travel_px).
JOYSTICK_REACH = 1.8
REACH_STEP = 0.05
REACH_EDGE_PX = 4
# No end point below the ring's own lowest point (walking lead 40's device check, 12-07 21:33: with the end at 1.8 x
# straight down, y 703, 17 px above the frame's bottom, seven of nine downward steps moved 0-0.88 u, every upward one
# fully; at the ring, y 645, lead 39's 44 steps all moved): the game drops the push there. A downward direction gets
# the largest reach whose end stays at or above this line (the layout's ring bottom: y 645 by default).
FRAME_W, FRAME_H = FRAME_SIZE


def joystick_travel_px(layout=DEFAULT_LAYOUT) -> float:
    """The joystick contact's farthest point from the centre: the clearance rule's joystick disc."""
    return layout.ring * JOYSTICK_REACH


def _other_controls(layout):
    """((centre, radius) discs, boxes) a joystick end point keeps CONTROL_CLEAR_PX away from."""
    from android.minimap import CENTER, RADIUS
    discs = [(tuple(layout.jump), JUMP_RADIUS_PX), (CENTER, RADIUS)]
    boxes = [box for name in ("jump", "bell", "sprint") for box in HUD_ICONS[name]]
    return discs, boxes


def joystick_reach(angle_deg, layout=DEFAULT_LAYOUT) -> float:
    """The reach for a push at screen ``angle_deg``: JOYSTICK_REACH, or the largest smaller one (REACH_STEP steps,
    never under 1.0) whose end point lies REACH_EDGE_PX inside the frame, not below the ring's own lowest point
    and CONTROL_CLEAR_PX clear of every other control (_other_controls)."""
    discs, boxes = _other_controls(layout)
    angle = math.radians(angle_deg)
    steps = round((JOYSTICK_REACH - 1.0) / REACH_STEP)
    for k in range(steps, -1, -1):
        reach = round(1.0 + k * REACH_STEP, 3)
        x = layout.joystick[0] + reach * layout.ring * math.cos(angle)
        y = layout.joystick[1] + reach * layout.ring * math.sin(angle)
        if not (REACH_EDGE_PX <= x <= FRAME_W - 1 - REACH_EDGE_PX and REACH_EDGE_PX <= y <= FRAME_H - 1 - REACH_EDGE_PX):
            continue
        if y > layout.joystick[1] + layout.ring + 1e-6:
            continue
        if any(math.hypot(x - c[0], y - c[1]) <= r + CONTROL_CLEAR_PX for c, r in discs):
            continue
        if any(_rect_disk_distance(box, (x, y)) <= CONTROL_CLEAR_PX for box in boxes):
            continue
        return reach
    return 1.0


def _within(extent, area) -> bool:
    return area[0] <= extent[0] and area[1] <= extent[1] and extent[2] <= area[2] and extent[3] <= area[3]


def near_pass(goal, left, *, last) -> bool:
    """A stalled step ``left`` u from ``goal`` passes it (NEAR_PASS_U): a plain intermediate point only."""
    return not last and not goal.action and not goal.jump and left <= goal.radius + NEAR_PASS_U


def in_hearts_slot(extent) -> bool:
    """A dropped piece of the 心誓 bar: in its fixed slot (HUD_SLOTS' hearts row, centre within BLOCK_PX of it); on
    the saved frames OCR drops 3, 33, 333 and ×1 there, next to the bell's clearance."""
    _region, x0, x1, cy, _ping = next(slot for slot in HUD_SLOTS if slot[0] == "hearts")
    return x0 <= extent[0] and extent[2] <= x1 and abs((extent[1] + extent[3]) / 2 - cy) <= BLOCK_PX


def icon_reading(extent, text) -> bool:
    """A dropped group that is a HUD icon's own reading: inside one of HUD_ICONS' boxes, at most ICON_NOISE_MAX_CJK
    CJK character; in the bottom-left corner's and the badge's boxes (ICON_LATIN_ONLY) Latin letters and digits only
    (ICON_LATIN)."""
    for name, boxes in HUD_ICONS.items():
        if not any(_within(extent, box) for box in boxes):
            continue
        if name in ICON_LATIN_ONLY:
            if ICON_LATIN.fullmatch(text.replace(" ", "")):
                return True
        elif _cjk(text) <= ICON_NOISE_MAX_CJK:
            return True
    return False


def uid_line_piece(extent, text) -> bool:
    """Risk 550: a dropped group wholly inside UID_LINE_BOX reading a piece of the UID line (see UID_LINE_BOX)."""
    if not _within(extent, UID_LINE_BOX):
        return False
    text = text.replace(" ", "")
    if not text:
        return False
    if not all("!" <= ch <= "~" or ch == "：" for ch in text):  # ASCII only (and the full-width colon)
        return False
    strays = sum(1 for ch in text if not ("0" <= ch <= "9" or ch in UID_LINE_CHARS))
    return strays <= UID_LINE_STRAYS


def fragments_clear(fragments, controls) -> bool:
    """Whether no dropped text group (Observation.fragments: (extent, text)) lies within CONTROL_CLEAR_PX of a
    control in ``controls`` ((centre, radius)), except the 心誓 bar's own pieces (in_hearts_slot) and the HUD icons'
    own readings (icon_reading) and a piece of the UID line wholly inside its box (uid_line_piece, risk 550)."""
    for extent, text in fragments:
        if in_hearts_slot(extent) or icon_reading(extent, text) or uid_line_piece(extent, text):  # risk 550
            continue
        if not all(clear_of(extent, centre, radius) for centre, radius in controls):
            return False
    return True


# The green item button's two charge pips just above it (game 3.0, on every saved frame since 12-07), inside the jump
# key's clearance: OCR read them once as a text group, [946, 610, 977, 626], on the step with route 2's single jump at
# point 3 (12-10 00:24:57; the same frame read again offline shows nothing there, and three other passes there went
# through), and the walk stopped; at 01:34:57 the button's own sparkle icon, [949, 630, 988, 651], on a purple patch
# behind it (route 2, the step before the single jump at point 48). A frame whose only text near the controls of a
# jumping step lies wholly in ITEM_PIPS (the button with its pips) is a recognised wait: nothing is decided or sent on
# it and the walker captures again, PIP_RECAPTURES times at most in a row; then it stops as before (PIP_STOP).
# The float's deciding frame has the same wait (12-10 06:45:38, route 2 before the float at point 20: the pips,
# [946, 610, 978, 626], stopped the float's decision at once; Walker._float answers PIPS_WAIT, the walk loop counts).
ITEM_PIPS = (940, 604, 1000, 692)  # x0, y0, x1, y1
PIP_RECAPTURES = 3
PIPS_WAIT = "pips"  # Walker._float's answer for a frame failing the clearance for the pips alone (pips_only)
PIP_STOP = "移动要用的跳跃键旁边一直读到文字（道具按钮和它上方的两个小点，连续几张图都读成了文字），已停止所有输入"


# Risk 543 (orchestrator 12-10 17:4x): the pips are part of the item key (two small light marks above its wand icon,
# on every saved frame since 12-08 at least, its place varying by up to ~10 px between sessions); OCR read them and the
# wand's top marks as text before a float, until the wait ran out (PIP_STOP), at route 3's point 32 (15:53, fragments
# [961,619,976,631] and [950,636,961,649]) and route 2's point 24 (17:26, [945,618,977,632] and [946,635,988,655]).
# They are recognised by their pixels: the pair's template (a crop of 12-10 15:49, ITEM_PIPS_TEMPLATE), high-passed
# (gray less its Gaussian blur, PIP_HP_SIGMA), matched (normalised correlation) within PIP_SEARCH; at least PIP_SCORE
# is the key's own pips (fitted 12-10: 108 of 116 float decision frames of the day reach it, background windows of the
# same frames at most 0.61). Then the fragments lying wholly inside PIP_MASK (relative to the match: the pips and the
# wand's top marks under them) are left out of the float's text check; a fragment reaching outside it, and any text
# when the pips are not recognised, are judged as before (the pips wait, then PIP_STOP, final).
ITEM_PIPS_TEMPLATE = "item_pips"  # walk_hud's template folder: the frame's crop PIP_CROP
PIP_CROP = (920, 590, 1010, 660)  # x0, y0, x1, y1 on the frame
PIP_PAIR = (26, 28, 60, 45)  # the pair's box within the crop (x0, y0, x1, y1): on the frame (946, 618)-(980, 635)
PIP_SEARCH = (935, 600, 995, 645)  # the window the pair is searched in (frame coordinates)
PIP_HP_SIGMA = 4.0
PIP_SCORE = 0.75
PIP_MASK = (-3, -2, 44, 39)  # x0, y0, x1, y1 relative to the matched pair's top-left


def _high_pass(gray):
    import cv2
    import numpy as np
    gray = gray.astype(np.float32)
    return gray - cv2.GaussianBlur(gray, (0, 0), PIP_HP_SIGMA)


def _pip_template():
    import cv2
    from android import walk_hud
    if "pips" not in _PIP_CACHE:
        crop = walk_hud._read(walk_hud.template_dir() / f"{ITEM_PIPS_TEMPLATE}.png")
        x0, y0, x1, y1 = PIP_CROP
        if crop is None or crop.shape != (y1 - y0, x1 - x0, 3):
            _PIP_CACHE["pips"] = None
        else:
            a, b, c, d = PIP_PAIR
            _PIP_CACHE["pips"] = _high_pass(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY))[b:d, a:c]
    return _PIP_CACHE["pips"]


_PIP_CACHE = {}


def item_pips(frame):
    """The mask box (x0, y0, x1, y1) of the item key's pips and marks recognised on ``frame`` (PIP_SCORE), else None
    (no usable frame or template, or no match)."""
    import cv2
    template = _pip_template()
    if template is None or not _usable(frame):
        return None
    x0, y0, x1, y1 = PIP_CROP
    gray = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    sx0, sy0, sx1, sy1 = PIP_SEARCH
    window = _high_pass(gray)[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0]
    _low, best, _at, (bx, by) = cv2.minMaxLoc(cv2.matchTemplate(window, template, cv2.TM_CCOEFF_NORMED))
    if best < PIP_SCORE:
        return None
    left, top = sx0 + bx, sy0 + by
    return left + PIP_MASK[0], top + PIP_MASK[1], left + PIP_MASK[2], top + PIP_MASK[3]


def pips_mask(obs):
    """``(obs, box, left out)``: ``obs`` without the fragments lying wholly inside the item key's recognised pips box
    (item_pips), that box (None when not recognised) and the fragments left out (``obs`` itself when none)."""
    fragments = tuple(getattr(obs, "fragments", ()) or ())
    if not fragments:
        return obs, None, ()
    box = item_pips(obs.frame)
    if box is None:
        return obs, None, ()
    out = tuple(row for row in fragments if _within(row[0], box))
    if not out:
        return obs, box, ()
    return replace(obs, fragments=tuple(row for row in fragments if row not in out)), box, out


def pips_masked(obs):
    """``obs`` less the item key's own pips and marks (pips_mask)."""
    return pips_mask(obs)[0]


def pips_only(obs) -> bool:
    """Whether ``obs`` fails the jumping step's clearance (contacts_clear with the jump key) only for text groups lying
    wholly in ITEM_PIPS, and passes it without them."""
    fragments = tuple(getattr(obs, "fragments", ()) or ())
    pips = tuple(row for row in fragments if _within(row[0], ITEM_PIPS))
    if not pips or contacts_clear(obs, jump=True):
        return False
    return contacts_clear(replace(obs, fragments=tuple(row for row in fragments if row not in pips)), jump=True)


def contacts_clear(obs, *, jump=False, bell=None, layout=DEFAULT_LAYOUT) -> bool:
    """Whether nothing on ``obs`` lies on or next to a control the gesture touches (controls_clear): no interaction
    prompt (Observation.prompts), and no text the noise filters dropped (Observation.fragments: single characters
    and low-score rows, adjacent ones judged together; route review round 3, finding 2: 「确」「认」 over the jump
    button were dropped one by one) beyond the HUD's own readings there (fragments_clear)."""
    controls = [(layout.joystick, joystick_travel_px(layout))]
    if jump:
        controls.append((layout.jump, JUMP_RADIUS_PX))
    if bell is not None:
        controls.append((tuple(bell), BELL_RADIUS_PX))
    return all(controls_clear(extent, jump=jump, bell=bell, layout=layout)
               for extent in (*obs.prompts, *getattr(obs, "world_labels", ()))) \
        and fragments_clear(getattr(obs, "fragments", ()), controls)


def _usable(frame) -> bool:
    shape = getattr(frame, "shape", None)
    return shape is not None and tuple(shape) == (720, 1280, 3)


def prompt_icon(frame):
    """The prompt's hexagon icon on ``frame``: (x, y, w, h) of the one bright low-saturation blob in
    PROMPT_ICON_AREA with the measured position, size, pixel count and fill; None without exactly one."""
    import cv2
    import numpy as np
    if not _usable(frame):
        return None
    x0, y0, x1, y1 = PROMPT_ICON_AREA
    hsv = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    mask = ((hsv[..., 2] >= 200) & (hsv[..., 1] <= 60)).astype(np.uint8)
    _count, labels, stats, _centroids = cv2.connectedComponentsWithStats(mask)
    found = []
    for index, (x, y, w, h, pixels) in enumerate(stats[1:], 1):
        x, y = int(x) + x0, int(y) + y0
        if PROMPT_ICON_X0[0] <= x <= PROMPT_ICON_X0[1] and PROMPT_ICON_Y0[0] <= y <= PROMPT_ICON_Y0[1] \
                and PROMPT_ICON_W[0] <= w <= PROMPT_ICON_W[1] and PROMPT_ICON_H[0] <= h <= PROMPT_ICON_H[1] \
                and PROMPT_ICON_PIXELS[0] <= pixels <= PROMPT_ICON_PIXELS[1] \
                and PROMPT_ICON_FILL[0] <= pixels / (w * h) <= PROMPT_ICON_FILL[1] \
                and _hexagon((labels == index).astype(np.uint8)):
            found.append((x, y, int(w), int(h)))
    return found[0] if len(found) == 1 else None


def _hexagon(mask) -> bool:
    """The blob's outer contour is convex and hexagon-like: solidity at least PROMPT_ICON_SOLIDITY and
    PROMPT_ICON_VERTICES corners (route review round 3, finding 2: a white L passed size and fill)."""
    import cv2
    contours, _hierarchy = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if len(contours) != 1:
        return False
    contour = contours[0]
    hull = cv2.contourArea(cv2.convexHull(contour))
    if hull <= 0 or cv2.contourArea(contour) / hull < PROMPT_ICON_SOLIDITY:
        return False
    corners = len(cv2.approxPolyDP(contour, 0.04 * cv2.arcLength(contour, True), True))
    return PROMPT_ICON_VERTICES[0] <= corners <= PROMPT_ICON_VERTICES[1]


def prompt_line(frame):
    """The prompt's gold line on ``frame``: (x, y, length) of the longest warm run (gaps up to PROMPT_LINE_GAP px
    bridged) over PROMPT_LINE_ROWS, when it covers PROMPT_LINE_SPAN (a warm background may extend it; the icon and
    the label are checked separately); else None."""
    import numpy as np
    if not _usable(frame):
        return None
    patch = frame[PROMPT_LINE_ROWS[0]:PROMPT_LINE_ROWS[1], PROMPT_LINE_X[0]:PROMPT_LINE_X[1]].astype(int)
    gold = ((patch[..., 2] - patch[..., 0]) > PROMPT_LINE_WARMTH) & (patch[..., 2] > PROMPT_LINE_RED)
    best = None
    for row, line in enumerate(gold):
        xs = np.flatnonzero(line)
        if not len(xs):
            continue
        for run in np.split(xs, np.flatnonzero(np.diff(xs) > PROMPT_LINE_GAP + 1) + 1):
            length = int(run[-1] - run[0] + 1)
            if best is None or length > best[2]:
                best = (int(run[0]) + PROMPT_LINE_X[0], row + PROMPT_LINE_ROWS[0], length)
    if best is None or best[0] > PROMPT_LINE_SPAN[0] or best[0] + best[2] - 1 < PROMPT_LINE_SPAN[1]:
        return None
    return best if line_thin(frame) else None


def line_thin(frame) -> bool:
    """The gold line's thickness (see PROMPT_LINE_MAX_ROWS): a thin bright ridge in PROMPT_LINE_ROWS."""
    import numpy as np
    top = PROMPT_LINE_ROWS[0] - 10
    profile = frame[top:PROMPT_LINE_ROWS[1] + 10, PROMPT_LINE_SPAN[0]:PROMPT_LINE_SPAN[1] + 1].max(axis=2) \
        .astype(float).mean(axis=1)
    peak = 10 + int(np.argmax(profile[10:10 + PROMPT_LINE_ROWS[1] - PROMPT_LINE_ROWS[0]]))
    side = min(profile[peak] - profile[peak - 5], profile[peak] - profile[peak + 5])
    if side < PROMPT_LINE_CONTRAST:
        return False
    floor = profile[peak] - side / 2
    rows, y = 1, peak - 1
    while y >= 0 and profile[y] >= floor:
        rows, y = rows + 1, y - 1
    y = peak + 1
    while y < len(profile) and profile[y] >= floor:
        rows, y = rows + 1, y + 1
    return rows <= PROMPT_LINE_MAX_ROWS


def prompt_verdict(column, frame):
    """(why, extents) for the OCR rows centred in PROMPT_COLUMN (``column``: [(text, box)], at least one): why is ""
    when they are one interaction prompt with the shape seen on the saved frames (one block inside the row, starting
    no later than the label and centred on the row; the hexagon icon and the gold line on ``frame``), else a fixed
    Chinese text; extents: that prompt's (x0, y0, x1, y1). Its words are never looked at."""
    if not _usable(frame):
        return "交互提示的位置上有文字，但没有画面可以核对它的形状", ()
    if len(column) != 1:
        return "交互提示的位置上有不止一行文字（没见过的形状）", ()
    _text, (x, y, w, h) = column[0]
    x0, y0, x1, y1 = PROMPT_COLUMN
    if not (x0 <= x and y0 <= y and x + w <= x1 and y + h <= y1 and x <= PROMPT_TEXT_X0_MAX
            and PROMPT_TEXT_CY[0] <= y + h / 2 <= PROMPT_TEXT_CY[1]):
        return "交互提示的位置上有文字，但位置或大小和见过的交互提示不一样", ()
    icon, line = prompt_icon(frame), prompt_line(frame)
    if icon is None or line is None:
        return "交互提示的位置上有文字，但没有交互提示的图标和横线（没见过的形状）", ()
    extent = (min(icon[0], line[0], x), min(icon[1], line[1], y), max(x + w, line[0] + line[2]),
              max(icon[1] + icon[3], y + h))
    return "", (extent,)


@dataclass(frozen=True)
class Verdict:
    kind: str  # "hud", "hud_prompt", "narration", "misread" (only a permanent-HUD block's text differs: see Walker)
    #            or "other"
    reason: str = ""  # for "other": a fixed Chinese text (never OCR text)
    regions: tuple = ()  # the quest tracker's rows top to bottom: tracker_name() for a name, TRACKER_DISTANCE
    blocks: tuple = ()  # Rows.blocks: the permanent-HUD text block layout
    name_only: bool = False  # name_only_tracker on the frame (set on "hud" and "hud_prompt" verdicts only)
    prompts: tuple = ()  # "hud_prompt": the prompt's extent (prompt_verdict)
    fragments: tuple = ()  # Rows.fragments: OCR text the noise filters dropped, judged near gesture contacts
    quest_distance: int | None = None  # Rows.quest_distance (on "hud" and "hud_prompt" verdicts only)
    world_labels: tuple = ()  # Rows.world_labels as extents (x0, y0, x1, y1), at most WORLD_LABELS_MAX
    # "other" for a text-class reason only (TEXT_CLASS): the offending rows [(text, box)] beyond the HUD (never the UID
    # corner's), possibly none; None for every other verdict (orchestrator 12-06 19:4x: such a frame is captured once
    # more, never decided on)
    text: tuple | None = None
    # "misread" only: the permanent-HUD blocks that did not read as themselves, (region, text, box), for the
    # diagnostics; a block in the UID corner is listed by its box only, its text never kept (orchestrator 12-06 21:3x)
    misread_rows: tuple = ()
    # classify only: the old rule's verdict on the same OCR pass (classify_text and the joystick clearance it used):
    # {"kind", "reason", "accept", "text_class"}; written into every step record, a disagreement saved (note_shadow)
    shadow: dict | None = None
    world: tuple = ()  # classify only: (text, box) rows beyond the HUD regions, never the UID corner's (logged)
    tracker_rows: tuple = ()  # Rows.tracker_rows: ((entry, box), ...) top to bottom, entry as in regions
    raw: tuple = ()  # Rows.raw: every OCR row with a box, at any score (bar_glyph's distance-row evidence)


def _inside(box, region) -> bool:
    x, y, w, h = box
    cx, cy = x + w / 2, y + h / 2
    return region[0] <= cx < region[2] and region[1] <= cy < region[3]


# Every frame's permanent-HUD text blocks must lie where the walk's first frame had a block, or in that region's own
# fixed slot (HUD_SLOTS: each label's place, the 心誓 bar, the UID text): each overlaps one of those in the same region
# (x ranges sharing at least a pixel, centres within BLOCK_PX vertically). The ping in the UID corner, read on only
# some frames, may appear at its place (PING_PLACE) in its observed forms only (46ms, 47m, 45mm). Any other block
# stops the walk. Why the slots and not the first frame's blocks alone: one frame reads the permanent text
# incompletely (a label, the 心誓 bar's ×1, the ping missing), and on the saved sequences (397 frames after their
# run's first clean one) the first frame's blocks alone stopped 23 clean frames, with the label and 心誓 slots 10
# (all pings read as 47m or 45mm), with the observed ping forms too 0.
BLOCK_PX = 12
PING_FORM = re.compile(r"\d{1,4}m{1,2}s?")
PING_PLACE = (110, 192, 700, 716)  # its box's left edge >= 110, right edge <= 192, centre y 700-716 (saved: 118-184)
BLOCK_REGIONS = ("labels", "hearts", "uid")  # the regions whose block layout a misread frame must keep
# Game 3.0 HUD text read by full-frame OCR, accepted only at its own place and in its seen form (87 open-world frames
# of 12-01 and 12-05 on 3.0.1, account 2): the 「2ND」 badge on the 商城 icon's lower right (2ND, ZND, —2ND, NTA; boxes
# x 641-690, y 34-66; after the first step on 12-05 16:25, with the scene behind the icon changed, 「—2ND」 boxes
# reaching x 697 and 700), a transient block like the ping (read on some frames only); and the 心誓 bar's 「300/300」
# number (300100, 303/303, 30010, 3434303, ...; boxes x 625-672, y 673-689) in the 心誓 slot. A box must lie inside the
# place entirely; CJK, glyphs or other shapes there stay misreads.
SHOP_BADGE_PLACE = (636, 28, 712, 70)  # x0, y0, x1, y1 (the right edge 12 px past the widest box seen)
SHOP_BADGE_FORM = re.compile(r"[—-]?[0-9A-Z]{2,3}")
HEARTS_BAR_PLACE = (620, 668, 678, 694)
HEARTS_BAR_FORM = re.compile(r"[0-9/]{3,9}")


def _box_within(box, place) -> bool:
    x, y, w, h = box
    return place[0] <= x and place[1] <= y and x + w <= place[2] and y + h <= place[3]


def shop_badge(squashed: str, box) -> bool:
    return _box_within(box, SHOP_BADGE_PLACE) and bool(SHOP_BADGE_FORM.fullmatch(squashed))


def hearts_bar(squashed: str, box) -> bool:
    return _box_within(box, HEARTS_BAR_PLACE) and bool(HEARTS_BAR_FORM.fullmatch(squashed))


@dataclass(frozen=True)
class Rows:
    outside: list  # [(text, box)] judged as overlay text (glyph rows among them, on their raw text)
    regions: tuple  # the quest tracker's rows (Verdict.regions)
    labels: int  # labels read in place, plus those a misread label-row block covers (see misread)
    blocks: tuple  # ((region, x0, x1, cy, ping), ...) of every counted block in BLOCK_REGIONS, matching or misread
    misread: int  # blocks in BLOCK_REGIONS whose text is not that region's exact form
    raw: tuple = ()  # every OCR row with a box, at any score, before any filtering: (text, box)
    column: tuple = ()  # [(text, box)] counted rows centred in PROMPT_COLUMN (judged by prompt_verdict)
    fragments: tuple = ()  # ((x0, y0, x1, y1), text) of the rows the noise filters dropped, adjacent ones merged
    read_labels: frozenset = frozenset()  # indices into LABEL_CENTRES of the labels positively read in place
    foreign_uid: int = 0  # UID-shaped blocks in the UID region outside the UID slot, or after the first one in it
    quest_distance: int | None = None  # the metres of the quest bar's distance line (quest_bar), when it is one
    bar_last: list | None = None  # a name-only bar wrapped onto two rows (wrapped_name): its last row's box
    world_labels: tuple = ()  # [(text, box)] world labels (world_label) outside the HUD regions and prompt column
    pickups: tuple = ()  # [(text, box)] pickup notices (pickup_notice)
    misread_rows: tuple = ()  # (region, text, box) of the misread blocks; the UID corner's without its text
    tracker_rows: tuple = ()  # ((entry, box), ...): the tracker region's counted rows, top to bottom
    hud_own: tuple = ()  # boxes (the raw rows' own objects) of the rows read as a HUD region's own text in its form
    tracker_raw_boxes: tuple = ()  # per tracker_rows entry: the raw rows' box objects it came from (bar_name_boxes)


def read_rows(result) -> Rows:
    """The full-frame OCR result sorted out: rows that are not the HUD's own text (outside), the quest tracker, the
    labels read in place, the permanent-HUD block layout, and how many of those blocks were misread (in a HUD region,
    not in its exact form; Walker gives such a frame one recapture when nothing else differs from the first frame)."""
    from android import actions, pages
    outside, tracker, blocks, labels, covered, misread, raw, column, dropped = [], [], [], 0, 0, 0, [], [], []
    world, pickups, misread_rows, own = [], [], [], []
    read_labels, uid_read, foreign_uid = set(), False, 0
    if result is not None and actions._hit(result):
        for row in pages._rows(result):
            if row is None:
                continue
            text, box = str(getattr(row, "text", "") or ""), getattr(row, "box", None)
            score = float(getattr(row, "score", 0) or 0)
            if box is None:
                continue
            box = [int(v) for v in box]
            raw.append((text, box))
            if _glyph(text):  # the raw text, before anything else
                if score >= TEXT_SCORE:
                    outside.append((text, box))
                else:
                    dropped.append((text, box))
                continue
            squashed = re.sub(r"\s", "", text)
            # A distance row in the tracker with its 米 (1米, 3米: two characters, under counts_as_text's floor) is
            # a distance at any score, recognised before the noise filters (score, counts_as_text) could drop it:
            # a distance appearing is a change (route review round 2, finding 6).
            if "米" in squashed and _inside(box, TRACKER_AREA) and TRACKER_DISTANCE_FORM.fullmatch(squashed):
                tracker.append((box[1], box[0], TRACKER_DISTANCE, box, squashed, (box,)))
                continue
            if score < (TEXT_SCORE if _cjk(text) else ASCII_SCORE) or not counts_as_text(text):
                if text.strip():
                    dropped.append((text, box))  # never dropped near a gesture contact (fragments, contacts_clear)
                continue
            region = next((name for name, area in HUD_REGIONS if _inside(box, area)), None)
            if region is None and not _inside(box, PROMPT_COLUMN) and world_label(squashed, box):
                world.append((text, box))
                continue
            if region is None and pickup_notice(squashed, box):
                pickups.append((text, box))
                continue
            if region is None:
                (column if _inside(box, PROMPT_COLUMN) else outside).append((text, box))
                continue
            if region == "tracker":
                distance = TRACKER_DISTANCE_FORM.fullmatch(squashed)
                tracker.append((box[1], box[0], TRACKER_DISTANCE if distance else tracker_name(text), box, squashed,
                                (box,)))
                continue
            cy = box[1] + box[3] / 2
            ping = region == "uid" and bool(PING_FORM.fullmatch(text.strip())) and box[0] >= PING_PLACE[0] \
                and box[0] + box[2] <= PING_PLACE[1] and PING_PLACE[2] <= cy <= PING_PLACE[3]
            badge = region == "labels" and shop_badge(squashed, box)
            blocks.append((region, box[0], box[0] + box[2], cy, ping or badge))  # transient blocks: ping, badge
            if badge:
                own.append(box)
                continue  # never a label, never covering one
            span = label_span(text, box) if region == "labels" else None
            if span is not None:
                labels += span[1] - span[0] + 1
                read_labels.update(range(span[0], span[1] + 1))
                own.append(box)
            elif region == "uid" and UID_FORM.fullmatch(text.strip()):
                if uid_read or not in_uid_slot(box):  # one UID, in its slot (account review round 2, finding 7)
                    foreign_uid += 1
                else:
                    own.append(box)
                uid_read = True
            elif (region == "hearts" and (HEARTS_FORM.fullmatch(squashed) or hearts_bar(squashed, box))) \
                    or (region == "uid" and ping):
                own.append(box)  # a ping only at its place
            else:
                misread += 1
                misread_rows.append((region, "" if region == "uid" else text, list(box)))
                if region == "labels":  # the labels whose places the misread block covers
                    covered += sum(1 for _label, x in LABEL_CENTRES if box[0] <= x <= box[0] + box[2])
    tracker.sort(key=lambda row: (row[0], row[1]))
    tracker = bar_name_boxes(tracker)
    bar = quest_bar(tracker)
    if bar and _bar_covered(tracker, raw):
        bar = None  # another OCR row (any score, a glyph too) over the bar's box: not the bar alone
    wrapped = None if bar else wrapped_name(tracker)
    regions = (bar[0], TRACKER_DISTANCE) if bar else tuple(row[2] for row in tracker)  # a wrapped name-only bar:
    # its two rows stay separate (bar_last marks the shape; joined only under a same-run linkage, first_frame_rule)
    return Rows(outside, regions, labels + covered, tuple(sorted(blocks)), misread, tuple(raw), tuple(column),
                merge_fragments(dropped), frozenset(read_labels), foreign_uid, bar[1] if bar else None,
                wrapped[1] if wrapped else None, tuple(world), tuple(pickups), tuple(misread_rows),
                tuple((row[2], row[3]) for row in tracker), tuple(own) + tuple(b for row in tracker for b in row[5]),
                tuple(row[5] for row in tracker))


# How OCR boxes the quest bar's name, tolerated (orchestrator 12-07 16:4x; risk 474). Neither changes what the name
# is; the merged or shifted row then goes through every rule a single-box name does.
# (b) The bar's own bullet read into the name's box: 「·前往锈舌巷，与阿轮商讨对策」 boxed from x 96-100 (12-07 14:01,
#     lead 35's two refused starts by the square's kerb; 6 saved frames), where the same name's box starts at 138-146
#     without it. Such a box (its text beginning with 「·」, its left edge before the bar's place, y at the bar's) is
#     placed as the name without the bullet: its right edge less BAR_CHAR_PX per character after the bullet (the
#     names' OCR boxes are 17.7-18.3 px per character at row heights 19-23 over the saved frames; this puts every
#     bullet-boxed name seen at x 130-145, the 12-07 14:01 ones at 140). A bullet boxed at the place itself (x 126-133
#     on 「·前往银岸沙滩…」, 「·登上鸣鸣列车」) is left as it is.
# (a) The name split by OCR at its comma into two boxes on one row: 「前往锈舌巷，」 [138,231,111,23] and
#     「与阿轮商讨对策」 [238,231,136,23] (12-07 15:34-15:35 and lead 36's back-l2-4a2/4a3 starts; 11 saved frames),
#     seen with the second box's left 11 px inside to 4 px past the first's right edge. Exactly two name boxes on one
#     row (vertical centres within BAR_SPLIT_DY, heights within BAR_SPLIT_DH, the gap within BAR_SPLIT_GAP), the first
#     at the bar's place, and nothing else on that row: one name row, its box from the first box's left (where its
#     distance row is) to the second's right, from the higher top to the lower bottom. Anything else on the row, or a
#     third box, is extra text as before. Walking lead 40 (12-07 21:52-21:55, two refused starts on line 13 by
#     无界枢纽, standing, the hub's arches behind the bar): 「前往锈舌巷」 [136,234,98,18] and 「与阿轮商讨对策」
#     [248,231,126,23], the comma dropped (a 14 px gap, under one character) and the first box 5 px lower: centres
#     0.5 px apart. So centres, not tops, heights within 6 px and a gap up to one character (BAR_CHAR_PX; since risk
#     555 one character and a punctuation mark, BAR_SPLIT_GAP_MAX).
BAR_BULLET = "·"
BAR_CHAR_PX = 18
BAR_SPLIT_DY = 3
BAR_SPLIT_DH = 6
# Walking risk 555 (the orchestrator 12-11 23:1x, lead 84's offline re-read of the 星海 hub frames of 12-11): the name
# 「深入锈舌巷，与阿轮会合」 split at its comma with the comma's own cell between the pieces, 「深入锈舌巷」
# [142,231,96,23] / [140,235,92,13] and 「与阿轮会合」 [258,232,78,19] / [257,232,79,19] / [253,234,81,18]: gaps of
# 19-21 px, one character's cell or a little more, which the old bound (one character) refused as extra text (16:46 and
# 19:17 at the hub; three of the nine hub frames). The bound is one character plus a full-width punctuation mark's ink
# margins, BAR_SPLIT_GAP_MAX; everything else of (a) is unchanged.
BAR_SPLIT_GAP_MAX = 24
BAR_SPLIT_GAP = (-12, BAR_SPLIT_GAP_MAX)  # the second box's left minus the first box's right edge (seen -11 to +21)


def bar_name_boxes(tracker):
    """``tracker`` (read_rows' sorted tracker rows: (y, x, entry, box, squashed, parts)) with the two tolerances above
    applied: a bullet-boxed name at the bar's place shifted (b), then a name split on one row merged (a). Rows are
    otherwise returned as they are; ``parts`` keeps the raw box objects a row was read from. Only on a tracker
    without a distance row (the name-only bar these were approved for; a bar with its distance keeps quest_bar's
    geometry as before: the bullet-boxed 「·登上鸣鸣列车」 over 1045米 at x 116 stays unrecognised)."""
    if any(row[2] == TRACKER_DISTANCE for row in tracker):
        return list(tracker)
    rows = []
    for row in tracker:
        y, x, entry, box, squashed, parts = row
        rest = squashed[len(BAR_BULLET):]
        left = box[0] + box[2] - BAR_CHAR_PX * len(rest)
        if entry != TRACKER_DISTANCE and squashed.startswith(BAR_BULLET) and rest and box[0] < NAME_ONLY_X0[0] \
                and NAME_ONLY_X0[0] <= left <= NAME_ONLY_X0[1] and BAR_NAME_Y0[0] <= box[1] <= BAR_NAME_Y0[1]:
            box = [left, box[1], box[0] + box[2] - left, box[3]]
            row = (y, box[0], entry, box, rest, parts)
        rows.append(row)
    for i, first in enumerate(rows):
        centre = first[3][1] + first[3][3] / 2
        same = sorted((row for row in rows if abs(row[3][1] + row[3][3] / 2 - centre) <= BAR_SPLIT_DY),
                      key=lambda row: row[3][0])  # left to right (rows come sorted by their tops)
        if len(same) != 2 or same[0] is not first:
            continue
        second = same[1]
        a, b = first[3], second[3]
        if abs(a[3] - b[3]) > BAR_SPLIT_DH \
                or not BAR_SPLIT_GAP[0] <= b[0] - (a[0] + a[2]) <= BAR_SPLIT_GAP[1] \
                or not (NAME_ONLY_X0[0] <= a[0] <= NAME_ONLY_X0[1] and BAR_NAME_Y0[0] <= a[1] <= BAR_NAME_Y0[1]):
            continue
        top = min(a[1], b[1])
        box = [a[0], top, max(a[0] + a[2], b[0] + b[2]) - a[0], max(a[1] + a[3], b[1] + b[3]) - top]
        merged = (first[0], first[1], first[2] + second[2], box, first[4] + second[4], first[5] + second[5])
        return [merged if row is first else row for row in rows if row is not second]
    return rows


def _bar_covered(tracker, raw) -> bool:
    """Whether any OCR row of ``raw`` (every row, at any score) other than the bar's own lines (``tracker``, the rows
    quest_bar recognised; the same box objects) overlaps the bar's box (the union of its lines' boxes)."""
    own = [row[3] for row in tracker]
    box = (min(b[0] for b in own), min(b[1] for b in own), max(b[0] + b[2] for b in own), max(b[1] + b[3] for b in own))
    return any(_overlaps(other, box) for _text, other in raw if not any(other is b for b in own))


def _bar_names_fit(names, x0=BAR_NAME_X0) -> bool:
    """The quest bar's name lines (rows as in quest_bar): one at the bar's place (its left edge within ``x0``), or
    two when the first reaches the wrap width and the second starts right under it; no line wider than the bar."""
    first, last = names[0][3], names[-1][3]
    if not (x0[0] <= first[0] <= x0[1] and BAR_NAME_Y0[0] <= first[1] <= BAR_NAME_Y0[1]):
        return False
    if any(row[3][0] + row[3][2] > BAR_WRAP_RIGHT[1] for row in names):
        return False
    return len(names) == 1 or (BAR_WRAP_RIGHT[0] <= first[0] + first[2] <= BAR_WRAP_RIGHT[1]
                               and abs(last[0] - first[0]) <= BAR_WRAP_X0
                               and BAR_LINE_GAP[0] <= last[1] - (first[1] + first[3]) <= BAR_LINE_GAP[1])


def wrapped_name(tracker):
    """``(name, last line's box)`` when ``tracker`` is exactly two name lines of the quest bar's wrapped shape
    (_bar_names_fit) and nothing else (no distance line: a name-only bar whose name wraps, as a quest tracked in
    another map shows it); the name joined as quest_bar joins it. None otherwise (a single line is judged as before)."""
    if len(tracker) != 2 or any(row[2] == TRACKER_DISTANCE for row in tracker) or not _bar_names_fit(tracker):
        return None
    return "".join(row[2] for row in tracker), tracker[-1][3]


def quest_bar(tracker):
    """``(name, metres)`` when ``tracker`` (the tracker region's counted rows, top to bottom: (y, x, entry, box,
    squashed text)) is exactly the quest bar's structure: one name line at the bar's place, or two when the first
    reaches the wrap width and the second starts under it (the name joined), then one distance line in the bar's
    format right under the last name line, every line BAR_LINE_H high; None for anything else (the rows are then
    judged one by one, as before). read_rows also requires no other OCR row over the bar's box (_bar_covered)."""
    names = [row for row in tracker if row[2] != TRACKER_DISTANCE]
    distances = [row for row in tracker if row[2] == TRACKER_DISTANCE]
    if len(distances) != 1 or not 1 <= len(names) <= 2 or tracker[-1] is not distances[0]:
        return None
    if any(not BAR_LINE_H[0] <= row[3][3] <= BAR_LINE_H[1] for row in tracker):
        return None
    first, last, distance = names[0][3], names[-1][3], distances[0][3]
    if not _bar_names_fit(names):
        return None
    if not (BAR_DISTANCE_X0[0] <= distance[0] - first[0] <= BAR_DISTANCE_X0[1]
            and distance[0] + distance[2] <= BAR_DISTANCE_RIGHT_MAX
            and BAR_LINE_GAP[0] <= distance[1] - (last[1] + last[3]) <= BAR_LINE_GAP[1]):
        return None
    metres = BAR_DISTANCE_FORM.fullmatch(distances[0][4])
    if metres is None:
        return None
    return "".join(row[2] for row in names), int(metres.group(1))


def shown_name(obs):
    """The quest name an observation's tracker shows: its one name row, or a name-only bar's two wrapped rows joined
    when the frame showed that shape (Observation.name_only with two rows: wrapped_name's geometry); None otherwise."""
    names, distances = tracker_parts(obs)
    if len(names) == 1:
        return names[0]
    if len(names) == 2 and distances == 0 and getattr(obs, "name_only", False):
        return "".join(names)
    return None


LEDGER_NAME_CHANGED = "画面（任务栏换了任务）"  # bar_ledger: once a reading is kept, a frame showing another name


def start_read(rt, obs):
    """In a start burst (no glyph reference yet, a far bar kept by the ledger): a frame the ledger refused only for
    showing another name than the kept one is an unconfirmed read of the burst, not a stop (Codex p7-nameonly-l34-r1
    finding 2: since the minimap tap no longer reads a burst, the first reference is built at the walk's or the bell's
    start, after the map flow kept the far bar; one OCR miss such as 「找唱诗蓝龙」 must not end the run). ``(obs, judged)``:
    the frame with its own kind back and ``("wait", LEDGER_NAME_CHANGED, None)``; ``(obs, None)`` for anything else.
    The burst then needs START_EXACT reads of the kept name (start_expected), and settle_start judges the deciding
    frame again by its pixels and the ledger (bar_ledger checks its distance too)."""
    kind = getattr(obs, "bar_refused", None)
    kept = getattr(rt, "android_quest_bar", None) if rt is not None else None
    if kind not in MOVE_KINDS or obs.reason != LEDGER_NAME_CHANGED or kept is None \
            or getattr(rt, "android_bar_glyph", None) is not None:
        return obs, None
    # the fix check's records (p7-nameonly-l34-r2): a distance it shows must pass the ledger's own rules (the name
    # check ran before them), and its rows must read as one name (not the name plus another row)
    metres = getattr(obs, "quest_distance", None)
    if metres is not None and (metres < QUEST_MIN_DISTANCE_M or abs(metres - kept[1]) > QUEST_DISTANCE_STEP_M):
        return obs, None
    if shown_name(obs) is None:
        return obs, None
    return replace(obs, kind=kind, bar_refused=None, reason=""), ("wait", LEDGER_NAME_CHANGED, None)


def start_expected(rt, map_id, map_unknown_ok=False, linked=None, recorded=None):
    """The name a start burst's name-only reads must be (settle_start's ``expected``): the far bar the run's ledger
    kept, when it kept one (start_read); else none where (ii) applies (name_only_free); else the record's or the
    linkage's (expected_name)."""
    kept = getattr(rt, "android_quest_bar", None) if rt is not None else None
    if kept is not None:
        return kept[0]
    if name_only_free(map_id, map_unknown_ok):
        return None
    return expected_name(linked, recorded)


def bar_ledger(rt, obs):
    """``obs`` checked against the run's history of a far quest bar (walk review round 2, findings 1 and 2): every
    open-world frame the run classifies (RuntimeIo.observe, teleport.Teleport.hud_verdict) passes here, so no wait,
    restart or retry loop can lose a reading. Only readings of a recognised bar whose name passes by its distance
    alone (tracker_name_denied without a distance) count. Against the last such reading of this run (kept on ``rt``):
    a distance under QUEST_MIN_DISTANCE_M or a change of more than QUEST_DISTANCE_STEP_M makes the observation
    "other" with a fixed reason, and the history keeps the last good reading; once a reading is kept, any frame whose
    tracker shows another quest name (with or without a distance) is "other" too. Anything else is returned
    unchanged."""
    metres = getattr(obs, "quest_distance", None)
    names = [entry for entry in getattr(obs, "regions", ()) if entry != TRACKER_DISTANCE]
    last = getattr(rt, "android_quest_bar", None)
    if names == [GLYPH_MISMATCH]:
        # the name pixels did not match the run's reference (bar_glyph): the frame rules decide (TRACKER_CHANGED with
        # its re-captures on a later frame, GLYPH_START_MISMATCH on a first one; Codex p7-float-u4-r1 finding 3); a
        # distance read on it still answers to the ledger, and nothing is kept from it
        if last is not None and metres is not None and (
                metres < QUEST_MIN_DISTANCE_M or abs(metres - last[1]) > QUEST_DISTANCE_STEP_M):
            return replace(obs, kind="other", bar_refused=obs.kind, reason="画面（任务栏的距离不到 200 米或跳变了）")
        return obs
    if last is not None and names and shown_name(obs) != last[0]:  # once one is kept, any other name (round 3, 1)
        return replace(obs, kind="other", bar_refused=obs.kind, reason=LEDGER_NAME_CHANGED)
    if metres is None or len(names) != 1 or not tracker_name_denied(names[0], None):
        return obs
    if metres < QUEST_MIN_DISTANCE_M:
        why = f"画面（追踪任务的距离不到 {QUEST_MIN_DISTANCE_M} 米）"
    elif last is not None and last[0] != names[0]:
        why = "画面（任务栏换了任务）"
    elif last is not None and abs(metres - last[1]) > QUEST_DISTANCE_STEP_M:
        why = "画面（任务栏的距离跳变了，可能换了任务，或读错了）"
    else:
        rt.android_quest_bar = (names[0], metres)
        from android import far_bar
        far_bar.note_bar(rt)  # the per-account record, when the run knows its map and account (android.far_bar)
        return obs
    return replace(obs, kind="other", bar_refused=obs.kind, reason=why)


# The same-run linkage for a name-only bar on another map (orchestrator 2026-12-05, a second deliberate narrowing of
# move review round 1 item 1): a run that read this quest's bar with a distance of at least QUEST_MIN_DISTANCE_M on
# the map it started on (the far bar kept in bar_ledger), then teleported to another map (note_teleport: the map card
# showed another region before the switch) and confirmed the arrival with a minimap fix near the destination point
# (confirm_link), may decide on that map on a name-only bar of exactly that name, its words not judged (accepted as a
# far bar where its distance was read; the narrowing above, its fourth form since 2026-12-05 21:45): the objective
# cannot be walked into there. Unseen on 3.0 for a tracked quest's bar on 星海 when written; any other bar stops
# (first_frame_rule).
LINK_RADIUS_U = 10.0  # the arrival fix within this of the destination point (teleports land within a few units)


def note_teleport(rt, map_id, point, start_region, destination_region) -> None:
    """Called once the run's own 传送 tap to ``point`` on ``map_id`` went out: the linkage is set up (unconfirmed)
    when the run's ledger keeps a far bar and the map card showed another region than the destination's before the
    switch; when the run kept no far bar, from the account's far-bar record (android.far_bar.recorded) whose map is
    not ``map_id`` (the third deliberate narrowing). Any earlier linkage is dropped, and so is the map the run knew
    it was on (android.far_bar.forget_map)."""
    from android import far_bar
    bar = getattr(rt, "android_quest_bar", None)
    rt.android_bar_link = None
    far_bar.forget_map(rt)
    point = (float(point[0]), float(point[1]))
    if bar is not None:
        if start_region and start_region != destination_region:
            rt.android_bar_link = {"map": map_id, "point": point, "bar": tuple(bar), "confirmed": False,
                                   "source": "run"}
        return
    record = far_bar.recorded(rt)
    if record is not None and record[2] != map_id:
        rt.android_bar_link = {"map": map_id, "point": point, "bar": (record[0], record[1]), "confirmed": False,
                               "source": "record"}


def link_in_place(rt, map_id, point, card_map) -> bool:
    """The linkage to ``map_id`` built from the account's far-bar record without a teleport of this run (orchestrator
    2026-12-06 00:40, case (B) of unit 2: a task starting with the character already at its teleport point, whose own
    pillar the character's marker covers on the map): only when the run kept no far bar itself, the map opened from
    this place showed a region card positively of ``map_id`` (``card_map``: far_bar.region_map of that card), the
    record's map is another map, and the caller has a confident fix hinted with ``point`` within LINK_RADIUS_U of it
    on a frame of this place (android.crystal_tree.TreeRun.at_hub). Confirmed at once (that fix stands for the
    arrival); everything else about the linkage is unchanged. True when built."""
    from android import far_bar
    rt.android_bar_link = None
    if getattr(rt, "android_quest_bar", None) is not None or card_map is None or card_map != map_id:
        return False
    record = far_bar.recorded(rt)
    if record is None or record[2] == map_id:
        return False
    rt.android_bar_link = {"map": map_id, "point": (float(point[0]), float(point[1])), "bar": (record[0], record[1]),
                           "confirmed": True, "source": "record_in_place"}
    return True


def drop_pending_link(rt) -> None:
    """The arrival wait of the teleport that set the linkage up is over: an unconfirmed linkage is dropped (walk
    review link round 1, finding 5: never confirmed later, on another frame)."""
    link = getattr(rt, "android_bar_link", None)
    if link and not link["confirmed"]:
        rt.android_bar_link = None


def confirm_link(rt, map_id, frame, reader) -> None:
    """The arrival confirmed for the run's linkage to ``map_id``: a trusted fix of ``reader`` (that map's) on
    ``frame`` within LINK_RADIUS_U of the destination point. Nothing happens otherwise."""
    link = getattr(rt, "android_bar_link", None)
    if not link or link["confirmed"] or link["map"] != map_id or getattr(reader, "map_id", None) != map_id:
        return
    from navigation.models import NavigationError
    try:
        fix = reader.fix(frame, link["point"], TRACK_SEARCH)
    except NavigationError:
        return
    if fix.reliable and _distance((fix.x, fix.y), link["point"]) <= LINK_RADIUS_U:
        link["confirmed"] = True


def linked_bar(rt, map_id):
    """``(name, metres)`` of the far bar this run linked to ``map_id`` (confirmed arrival), else None."""
    link = getattr(rt, "android_bar_link", None) if rt is not None else None
    return link["bar"] if link and link["confirmed"] and map_id is not None and link["map"] == map_id else None


LINKED_DISTANCE = "传送到另一张地图之后任务栏出现了距离（可能是别的任务，或任务就在这张地图上），没有开始移动"
NAME_ONLY_DENIED = ("没有开始移动：正在追踪的任务名里有一个本工具当作提示的词（例如「前往」「找」），这张地图上又读不到它的距离，"
                    "没法确认离任务目标够远。可以这样做：换一个追踪的任务，或者取消追踪这个任务；"
                    "或者先在这个任务显示距离的那张地图上跑一次走路的任务（之后七天内从别的地图开始也认得它）")


def tracker_name_denied(name: str, quest_distance) -> bool:
    """Whether a quest name read in the tracker stops a walk: any NARRATION_DENY word, unless it is the name of a
    recognised quest bar (``quest_distance``: Observation.quest_distance, set only for one) at least
    QUEST_MIN_DISTANCE_M away, whose words are not judged (the deliberate narrowing above)."""
    if quest_distance is not None and quest_distance >= QUEST_MIN_DISTANCE_M:
        return False
    return any(word in name for word in NARRATION_DENY)


# A quest tracker without a distance row. On 星海 the tracked story quest lies in another map and the tracker shows
# its name alone: phase0/hud-1280x720.png (星海, 大喵's bell remark) reads 「·登上鸣鸣列车」 [126,231,126,23] with
# nothing below it, like the other survey/* frames with that shoreline; on the saved 奇迹大陆 frames the distance is
# read right under the name (name box ~[140,231,112,23]; distance box x 129-146, y 255-256, 60-80 x 20-24). Such a
# first frame is accepted only with positive evidence that the distance row is empty, not merely unread: no OCR row
# at any score in DISTANCE_AREA (relative to the name row's box) and the area's Canny edge fraction at most
# DISTANCE_EDGE_MAX. Over the saved HUD frames (full-frame OCR, .build/android): the 61 name-only 星海 frames
# 0.000-0.049 (a sand/water boundary crossing the row), the 439 frames whose distance was read 0.148-0.236, and the
# one 奇迹大陆 frame whose drawn 「1040米」 OCR missed (m2-rl10b t18) 0.22. A busier background refuses (the safe side).
TRACKER_NAME_MIN_CJK = 4
DISTANCE_AREA = (-16, 1, 76, 27)  # x0, y0 from the name box's left and bottom; x1, y1 likewise
# 0.08 until 12-06 19:5x; then 0.14 (orchestrator, risk 410): by the 星忆晶树 on the round platform the empty row
# read 0.092 and 0.0995 (the platform's floor stripes; tonight's other empty backgrounds 0-0.0773), while drawn
# distances read 0.148-0.236 and the drawn-but-unread one 0.22. A busier ground may still refuse (the safe side).
# 0.17 on 12-10 05:3x for that night only (orchestrator, option A; risk 508): on 主岛's round square (route 3, points
# 17-19) the square's kerb under the tracker reads 0.150 and 0.156 with no OCR row in the area. Back to 0.14 with the
# sticky rule (orchestrator 12-10, decision 1; bar_glyph, STICKY_EDGE_MAX): fresh evidence needs 0.14, a run that has
# established name-only on clean evidence keeps it up to 0.20.
DISTANCE_EDGE_MAX = 0.14


def distance_area(name_box):
    x, y, w, h = name_box
    return (x + DISTANCE_AREA[0], y + h + DISTANCE_AREA[1], x + DISTANCE_AREA[2], y + h + DISTANCE_AREA[3])


def _overlaps(box, area) -> bool:
    x, y, w, h = box
    return x < area[2] and area[0] < x + w and y < area[3] and area[1] < y + h


def edge_fraction(frame, area) -> float | None:
    """The fraction of Canny edge pixels in ``area`` (x0, y0, x1, y1) of ``frame``; None when the area does not lie
    inside the frame."""
    import cv2
    shape = getattr(frame, "shape", None)
    if shape is None or len(shape) != 3 or area[0] < 0 or area[1] < 0 or area[2] > shape[1] or area[3] > shape[0] \
            or area[2] <= area[0] or area[3] <= area[1]:
        return None
    gray = cv2.cvtColor(frame[area[1]:area[3], area[0]:area[2]], cv2.COLOR_BGR2GRAY)
    return float((cv2.Canny(gray, 60, 180) > 0).mean())


def name_only_tracker(rows, frame) -> bool:
    """Whether the quest tracker shows a quest name and positively no distance row: one name row (rows.regions; a
    wrapped name joined, wrapped_name) of at least TRACKER_NAME_MIN_CJK CJK characters, no overlay glyph read at any
    score over the tracker region, and its (last line's) distance row area (distance_area) free of any OCR row and of
    edges (DISTANCE_EDGE_MAX) on ``frame``. Structure only: the name's words are judged by first_frame_rule
    (tracker_name_denied, with the same-run linkage), which every start goes through; until 2026-12-05 a danger word
    here made the evidence false, so the 12-01 bar 「与梅琳和爱斯黛拉对话」 never showed as name-only at all."""
    if frame is None or TRACKER_DISTANCE in rows.regions or len(rows.regions) != (2 if rows.bar_last is not None else 1):
        return False
    name = "".join(rows.regions)
    if _cjk(name) < TRACKER_NAME_MIN_CJK:
        return False
    tracker = dict(HUD_REGIONS)["tracker"]
    if any(_glyph(text) for text, box in rows.raw if _overlaps(box, tracker)):
        return False
    pairs = list(zip(rows.tracker_rows, rows.tracker_raw_boxes or tuple((box,) for _e, box in rows.tracker_rows)))
    named = [(box, parts) for (entry, box), parts in pairs if entry == name]
    own = [rows.bar_last] if rows.bar_last is not None else [box for box, _parts in named]
    if len(own) != 1:
        return False
    if rows.bar_last is None and not _bar_names_fit([(None, None, name, own[0])], NAME_ONLY_X0):  # at the bar's place
        return False
    mine = [own[0]] + [b for _box, parts in named for b in parts] if rows.bar_last is None else [own[0]]
    if rows.bar_last is None and any(_inside(box, tracker) and tracker_name(text) == name
                                     and not any(box is b for b in mine) for text, box in rows.raw):
        return False  # another row (any score) reading the same name: not the bar alone
    area = distance_area(own[0])
    if any(_overlaps(box, area) for _text, box in rows.raw if not any(box is b for b in mine)):
        return False
    edges = edge_fraction(frame, area)
    return edges is not None and edges <= DISTANCE_EDGE_MAX


def _slots():
    labels = tuple(("labels", x - len(label) * LABEL_HALF_CHAR_PX - BLOCK_PX, x + len(label) * LABEL_HALF_CHAR_PX
                    + BLOCK_PX, 73.5, False) for label, x in LABEL_CENTRES)
    return labels + (("hearts", 500, 735, 679.0, False), ("uid", 0, 92, 708.0, False))


HUD_SLOTS = _slots()  # (region, x0, x1, cy, False): where the permanent text always is on the saved frames




# ---- the walk's screen rules, shared with every touch decided on the open world (android.teleport) ----

NAME_ONLY_MAPS = frozenset({"starsea"})  # maps where a name-only tracker may start a walk (route review round 2, 6)


@dataclass(frozen=True)
class Shape:
    """What a walk's first frame fixed: the quest name, the permanent-HUD block layout, and whether the tracker
    showed that name alone (its distance row positively empty)."""
    name: str
    blocks: tuple
    name_only: bool = False
    distance: int | None = None  # the quest bar's metres when the name passed only by tracker_name_denied's narrowing
    lines: tuple = ()  # a linked name-only bar wrapped onto two rows: the rows later frames must show


def tracker_parts(obs):
    """``(names, distances)`` of an observation's quest tracker rows."""
    names = [entry for entry in obs.regions if entry != TRACKER_DISTANCE]
    return names, len(obs.regions) - len(names)


def tracker_kept(obs, shape) -> bool:
    """The tracker still shows ``shape``'s name exactly, at most its distance besides (none on a name-only shape)."""
    names, distances = tracker_parts(obs)
    return names == (list(shape.lines) if shape.lines else [shape.name]) and distances <= (0 if shape.name_only else 1)


def first_frame_rule(obs, reader, map_id, *, map_unknown_ok=False, linked=None, recorded=None):
    """Walker._first_look's decision on one observation (blank captures and the wait's deadline stay with the
    caller): ``("ok", "", Shape)`` for a frame a walk (or a touch on the open world) may start on: the HUD (with at
    most an allowed interaction prompt: MOVE_KINDS), the minimap chevron at its pivot, and the tracker showing one
    quest name and its distance, or, on NAME_ONLY_MAPS only, one name of at least TRACKER_NAME_MIN_CJK characters
    with its distance row positively empty (Observation.name_only); ``("wait", reason, None)`` for a frame the start
    waits through (a blank capture, an ambient remark, a distance neither read nor shown absent);
    ``("stop", reason, None)`` for one it refuses on (a misread before any clean frame, anything else on screen, the
    chevron away, extra tracker text or a NARRATION_DENY word, a name-only tracker on a map not in NAME_ONLY_MAPS or
    not known: ``map_id`` None). ``map_unknown_ok``: with ``map_id`` None, a name-only tracker is accepted as on
    NAME_ONLY_MAPS (only for the minimap tap that opens the map, which commits nothing: the map card then has to show
    星海 positively, android.teleport.Teleport.open_map; route review round 3, finding 9). ``recorded``: the
    account's far-bar record for that tap (android.far_bar.unknown_map_bar), used only with ``map_id`` None and
    ``map_unknown_ok`` and no ``linked``: a name-only bar of exactly its name passes as under a linkage. Reasons are
    fixed text."""
    if obs.kind == "blank":
        return "wait", "没有拿到截图", None
    if obs.kind == TRANSITION:  # the HUD not fully exposed yet (classify): waited through, never decided on
        return "wait", obs.reason or HUD_HIDDEN, None
    # (classify gives no "misread" or "narration" since 2026-12-07: those are the old rule's, in shadow only)
    if obs.kind not in MOVE_KINDS:
        return "stop", f"开始时画面不是干净的大世界（{obs.reason or '认不出的画面'}），没有开始移动", None
    if not reader.present(obs.frame):
        return "stop", "没有在默认位置认出小地图（界面布局可能改过，或被挡住了），没有开始移动", None
    names, distances = tracker_parts(obs)
    if GLYPH_MISMATCH in names:
        # the run's glyph reference does not match (bar_glyph): never decided on; waited through like a text-class
        # frame within the caller's start wait, then refused (Codex p7-float-u4-r1 finding 3; risk 430)
        return "wait", GLYPH_START_MISMATCH, None
    quest_distance = getattr(obs, "quest_distance", None) if distances == 1 else None
    shown, evidence = shown_name(obs), bool(getattr(obs, "name_only", False))
    # linked: linked_bar for map_id (the caller's run). On that map a distance row stops (the bar is not the one the
    # linkage was made for); a name-only bar of exactly its name, with positive name-only evidence, passes with the
    # far bar's narrowing; ambient narration over it is waited through.
    if linked is None and recorded is not None and map_id is None and map_unknown_ok and not distances:
        linked = recorded  # the far-bar record for the map-opening tap (android.far_bar; the third narrowing)
    if linked is not None and distances:
        return "stop", LINKED_DISTANCE, None
    if linked is not None and obs.kind in MOVE_KINDS and evidence and shown == linked[0]:
        # the recorded far bar's exact name: its words are not judged (accepted as a far bar where its distance was
        # read; the narrowing's second part)
        if linked[1] is None or linked[1] < QUEST_MIN_DISTANCE_M or _cjk(shown) < TRACKER_NAME_MIN_CJK:
            return "stop", "开始时任务栏的位置有多余的文字，不是干净的大世界，没有开始移动", None
        return "ok", "", Shape(shown, obs.blocks, True, None, tuple(names) if len(names) == 2 else ())
    if obs.kind in MOVE_KINDS and distances == 0 and evidence and shown is not None and len(names) in (1, 2) \
            and _cjk(shown) >= TRACKER_NAME_MIN_CJK and name_only_free(map_id, map_unknown_ok) \
            and not any(word in shown for word in TAP_WORDS):
        # (ii), the maintainer 2026-12-07 10:48 ("(ii) 加补充"): on 星海 a positively recognised name-only bar is
        # accepted whatever its words and without the record: on every saved frame a name-only bar stood on 星海 and
        # the quest elsewhere (lead 31's evidence, 12-07); the glyph reference and NAME_ONLY_LOST stop on any change
        # later. (map_unknown_ok: no product caller since the supplement; the map inputs use map_input_rule.)
        return "ok", "", Shape(shown, obs.blocks, True, None, tuple(names) if len(names) == 2 else ())
    if not names and not distances and obs.kind in MOVE_KINDS:
        return "wait", NO_QUEST_TRACKED, None  # nothing tracked: never a start (the refusal unchanged, its words fixed)
    if len(names) > 1 or distances > 1 or any(tracker_name_denied(name, quest_distance) for name in names):
        if distances == 0 and obs.kind in MOVE_KINDS and evidence and shown is not None \
                and tracker_name_denied(shown, None):
            return "stop", NAME_ONLY_DENIED, None  # a name-only bar with a danger word, no linkage (plain words)
        return "stop", "开始时任务栏的位置有多余的文字，不是干净的大世界，没有开始移动", None
    if obs.kind in MOVE_KINDS and len(names) == 1 and distances == 1:
        narrowed = any(word in names[0] for word in NARRATION_DENY)  # passed only as a far quest bar's name
        return "ok", "", Shape(names[0], obs.blocks, False, quest_distance if narrowed else None)
    if obs.kind in MOVE_KINDS and len(names) == 1 and distances == 0 and obs.name_only \
            and _cjk(names[0]) >= TRACKER_NAME_MIN_CJK:
        if map_id not in NAME_ONLY_MAPS and not (map_id is None and map_unknown_ok):
            return "stop", ("任务栏只显示任务名、没有距离；只在星海认这种任务栏（这里不是星海，或还不知道在哪张地图），"
                            "没有开始移动"), None
        return "ok", "", Shape(names[0], obs.blocks, True)
    return "wait", "开始时一直没有等到干净的大世界画面（任务栏没有显示任务名和距离，或旁白没有消失），没有开始移动", None


def map_input_rule(obs, reader):
    """The supplement to (ii) (the maintainer 2026-12-07 10:48, "(ii) 加补充"): what the minimap tap and the map flow's
    waits (Teleport.clean_hud with bar=False, Teleport.hud_verdict with bar=False) need of an open-world frame. The
    quest bar's name rule exists so that the walk does not carry the character into a quest's trigger; opening the map,
    the taps on the map page and the teleport do not move the character through the world, so the bar's name evidence
    (the record, the linkage, the name-only acceptance, the start burst, the far bar's ledger) gates joystick gestures
    and the bell only. Kept here: the HUD positively recognised and exposed (classify: stop screens and blocking
    structure "other", a transition waited through), the minimap chevron at its pivot, and nothing in the tracker
    reading as a tap prompt (TAP_WORDS, an overlay glyph over the tracker). A frame the ledger refused (bar_refused)
    is judged by its own kind. ``(verdict, reason, None)`` like first_frame_rule."""
    kind = getattr(obs, "bar_refused", None) or obs.kind
    if kind == "blank":
        return "wait", "没有拿到截图", None
    if kind == TRANSITION:
        return "wait", obs.reason or HUD_HIDDEN, None
    if kind not in MOVE_KINDS:
        return "stop", f"画面不是干净的大世界（{obs.reason or '认不出的画面'}）", None
    if not reader.present(obs.frame):
        return "stop", "没有在默认位置认出小地图（界面布局可能改过，或被挡住了）", None
    tracker = dict(HUD_REGIONS)["tracker"]
    if any(word in str(entry) for entry, _box in getattr(obs, "tracker_rows", ()) or () for word in TAP_WORDS) \
            or any(word in str(entry) for entry in obs.regions for word in TAP_WORDS) \
            or any(_glyph(text) for text, box in getattr(obs, "raw", ()) or () if _overlaps(box, tracker)):
        return "stop", "任务栏的位置上有要人点的文字或标记", None
    return "ok", "", None


def name_only_free(map_id, map_unknown_ok=False) -> bool:
    """Where a positively recognised name-only bar starts without the record or the deny list ((ii), adopted 12-07): the
    maps of NAME_ONLY_MAPS, and the map-opening tap from a map not known yet (map_unknown_ok)."""
    return map_id in NAME_ONLY_MAPS or (map_id is None and map_unknown_ok)


# Tap prompts never part of a quest name: a name-only bar reading one is not accepted by (ii) (lead 31's own narrowing;
# 对话/交谈 cannot be listed: 「与梅琳和爱斯黛拉对话」 is a real quest shown name-only on 星海, 12-01)
TAP_WORDS = ("点击", "点按")
NAME_ONLY_START = ("任务栏追踪的任务是「{name}」，只显示名字、没有距离：它不在星海，所以照常移动；之后每张图都要保持只显示这个名字，"
                   "出现距离、换了任务或被挡住就停下，什么都不点。")
# Also what a frame shows when OCR misses the bar on bright ground (12-05 23:xx by the 星忆晶树, two frames): the words
# say both.
NO_QUEST_TRACKED = ("任务栏上没有读到追踪的任务（没有追踪任务，或这几张图上没读出来）：现在还不支持在没有追踪任务时走路，"
                    "请先追踪一个任务再试；没有开始移动")
TRACKER_CHANGED = "大世界界面上的任务栏文字变了（可能出现了新的提示或任务），已停止所有输入"
NAME_ONLY_LOST = "任务栏距离那一行不能再确认是空的（追踪的任务可能出现在这张地图上），已停止所有输入"
# later_frame_rule's reasons of the text class (orchestrator 12-06 19:4x): the walk captures once more before stopping
TEXT_CLASS_LATER = (TRACKER_CHANGED, NAME_ONLY_LOST)
# Re-captures in a row for text-class reasons before the walk stops (orchestrator 12-06 20:0x: three frames in all; at
# 19:54 by the tree the bar read empty, then without its first character, on two frames running)
TEXT_RECAPTURES = 2






def later_frame_rule(obs, reader, shape, last_distance=None, *, distance_recapture=False):
    """What Walker._look stops on at first sight on a frame after the first (``shape``: first_frame_rule's; None
    before there is one): ``("stop", reason)`` for an open-world frame (MOVE_KINDS, narration, misread) whose minimap
    chevron is gone, whose tracker is not ``shape``'s any more (another name, a distance appearing on a name-only
    shape, a second one), whose name-only evidence is gone on a frame a step could be decided on (the distance row no
    longer positively empty), or with a permanent-HUD text block neither the first frame nor the HUD's slots have;
    ``("ok", "")`` otherwise: the caller then goes by the frame's kind (move, wait through narration, recapture after
    a misread, stop on anything else). On a shape whose name passed only by the quest bar's distance (Shape.distance),
    also ``("stop", reason)`` for a distance read under QUEST_MIN_DISTANCE_M or changed by more than
    QUEST_DISTANCE_STEP_M from ``last_distance`` (the last one read in this walk; the shape's own when None), and for a
    frame a step could be decided on with no distance read, unless ``distance_recapture`` (the walker: one recapture,
    then stop)."""
    if obs.kind not in MOVE_KINDS:  # the caller goes by the kind (no "narration"/"misread" from classify any more)
        return "ok", ""
    if not reader.present(obs.frame):
        return "stop", "小地图上的位置标记不见了（可能有东西挡住了大世界），已停止所有输入"
    if shape is not None and shape.name_only and (getattr(obs, "glyph", None) or {}).get("sticky_distance"):
        return "stop", STICKY_DISTANCE  # a distance row read once name-only was established: no re-capture (bar_glyph)
    if shape is not None and not tracker_kept(obs, shape):
        return "stop", TRACKER_CHANGED
    if shape is not None and shape.name_only and obs.kind in MOVE_KINDS and not obs.name_only:
        return "stop", NAME_ONLY_LOST
    if shape is not None and shape.distance is not None:
        metres = getattr(obs, "quest_distance", None)
        last = shape.distance if last_distance is None else last_distance
        if metres is not None and metres < QUEST_MIN_DISTANCE_M:
            return "stop", f"追踪任务的距离不到 {QUEST_MIN_DISTANCE_M} 米了，已停止所有输入"
        if metres is not None and abs(metres - last) > QUEST_DISTANCE_STEP_M:
            return "stop", "任务栏的距离跳变了（可能换了任务，或读错了），已停止所有输入"
        if metres is None and obs.kind in MOVE_KINDS and not distance_recapture:
            return "stop", "这张图上没有读到追踪任务的距离，已停止所有输入"
    return "ok", ""


# 大喵's bell reminder (until the bell is rung on that game day): read without its speaker while it fades (12-06
# 18:37 by 无界枢纽: 「暖暖，星之铃似乎在闪烁呢！摇动它试试」, 「大喵」 not read). The line or its start, at least
# BELL_REMINDER_MIN characters, at the narration place, counts as narration then (orchestrator 12-06 18:4x, C).
BELL_REMINDER = "暖暖星之铃似乎在闪烁呢摇动它试试吧"
BELL_REMINDER_MIN = 10


def bell_reminder(joined) -> bool:
    text = re.sub(r"[\s，。！？、,.!?…]", "", str(joined))
    return len(text) >= BELL_REMINDER_MIN and BELL_REMINDER.startswith(text)


GLYPH_REASON = "画面上有继续或点击的标记"  # a tap marker: structural (no re-capture), not of the text class


def shown_rows(rows) -> tuple:
    """(text, box) rows for a text-class verdict's diagnostic: never one overlapping the UID corner (HUD_REGIONS)."""
    uid = dict(HUD_REGIONS)["uid"]
    return tuple((str(text), list(box)) for text, box in rows if not _overlaps(box, uid))


def narration_verdict(rows) -> str:
    """"" when ``rows`` (text outside the HUD regions, at least one) are one ambient remark; otherwise why not (a fixed
    Chinese text, no OCR text)."""
    if not all(_inside(box, SUBTITLE_BAND) for _text, box in rows):
        return "大世界以外的文字（可能是提示、横幅、任务或交互按钮）"
    if any(_glyph(text) for text, _box in rows):
        return GLYPH_REASON
    labels = [(text, box) for text, box in rows if _inside(box, LABEL_ZONE) and box[3] <= 45]
    line = sorted(((box[0], box[1] + box[3] / 2, text, box) for text, box in rows if (text, box) not in labels))
    joined = "".join(re.sub(r"\s", "", text) for _x, _y, text, _b in line)  # the line as one text: 现在点 + 击屏幕
    if any(word in text for text in (joined, *(text for text, _box in labels)) for word in NARRATION_DENY):
        return "画面下方像是要点击的提示、对话、任务或指引的文字"
    speakerless = not labels and bell_reminder(joined)  # its speaker not read (fading): orchestrator 12-06, C
    if not speakerless and (len(labels) != 1 or labels[0][0].strip() not in AMBIENT_SPEAKERS):
        return "画面下方的文字没有已知的旁白说话人（可能是对话）"
    if not line:
        return "画面下方的文字不像一行环境旁白"
    if max(y for _x, y, _t, _b in line) - min(y for _x, y, _t, _b in line) > LINE_MERGE_PX:
        return "画面下方有不止一行文字（可能是对话或选项）"
    for (_x0, _y0, _t0, first), (_x1, _y1, _t1, second) in zip(line, line[1:]):
        if second[0] - (first[0] + first[2]) > LINE_GAP_PX:
            return "画面下方的文字分成了几块（可能是选项）"
    centre = sum(y for _x, y, _t, _b in line) / len(line)
    if not LINE_Y[0] <= centre < LINE_Y[1] or (labels and labels[0][1][1] + labels[0][1][3] / 2 >= centre):
        return "画面下方的文字不在环境旁白的位置"
    if len(joined) > LINE_MAX_CHARS:
        return "画面下方的文字太长，不像一句环境旁白"
    return ""


def classify_text(screen, recognize, frame=None) -> Verdict:
    """The old screen rule (until 2026-12-07; since then only the shadow of classify, run on the same OCR pass).
    The Verdict for one frame, from android.actions.read_screen's ``screen`` and ``recognize`` on it: "hud"
    when the HUD is positively recognised and no text is read outside the HUD's own text regions (each region matching
    its pattern); "hud_prompt" when the only other text is one interaction prompt in its column with the seen shape on
    ``frame`` (prompt_verdict; never without the frame); "narration" when the only such text is one ambient remark
    (narration_verdict); otherwise "other" with a fixed description (what OCR read is never part of it). The quest
    tracker's text is returned for the walk to compare with its first frame, and on a "hud" or "hud_prompt" verdict
    whether ``frame`` (the image OCR read) shows the tracker's name with its distance row positively empty
    (name_only_tracker; never without the frame)."""
    from android import actions, pages
    if screen.kind == actions.DUPLICATE_LOGIN_KIND:  # stops the walk like any "other" frame, with the fixed message
        return Verdict("other", screen.reason)
    if screen.kind != "hud":
        what = pages.SCREEN_KINDS.get(screen.kind, "认不出的画面")
        return Verdict("other", f"{what}（{screen.reason}）" if screen.reason else what)
    result = recognize(SCREEN_TEXT)
    if result is None:
        return Verdict("other", "画面（画面文字的检查没能完成）")
    return text_verdict(read_rows(result), frame)


def text_verdict(rows, frame=None) -> Verdict:
    """classify_text's decision on a "hud" frame's full-frame OCR rows (read_rows), the old rule's part after
    read_screen."""
    regions, blocks = rows.regions, rows.blocks
    if rows.labels < MIN_LABELS:  # positive evidence from this pass itself, not only read_screen's label check
        return Verdict("other", "画面（全画面文字里没有在原位读到大世界的快捷栏）", regions, blocks, text=())
    if rows.foreign_uid:  # never an allowed block of the walk's first frame, never waited through as a misread
        return Verdict("other", "画面（左下角 UID 的位置之外还读到了像 UID 的文字）", regions, blocks)
    prompts = ()
    labels = tuple((box[0], box[1], box[0] + box[2], box[1] + box[3]) for _text, box in rows.world_labels)
    if len(labels) > WORLD_LABELS_MAX:
        return Verdict("other", f"大世界里同时有 {WORLD_LABELS_MAX} 个以上的小标签", regions, blocks,
                       text=shown_rows(rows.world_labels))
    if rows.pickups:  # a pickup notice: paused while it shows (pickup_notice's note)
        if rows.column or len(rows.pickups) > PICKUP_MAX or rows.misread \
                or (rows.outside and narration_verdict(rows.outside)):
            return Verdict("other", "拾取提示之外还有别的文字（可能是提示、横幅或按钮）", regions, blocks,
                           text=shown_rows((*rows.outside, *rows.column)))
        return Verdict("narration", "", regions, blocks, quest_distance=rows.quest_distance, world_labels=labels)
    if rows.column:  # the interaction-prompt column: one prompt of the seen shape, and nothing else beyond the HUD
        why, prompts = prompt_verdict(rows.column, frame)
        if why:
            return Verdict("other", why, regions, blocks)
        if rows.outside or labels:
            return Verdict("other", "交互提示之外还有别的文字（可能是旁白、提示、横幅或按钮）", regions, blocks,
                           text=shown_rows((*rows.outside, *rows.world_labels)))
    if rows.outside:
        outside = without_top_notice(without_place_banner(rows.outside))
        why = (narration_verdict(outside) if outside else "") if not rows.misread \
            else "大世界的界面文字读错了，同时还有别的文字"
        return Verdict("narration", "", regions, blocks, quest_distance=rows.quest_distance,
                       world_labels=labels) if not why else \
            Verdict("other", why, regions, blocks, text=None if why == GLYPH_REASON else shown_rows(rows.outside))
    if rows.misread:  # the distance read on it still counts for the far-bar checks (later_frame_rule)
        return Verdict("misread", "大世界常驻界面的文字没有按原样读出", regions, blocks,
                       quest_distance=rows.quest_distance, misread_rows=rows.misread_rows)
    return Verdict("hud_prompt" if prompts else "hud", "", regions, blocks, name_only_tracker(rows, frame), prompts,
                   rows.fragments, rows.quest_distance, labels)


# ---- the walk's screen rule since 2026-12-07 (the maintainer: "采用", 00:55) ----
# It replaces the reviewed guard "any text outside the known HUD stops" (move review round 1 and its later
# narrowings; that rule is classify_text, kept as the shadow). A frame is good for a step when:
# 1. the open-world HUD is positively recognised as present and exposed without OCR: read_screen's "hud" (the
#    duck lit, the label row, no stop screen, quit dialog, popup close mark, back arrow or skip banner), the masked
#    pixel templates of android.walk_hud (the duck, the three minimap-side buttons, the jump key, the five shortcut
#    icons; the bell only for a bell press: Walker._check_controls, crystal_route) and the minimap's cyan chevron at
#    its pivot. A frame failing only the pixels is a transition (in the air, an element fading in): waited through
#    up to HUD_WAIT_S, never decided on;
# 2. no recognised blocking structure: read_screen's (above), an overlay glyph (continue/tap marker) beyond the HUD
#    regions, and an action word (ACTION_WORDS) anywhere but the quest tracker, read by the full-frame pass at any
#    score, adjacent pieces joined (merge_fragments): stop at once, structural (never re-captured);
# 3. nothing readable within the clearance of the gesture's contact points (contacts_clear: the joystick ring; the
#    jump key when the step jumps; the bell point for a bell press; teleport.prompt_clear for the map flow's taps):
#    the OCR pass is the walk's one full-frame pass (SCREEN_TEXT): every row it returned with a box, at any score,
#    adjacent ones merged (Verdict.fragments), except the rows read as a HUD region's own text in its form (the label
#    row's labels in place, the 心誓 bar, the UID in its slot, the ping, the 2ND badge, the quest tracker's rows:
#    Rows.hud_own) and, as before, the 心誓 bar's dropped pieces and the HUD icons' own readings (fragments_clear);
#    plus an interaction prompt's drawn extent. Text there on the joystick (the contact of every step) makes the
#    frame a transition (a pickup notice fades); the jump key's and the bell's are checked before the gesture
#    (Walker._check_controls: stop);
# 4. the quest bar: first_frame_rule / later_frame_rule as before, the name read by its glyph pixels against the
#    run's reference once the run has one (bar_glyph, establish_glyph).
# World text elsewhere (labels such as 点亮, narration, toasts, place banners, pickup notices, interaction prompts)
# is logged (Verdict.world) and ignored.
ACTION_WORDS = ("点击", "点按", "继续", "跳过", "领取", "确认", "选择", "对话", "开始", "完成")
ACTION_REASON = "画面上有要人点的文字（点击、继续、跳过、领取、确认一类）"
TRANSITION = "transition"
# A recognised wait (risk 496): the toast 「星忆晶树暂无可凝结的星光结晶……」 that the 星忆晶树 shows to a character passing
# it, with a purple glow along the screen's edges that dims the HUD (the duck: read_screen does not see the open world).
# Five or six walks stopped on it in three days (12-08 20:57, 12-10 00:13 and 00:29 among them). A frame read_screen
# finds no open world on for one of NOTICE_SCREENS' reasons, or one the HUD's pixels are hidden on (a transition),
# whose full-frame OCR shows the toast exactly in its place (tree_notice: top_notice, the 12-06 example) is a NOTICE:
# nothing is decided or sent on it, and it is waited through up to NOTICE_WAIT_S from its first frame in a row (then
# the walk stops, frame saved); every frame in it is still judged whole.
# Since risk 541 (12-10 17:01, route 2) also over the exposed HUD (classify), its own dots no continue mark there.
NOTICE = "notice"
NOTICE_SCREENS = ("大世界的鸭子图标被压暗了，前面可能有认不出的弹窗", UNRECOGNISED)
NOTICE_WAIT_S = 40.0
NOTICE_REASON = "星忆晶树的通知（暂无可凝结的星光结晶）"
NOTICE_STOP = f"星忆晶树的通知 {NOTICE_WAIT_S:.0f} 秒还没有过去，已停止所有输入"
HUD_WAIT_S = 5.0  # a transition is waited through this long (from its first frame in a row), then the walk stops
HUD_HIDDEN = "大世界的界面没有完整露出"
# A float's frame in the air that neither the duck nor a back arrow was recognised on (device 12-10 06:55:07, route 3
# the float from point 21 to 22: gliding, the jump key showing the umbrella and a descend key below it, the duck not
# matched): within the landing's deadline it is a frame in the air like one without the jump key (nothing sent on it,
# the landing still the first frame a step could be decided on with the jump key back, by FLOAT_LAND_WAIT_S from the
# lift); outside a landing, and any other unrecognised reason, it stops as before.
AIRBORNE_UNRECOGNISED = "认不出的画面（认不出当前画面（既不是大世界也不是带返回箭头的页面））"
# The full-frame pass is seen working on the frame itself when it reads at least this many of the label row's labels
# in place (Rows.read_labels): nothing read near a contact means something only from a pass that reads. The old rule
# needed MIN_LABELS (7 of 9); one is enough evidence that the pass ran on this image.
PASS_LABELS = 1
PASS_SILENT = "画面（全画面文字识别没有在原位读到大世界快捷栏的任何文字，不能确认触点旁边没有文字）"
# Risk 545: a silent pass is read again (12-10 18:25, route 3 after its last step: the pass read none of the labels on
# the device; offline the same saved frame read 7 of 9 in place three times, the four captures 0.6-3.9 s after it 6-7
# each, and 772 of 773 kept decision frames of ten runs that day at least 2, one 0 that the device had read). The rule
# itself stays: nothing read near a contact means something only from a pass seen working on that very image. What
# changes is the handling: the walker (start and every later frame) captures again, nothing sent, PASS_REREAD_S apart,
# and only PASS_SILENT_READS silent passes in a row stop, as before (final); any other frame in between ends the row.
PASS_SILENT_READS = 3
PASS_REREAD_S = 0.8
JOYSTICK_TEXT = "移动要用的摇杆旁边有文字"
# A pickup notice by the joystick (pickup_only; risk 507): walking route 3 on 12-10 05:14 the crystal's two stacked
# rows 「星光结晶×1」「星光微尘×1」 showed about 6 s, past HUD_WAIT_S, and the walk stopped. A row of transitions that are
# all such frames is waited through up to PICKUP_WAIT_S instead (nothing decided or sent, never tapped). At 05:20 the
# next stretch stopped the same way after collecting a 星之魄: the row began with another transition (its frame not
# kept) and went on with a pickup notice; so each run in a row has its own bound (a pickup notice's PICKUP_WAIT_S,
# anything else's HUD_WAIT_S from its run's first frame) and the row as a whole HUD_WAIT_S + PICKUP_WAIT_S.
PICKUP_TEXT = "移动要用的摇杆旁边有拾取提示"
PICKUP_WAIT_S = 20.0  # 12 until 12-10 (lead 54): by a shell lamp the dust notices queued for about 15 s (05:46)
PICKUP_STOP = f"移动要用的摇杆旁边的拾取提示 {PICKUP_WAIT_S:.0f} 秒还没有消失，已停止所有输入"
HUD_WAIT_STOP = f"大世界的界面 {HUD_WAIT_S:.0f} 秒没有完整露出（可能在空中、界面正在淡入，或有东西盖住了界面），已停止所有输入"
# The game's own HUD changes for a few seconds (risk 536; route 1, 12-10 15:05:28-32, no input since the step before):
# the top-right row folded by itself (not even its left 「›」 shown), so read_screen saw the lit duck but not the
# label row (actions.HUD_TEXT_UNREAD); two captures entirely black (every pixel 0) in between; folded again; a minute
# later the HUD standard again with the time of day changing fast. Such frames are transitions (nothing decided or
# sent, never tapped; the row's fold arrow least of all): waited through up to HUD_WAIT_S, then the walk stops with
# the resumable "hud_wait" class (route_resume: a clean open-world frame within RESUME_HUD_WAIT_S, counted in the five).
HUD_ROW_UNREAD = f"{HUD_HIDDEN}（右上角那一排的文字没有读到）"
BLACK_FRAME = f"{HUD_HIDDEN}（画面全黑）"
BLACK_MAX = 8  # a black frame: no pixel brighter than this (the two 15:05 captures: all 0)


# A landed float's class (the orchestrator 12-10, item 3; walking lead 62's long-hold flights): "long" when the first
# frame after the lift already shows the jump key's ground template (the float ended during the hold and the
# character ran on), "short" when frames in the air were seen and the flight covered under SHORT_CLASS_FRACTION of
# the model (the horizontal movement stopped early while the key still showed the air icon), else "normal". By
# distance, not by time in the air (a flight downhill hangs longer). Counted per walk (Walker.float_classes), summed in
# the route's report and kept per game account (route_resume.record_classes); nothing is decided on it.
# Risk 544: "very_short" when frames in the air were seen and the flight covered under VERY_SHORT_CLASS_FRACTION of
# the model (12-10 18:12, route 3 point 32 to 33: hold 2.914 s, 6.6 of 13.2 units, 50 %, four frames in the air to
# 3.9 s), its own kind, outside the measured "short" ones (82-89 %); nothing more is decided on it.
FLOAT_CLASSES = {"normal": "正常", "short": "短", "long": "长", "very_short": "很短"}
SHORT_CLASS_FRACTION = 0.92
VERY_SHORT_CLASS_FRACTION = 0.7


def float_class(air_frames, along, predicted) -> str:
    """The class (FLOAT_CLASSES key) of a landed float: its frames in the air after the lift, the distance along its
    line and the model's distance."""
    if not air_frames:
        return "long"
    if along < VERY_SHORT_CLASS_FRACTION * predicted:
        return "very_short"
    return "short" if along < SHORT_CLASS_FRACTION * predicted else "normal"


def airborne(obs) -> bool:
    """Whether a landing loop's frame shows the character in the air: the jump key's ground template missing on a
    captured frame, or the gliding frame neither the duck nor a back arrow was recognised on (AIRBORNE_UNRECOGNISED)."""
    from android import walk_hud
    if obs.reason == AIRBORNE_UNRECOGNISED:
        return True
    return obs.kind in (*MOVE_KINDS, TRANSITION) and obs.frame is not None and "jump" in walk_hud.missing(obs.frame)


def black_frame(frame) -> bool:
    """Whether ``frame`` (a 1280x720 capture) is entirely black (BLACK_MAX)."""
    return _usable(frame) and int(frame.max()) <= BLACK_MAX


def _region_of(box):
    return next((name for name, area in HUD_REGIONS if _inside(box, area)), None)


def shadow_of(verdict) -> dict:
    """The old rule's verdict for the step records: its kind and reason, and whether it would have let a step be
    decided (a move kind with the joystick clear by its own fragments, as Walker._check_controls judged it), and
    whether its refusal was of the text class (re-captured, never decided on)."""
    accept = verdict.kind in MOVE_KINDS and contacts_clear(verdict)
    return {"kind": verdict.kind, "reason": verdict.reason, "accept": bool(accept),
            "text_class": verdict.text is not None}  # the old rule would have captured again (12-06 19:4x)


def dimmed_pickup(rows) -> bool:
    """Whether a frame read_screen finds no open world on (NOTICE_SCREENS: the duck dimmed, or nothing recognised)
    shows the HUD faded under pickup notices (risk 507; route 3, 12-10 05:34 and 05:38: the HUD half transparent for a
    moment with two or three pickup rows): 1 to PICKUP_MAX pickup notice rows, the HUD's label row read in place (at
    least PASS_LABELS labels: the HUD is there), nothing else beyond the HUD, no prompt column, no misread HUD block
    and no action word anywhere. Such a frame is a transition with PICKUP_TEXT (waited through up to PICKUP_WAIT_S)."""
    return 1 <= len(rows.pickups) <= PICKUP_MAX and len(rows.read_labels) >= PASS_LABELS and not rows.outside \
        and not rows.column and not rows.misread \
        and not any(word in text for text, _box in rows.raw for word in ACTION_WORDS)


def tree_notice(raw) -> bool:
    """Whether OCR rows ``raw`` ((text, [x, y, w, h])) show the 星忆晶树's toast (NOTICE): one row that is exactly
    TOP_NOTICE_TEXT in the top-notification place (top_notice)."""
    return any(top_notice(text, box) for text, box in raw)


def classify(screen, recognize, frame=None) -> Verdict:
    """The walk's screen rule (see the note above): "hud" / "hud_prompt" (a step may be decided on it; hud_prompt:
    an interaction prompt of the seen shape, its extent in ``prompts``), "transition" (wait, nothing decided) or
    "other" (stop, ``reason`` a fixed Chinese text; ``text`` is never set: no text-class re-capture comes from here).
    The old rule (classify_text) runs on the same OCR pass; its verdict is ``shadow``. ``frame``: the image OCR read
    (without it the HUD cannot be recognised: a transition)."""
    from android import actions, pages, walk_hud
    from android.minimap import chevron_at_pivot
    if screen.kind == actions.DUPLICATE_LOGIN_KIND:
        verdict = Verdict("other", screen.reason)
        return replace(verdict, shadow=shadow_of(verdict))
    if screen.kind == "unknown" and (screen.reason == actions.HUD_TEXT_UNREAD
                                     or (screen.reason == actions.UNRECOGNISED and black_frame(frame))):
        verdict = Verdict(TRANSITION, HUD_ROW_UNREAD if screen.reason == actions.HUD_TEXT_UNREAD else BLACK_FRAME)
        return replace(verdict, shadow=shadow_of(verdict))  # risk 536: the game's own HUD change, waited through
    if screen.kind == "unknown" and screen.reason in NOTICE_SCREENS:
        seen = recognize(SCREEN_TEXT)
        if seen is not None and tree_notice(read_rows(seen).raw):
            verdict = Verdict(NOTICE, NOTICE_REASON)
            return replace(verdict, shadow=shadow_of(verdict))
        if seen is not None and dimmed_pickup(read_rows(seen)):
            verdict = Verdict(TRANSITION, PICKUP_TEXT)
            return replace(verdict, shadow=shadow_of(verdict))
    if screen.kind != "hud":
        what = pages.SCREEN_KINDS.get(screen.kind, "认不出的画面")
        verdict = Verdict("other", f"{what}（{screen.reason}）" if screen.reason else what)
        return replace(verdict, shadow=shadow_of(verdict))
    result = recognize(SCREEN_TEXT)
    if result is None:
        verdict = Verdict("other", "画面（画面文字的检查没能完成）")
        return replace(verdict, shadow=shadow_of(verdict))
    rows = read_rows(result)
    old = text_verdict(rows, frame)
    if len(rows.read_labels) < PASS_LABELS:  # the pass itself must be seen working: clause 3 rests on what it read
        return Verdict("other", PASS_SILENT, rows.regions, rows.blocks, shadow=shadow_of(old))
    beyond = [(text, box) for text, box in rows.raw if text.strip() and _region_of(box) is None]
    own = rows.hud_own
    fragments = merge_fragments([(text, box) for text, box in rows.raw
                                 if text.strip() and not any(box is mine for mine in own)])
    common = dict(regions=rows.regions, blocks=rows.blocks, quest_distance=rows.quest_distance,
                  shadow=shadow_of(old), world=shown_rows(beyond), tracker_rows=rows.tracker_rows, raw=rows.raw,
                  fragments=fragments)
    # risk 541: the 星忆晶树's toast's own dots (「……」) are no continue mark; any other row's glyph stays final
    if any(_glyph(text) and _region_of(box) is None for text, box in without_top_notice(rows.outside)):
        return Verdict("other", GLYPH_REASON, **common)
    tracker = dict(HUD_REGIONS)["tracker"]
    words = merge_fragments([(text, box) for text, box in rows.raw if text.strip() and not _inside(box, tracker)])
    if any(word in text for _extent, text in words for word in ACTION_WORDS):
        return Verdict("other", ACTION_REASON, **common)
    if tree_notice(rows.raw):  # risk 541: waited through with the HUD shown too (12-10 17:01, route 2 by the tree)
        return Verdict(NOTICE, NOTICE_REASON, **common)
    hidden = walk_hud.missing(frame) if _usable(frame) else ("frame",)
    if not hidden and not chevron_at_pivot(frame):
        hidden = ("minimap",)
    if hidden:
        return Verdict(TRANSITION, f"{HUD_HIDDEN}（{'、'.join(hidden)}）", **common)
    prompts = ()
    if rows.column:
        why, found = prompt_verdict(rows.column, frame)
        prompts = () if why else found  # another shape: world text, judged by its rows near the contacts only
    return Verdict("hud_prompt" if prompts else "hud", "", name_only=name_only_tracker(rows, frame),
                   prompts=prompts, **common)


def joystick_wait(obs):
    """The walker's view of ``obs``: a frame a step could be decided on (MOVE_KINDS) with something readable within the
    joystick's clearance (contacts_clear: the contact of every step) is a transition (JOYSTICK_TEXT: waited through
    up to HUD_WAIT_S, nothing decided; a pickup notice fades). Only the walker applies it: the map flow's taps and
    the bell pairs check their own contact's clearance (teleport.prompt_clear; Codex p7-float-u4-r1 finding 6)."""
    if obs.kind in MOVE_KINDS and not contacts_clear(obs):
        return replace(obs, kind=TRANSITION, reason=PICKUP_TEXT if pickup_only(obs) else JOYSTICK_TEXT)
    return obs


def pickup_only(obs) -> bool:
    """Whether ``obs`` fails the joystick's clearance (contacts_clear) only for pickup notices (pickup_notice: an
    item's name and count in PICKUP_ZONE, at most PICKUP_MAX of them), and passes it without them."""
    fragments = tuple(getattr(obs, "fragments", ()) or ())

    def box(row):
        return row[0][0], row[0][1], row[0][2] - row[0][0], row[0][3] - row[0][1]
    pickups = tuple(row for row in fragments if pickup_notice(re.sub(r"\s", "", row[1]), box(row)))
    # a stacked row whose count OCR dropped (12-10 05:31: 「星光微尘」 under 「星光微尘×1」): the item's name alone, in
    # the zone, no action word, stacked on a full notice row of the same frame (left edges within PICKUP_COLUMN_PX,
    # tops one or two PICKUP_PITCH_PX apart, within PICKUP_COLUMN_PX)
    def stacked(row, full):
        dy = abs(row[0][1] - full[0][1])
        return abs(row[0][0] - full[0][0]) <= PICKUP_COLUMN_PX \
            and any(abs(dy - k * PICKUP_PITCH_PX) <= PICKUP_COLUMN_PX for k in (1, 2))
    pickups += tuple(row for row in fragments if row not in pickups
                     and PICKUP_NAME.fullmatch(re.sub(r"\s", "", row[1]))
                     and not any(word in row[1] for word in ACTION_WORDS)
                     and pickup_notice(re.sub(r"\s", "", row[1]) + "×1", box(row))
                     and any(stacked(row, full) for full in pickups))
    if not pickups or len(pickups) > PICKUP_MAX or contacts_clear(obs):
        return False
    return contacts_clear(replace(obs, fragments=tuple(row for row in fragments if row not in pickups)))


def note_shadow(rt, frame, verdict, where) -> None:
    """A frame on which the new rule and the old one (Verdict.shadow) disagree about deciding a step (new: a move
    kind; old: accept) is saved UID-masked (Runtime.diagnostic, android_move_shadow) with both verdicts and the old
    rule's reading, at most SHADOW_SAVES per run (rt.android_shadow_saved), then only logged."""
    shadow = getattr(verdict, "shadow", None)
    if rt is None or shadow is None or (verdict.kind in MOVE_KINDS and contacts_clear(verdict)) == bool(
            shadow.get("accept")):
        return
    count = getattr(rt, "android_shadow_saved", 0)
    details = {"where": where, "new": {"kind": verdict.kind, "reason": verdict.reason}, "old": shadow,
               "world": [list(row) for row in getattr(verdict, "world", ()) or ()]}
    if count >= SHADOW_SAVES:
        rt.log(f"android move shadow (not saved, {SHADOW_SAVES} already): "
               f"{json.dumps(details, ensure_ascii=False, default=str)}", detail=True)
        return
    save = getattr(rt, "diagnostic", None)
    if save is None:
        return
    rt.android_shadow_saved = count + 1
    save("android_move_shadow", "新旧画面规则对这张图的判断不一样（只记录，按新规则走）", image=frame,
                  details=details)


SHADOW_SAVES = 30


# ---- the quest bar's name by its glyph pixels (the 2026-12-07 rule, clause 4) ----
# At the run's start three frames are read (START_FRAMES); at least START_EXACT must pass first_frame_rule with one
# name exactly (against the per-account far-bar record or the run's linkage where those apply: first_frame_rule
# itself; the record and the 200 m rule unchanged). From those frames the run's glyph reference is built (BarGlyph:
# the name rows' bright pixels, GLYPH_BRIGHT, that stay within GLYPH_STABLE on every one of them and are strokes,
# GLYPH_STROKE_MIN above their local ground); every later frame
# of the run reads the name by those pixels (bar_glyph: the best offset within GLYPH_SEARCH, at most GLYPH_MAX), the
# OCR reading only logged. Lead 28's evidence (12-06): the exact reads of 「寻找唱诗蓝龙」 score at most 18.6, the 12
# open-world frames OCR read short of characters 3.8-8.9, other quest names at least 34.1; at 无界枢纽 the bar sits
# ~13 px further left (hence the wide search). The distance row keeps its rules (the edge ratio on a name-only map at
# the matched place, the reading and the 13 m ledger where a distance shows). Fewer than START_EXACT exact reads (the
# bright ground by the 星忆晶树): the glyph stored with the account's far-bar record (android.far_bar, written only by
# a run that started with START_EXACT exact reads, expiring and voided with the record) must match on START_EXACT of
# the three frames; else nothing is sent.
START_FRAMES = 3
START_EXACT = 2
GLYPH_PAD_PX = 6
GLYPH_BRIGHT = 200
GLYPH_STABLE = 20
GLYPH_SEARCH = (16, 4)  # dx, dy
GLYPH_MAX = 25.0
GLYPH_MIN_PX = 40
# The glyph must also stand out at the matched place: its pixels' mean brightness (max channel) at least GLYPH_CONTRAST
# above the ring around them (the mask dilated by GLYPH_RING_PX, less the mask). The score alone only asks the glyph
# pixels to be bright: a uniform white panel over the bar matched 9 of 13 references (lead 29's pass, 12-07); the real
# matches (score <= GLYPH_MAX) stood at least 38 above their ring, other names p50 14, the white panel 0.
GLYPH_CONTRAST = 20.0
GLYPH_RING_PX = 2
# Only the letters' strokes, never the ground behind them: a reference pixel must stand at least GLYPH_STROKE_MIN above
# the median's grey opening (max channel) with a GLYPH_STROKE_PX square, which removes the strokes (narrower than the
# square) and keeps the ground. Without it a run that started still on bright, static ground took that ground in
# (12-07 12:36 at 无界枢纽: 1826 pixels against 744 in the city) and stopped two steps later on TRACKER_CHANGED, the
# same name scoring 55-59 on the blue ground by the 星忆晶树 (risk 430). With it (lead 35's pass over lead 28's saved
# frames, 12-07): the same name elsewhere matched 486/487 (409 before), OCR-short frames 37/37 (30), other names still
# 0/780, the uniform white panel 0/13 (by contrast); references of 193-816 pixels on dark, bright and coloured ground,
# today's from the city, the hub and the tree 395-759, each matching every frame of the session (scores at most 14).
GLYPH_STROKE_PX = 7
GLYPH_STROKE_MIN = 60
GLYPH_MISMATCH = "≠"  # the name entry of a frame whose name pixels do not match the run's reference
GLYPH_START_MISMATCH = "任务栏的名字和这一轮开始时读对的任务名字形对不上（可能换了任务，或被挡住了）"
START_NOT_EXACT = (f"开始时连续 {START_FRAMES} 张图里任务栏的名字读对的不到 {START_EXACT} 张，"
                   "也没有这个账号存下的任务名字形可以核对，没有开始移动")


@dataclass(frozen=True)
class BarGlyph:
    name: str  # the quest name (tracker_name form; a wrapped name joined)
    lines: tuple  # the name's rows as the tracker shows them (one, or two for a wrapped name)
    origin: tuple  # (x0, y0) of the window on the frames it was built from
    median: object  # HxWx3 uint8
    mask: object  # HxW bool
    last: tuple  # the last name row's box relative to origin (x, y, w, h): where its distance row is (distance_area)
    # "run": this run's exact reads; "record": the account's stored glyph (android.far_bar); "note": the restart note
    # (android.name_only_note); "name_only": the account's 星海 reference (android.far_bar.name_only_glyph, risk 557)
    source: str = "run"
    display: str = ""  # the name as OCR read it whole with its punctuation (risk 557's whole parts); "" when unknown


def name_rows(obs):
    """``[(entry, box)]`` of ``obs``'s tracker name rows (Verdict.tracker_rows), top to bottom."""
    return [(entry, box) for entry, box in getattr(obs, "tracker_rows", ()) or () if entry != TRACKER_DISTANCE]


def glyph_reference(observations, name, source="run"):
    """The glyph reference of ``name`` from ``observations`` (at least START_EXACT frames whose tracker name rows
    read ``name`` exactly): the window is the union of their name rows' boxes padded by GLYPH_PAD_PX; the mask the
    pixels bright in the median (max channel at least GLYPH_BRIGHT), within GLYPH_STABLE of it on every frame, and
    strokes (glyph_strokes). None when a frame lacks those rows or fewer than GLYPH_MIN_PX pixels qualify."""
    import numpy as np
    rows = [name_rows(obs) for obs in observations]
    if len(observations) < START_EXACT or any(not r or "".join(e for e, _b in r) != name for r in rows) \
            or not all(_usable(obs.frame) for obs in observations):
        return None
    boxes = [box for r in rows for _entry, box in r]
    x0, y0 = max(0, min(b[0] for b in boxes) - GLYPH_PAD_PX), max(0, min(b[1] for b in boxes) - GLYPH_PAD_PX)
    x1 = min(1280, max(b[0] + b[2] for b in boxes) + GLYPH_PAD_PX)
    y1 = min(720, max(b[1] + b[3] for b in boxes) + GLYPH_PAD_PX)
    stack = np.stack([obs.frame[y0:y1, x0:x1] for obs in observations]).astype(np.int16)
    median = np.median(stack, axis=0)
    deviation = np.abs(stack - median[None]).max(axis=3).max(axis=0)
    median = median.astype(np.uint8)
    mask = (median.max(axis=2) >= GLYPH_BRIGHT) & (deviation <= GLYPH_STABLE) & glyph_strokes(median)
    if int(mask.sum()) < GLYPH_MIN_PX:
        return None
    last = rows[0][-1][1]
    return BarGlyph(name, tuple(e for e, _b in rows[0]), (x0, y0), median, mask,
                    (last[0] - x0, last[1] - y0, last[2], last[3]), source)


def glyph_strokes(image):
    """HxW bool: ``image``'s pixels (HxWx3 uint8) whose max channel stands at least GLYPH_STROKE_MIN above its grey
    opening with a GLYPH_STROKE_PX square (the strokes; the ground behind them is not)."""
    import cv2
    import numpy as np
    grey = image.max(axis=2)
    ground = cv2.morphologyEx(grey, cv2.MORPH_OPEN, np.ones((GLYPH_STROKE_PX, GLYPH_STROKE_PX), np.uint8))
    return (grey.astype(np.int16) - ground.astype(np.int16)) >= GLYPH_STROKE_MIN


def glyph_score(frame, ref):
    """``(score, dx, dy)``: the mean over ``ref``'s mask of the largest channel difference, the best offset within
    GLYPH_SEARCH; score inf when no offset fits the frame."""
    import numpy as np
    best = (float("inf"), 0, 0)
    if not _usable(frame):
        return best
    h, w = ref.mask.shape
    median = ref.median.astype(np.int16)
    for dy in range(-GLYPH_SEARCH[1], GLYPH_SEARCH[1] + 1):
        for dx in range(-GLYPH_SEARCH[0], GLYPH_SEARCH[0] + 1):
            x0, y0 = ref.origin[0] + dx, ref.origin[1] + dy
            if x0 < 0 or y0 < 0 or x0 + w > 1280 or y0 + h > 720:
                continue
            value = float(np.abs(frame[y0:y0 + h, x0:x0 + w].astype(np.int16) - median).max(axis=2)[ref.mask].mean())
            if value < best[0]:
                best = (value, dx, dy)
    return best


def glyph_contrast(frame, ref, dx, dy) -> float:
    """The glyph pixels' mean brightness minus their ring's at ``ref``'s window shifted by (dx, dy) (GLYPH_CONTRAST)."""
    import cv2
    import numpy as np
    h, w = ref.mask.shape
    x0, y0 = ref.origin[0] + dx, ref.origin[1] + dy
    window = frame[y0:y0 + h, x0:x0 + w].max(axis=2).astype(np.float32)
    size = 2 * GLYPH_RING_PX + 1
    ring = cv2.dilate(ref.mask.astype(np.uint8), np.ones((size, size), np.uint8)).astype(bool) & ~ref.mask
    if not ring.any():
        return 0.0
    return float(window[ref.mask].mean() - window[ring].mean())


def glyph_match(frame, ref):
    """``(matched, score, dx, dy, contrast)``: the best offset's score at most GLYPH_MAX and its contrast at least
    GLYPH_CONTRAST."""
    value, dx, dy = glyph_score(frame, ref)
    if not value <= GLYPH_MAX:
        return False, value, dx, dy, None
    contrast = glyph_contrast(frame, ref, dx, dy)
    return contrast >= GLYPH_CONTRAST, value, dx, dy, contrast


# The sticky name-only rule (orchestrator 2026-12-10, decision 1; replaces lead 50's one-night 0.17 of risk 508). Fresh
# evidence of a name-only bar keeps DISTANCE_EDGE_MAX (0.14). Within one run, once name-only has been established on
# this map on clean evidence (STICKY_CLEAN_FRAMES frames whose name pixels matched the run's glyph reference with no
# OCR row at the distance place and the edge ratio at most DISTANCE_EDGE_MAX), a later frame of the same run, the same
# map (rt.android_walk_map, set by Walker.walk) and the same reference counts as name-only with the edge ratio up to
# STICKY_EDGE_MAX, everything else unchanged: the glyph must match, no OCR row in the distance area, no distance row read,
# no further tracker row, no overlay glyph over the tracker. A distance row read on such a run stops at once
# (STICKY_DISTANCE, not a text-class reason); a glyph mismatch (TRACKER_CHANGED), a ratio above STICKY_EDGE_MAX or a
# broken bar structure (NAME_ONLY_LOST) stop as before. A restart within NOTE_VALID_S on the same map starts on the
# account's note (android.name_only_note, settle_start) when START_EXACT of the start frames match its glyph by this
# same rule. The state (rt.android_name_only_sticky): {"map", "ref" (the BarGlyph object), "clean" (count), "source"
# ("clean" or "note")}.
STICKY_EDGE_MAX = 0.20
STICKY_CLEAN_FRAMES = 3
STICKY_DISTANCE = "只显示名字的任务栏下面读到了距离（追踪的任务可能就在这张地图上），已停止所有输入"


def _sticky(rt, ref):
    """The run's sticky state when it belongs to the walk's map and to ``ref`` (the run's current reference)."""
    state = getattr(rt, "android_name_only_sticky", None)
    walk_map = getattr(rt, "android_walk_map", None)
    if not isinstance(state, dict) or walk_map is None or state.get("map") != walk_map or state.get("ref") is not ref:
        return None
    return state


def sticky_established(rt, ref) -> bool:
    """Name-only established for this run, map and reference: STICKY_CLEAN_FRAMES clean frames, or the restart note."""
    state = _sticky(rt, ref)
    return state is not None and (state["clean"] >= STICKY_CLEAN_FRAMES or state["source"] == "note")


def established_on_clean(rt, ref) -> bool:
    """Established on this run's own clean frames (what the restart note may record; a note never re-notes itself)."""
    state = _sticky(rt, ref)
    return state is not None and state["clean"] >= STICKY_CLEAN_FRAMES


def note_clean(rt, ref) -> None:
    """One clean name-only frame on the walk's map against ``ref``: counted (a new map or reference starts again)."""
    walk_map = getattr(rt, "android_walk_map", None)
    if walk_map is None:
        return
    state = _sticky(rt, ref)
    if state is None:
        state = {"map": walk_map, "ref": ref, "clean": 0, "source": "clean"}
        rt.android_name_only_sticky = state
    state["clean"] += 1


def bar_evidence(obs, ref):
    """``(matched, info, extra, clean, edges, distances)`` of ``obs`` against ``ref`` (bar_glyph's reading): the glyph
    match and its numbers, the counted tracker rows away from the matched name, whether the bar's structure is that of a
    name-only bar at the matched place apart from the edge ratio (no distance row read, no further row, no OCR row at any
    score in the distance row's area outside the name's window, no overlay glyph over the tracker), and the ratio."""
    matched, value, dx, dy, contrast = glyph_match(obs.frame, ref)
    read = [entry for entry in obs.regions if entry != TRACKER_DISTANCE]
    distances = len(obs.regions) - len(read)
    info = {"score": round(value, 1), "dx": dx, "dy": dy, "read": read, "source": ref.source,
            "contrast": None if contrast is None else round(contrast, 1)}
    if not matched:
        return False, info, [], False, None, distances
    h, w = ref.mask.shape
    x0, y0 = ref.origin[0] + dx, ref.origin[1] + dy
    name_window = (x0, y0, x0 + w, y0 + h)
    extra = [entry for entry, box in name_rows(obs) if not _overlaps(box, name_window)]
    area = distance_area((x0 + ref.last[0], y0 + ref.last[1], ref.last[2], ref.last[3]))
    tracker = dict(HUD_REGIONS)["tracker"]
    edges = edge_fraction(obs.frame, area)
    clean = distances == 0 and not extra \
        and not any(_overlaps(box, area) and not _inside(box, name_window) for _text, box in obs.raw) \
        and not any(_glyph(text) for text, box in obs.raw if _overlaps(box, tracker))
    info["edges"] = None if edges is None else round(edges, 3)
    return True, info, extra, clean, edges, distances


def sticky_frame(obs, ref) -> bool:
    """``obs`` would count as name-only against ``ref`` under the sticky rule (the restart note's start test)."""
    if obs.kind not in MOVE_KINDS or not _usable(obs.frame):
        return False
    matched, _info, _extra, clean, edges, _distances = bar_evidence(obs, ref)
    return matched and clean and edges is not None and edges <= STICKY_EDGE_MAX


def bar_glyph(rt, obs):
    """``obs`` with its quest bar's name read by pixels once the run has a glyph reference (rt.android_bar_glyph),
    on an open-world frame (a move kind or a transition). Its name pixels matching (glyph_match: the score at most GLYPH_MAX,
    standing GLYPH_CONTRAST above their ring):
    the tracker's name rows are the reference's (Observation.regions), a counted tracker row away from the matched
    name stays as read (the bar changed), the distance row stays OCR's (TRACKER_DISTANCE, quest_distance), and the
    name-only evidence is taken at the matched place (bar_evidence; its edge fraction at most DISTANCE_EDGE_MAX, or
    STICKY_EDGE_MAX once the run established name-only: sticky_established; a clean frame counted: note_clean). Not
    matching: the name is GLYPH_MISMATCH (later_frame_rule's TRACKER_CHANGED; first_frame_rule refuses).
    ``Observation.glyph`` keeps the score, the offset, the edge ratio, "sticky" when only the sticky band passed it,
    "sticky_distance" when a distance row was read on a run with name-only established (later_frame_rule: STICKY_DISTANCE),
    and what OCR read (diagnostics only). Unchanged without a reference or a usable frame."""
    ref = getattr(rt, "android_bar_glyph", None) if rt is not None else None
    if ref is None or obs.kind not in (*MOVE_KINDS, TRANSITION) or not _usable(obs.frame):
        return obs
    matched, info, extra, clean, edges, distances = bar_evidence(obs, ref)
    if not matched:
        return replace(obs, regions=(GLYPH_MISMATCH,) + (TRACKER_DISTANCE,) * distances, name_only=False,
                       glyph=info)
    name_only = clean and edges is not None and edges <= DISTANCE_EDGE_MAX
    if name_only and obs.kind in MOVE_KINDS:
        note_clean(rt, ref)
    elif clean and edges is not None and edges <= STICKY_EDGE_MAX and sticky_established(rt, ref):
        name_only = True
        info["sticky"] = True
    if distances and sticky_established(rt, ref):
        info["sticky_distance"] = True
    # a far bar (its distance row read) shows its name joined, as read_rows gives a recognised bar (quest_bar); a
    # name-only bar its rows (a wrapped one joined only under the same-run linkage: first_frame_rule, Shape.lines)
    names = (ref.name,) if distances else tuple(ref.lines)
    return replace(obs, regions=names + tuple(extra) + (TRACKER_DISTANCE,) * distances,
                   name_only=name_only, glyph=info)


def restart_note(rt, burst):
    """The account's restart note (android.name_only_note: a run ended within NOTE_VALID_S on the walk's map with
    name-only established on clean evidence) when at least START_EXACT of the start ``burst``'s frames match its glyph
    by the sticky rule (sticky_frame); the run's sticky state then starts established from the note. None otherwise."""
    from android import name_only_note
    walk_map = getattr(rt, "android_walk_map", None) if rt is not None else None
    note = name_only_note.read(rt, walk_map)
    if note is None or sum(1 for obs, _judged in burst if sticky_frame(obs, note)) < START_EXACT:
        return None
    rt.android_name_only_sticky = {"map": walk_map, "ref": note, "clean": 0, "source": "note"}
    rt.log(f"开始时按 {name_only_note.NOTE_VALID_S // 60} 分钟内上一次运行留下的记录核对了任务栏的名字字形，"
           "沿用「只显示名字」的确认。")
    return note


# Walking risk 557 (the orchestrator 12-11 23:2x, "②"; lead 84's offline re-read of the 星海 hub frames of 12-11): at
# 无界枢纽 OCR dropped one of the two comma-separated pieces of 「深入锈舌巷，与阿轮会合」 on four of nine frames and read
# nothing on one, while the name stood drawn whole (glyph scores 4.2-12.0 against a reference from whole reads away
# from the hub). Pixels alone do not tell the name (the earlier quest 「前往锈舌巷，与阿轮商讨对策」 matched that
# reference at 17.8-23.0 on 9 of 23 frames: its middle 「锈舌巷，与阿轮」 lies at the same place), the text of a half
# alone does not either; both together do. A start frame counts toward START_EXACT when it reads the whole name (as
# before), or when (part_frame) the account's 星海 reference for that name (android.far_bar.name_only_glyph, written by
# a start burst that read the whole name on all START_FRAMES frames, name-only, each frame matching the reference built
# from the other two) matches by glyph_match and the one OCR row in the tracker's box is one whole part of the name: a run
# of at least PART_MIN_CHARS characters between the name's start or a punctuation mark and the name's end or one
# (PART_BREAKS; a leading 「·」 or space ignored). An empty read, a piece that is not a whole part, a part of another
# name, a match without text, a second row in the box: as before.
PART_MIN_CHARS = 5
PART_BREAKS = "，,。．.、；;：:！!？?"


def name_parts(display) -> tuple:
    """The whole parts of a quest name's display text (tracker_name form): its runs between PART_BREAKS of at least
    PART_MIN_CHARS characters, the whole name itself excluded; () without punctuation."""
    text = str(display or "").lstrip("·• \t")
    whole = tracker_name(text)
    pieces = (tracker_name(piece) for piece in re.split(f"[{re.escape(PART_BREAKS)}]", text))
    return tuple(piece for piece in pieces if len(piece) >= PART_MIN_CHARS and piece != whole)


def part_frame(obs, ref) -> bool:
    """Risk 557's second way for a start frame to count: ``ref`` (a reference with its display text) matches ``obs``'s
    pixels (glyph_match) and the only OCR row (any score) overlapping the tracker's box is one whole part of ref's name
    (name_parts)."""
    if ref is None or not getattr(ref, "display", "") or obs.kind not in MOVE_KINDS or not _usable(obs.frame):
        return False
    tracker = dict(HUD_REGIONS)["tracker"]
    inside = [text for text, box in getattr(obs, "raw", ()) or () if _overlaps(box, tracker)]
    if len(inside) != 1 or tracker_name(inside[0]) not in name_parts(ref.display):
        return False
    return bool(glyph_match(obs.frame, ref)[0])


def whole_display(observations, name):
    """The display text (with punctuation) of ``name`` read whole on every one of ``observations``: each frame's one OCR
    row in the tracker's box whose tracker_name is ``name``; the first frame's text when every frame has it, else None."""
    tracker = dict(HUD_REGIONS)["tracker"]
    texts = []
    for obs in observations:
        own = [text for text, box in getattr(obs, "raw", ()) or () if _overlaps(box, tracker) and tracker_name(text) == name]
        if len(own) != 1:
            return None
        texts.append(own[0].lstrip("·• \t"))
    return texts[0] if texts else None


def note_name_only(rt, ref, frames, shapes) -> bool:
    """Write the account's 星海 reference (android.far_bar.note_name_only_glyph) from a start burst whose START_FRAMES
    frames all read ``ref.name`` whole in the name-only form on a NAME_ONLY_MAPS walk, each frame matching the reference
    built from the others (glyph_match: no outlier frame), the display text read whole on all of them (whole_display).
    True when written."""
    from android import far_bar
    if ref is None or len(frames) < START_FRAMES or getattr(rt, "android_walk_map", None) not in NAME_ONLY_MAPS \
            or not all(shape is not None and shape.name_only and shape.name == ref.name for shape in shapes):
        return False
    for index, obs in enumerate(frames):  # leave one out: the reference of all of them keeps only their common pixels
        others = glyph_reference(frames[:index] + frames[index + 1:], ref.name)
        if others is None or not glyph_match(obs.frame, others)[0]:
            return False
    display = whole_display(frames, ref.name)
    if not display:
        return False
    return far_bar.note_name_only_glyph(rt, replace(ref, display=display))


def name_only_start(rt, burst):
    """The account's 星海 reference when at least START_EXACT of the start ``burst``'s frames count for its name: an
    "ok" verdict reading the name whole, or part_frame (a half read "ok" by itself included); never with a frame
    reading another name ("ok", not a whole part), never off NAME_ONLY_MAPS. None otherwise."""
    from android import far_bar
    if getattr(rt, "android_walk_map", None) not in NAME_ONLY_MAPS:
        return None
    stored = far_bar.name_only_glyph(rt)
    if stored is None:
        return None
    count = 0
    for obs, (verdict, _reason, shape) in burst:
        if (verdict == "ok" and shape is not None and shape.name == stored.name) or part_frame(obs, stored):
            count += 1
        elif verdict == "ok":
            return None  # another name read whole (not a whole part of this one): never this reference
    return stored if count >= START_EXACT else None


def expected_name(linked=None, recorded=None):
    """The quest name settle_start's exact reads of a name-only bar must equal: the same-run linkage's
    (linked_bar), else the account's far-bar record the caller passes to first_frame_rule; None without either."""
    pair = linked if linked is not None else recorded
    return pair[0] if pair is not None else None


def settle_start(rt, burst, rule, expected=None):
    """The run's start (no glyph reference yet): ``burst`` is START_FRAMES ``(obs, (verdict, reason, shape))`` of
    open-world frames (move kinds) judged by ``rule`` (first_frame_rule as the caller applies it). With at least
    START_EXACT "ok" of one name, the run's reference is built from them (glyph_reference; the account's stored glyph
    written when its record names that quest: android.far_bar.note_glyph); else the account's stored glyph
    (android.far_bar.stored_glyph) must match on START_EXACT of the frames (the run then starts on it, logged). The
    last frame is judged again with the name read by pixels and returned: ``(obs, (verdict, reason, shape))``; no
    reference: the last frame with its own verdict when that was a stop, else START_NOT_EXACT."""
    from android import far_bar
    exact, shapes = {}, {}
    for obs, (verdict, _reason, shape) in burst:
        # ``expected``: the name of the record or linkage the caller's rule applies to a name-only bar (expected_name):
        # a name-only read of another name is not an exact read against it, even where the rule's general branch
        # passes it (Codex p7-float-u4-r1 finding 2); a far bar read with its distance stands on the 200 m rule
        if verdict == "ok" and (expected is None or not shape.name_only or shape.name == expected):
            exact.setdefault(shape.name, []).append(obs)
            shapes.setdefault(shape.name, []).append(shape)
    name, frames = max(exact.items(), key=lambda item: len(item[1]), default=(None, []))
    ref = glyph_reference(frames, name) if len(frames) >= START_EXACT else None
    if ref is not None:
        far_bar.note_glyph(rt, ref)
        note_name_only(rt, ref, frames, shapes.get(name, []))  # risk 557: only on all START_FRAMES, see there
    elif (note := restart_note(rt, burst)) is not None:
        ref = note
    else:
        stored = far_bar.stored_glyph(rt)
        if stored is not None and sum(1 for obs, _r in burst if glyph_match(obs.frame, stored)[0]) >= START_EXACT:
            ref = stored
            rt.log(f"开始时 {START_FRAMES} 张图里任务栏的名字读对的不到 {START_EXACT} 张，按这个账号存下的任务名字形核对后开始。")
        elif (parts := name_only_start(rt, burst)) is not None:
            ref = parts
            rt.log(f"开始时 {START_FRAMES} 张图里任务栏的名字整段读对的不到 {START_EXACT} 张；按这个账号在星海存下的任务名字形，"
                   "加上读出来的是名字里完整的一段，核对后开始。")
    last, judged = burst[-1]
    if ref is None:
        rt.log(f"start burst: exact {[len(v) for v in exact.values()]}, no glyph reference", detail=True)
        if judged[0] == "stop":
            return last, judged
        if all(r[1] == NO_QUEST_TRACKED for _o, r in burst):
            return last, ("stop", NO_QUEST_TRACKED, None)
        return last, ("stop", START_NOT_EXACT, None)
    rt.android_bar_glyph = ref
    rt.log(f"start burst: glyph reference of the quest bar from {ref.source} "
           f"({int(ref.mask.sum())} px, exact reads {len(frames)})", detail=True)
    again = bar_ledger(rt, bar_glyph(rt, last))  # by pixels, then the ledger (an unconfirmed read's distance too)
    return again, rule(again)


def without_place_banner(outside):
    """``outside`` (text, box) rows less one place-name banner: a row reading exactly a point name of
    checkpoints.json, inside the arrival banner's zone and centred (teleport.banner_row). Game 3.0 shows it on arriving
    by 传送 and also when the character walks into a place's area (12-06 18:09, 「无界枢纽」 on the tree walk's second
    step); the walk pauses while it shows, as for an ambient remark (classify). Two such rows: none is taken away."""
    from android.teleport import banner_row, place_names, point_name
    banners = [row for row in outside if banner_row(row[1]) and point_name(row[0]) in place_names()]
    return [row for row in outside if row is not banners[0]] if len(banners) == 1 else list(outside)


# The top-notification place (orchestrator 12-06 18:4x, B): one example seen, 12-06 18:36 on landing at 无界枢纽 with
# nothing to collect: 「星忆晶树暂无可凝结的星光结晶……」 [444,111,356,30] (the dots not read), centred under the
# shortcut bar. Exactly that notice there is waited through (a pause, never decided on); anything else there stops.
TOP_NOTICE_TEXT = "星忆晶树暂无可凝结的星光结晶"
TOP_NOTICE_ZONE = (400, 95, 880, 155)  # x0, y0, x1, y1; centred within 40 px of x 640
TOP_NOTICE_DOTS = "…．.。·"


def top_notice(text, box) -> bool:
    x, y, w, h = box
    x0, y0, x1, y1 = TOP_NOTICE_ZONE
    return re.sub(r"\s", "", str(text)).rstrip(TOP_NOTICE_DOTS) == TOP_NOTICE_TEXT and x0 <= x and y0 <= y \
        and x + w <= x1 and y + h <= y1 and abs(x + w / 2 - 640) <= 40


def without_top_notice(outside):
    """``outside`` less its first top notice (top_notice); any further row, a second notice included, stays (and stops
    the frame: classify)."""
    notice = next((row for row in outside if top_notice(*row)), None)
    return [row for row in outside if row is not notice]


def observation_of(frame, at, verdict, captured=None) -> Observation:
    """The Observation of ``verdict`` (classify's) on ``frame``, every field carried."""
    return Observation(frame, verdict.kind, at, verdict.reason, captured, verdict.regions, verdict.blocks,
                       verdict.name_only, verdict.prompts, verdict.fragments, verdict.quest_distance,
                       verdict.world_labels, verdict.text, verdict.misread_rows, verdict.shadow, verdict.world,
                       verdict.tracker_rows, verdict.raw)


class RuntimeIo:
    """Walker I/O on the agent's Runtime: focus-checked frames classified with the Android action table
    (android.actions.read_screen) plus full-frame OCR (classify), joystick steps through Runtime.gesture,
    diagnostics through Runtime.diagnostic. Android only (Runtime.gesture refuses elsewhere)."""

    BELL_POINT = (616, 612)  # the bottom-centre bell icon on the saved HUD frames (inference; bell is off by default)
    BELL_S = 4.0  # 0.5 s under BELL_PRESS_MAX_S (4.5 s): more than HOLD_MARGIN_S, checked before the press

    def __init__(self, rt, *, clock=time.monotonic):
        self.rt, self.clock = rt, clock

    def stopped(self) -> bool:
        from android.device import android_user_stop
        return bool(self.rt.stopped or android_user_stop())

    def observe(self):
        """The next frame and its class. Only a capture that returned no image is "blank" (tried again once); a frame
        whose focus mark is no longer current, or whose touch reading shows a contact held (or none readable), is
        "other": it cannot stand for the screen a gesture would act on, so the walk stops on it."""
        from android.device import device_input, frame_dispatched
        from android import actions
        at = self.clock()
        frame = self.rt._fresh_device_frame()
        captured = self.clock()
        if frame is None:
            return None if self.stopped() else Observation(None, "blank", at, captured=captured)
        at = frame_dispatched(frame)  # every decision age counts from the frame's screencap dispatch
        if not self.rt._frame_still_valid(frame):
            return Observation(frame, "other", at, "画面（截图之后游戏焦点变过）", captured)
        touch = device_input().touch_of(frame)
        if touch is None or getattr(touch, "state", None) != "none":
            return Observation(frame, "other", at, "画面（截图时设备上有按住的触点，或读不出触摸状态）", captured)
        recognize = self.rt._recognizer_on(frame)
        verdict = classify(actions.read_screen(recognize), recognize, frame)
        note_shadow(self.rt, frame, verdict, "observe")
        return bar_ledger(self.rt, bar_glyph(self.rt, observation_of(frame, at, verdict, captured)))

    def confirm_capture(self):
        """A fresh frame for a tap's light confirmation (android.teleport.Teleport.confirm_minimap), nothing
        recognised: ``(at, captured, frame, valid, touch_clear)``; frame None when the capture returned no image,
        valid False when its focus mark is no longer current, touch_clear False when its touch reading shows a contact
        held or none readable."""
        from android.device import device_input
        # THE ONE EXCEPTION to the frame clock (every other decision deadline counts from the frame's screencap
        # dispatch, android.device.frame_dispatched; the orchestrator 2026-12-08): the minimap tap that opens the map
        # (teleport.confirm_minimap -> open_map's MAP_INPUT_AGE_S) keeps its stopwatch from this capture call, as
        # reviewed, because its confirming frame does not read the quest bar's place for tap-prompt text, so a longer
        # gap between its two frames must not open up (Codex p8-clock-r1, finding 1; risk 374). It can go, to
        # frame_dispatched(frame) after the capture, once teleport.confirm_minimap reads the quest bar's place for
        # tap-prompt text on the confirming frame.
        at = self.clock()
        frame = self.rt._fresh_device_frame()
        captured = self.clock()
        if frame is None:
            return at, captured, None, False, False
        touch = device_input().touch_of(frame)
        return at, captured, frame, self.rt._frame_still_valid(frame), \
            touch is not None and getattr(touch, "state", None) == "none"

    def step(self, frame, angle, seconds, jump_at, *, not_after, magnitude=1.0) -> bool:
        """One joystick step: full deflection with the direction's over-travel, or (``magnitude`` < 1: the jump in
        place of STUCK_STALLS) that fraction of the ring without it."""
        from android import gesture
        return bool(gesture.joystick_step(self.rt, frame, angle, magnitude, seconds, jump_at, not_after=not_after,
                                          reach=joystick_reach(angle) if magnitude == 1.0 else 1.0))

    def bell(self, frame, *, not_after) -> bool:
        from android import gesture
        return bool(gesture.bell_step(self.rt, frame, self.BELL_POINT, self.BELL_S, not_after=not_after))

    def camera_drag(self, frame, begin, end, seconds, *, end_hold_s, not_after) -> bool:
        """One camera drag (gesture.camera_drag, its contact held still ``end_hold_s`` before the lift)."""
        from android import gesture
        return bool(gesture.camera_drag(self.rt, frame, begin, end, seconds, not_after=not_after,
                                        end_hold_s=end_hold_s))

    def float_step(self, frame, angle, seconds, *, not_after, magnitude=1.0) -> bool:
        """One float gesture (FLOAT_PRESS_COUNT presses from FLOAT_AT_S) decided on ``frame``: full deflection with
        the direction's over-travel, or a half push (``magnitude`` < 1) at the ring as measured (HALF_PUSH_POINTS);
        GestureMistimed when a press missed its timing (lifted early, confirmed)."""
        from android import gesture
        return bool(gesture.float_step(self.rt, frame, angle, magnitude, seconds, FLOAT_PRESS_COUNT, FLOAT_AT_S,
                                       not_after=not_after, reach=joystick_reach(angle) if magnitude == 1.0 else 1.0))

    def pause(self, seconds) -> bool:
        """Wait ``seconds`` of wall time (the walker passes at most the time left before its deadline), checking the
        stop signals; no input is sent and none decided. Not Runtime.pause: its focus gate may block past the
        deadline, and the next capture waits for focus anyway."""
        end = self.clock() + max(0.0, seconds)
        while not self.stopped():
            left = end - self.clock()
            if left <= 0:
                return True
            time.sleep(min(0.05, left))
        return False

    def save(self, stage, reason, frame, details=None):
        reference = self.rt.diagnostic(stage, reason, image=frame, details=details)
        return isinstance(reference, dict) and reference.get("image_status") == "saved"

    def log(self, text, *, detail=False):
        self.rt.log(text, detail=detail)

    def record(self, kind, record, frame):
        import json
        self.rt.log(f"android move {kind}: {json.dumps(record, ensure_ascii=False, default=str)}", detail=True)
        return None


def walk_to(rt, map_id: str, target, hint, *, radius: float = ARRIVAL_U, timeout: float = 60.0, **options):
    """Walk to ``target`` (map x, y) on ``map_id``, starting from the position near ``hint``."""
    from android.minimap import MinimapReader
    walker = Walker(RuntimeIo(rt), MinimapReader(map_id), map_id=map_id, **options)
    return walker.walk([Goal(float(target[0]), float(target[1]), float(radius))], hint, timeout)


FLOAT_REFUSAL = ("路线上有要「漂浮跳」的点（上游 3.0 的连按跳跃），这里没有打开漂浮步，没有开始移动。")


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


def hop_at(seconds, remaining, lead) -> float:
    """When a step of ``seconds`` towards a single-hop point ``remaining`` away presses the hop: JUMP_AT_S, or with a
    hop lead (HOP_LEADS) when the model (expected_distance) puts the character ``lead`` before the point, never
    before JUMP_AT_S nor later than HOP_TAIL_S before the push ends."""
    if not lead:
        return JUMP_AT_S
    at = DEAD_S + max(0.0, remaining - lead) / SPEED_U_S
    return round(max(JUMP_AT_S, min(at, seconds - HOP_TAIL_S)), 3)


def walk_route(rt, route, hint, **options):
    """Walk all of ``route`` (navigation.models.Route) from the position near ``hint`` within the route's timeout;
    the first trusted fix must lie within the route's start radius of its first point (else nothing is sent)."""
    from android.minimap import MinimapReader
    walker = Walker(RuntimeIo(rt), MinimapReader(route.map_id), map_id=route.map_id, **options)
    return walker.walk(route_goals(route), hint, route.timeout, start_radius=route.start_radius)
