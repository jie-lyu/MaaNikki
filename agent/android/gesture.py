"""Android: short scripted multi-contact gestures for movement (phase E), sent as one unit by Runtime.gesture.

A gesture is a fixed script of MaaFramework touch down/move/up calls on contacts 0 and 1 at offsets from its start.
Two shapes exist and nothing else is accepted (check_gesture):

- the joystick (JOYSTICK): one continuous contact-0 hold, its down first and its up last (down at the centre, a
  short ramp out to the chosen angle and magnitude, a hold, up), with at most one tap of the jump button on contact
  1 (one down, one up) strictly inside the hold;
- the bell long-press (BELL_PRESS): contact 0 pressed and released in place;
- the float jump (FLOAT, walking unit 3, built offline and never sent to a device; no caller yet): the joystick's
  hold with two or three presses of the jump button on contact 1 strictly inside it, one at a time, the way
  upstream's Motion presses for a float (hold 0.3 s, gap 0.1 s, press 0.08 s; on some 3.0 outfits a third press
  after 0.36 s). Its contact-1 steps keep their schedule within PRESS_TOLERANCE_S; one that misses it ends the
  gesture early (MISTIMED: every contact lifted at once and confirmed by the device, GestureMistimed raised).
  Its second mode (walking lead 41, the orchestrator 12-07 23:1x; upstream's engine.py ends a float at the point by
  one more jump press): the same presses, then a cancel press (one more contact-1 press of JUMP_TAP_S at a given time
  after the joystick's down), the joystick lifted CANCEL_LIFT_S after it; the same timing rule holds for it.

It is decided on one current, focus-checked frame, captured after the previous Android input was confirmed, and sent
whole through the same path as a tap or swipe (Runtime._dispatch_touch): the touch marker is held for all of it, its
intent is logged first, nothing is captured or decided while it runs (capture takes the same input lock), every
contact it put down is lifted in ``finally``, and the device must then show its final lift with nothing held before
anything else happens.

Limits, checked before anything is reserved or sent: at most GESTURE_MAX_S from the first down to the last up; the
bell press, at most BELL_PRESS_MAX_S. While it runs no controller job is waited on blocking: one status read per
poll, together with the local stop signals (the stop request on disk, a halt; no device read). On a stop, a failed
or rejected call or an overrun, an up is posted at once for every contact whose down was posted, before any further
status read, and the lifts are awaited at most CLEANUP_S; the device confirmation then reads until CONFIRM_S, so the
stopper's 5 s wait for the touch marker is answered with margin. Every step is submitted by its own limit (OVERRUN_S
after its scheduled time, never past the cap); a down or move must complete by then, a lift within OVERRUN_S past
the cap; a down or move still pending at a stop must be seen finished by its limit. Otherwise the gesture is an
overrun: from then on only lifts are sent and the result is unconfirmed (input halted, marker kept). A lift still
queued at the end (a slow or wedged controller) keeps the tasker from being stopped, as stopping it would clear that
lift from the controller's queue (DeviceInputState.lifts_outstanding). If the agent dies between down and up the
contact stays down on the device (MaaTouch keeps it); the next run reads it from the device before its first touch
and refuses (DeviceInputState, the runner's recovery).

The Windows package does not ship host/android, and Runtime.gesture raises before importing this module on any
other backend; camera_drag refuses off Android before it reaches Runtime.gesture.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import time

from android import FRAME_SIZE

GESTURE_MAX_S = 1.5  # first down to last up, every gesture but the bell press (docs/android-support-plan.md)
JOYSTICK = "joystick"
BELL_PRESS = "bell_press"
BELL_PRESS_MAX_S = 4.5  # the 星海 bell is held about 4 s (PC: rt.hold("bell", 4)); its own, single exception
FLOAT = "float_joystick"
# The camera drag (walking lead 41): one contact-0 drag sent as a gesture (the joystick's path through
# Runtime.gesture), not as a Runtime.action swipe: on the device (12-07 23:47) the swipe path took ~0.6 s before its
# send (an extra capture before the run's first input), so every drag decided by the walker expired before it went out.
CAMERA = "camera_drag"
CAMERA_MOVES = 8
# The float gesture's own cap (decided 2026-12-07 13:35 by the orchestrator, the maintainer having handed it the
# decision: 「漂浮跳的手势上限你来定」): 4.5 s, the bell's number; every other walking step stays at GESTURE_MAX_S. Three
# presses float for about 3 s and the character advances only while the joystick is held (about 4 u/s), so 1.5 s
# covers 5-6 u where the routes' float segments have a median of 8.4 u and a maximum of 17.25 u. Conditions of the
# decision (plan doc «走路线：第三十五任»): only a point upstream's route data marks as a float jump, the hold computed
# per segment within the cap, the deciding frame a normal step's with the jump key's template, the stop path and the
# overrun handling as for every gesture, airborne frames waited through and the landing recognised positively.
FLOAT_MAX_S = 4.5
# A down or move must complete within this of its scheduled time and before the cap; a lift within this past the
# cap. Later, the gesture's timing is no longer what was decided: it is an overrun (only lifts are sent after it).
OVERRUN_S = 0.3
# How long the lifts sent after a stop, a failure or an overrun are awaited. With a stop seen within POLL_S and the
# device read after it (Runtime.RELEASE_READS) this stays well inside the stopper's 5 s wait for the touch marker.
CLEANUP_S = 1.0
# The device confirmation after a gesture reads until this long after the gesture's last call (Runtime): with
# CLEANUP_S, a stop is answered in about 2.5 s plus one read's capped timeout, inside the stopper's 5 s.
CONFIRM_S = 1.5
# A lift submitted this little after its limit (timer and scheduler jitter of the poll's sleep) is still on time:
# without it a gesture exactly at its cap would overrun on every real clock. A down or move gets no slack.
TIMER_SLACK_S = 0.005
CONTACTS = (0, 1)
MAX_STEPS = 64  # a 4.5 s float with its re-assertion pairs (REASSERT_*) stays near 50
POLL_S = 0.02  # how often a held gesture looks for a stop while it waits for its next step
JOB_POLL_S = 0.002  # how often a posted job's status is polled (a touch job normally completes in a few ms)
KINDS = ("down", "move", "up")

DONE, ABORTED, FAILED, OVERRUN = "done", "aborted", "failed", "overrun"
EXPIRED = "expired"  # the deciding frame's not_after passed right before the first down: nothing was posted
MISTIMED = "mistimed"  # a float press missed PRESS_TOLERANCE_S: every contact lifted early, nothing else wrong

# The joystick: down at the centre, then RAMP_MOVES moves RAMP_STEP_S apart out to the target, hold, up (the ramp is
# inside the hold: a gesture's duration, first down to last up, is what its caller asked for, so every cap holds as
# before). The jump tap on contact 1 is held JUMP_TAP_S. The ramp is S, 8 moves 15 ms apart (full deflection at
# 120 ms, about 9 px a move on the 73 px ring), the orchestrator's decision of 2026-12-07 18:4x after walking lead
# 38's device cells: a step turning round from standstill failed (under 30 % of its expected displacement) 7 of 30
# times with phase E's 3 moves in 45 ms (A) and 1 of 20 with S; going on the same way after a 5 s stand A 1 of 20, S
# 0 of 25; one jump to full deflection and a 100 ms dwell before the ramp were both worse (plan doc «走路线：第三十八任»).
RAMP_MOVES = 8
RAMP_STEP_S = 0.015
# The lead-in's bounds (joystick(): a still dwell after the down, then the ramp's moves), for the dev walk probe's
# joystick experiment (walking lead 38, H6: does the game miss a stick whose down and moves land in one frame?).
MAX_DWELL_S = 0.2
MAX_RAMP_MOVES = 10
MAX_RAMP_STEP_S = 0.05
# The dev walk probe's over-travel experiment (walking lead 39, orchestrator 12-07 20:1x, experiment O): the ramp's end
# beyond the ring, at ``reach`` x the magnitude's radius (product callers keep 1.0). Every point stays inside the frame
# (check_gesture).
MAX_REACH = 2.0
JUMP_TAP_S = 0.08
# Re-assertion (orchestrator 2026-12-08 19:5x, after walking lead 44's joystick crops: on one 0.52 half push the game
# drew the knob where the ramp's fifth move put it and the flight was short; the later moves never reached the game and
# nothing said the position again). Every joystick hold (JOYSTICK and FLOAT) says its final position again after the
# ramp: a pair of moves, REASSERT_OFF_PX off and back REASSERT_PAIR_S later, at REASSERT_EARLY_S after the ramp's end
# and then every REASSERT_BEAT_S until REASSERT_TAIL_S before the lift, so a move lost at any time is repaired within a
# beat. A pair (its first move REASSERT_CLEAR_S before to its second REASSERT_CLEAR_S after) never comes near a
# contact-1 step: a beat that would is left out at build time. The pair's moves are optional on the device: one that
# cannot be posted within REASSERT_LATE_S of its time is skipped (with its partner), never sent late; one posted has
# an ordinary move's completion limit (a press after a slow one is judged by its own tolerance, as before).
# Contact 0 stays down throughout, so the confirmation by one ACTION_UP (lift) is unchanged.
REASSERT = True  # the product always re-asserts; tests that address a gesture's calls by index turn it off
REASSERT_OFF_PX = 1
REASSERT_PAIR_S = 0.02
REASSERT_EARLY_S = (0.04, 0.1, 0.18)
REASSERT_BEAT_S = 0.27
REASSERT_TAIL_S = 0.1
REASSERT_CLEAR_S = 0.05
REASSERT_LATE_S = 0.02

# The float's presses of the jump button, (down, up) after the first press, as upstream's Motion sends them
# (agent/navigation/engine.py: JUMP_HOLD .3, JUMP_GAP .1, FLOAT_PRESS .08, AIR_JUMP_GAP .36): two presses enter the
# float; some 3.0 outfits need a third. Upstream decides which once per session from how long a two-press jump stays
# airborne (Navigator._ensure_float_press_mode); on the phone that is a device measurement still to come.
FLOAT_PRESSES = {2: ((0.0, 0.3), (0.4, 0.48)), 3: ((0.0, 0.3), (0.4, 0.48), (0.84, 0.92))}
FLOAT_AT_S = 0.35  # the first press after the joystick's down, as the single hop's JUMP_AT_S (to be measured)
# The float shape's bounds (check_gesture): every press and every gap between presses at least this long, so two
# presses can never merge into one on the device, and at most three presses.
FLOAT_MIN_PRESS_S = 0.05
FLOAT_MIN_GAP_S = 0.05
FLOAT_MAX_PRESSES = 4  # two or three float presses, and a cancel press after them (float_joystick's cancel_at_s)
# The cancel press's mode: the joystick stays down until this long after the cancel press's up (the press must land
# inside the hold, and the character is not left running on after the float ends; how far it still travels after the
# press is what B2 measures).
CANCEL_LIFT_S = JUMP_TAP_S
# A float press only works with its timing: each contact-1 step of a float must be posted and seen done within this
# of its scheduled time (OVERRUN_S, 0.3 s, would let a 0.08 s press become 0.38 s or a 0.1 s gap 0.4 s). Missing it
# is no safety matter: the gesture ends early with every contact lifted (MISTIMED). On the host's own clock the
# schedule holds to a few ms (the poll sleeps to the due time); the device-side spread is to be measured.
PRESS_TOLERANCE_S = 0.03
# The last perform()'s steps as the host saw them, seconds after its start: due, the post's return and the job seen
# done (a diagnostic for the float measurements, plan doc «走路线：第二十四任» item 6; read by the dev walk probe only).
LAST_TIMINGS: list = []
LATE_REASSERTS: list = []  # every re-assertion whose call returned past REASSERT_LATE_S in this process (risk 516)


@dataclass(frozen=True)
class Layout:
    """Where the movement controls are on the 1280x720 frame. The defaults were measured on BlueStacks Air with the
    default HUD (phase E research); the player can move them, so recognition is to replace these later."""
    joystick: tuple[int, int] = (212, 572)
    ring: int = 73  # the joystick ring's radius: a magnitude of 1 pushes the knob to it
    jump: tuple[int, int] = (965, 537)


DEFAULT_LAYOUT = Layout()


@dataclass(frozen=True)
class Step:
    at: float  # seconds after the gesture's first step
    kind: str  # "down", "move" or "up"
    contact: int
    point: tuple[int, int] | None = None  # down and move only
    optional: bool = False  # a re-assertion move (REASSERT_*): skipped rather than sent late


@dataclass(frozen=True)
class Gesture:
    name: str
    steps: tuple[Step, ...]

    @property
    def duration(self) -> float:
        return self.steps[-1].at

    def log_fields(self) -> dict:
        """What the input log and the failure evidence record for this gesture (times in ms)."""
        return {"gesture": self.name, "duration": round(self.duration * 1000),
                "steps": [[round(s.at * 1000), s.kind, s.contact, *(list(s.point) if s.point else []),
                           *(["r"] if s.optional else [])] for s in self.steps]}


def _refuse(reason: str):
    from android.target import UnsupportedInput
    raise UnsupportedInput(f"安卓模拟器上的手势{reason}，没有发送。")


def cap_for(gesture: Gesture) -> float:
    if gesture.name == BELL_PRESS:
        return BELL_PRESS_MAX_S
    return FLOAT_MAX_S if gesture.name == FLOAT else GESTURE_MAX_S


def check_gesture(gesture) -> None:
    """Raise UnsupportedInput unless ``gesture`` is a well-formed script of one of the two shapes within its time cap:
    contacts 0 and 1 only, integer points inside the frame, steps in time order starting with a down at 0, each
    contact put down before it moves or lifts and lifted by the end; the joystick one continuous contact-0 hold (down
    first, up last) with at most one contact-1 down and up strictly inside it, the bell press contact 0 down then up
    in place, the float the joystick's hold with two to four contact-1 presses at one point (two or three float
    presses and, in the cancel mode, one cancel press after them), one at a time, each down and up strictly inside
    the hold, every press and gap at least its floor (float_shape). Why the shape matters: the device confirmation (Runtime._dispatch_touch) is one injected ACTION_UP after
    the frame's baseline with nothing held, which covers every contact only when contact 0 is lifted last (see
    lift)."""
    if not isinstance(gesture, Gesture) or not isinstance(gesture.name, str) or not isinstance(gesture.steps, tuple):
        _refuse("格式不对")
    steps = gesture.steps
    if not 2 <= len(steps) <= MAX_STEPS:
        _refuse(f"步数 {len(steps)} 不在 2–{MAX_STEPS} 之内")
    width, height = FRAME_SIZE
    down, previous = set(), 0.0
    for step in steps:
        if not isinstance(step, Step) or step.kind not in KINDS or type(step.contact) is not int \
                or step.contact not in CONTACTS:
            _refuse("里有不支持的一步（只能是触点 0 和 1 的按下、移动、抬起）")
        if type(step.at) not in (int, float) or not math.isfinite(step.at) or step.at < previous:
            _refuse("的时间顺序不对")
        previous = step.at
        if step.kind == "up":
            if step.point is not None:
                _refuse("的抬起不带位置")
        elif (not isinstance(step.point, tuple) or len(step.point) != 2 or any(type(v) is not int for v in step.point)
              or not (0 <= step.point[0] < width and 0 <= step.point[1] < height)):
            _refuse(f"的位置 {step.point!r} 无效或超出画面")
        if step.kind == "down":
            if step.contact in down:
                _refuse(f"在触点 {step.contact} 还按着时又按下")
            down.add(step.contact)
        elif step.contact not in down:
            _refuse(f"在触点 {step.contact} 没按下时移动或抬起")
        elif step.kind == "up":
            down.discard(step.contact)
    if steps[0].at != 0 or steps[0].kind != "down":
        _refuse("必须从第 0 秒的按下开始")
    reassert_shape(gesture)
    if down:
        _refuse(f"结束时触点 {sorted(down)} 还没抬起")
    first, last = steps[0], steps[-1]
    if gesture.name == BELL_PRESS:
        if not (len(steps) == 2 and first.contact == 0 and last.kind == "up" and last.contact == 0):
            _refuse("「按铃」只能是触点 0 原地按下再抬起")
    elif gesture.name == CAMERA:
        # One contact-0 drag: down first, moves only, up last, nothing on contact 1 (the confirmation's one
        # ACTION_UP is that up).
        if any(step.contact != 0 for step in steps) or first.kind != "down" or last.kind != "up" \
                or any(step.kind != "move" for step in steps[1:-1]):
            _refuse("「转镜头」只能是触点 0 按下、移动、抬起")
    elif gesture.name in (JOYSTICK, FLOAT):
        # One continuous contact-0 hold: its only down is the first step and its only up the last.
        contact0 = [(index, step.kind) for index, step in enumerate(steps) if step.contact == 0 and step.kind != "move"]
        if contact0 != [(0, "down"), (len(steps) - 1, "up")]:
            _refuse("的摇杆必须是触点 0 一直按住：第一步按下、最后一步抬起，中间不抬起")
        if gesture.name == FLOAT:
            float_shape(steps)
        else:
            # At most one jump tap: one contact-1 down and one up (no move), strictly inside the hold in time.
            contact1 = [step for step in steps if step.contact == 1]
            if contact1 and not (len(contact1) == 2 and [s.kind for s in contact1] == ["down", "up"]
                                 and first.at < contact1[0].at and contact1[1].at < last.at):
                _refuse("里的触点 1 只能在摇杆按住期间按下、抬起一次（不移动，也不能比摇杆先按下或晚抬起）")
    else:
        _refuse(f"「{gesture.name}」不认识（只能是摇杆、漂浮跳、转镜头或按铃）")
    cap = cap_for(gesture)
    if not 0 < gesture.duration <= cap:
        _refuse(f"时长 {gesture.duration:.2f} 秒超过上限 {cap} 秒（或为零）")


def reassert_shape(gesture) -> None:
    """The re-assertion moves' rule (check_gesture): optional steps only in a joystick or float hold, each a contact-0
    move strictly inside the hold, and none within REASSERT_CLEAR_S of a contact-1 step (a press's timing is never
    shared with one)."""
    steps = gesture.steps
    optional = [step for step in steps if getattr(step, "optional", False)]
    if not optional:
        return
    if gesture.name not in (JOYSTICK, FLOAT):
        _refuse("里只有摇杆和漂浮跳可以有重发的移动")
    first, last = steps[0], steps[-1]
    presses = [step.at for step in steps if step.contact == 1]
    for step in optional:
        if step.kind != "move" or step.contact != 0 or not first.at < step.at < last.at:
            _refuse("的重发只能是摇杆按住期间触点 0 的移动")
        if any(abs(step.at - at) < REASSERT_CLEAR_S - 1e-9 for at in presses):
            _refuse(f"的重发移动离跳跃键的按下或抬起要至少 {REASSERT_CLEAR_S} 秒")


def with_reassert(steps, ramp_end: float, end: float) -> tuple:
    """``steps`` (a joystick hold's, contact 1 included) with the re-assertion pairs (REASSERT_*) of the last contact-0
    position merged in time order: REASSERT_EARLY_S after ``ramp_end``, then every REASSERT_BEAT_S, the last pair's
    second move at least REASSERT_TAIL_S before ``end`` (the lift); a pair that would come within REASSERT_CLEAR_S of
    a contact-1 step is left out."""
    final = [step.point for step in steps if step.contact == 0 and step.kind in ("down", "move")][-1]
    off = (final[0] + REASSERT_OFF_PX, final[1]) if final[0] + REASSERT_OFF_PX < FRAME_SIZE[0] \
        else (final[0] - REASSERT_OFF_PX, final[1])
    presses = [step.at for step in steps if step.contact == 1]
    times = [ramp_end + t for t in REASSERT_EARLY_S]
    beat = times[-1] + REASSERT_BEAT_S
    while beat + REASSERT_PAIR_S <= end - REASSERT_TAIL_S + 1e-9:
        times.append(beat)
        beat += REASSERT_BEAT_S
    pairs = []
    for at in times:
        at = round(at, 6)
        if at + REASSERT_PAIR_S > end - REASSERT_TAIL_S + 1e-9:
            continue
        if any(at - REASSERT_CLEAR_S < press < at + REASSERT_PAIR_S + REASSERT_CLEAR_S for press in presses):
            continue
        pairs += [Step(at, "move", 0, off, True), Step(round(at + REASSERT_PAIR_S, 6), "move", 0, final, True)]
    body, lift_step = list(steps[:-1]), steps[-1]
    return tuple(sorted(body + pairs, key=lambda step: step.at)) + (lift_step,)


def float_shape(steps) -> None:
    """The float's contact-1 rule (check_gesture, after the contact-0 hold was checked): two to four presses (the fourth
    only as the cancel press: float_joystick never builds four float presses), each a
    down then an up at the same point with no move, alternating, the first down strictly after contact 0's down and
    the last up strictly before contact 0's up, every press and every gap at least FLOAT_MIN_PRESS_S /
    FLOAT_MIN_GAP_S (so each contact-1 step comes strictly after the one before it). The device confirmation's argument
    (lift) holds unchanged: contact 0 is down for every contact-1 event, so each contact-1 down and up is a
    POINTER_DOWN or POINTER_UP and the first ACTION_UP after the baseline is still contact 0's final lift. A fourth
    press (the cancel press) changes nothing in it: the argument rests on contact 0 being down at every contact-1
    event, not on how many there are, and the cancel press too lies strictly inside the hold."""
    first, last = steps[0], steps[-1]
    contact1 = [step for step in steps if step.contact == 1]
    presses = len(contact1) // 2
    if not 2 <= presses <= FLOAT_MAX_PRESSES or len(contact1) != 2 * presses \
            or [s.kind for s in contact1] != ["down", "up"] * presses:
        _refuse(f"的漂浮跳只能在摇杆按住期间按跳跃键 2–{FLOAT_MAX_PRESSES} 次（每次按下、抬起，不移动）")
    if len({s.point for s in contact1 if s.kind == "down"}) != 1:
        _refuse("的漂浮跳每次都要按在同一个跳跃键上")
    if not (first.at < contact1[0].at and contact1[-1].at < last.at):
        _refuse("的漂浮跳的按键必须严格在摇杆按下之后、抬起之前")
    for earlier, later in zip(contact1, contact1[1:]):  # the floors also keep every step strictly after the last
        floor = FLOAT_MIN_PRESS_S if earlier.kind == "down" else FLOAT_MIN_GAP_S
        if later.at - earlier.at < floor - 1e-9:
            _refuse(f"的漂浮跳每次按住和每次间隔都至少 {floor} 秒")


def joystick(angle_deg, magnitude, duration_s, jump_at_s=None, layout: Layout = DEFAULT_LAYOUT, *,
             dwell_s=0.0, ramp_moves=RAMP_MOVES, ramp_step_s=RAMP_STEP_S, reach=1.0, reassert=True) -> Gesture:
    """One movement step: the joystick (contact 0) down at its centre, held still ``dwell_s``, pushed to
    ``magnitude`` (0–1 of the ring) at ``angle_deg`` in screen terms (0 right, 90 down, 270 up, the way measure.py
    measured it) in ``ramp_moves`` moves ``ramp_step_s`` apart, held, and lifted ``duration_s`` after the down; with
    ``jump_at_s``, the jump button tapped on contact 1 that long after the down (after the ramp)."""
    for value in (angle_deg, magnitude, duration_s, dwell_s, ramp_step_s, reach) + (
            () if jump_at_s is None else (jump_at_s,)):
        if type(value) not in (int, float) or not math.isfinite(value):
            _refuse("的参数无效")
    if not 0 < magnitude <= 1:
        _refuse(f"的摇杆幅度 {magnitude} 不在 0–1 之内")
    if not 0 <= dwell_s <= MAX_DWELL_S or type(ramp_moves) is not int or not 1 <= ramp_moves <= MAX_RAMP_MOVES \
            or not 0 < ramp_step_s <= MAX_RAMP_STEP_S:
        _refuse("的摇杆起步参数无效")
    if not 1.0 <= reach <= MAX_REACH:
        _refuse(f"的摇杆超出量 {reach} 不在 1–{MAX_REACH} 之内")
    ramp = dwell_s + ramp_moves * ramp_step_s
    if duration_s <= ramp:
        _refuse(f"的时长 {duration_s} 秒比推摇杆的 {ramp:.3f} 秒还短")
    cx, cy = layout.joystick
    angle = math.radians(angle_deg)
    radius = magnitude * reach * layout.ring
    tx, ty = cx + radius * math.cos(angle), cy + radius * math.sin(angle)
    steps = [Step(0.0, "down", 0, (cx, cy))]
    steps += [Step(round(dwell_s + k * ramp_step_s, 6), "move", 0, (round(cx + (tx - cx) * k / ramp_moves),
                                                                     round(cy + (ty - cy) * k / ramp_moves)))
              for k in range(1, ramp_moves + 1)]
    if jump_at_s is not None:
        if not (ramp <= jump_at_s and jump_at_s + JUMP_TAP_S < duration_s):
            _refuse(f"的跳跃时间 {jump_at_s} 秒要在推完摇杆之后、抬起摇杆 {JUMP_TAP_S} 秒之前")
        steps += [Step(float(jump_at_s), "down", 1, tuple(layout.jump)),
                  Step(float(jump_at_s) + JUMP_TAP_S, "up", 1)]
    steps.append(Step(float(duration_s), "up", 0))
    if reassert and REASSERT:
        return Gesture(JOYSTICK, with_reassert(steps, ramp, float(duration_s)))
    return Gesture(JOYSTICK, tuple(steps))


def float_joystick(angle_deg, magnitude, duration_s, presses=2, start_at_s=FLOAT_AT_S,
                   layout: Layout = DEFAULT_LAYOUT, *, reach=1.0, cancel_at_s=None) -> Gesture:
    """The float jump: joystick() without its single tap, with FLOAT_PRESSES[``presses``] (2 or 3) on the jump button,
    the first press ``start_at_s`` after the joystick's down (after the ramp), the last lifted before the joystick
    is (by at least JUMP_TAP_S, as the single hop). ``cancel_at_s`` (the cancel mode): one more press of JUMP_TAP_S
    that long after the joystick's down, at least FLOAT_MIN_GAP_S after the last float press's up, and the joystick
    lifted exactly CANCEL_LIFT_S after it (``duration_s`` must say so: the caller states the whole hold)."""
    for value in (angle_deg, magnitude, duration_s, start_at_s) + (() if cancel_at_s is None else (cancel_at_s,)):
        if type(value) not in (int, float) or not math.isfinite(value):
            _refuse("的参数无效")
    if presses not in FLOAT_PRESSES or type(presses) is not int:
        _refuse(f"的漂浮跳按键次数 {presses!r} 只能是 2 或 3")
    base = joystick(angle_deg, magnitude, duration_s, None, layout, reach=reach, reassert=False)
    ramp = RAMP_MOVES * RAMP_STEP_S
    end = start_at_s + FLOAT_PRESSES[presses][-1][1]
    if not (ramp <= start_at_s and end + JUMP_TAP_S <= duration_s):
        _refuse(f"的漂浮跳要在推完摇杆之后开始（{start_at_s} 秒），在抬起摇杆 {JUMP_TAP_S} 秒之前按完（{end:.2f} 秒）")
    presses_steps = []
    for down, up in FLOAT_PRESSES[presses]:
        presses_steps += [Step(round(start_at_s + down, 6), "down", 1, tuple(layout.jump)),
                          Step(round(start_at_s + up, 6), "up", 1)]
    if cancel_at_s is not None:
        if cancel_at_s < end + FLOAT_MIN_GAP_S - 1e-9:
            _refuse(f"的取消按键（{cancel_at_s} 秒）要在漂浮的最后一次按键抬起（{end:.2f} 秒）至少 {FLOAT_MIN_GAP_S} 秒之后")
        if abs(duration_s - (cancel_at_s + JUMP_TAP_S + CANCEL_LIFT_S)) > 1e-6:
            _refuse(f"的取消按键之后摇杆要在 {CANCEL_LIFT_S} 秒后抬起（时长应为 {cancel_at_s + JUMP_TAP_S + CANCEL_LIFT_S:.2f} 秒）")
        presses_steps += [Step(round(cancel_at_s, 6), "down", 1, tuple(layout.jump)),
                          Step(round(cancel_at_s + JUMP_TAP_S, 6), "up", 1)]
    steps = base.steps[:-1] + tuple(presses_steps) + base.steps[-1:]
    return Gesture(FLOAT, with_reassert(steps, ramp, float(duration_s)) if REASSERT else steps)


def bell_press(point, duration_s) -> Gesture:
    """The bell long-press: contact 0 pressed at ``point`` and released ``duration_s`` later (the only gesture
    allowed past GESTURE_MAX_S, up to BELL_PRESS_MAX_S)."""
    if type(duration_s) not in (int, float) or not math.isfinite(duration_s):
        _refuse("的参数无效")
    point = tuple(point) if isinstance(point, (list, tuple)) else point
    return Gesture(BELL_PRESS, (Step(0.0, "down", 0, point), Step(float(duration_s), "up", 0)))


def perform(controller, gesture: Gesture, abort, keep_queue=None, not_after=None) -> str:
    """Send a checked gesture's steps on schedule through ``controller``. Returns DONE; ABORTED (``abort()`` became
    true while a contact was held: it was lifted early); FAILED (a call reported failure or was rejected, or a lift
    was not reported done within CLEANUP_S); or OVERRUN (a step not submitted or completed by its limit, see
    OVERRUN_S, a job still pending at the stop seen done only after its limit, or the gesture ending past the cap's
    grace). Every contact whose down was posted and whose up was not reported done is lifted in ``finally``, also
    when a call or a wait raises; ``keep_queue()`` is called when a lift is still outstanding at the end (nothing
    may clear the controller's queue then, see DeviceInputState.lifts_outstanding). No job is waited on blocking:
    one status read per poll (_status). Nothing here captures, reads the device or decides. ``not_after``
    (time.monotonic): the deciding frame's expiry, checked immediately before the first post_touch_down: past it,
    EXPIRED and nothing posted (route review round 3, finding 5)."""
    start = time.monotonic()
    del LAST_TIMINGS[:]
    cap_end = start + cap_for(gesture)
    late_end = cap_end + OVERRUN_S
    held = {}  # contact -> the job of an up posted for it and not yet reported done (None: no up posted)
    pending = []  # (job, limit) of a down or move posted and not yet seen done: carried into the cleanup
    result, late, lifted, failed = FAILED, False, False, False
    try:
        result = _send_steps(controller, gesture, abort, held, pending, start, cap_end, late_end, not_after)
    finally:
        try:
            lifted, late, failed = lift(controller, held, pending)
        finally:
            if held and keep_queue is not None:
                keep_queue()
    if result == EXPIRED and not held and not pending:
        return EXPIRED  # nothing was posted: the caller treats it as never sent
    if result == OVERRUN or late or time.monotonic() > late_end:
        return OVERRUN  # checked after the last call too: a lift that completed late is no confirmed gesture
    if failed or not lifted:
        return FAILED  # a job seen failed during the cleanup is never a clean stop
    return result


# ---- the steered hold (speed track, risk 805; dev only, android.steer through AndroidRuntime.steered) ----
# One contact-0 hold whose moves are decided while it is held by ``drive(move)`` (android.steer.steer_push on fast
# frames, the orchestrator's rule of 2026-12-11 19:00). Only this module posts: the down at the joystick's centre,
# each move ``drive`` asks for through ``move(point)`` (_steer_move), and the lift (lift(), in ``finally``: also when
# ``drive`` raises). A move must lie inside the frame and within STEER_TRAVEL_PX of the centre, and is refused past
# STEER_MAX_S after the down (the caller's own bound is 4.0 s); each is awaited by STEER_MOVE_LIMIT_S.
STEERED = "steered_joystick"
STEER_MAX_S = 4.5  # FLOAT_MAX_S: never longer than the longest hold the walker already sends
STEER_MOVE_LIMIT_S = 0.15
STEER_TRAVEL_PX = DEFAULT_LAYOUT.ring * MAX_REACH


def perform_steered(controller, drive, abort, keep_queue=None, not_after=None, layout: Layout = DEFAULT_LAYOUT):
    """Send a steered hold through ``controller``: (result, drive's value). Results as perform's: DONE, ABORTED
    (``abort()`` true: lifted early), FAILED (a call failed or was rejected, a move refused, a lift not reported done
    within CLEANUP_S), OVERRUN (a call not done by its limit), EXPIRED (``not_after`` passed before the down: nothing
    posted). Every contact posted is lifted in ``finally`` (perform's cleanup, ``keep_queue`` included); an
    exception from ``drive`` propagates after that lift."""
    held, pending = {}, []
    result, value, lifted, late, failed = FAILED, None, False, False, False
    try:
        result, value = _steer_steps(controller, drive, abort, held, pending, not_after, layout)
    finally:
        try:
            lifted, late, failed = lift(controller, held, pending)
        finally:
            if held and keep_queue is not None:
                keep_queue()
    if result == EXPIRED and not held and not pending:
        return EXPIRED, value
    if result == OVERRUN or late:
        return OVERRUN, value
    if failed or not lifted:
        return FAILED, value
    return result, value


def _steer_steps(controller, drive, abort, held, pending, not_after, layout):
    if not_after is not None and time.monotonic() > not_after:
        return EXPIRED, None
    start = time.monotonic()
    held[0] = None  # before the call: a down that raised may still have reached the device
    job = controller.post_touch_down(*layout.joystick, 0, 1)
    pending.append((job, start + OVERRUN_S))
    stopped = _await(job, start + OVERRUN_S, abort)
    if stopped:
        return stopped, None
    pending.pop()
    seen = []  # the first failed or overrun move's result: the hold ends there
    ring = [0.0, False]  # the farthest distance from the down point so far; whether the opening ramp reached the ring

    def move(point):
        if seen:  # nothing more is posted after a failed or overrun move
            return False if seen[0] == FAILED else None
        if abort():
            return True  # not posted: drive sees abort() next and returns; the lift follows
        if not _steer_keeps_the_ring(point, ring, layout):  # risk 810: refused, never posted; the hold ends
            seen.append(FAILED)
            return False
        result = _steer_move(controller, point, abort, pending, start, layout)
        if result in (FAILED, OVERRUN):
            seen.append(result)
            return False if result == FAILED else None
        return True

    value = drive(move)
    if seen:
        return seen[0], value
    return (ABORTED if abort() else DONE), value


STEER_RING_SLACK_PX = 2  # the ring's radius less this: stick_point's rounding and a re-assertion's 1 px offset


def _steer_keeps_the_ring(point, ring, layout) -> bool:
    """Risk 810 (12-11 22:32: a lift about 29 px from the down point, over another player's character drawn on the
    stick, was very likely taken as a tap on that player): a steered hold's opening ramp only goes outward, and once a
    move has reached the ring (``layout.ring`` less STEER_RING_SLACK_PX) every later move stays on it or beyond, so the
    finger never comes back toward its down point. ``ring``: [farthest distance so far, opened], updated here."""
    try:
        distance = math.hypot(point[0] - layout.joystick[0], point[1] - layout.joystick[1])
    except (TypeError, IndexError):
        return True  # _steer_move refuses a malformed point
    floor = layout.ring - STEER_RING_SLACK_PX
    if ring[1] and distance < floor:
        return False
    if not ring[1] and distance < ring[0]:
        return False
    ring[0] = max(ring[0], distance)
    ring[1] = ring[1] or distance >= floor
    return True


def _steer_move(controller, point, abort, pending, start, layout):
    """One move of the held contact: None when done, ABORTED, FAILED (refused point or failed call) or OVERRUN."""
    x, y = point
    if type(x) is not int or type(y) is not int or not (0 <= x < FRAME_SIZE[0] and 0 <= y < FRAME_SIZE[1]) \
            or math.hypot(x - layout.joystick[0], y - layout.joystick[1]) > STEER_TRAVEL_PX + 1:
        return FAILED
    now = time.monotonic()
    if now - start > STEER_MAX_S:
        return OVERRUN
    job = controller.post_touch_move(x, y, 0, 1)
    pending.append((job, now + STEER_MOVE_LIMIT_S))
    stopped = _await(job, now + STEER_MOVE_LIMIT_S, abort)
    if stopped is None:
        pending.pop()
    return stopped  # ABORTED, FAILED, OVERRUN: the job stays pending for lift()


def _opens_pair(steps, index) -> bool:
    """Whether optional step ``index`` is a re-assertion pair's first (off) move: its partner follows next,
    REASSERT_PAIR_S later (with_reassert)."""
    nxt = steps[index + 1] if index + 1 < len(steps) else None
    return bool(nxt is not None and getattr(nxt, "optional", False)
                and abs(nxt.at - steps[index].at - REASSERT_PAIR_S) < 1e-6)


def _send_steps(controller, gesture, abort, held, pending, start, cap_end, late_end, not_after=None) -> str:
    skip_partner = False  # a re-assertion pair's first (off) move was skipped: its second is skipped too
    for index, step in enumerate(gesture.steps):
        due = start + step.at
        lifting = step.kind == "up"
        # Every step is submitted by its own limit, never past the cap: a hard limit for a down or move, which must
        # also complete by then; TIMER_SLACK_S for a lift only. A lift whose post returned by then may complete
        # within the cap's grace (it may still be in flight).
        submit_by = min(due + OVERRUN_S, cap_end) + (TIMER_SLACK_S if lifting else 0.0)
        complete_by = late_end if lifting else submit_by
        # A float press (FLOAT, contact 1) is tighter: posted and done within PRESS_TOLERANCE_S of its schedule, else
        # MISTIMED (lifted early). The cleanup still judges a pending down by the ordinary limit (lift's ``late``).
        timed = gesture.name == FLOAT and step.contact == 1
        ordinary_complete_by = complete_by
        if timed:
            submit_by = min(submit_by, due + PRESS_TOLERANCE_S)
            complete_by = min(complete_by, due + PRESS_TOLERANCE_S)
        optional = getattr(step, "optional", False)
        returned_by = submit_by  # the post's return: by the step's own limit (a re-assertion's: a move's, below)
        if optional:  # a re-assertion move: skipped rather than late; done well inside its clearance
            if skip_partner:
                skip_partner = False
                LAST_TIMINGS.append({"step": index, "kind": "move", "contact": 0, "due": round(step.at, 4),
                                     "skipped": True})
                continue
            stopped = None if time.monotonic() > due + REASSERT_LATE_S else _wait_until(due, due + REASSERT_LATE_S, abort)
            if stopped and stopped != OVERRUN:
                return stopped
            if stopped == OVERRUN or time.monotonic() > due + REASSERT_LATE_S:
                skip_partner = _opens_pair(gesture.steps, index)
                LAST_TIMINGS.append({"step": index, "kind": "move", "contact": 0, "due": round(step.at, 4),
                                     "skipped": True})
                continue
            submit_by = due + REASSERT_LATE_S  # completion keeps a move's ordinary limit (device 12-08 20:33: a
            # tighter one turned a loaded host's slow move into a halted, unconfirmed walk step)
        # The first down follows the dispatch's own last checks at once (a stop seen here, before anything was
        # sent, would leave nothing for the device to confirm).
        stopped = _wait_until(due, submit_by, abort if index else None)
        if stopped:
            return _mistimed(stopped) if timed else _overran(index, step, "wait", start, stopped)
        if time.monotonic() > submit_by:  # right before the post: the stop check above may itself have been slow
            return MISTIMED if timed else _overran(index, step, "submit", start)
        if index == 0 and not_after is not None and time.monotonic() > not_after:
            return EXPIRED  # the deciding frame aged out before anything was posted
        called = time.monotonic()
        if step.kind == "down":
            held[step.contact] = None  # before the call: a down that raised may still have reached the device
            job = controller.post_touch_down(*step.point, step.contact, 1)
        elif step.kind == "move":
            job = controller.post_touch_move(*step.point, step.contact, 1)
        else:
            job = held[step.contact] = controller.post_touch_up(step.contact)
        timing = {"step": index, "kind": step.kind, "contact": step.contact, "due": round(step.at, 4),
                  "posted": round(time.monotonic() - start, 4)}
        LAST_TIMINGS.append(timing)
        if not lifting:
            pending.append((job, ordinary_complete_by))
        if time.monotonic() > returned_by:  # the post itself returned late: not known to be on the controller in time
            return MISTIMED if timed else _overran(index, step, "post", start)
        if optional and time.monotonic() > submit_by:
            # A re-assertion posted inside its window whose call returned after it (device 12-10 07:34: 0.1914 s for a
            # move due at 0.160, the controller taking 13-16 ms a call): judged as the move it is, by the ordinary
            # limit above (risk 516); logged and counted (LATE_REASSERTS). It repeats the held position, so it cannot
            # change the direction, only delay what follows, and what follows keeps its own limits.
            late = {"step": index, "kind": "move", "contact": step.contact, "due": round(step.at, 4),
                    "returned": round(time.monotonic() - start, 4), "call": round(time.monotonic() - called, 4),
                    "late_reassert": True}
            LAST_TIMINGS.append(late)
            LATE_REASSERTS.append(late)
        stopped = _await(job, complete_by, abort)
        if stopped:
            return _mistimed(stopped) if timed else _overran(index, step, "complete", start, stopped)
        timing["done"] = round(time.monotonic() - start, 4)
        if lifting:
            del held[step.contact]
        else:
            pending.pop()
    return DONE


def _overran(index, step, where, start, result=None):
    """Diagnosis only (orchestrator 12-10 07:2x, risk 516): note in LAST_TIMINGS which step overran and where
    ("wait": its due time passed its limit while waiting, "submit": late right before its post, "post": its post
    returned late, "complete": not done by its limit), then hand ``result`` (OVERRUN when None) back unchanged."""
    result = OVERRUN if result is None else result
    if result == OVERRUN:
        LAST_TIMINGS.append({"step": index, "kind": step.kind, "contact": step.contact, "due": round(step.at, 4),
                             "overran": where, "at": round(time.monotonic() - start, 4)})
    return result


def _mistimed(result: str) -> str:
    """A float press's wait ended early: past its tight limit (OVERRUN there) it is MISTIMED; a stop or a failure
    stays what it is. A step past its ordinary limit cannot get here first (the tight limit is never later)."""
    return MISTIMED if result == OVERRUN else result


def _status(job) -> str:
    """One status read of a posted job: "done", "failed" or "pending". A job MaaFramework never queued (a rejected
    post returns the invalid id 0) or no longer knows (status invalid) counts as failed: it will never run."""
    if job is None or not getattr(job, "job_id", 0):
        return "failed"
    status = job.status
    if status.succeeded:
        return "done"
    if status.pending or status.running:
        return "pending"
    return "failed"


def _wait_until(due, limit, abort):
    """Poll (POLL_S) until ``due``: None then; OVERRUN once past ``limit``; ABORTED once ``abort()`` (when given) is
    true, checked before the step is sent."""
    while True:
        now = time.monotonic()
        if now > limit:
            return OVERRUN
        if abort is not None and abort():
            # The stop check itself may have been slow: a stop seen past the limit is an overrun, not an early stop.
            return OVERRUN if time.monotonic() > limit else ABORTED
        if time.monotonic() >= due:
            return None
        time.sleep(min(POLL_S, max(0.0, due - now)))


def _await(job, limit, abort):
    """Poll a posted job (one status read every JOB_POLL_S): None once it is done by ``limit``; FAILED; OVERRUN once
    past ``limit``, also when the read that saw it done returned after it (it proves nothing in time, and the
    overrun is checked before a stop, so a stop never masks it); ABORTED once ``abort()`` is true."""
    while True:
        if time.monotonic() > limit:
            return OVERRUN
        state = _status(job)
        if time.monotonic() > limit:
            return OVERRUN
        if state == "done":
            return None
        if state == "failed":
            return FAILED
        if abort():
            return OVERRUN if time.monotonic() > limit else ABORTED  # a slow stop check: as in _wait_until
        time.sleep(JOB_POLL_S)


def lift(controller, held, pending=()):
    """Lift every contact in ``held`` (contact -> its pending up job, or None) and return (lifted, late, failed).

    First an up is posted for every contact without one (contact 1 first, so contact 0's up comes last), before
    any status read: a stalled status read cannot delay them. Posting does not wait for jobs still pending (a down
    whose job has not completed): the controller runs posted jobs in order, so these ups follow it. Then the jobs
    are polled (one status read each per pass, never a blocking wait) until CLEANUP_S has passed: an up reported
    failed, rejected (invalid id) or whose status read raised is posted once more; a status-read exception is kept
    for that contact only, so every other lift is still attempted, and the first exception is raised at the end.
    ``lifted`` is True when every contact's up was reported done (``held`` keeps the others). ``pending`` holds the
    (job, limit) of a down or move still pending when the gesture stopped; ``late`` is True unless each was seen
    finished by its limit (a jump down that completes after the cap is an overrun, not an early stop). ``failed``
    is True when any job was seen failed or rejected here (a pending down or move, or an up before its retry): the
    gesture is then FAILED, never a clean stop.

    Why the device confirmation covers both contacts (Runtime._dispatch_touch: an injected UP after the frame's
    baseline and the last confirmed lift, then a reading with nothing held). Android reports a contact's lift as
    ACTION_POINTER_UP while another contact is still down, and as ACTION_UP only when the last contact leaves; only
    ACTION_UP is counted as the lift (host.android.target.touch_snapshot). In every shape check_gesture accepts,
    contact 0 is down from the first step to the last, so the enclosed jump's lift is a POINTER_UP and the first
    ACTION_UP after the baseline is the gesture's own final lift; MaaTouch handles commands in the order they were
    posted, so every down and move of the gesture was handled before it. Had contact 1 still been held, contact 0's
    lift would have been a POINTER_UP (no ACTION_UP), and the reading would show the held contact. The cleanup
    keeps the same order (contact 1's up is posted before contact 0's); if a retry reorders them, the last contact
    to leave still produces the only ACTION_UP and the reading after it still shows nothing held, so no
    confirmation can come from a contact that is down. (A partly delivered gesture, a lost jump down for one, is
    not detected this way: risk 113.)"""
    deadline = time.monotonic() + CLEANUP_S
    raised = None
    tries = {contact: 1 for contact, job in held.items() if job is not None}  # a scripted up is the first try

    def post(contact):
        nonlocal raised
        tries[contact] = tries.get(contact, 0) + 1
        try:
            held[contact] = controller.post_touch_up(contact)
        except BaseException as error:  # noqa: BLE001 - the other contacts are still lifted first
            raised = raised or error
            held[contact] = None

    for contact in sorted(held, reverse=True):
        if held[contact] is None:
            post(contact)
    waiting, late, failed, given_up = list(pending), False, False, set()
    while True:
        for contact in sorted(held, reverse=True):
            if contact in given_up:
                continue
            try:
                state = _status(held[contact])
            except BaseException as error:  # noqa: BLE001 - this contact only; the others are still lifted
                raised, state = raised or error, "failed"
            if state == "done":
                del held[contact]
            elif state == "failed":
                failed = True
                if tries.get(contact, 0) < 2:
                    post(contact)  # failed, rejected, or its status unreadable: once more
                else:
                    given_up.add(contact)
        for item in list(waiting):
            job, limit = item
            try:
                state = _status(job)
            except BaseException as error:  # noqa: BLE001 - unknown: it may still be running
                raised, state = raised or error, "pending"
            if time.monotonic() > limit:
                late = True  # not seen finished by its limit
                waiting.remove(item)
            elif state != "pending":
                failed = failed or state == "failed"  # a known controller failure is kept, never a clean stop
                waiting.remove(item)
        if (set(held) <= given_up and not waiting) or time.monotonic() >= deadline:
            break
        time.sleep(JOB_POLL_S)
    late = late or bool(waiting)
    if raised is not None:
        raise raised
    return not held, late, failed


def confirmation_clock():
    """For Runtime's device confirmation after a gesture: (now, sleep, deadline) on this module's clock, the reads
    to end by CONFIRM_S from now. With CLEANUP_S before it, a stop seen during a gesture is answered (marker
    released or kept) well inside the stopper's 5 s, device reads and status RPCs included (each read's own
    timeout is capped by the time left); a status RPC that itself stalls for seconds is risk 112."""
    return (lambda: time.monotonic()), (lambda seconds: time.sleep(seconds)), time.monotonic() + CONFIRM_S


def _refuse_off_android(frame):
    from android.target import UnsupportedInput
    if frame is None:
        raise UnsupportedInput("安卓模拟器上的手势必须说明它依据的是哪一张截图，这一步暂不支持。")


class DecisionExpired(Exception):
    """A gesture's ``not_after`` (time.monotonic) passed before its first contact went down: nothing was sent and
    nothing is halted; the caller captures a new frame and decides again. Raised by Runtime._dispatch_touch at its
    last check, or after perform returned EXPIRED (checked immediately before the first post_touch_down; the input
    count DeviceInputState.inputs has then already counted it, which only makes later frames' freshness stricter)."""


class GestureMistimed(Exception):
    """A float gesture's press missed PRESS_TOLERANCE_S: it ended early, every contact lifted and the lift confirmed
    by the device (nothing held, input not halted, the touch marker released). Raised by Runtime._dispatch_touch
    after that confirmation; the caller stops the walk (the character may be mid-hop: judge a new frame first)."""


def joystick_step(rt, frame, angle_deg, magnitude, duration_s, jump_at_s=None, layout: Layout = DEFAULT_LAYOUT, *,
                  not_after, **lead_in):
    """One joystick movement step decided on ``frame`` (Runtime.gesture's rules); see joystick() (``lead_in``: its
    dwell_s, ramp_moves, ramp_step_s). ``not_after``: the deciding frame's expiry (time.monotonic); past it, right
    before contact-down, DecisionExpired and nothing sent."""
    return rt.gesture(joystick(angle_deg, magnitude, duration_s, jump_at_s, layout, **lead_in), source_frame=frame,
                      not_after=not_after)


def float_step(rt, frame, angle_deg, magnitude, duration_s, presses, start_at_s=FLOAT_AT_S,
               layout: Layout = DEFAULT_LAYOUT, *, not_after, reach=1.0, cancel_at_s=None):
    """One float jump decided on ``frame`` (Runtime.gesture's rules, ``not_after`` as in joystick_step); see
    float_joystick() (``cancel_at_s``: the cancel mode). True when it ran whole and its lift was confirmed;
    GestureMistimed when a press (the cancel press included) missed its timing (lifted early, confirmed)."""
    return rt.gesture(float_joystick(angle_deg, magnitude, duration_s, presses, start_at_s, layout, reach=reach,
                                     cancel_at_s=cancel_at_s),
                      source_frame=frame, not_after=not_after)


def bell_step(rt, frame, point, duration_s, *, not_after):
    """The bell long-press decided on ``frame`` (Runtime.gesture's rules, ``not_after`` as in joystick_step)."""
    return rt.gesture(bell_press(point, duration_s), source_frame=frame, not_after=not_after)


def camera_drag(rt, frame, begin, end, duration_s, *, not_after, end_hold_s=0.0):
    """Turn the camera: a one-contact swipe from ``begin`` to ``end`` over ``duration_s`` (at most GESTURE_MAX_S),
    the ordinary confirmed swipe (Runtime.action) decided on ``frame``, with the gesture freshness rule. Android
    only, with a source frame: refused before Runtime.action otherwise (a desktop swipe must never come from
    here). ``end_hold_s``: the contact held still at ``end`` before it lifts (JSwipe end_hold, as the map's drags:
    a moving lift would carry the camera on), within GESTURE_MAX_S together with the swipe."""
    _refuse_off_android(frame)
    if type(duration_s) not in (int, float) or not math.isfinite(duration_s) or not 0 < duration_s <= GESTURE_MAX_S:
        _refuse(f"的镜头滑动时长 {duration_s} 秒不在 0–{GESTURE_MAX_S} 秒之内")
    if type(end_hold_s) not in (int, float) or not math.isfinite(end_hold_s) or end_hold_s < 0 \
            or duration_s + end_hold_s > GESTURE_MAX_S:
        _refuse(f"的镜头滑动停留 {end_hold_s} 秒不合适（和滑动一起不能超过 {GESTURE_MAX_S} 秒）")
    # Runtime.gesture: the gesture freshness rule (decided on a frame captured after the last input, and counted as
    # a gesture, so no later input uses a frame from before the camera turned), the stop window, the device-confirmed
    # lift.
    return rt.gesture(camera_swipe(begin, end, duration_s, end_hold_s), source_frame=frame, not_after=not_after)


def camera_swipe(begin, end, duration_s, end_hold_s=0.0) -> Gesture:
    """The camera drag's script: contact 0 down at ``begin``, CAMERA_MOVES even moves to ``end`` over ``duration_s``,
    held still ``end_hold_s``, lifted."""
    begin, end = tuple(int(round(v)) for v in begin), tuple(int(round(v)) for v in end)
    steps = [Step(0.0, "down", 0, begin)]
    steps += [Step(round(duration_s * k / CAMERA_MOVES, 6), "move", 0,
                   (round(begin[0] + (end[0] - begin[0]) * k / CAMERA_MOVES),
                    round(begin[1] + (end[1] - begin[1]) * k / CAMERA_MOVES))) for k in range(1, CAMERA_MOVES + 1)]
    steps.append(Step(round(duration_s + end_hold_s, 6), "up", 0))
    return Gesture(CAMERA, tuple(steps))
