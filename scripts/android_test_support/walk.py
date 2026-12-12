"""The walk simulator shared by the movement tests (android.move's Walker on a scripted world and a fake clock): the
clock, the frames, the world, the gesture recorder (FakeIo), the minimap reader (FakeReader) and ``walker``.

Imported after the test module has put ``agent/`` on sys.path. Its frames carry no pixels: a test module walking them
installs android_test_support.hud's scoped walk_hud.missing in its setUpModule. No device, no input.
"""
from __future__ import annotations

import math

from android import move
from android.minimap import Fix
from android.move import Observation, Walker

PROMPT_EXTENT = (747, 324, 1021, 360)  # prompt_verdict's extent on m2-rl10 t00-b-hud


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class Frame:
    """What one capture showed: the minimap position (lagging right after a lift when the world says so)."""

    def __init__(self, number, position, kind="hud", present=True, reason=""):
        self.number, self.position, self.kind, self.present, self.reason = number, position, kind, present, reason

    def __repr__(self):
        return f"Frame({self.number}, {self.position}, {self.kind})"


class World:
    """The character (map units), the camera yaw, and how a step moves it: full deflection covers
    move.expected_distance(seconds) * ``gain`` along yaw + angle - 270 (unless ``blocked``)."""

    def __init__(self, start, yaw=30.0, gain=1.0, blocked=False, lag=0.0):
        self.position, self.yaw, self.gain, self.blocked, self.lag = tuple(start), yaw, gain, blocked, lag
        self.before = self.position  # where the minimap still was when the last step began


class FakeIo:
    CAPTURE_S = 0.3  # reading + capture + classification
    OVERHEAD_S = 0.1  # lift confirmation after the gesture's own duration

    def __init__(self, world, clock, kinds=None, step_results=None):
        self.world, self.clock = world, clock
        self.kinds = list(kinds or [])  # kinds of the next observations (then "hud")
        self.step_results = list(step_results or [])
        self.steps, self.pauses, self.saved, self.logs, self.records, self.bells = [], [], [], [], [], []
        self.observed, self.frames = 0, []
        self.lift_at = None
        self.stop_after_steps = None
        self.stop_after_observations = None
        self.bell_raises = None
        self.captured, self.started, self.not_afters = {}, {}, []
        self.present = True  # the minimap chevron on the next frames
        self.regions = lambda number: ("登上鸣鸣列车", move.TRACKER_DISTANCE)  # the tracker's rows on frame ``number``
        self.name_only = lambda number: False  # Verdict.name_only on frame ``number``
        self.prompts = lambda number: (PROMPT_EXTENT,) if self.kinds_seen.get(number) == "hud_prompt" else ()
        self.fragments = lambda number: ()  # Verdict.fragments: text the noise filters dropped
        self.quest_distance = lambda number: None  # Verdict.quest_distance: the quest bar's metres on frame ``number``
        self.kinds_seen = {}
        self.floats, self.float_results, self.air_until = [], [], None  # the float step (lead 36)

    def stopped(self):
        return (self.stop_after_steps is not None and len(self.steps) >= self.stop_after_steps) or (
            self.stop_after_observations is not None and self.observed >= self.stop_after_observations)

    def observe(self):
        self.clock.t += getattr(self, "delay_next", 0.0)
        self.delay_next = 0.0
        at = self.clock()
        self.clock.t += self.CAPTURE_S
        kind = self.kinds.pop(0) if self.kinds else "hud"
        reason, text = "", None
        if isinstance(kind, tuple):
            kind, reason, *more = kind
            text = more[0] if more else None  # Verdict.text: an "other" of the text class
        x, y = self.world.position
        if self.world.lag and self.lift_at is not None and at - self.lift_at < move.SETTLE_S:
            bx, by = self.world.before
            x, y = bx + (x - bx) * (1 - self.world.lag), by + (y - by) * (1 - self.world.lag)
        self.observed += 1
        frame = Frame(self.observed, (x, y), kind, reason=reason, present=self.present)
        if self.air_until is not None and at < self.air_until:
            frame.hidden = ("jump",)  # in the air after a float: the jump key's icon is not its template
        self.frames.append(frame)
        self.captured[frame.number] = self.clock()
        self.started[frame.number] = at
        self.kinds_seen[frame.number] = kind
        return Observation(frame, kind, at, reason, self.clock(), self.regions(self.observed),
                           name_only=self.name_only(self.observed), prompts=self.prompts(self.observed),
                           fragments=self.fragments(self.observed), quest_distance=self.quest_distance(self.observed),
                           text=text)

    BELL_S = 4.0

    def step(self, frame, angle, seconds, jump_at, *, not_after=None, magnitude=1.0):
        assert frame is self.frames[-1], "a step must be decided on the frame just captured"
        assert not_after is not None and not_after <= self.started[frame.number] + move.MAX_DECISION_AGE_S + 1e-9
        self.not_afters.append(not_after)
        assert not any(kind == "step" and record["step"] == len(self.steps) + len(self.floats)
                       for kind, record in self.records), \
            "a step's record is written only after its lift"
        ok = self.step_results.pop(0) if self.step_results else True
        if isinstance(ok, BaseException):
            raise ok  # raised before contact-down: nothing sent
        self.steps.append({"frame": frame, "angle": angle, "seconds": seconds, "jump_at": jump_at,
                           "position": self.world.position, "magnitude": magnitude})
        self.world.before = self.world.position
        if ok and not self.world.blocked:
            heading = math.radians((self.world.yaw + angle - 270) % 360)
            distance = move.expected_distance(seconds) * self.world.gain * magnitude
            x, y = self.world.position
            self.world.position = (x + distance * math.sin(heading), y - distance * math.cos(heading))
        self.clock.t += seconds + self.OVERHEAD_S
        self.lift_at = self.clock()
        return ok

    def bell(self, frame, *, not_after=None):
        assert frame is self.frames[-1]
        assert not_after is not None and not_after <= self.started[frame.number] + move.MAX_DECISION_AGE_S + 1e-9
        self.not_afters.append(not_after)
        if self.bell_raises is not None:
            error, self.bell_raises = self.bell_raises, None
            raise error
        self.bells.append(frame)
        self.clock.t += 4.1
        self.lift_at = self.clock()
        return True

    FLOAT_AIR_S = 1.5  # after the lift, until the jump key's template is back
    FLOAT_AFTER_S = 1.0

    def float_step(self, frame, angle, seconds, *, not_after=None, magnitude=1.0):
        """One float gesture: the character moves the model's distance (a half push: HALF_PUSH_POINTS) x
        world.float_gain along the push, plus world.float_side sideways (to the right of it)."""
        assert frame is self.frames[-1], "a float must be decided on the frame just captured"
        assert not_after is not None and not_after <= self.started[frame.number] + move.MAX_DECISION_AGE_S + 1e-9
        self.not_afters.append(not_after)
        ok = self.float_results.pop(0) if self.float_results else True
        if isinstance(ok, BaseException):
            raise ok
        self.floats.append({"frame": frame, "angle": angle, "seconds": seconds, "position": self.world.position,
                            "magnitude": magnitude})
        self.world.before = self.world.position
        if ok:
            heading = math.radians((self.world.yaw + angle - 270) % 360)
            distance = (move.float_distance(seconds) if magnitude == 1.0 else move.half_push_distance(magnitude)) \
                * getattr(self.world, "float_gain", 1.0)
            side = getattr(self.world, "float_side", 0.0)
            x, y = self.world.position
            self.world.position = (x + distance * math.sin(heading) + side * math.cos(heading),
                                   y - distance * math.cos(heading) + side * math.sin(heading))
        self.clock.t += seconds + self.OVERHEAD_S
        self.lift_at = self.clock()
        self.air_until = self.clock() + self.FLOAT_AIR_S
        self.delay_next = self.FLOAT_AFTER_S  # the walker's own work after the lift, before its next capture
        return ok

    def camera_drag(self, frame, begin, end, seconds, *, end_hold_s, not_after=None):
        """A camera drag: the yaw turns by px x world.camera_sign / world.camera_ratio (default: as move assumes)."""
        assert frame is self.frames[-1], "a camera drag must be decided on the frame just captured"
        assert not_after is not None and not_after <= self.started[frame.number] + move.MAX_DECISION_AGE_S + 1e-9
        results = getattr(self, "camera_results", [])
        ok = results.pop(0) if results else True
        if isinstance(ok, BaseException):
            raise ok
        self.cameras = getattr(self, "cameras", []) + [{"frame": frame, "begin": begin, "end": end,
                                                         "seconds": seconds, "hold": end_hold_s}]
        camera = self.cameras[-1]
        px = end[0] - begin[0]
        if ok:
            ratio = getattr(self.world, "camera_ratio", move.CAMERA_PX_PER_DEG)
            sign = getattr(self.world, "camera_sign", move.CAMERA_DRAG_SIGN)
            self.world.yaw = (self.world.yaw + px * sign / ratio) % 360 if ratio else self.world.yaw
        self.clock.t += seconds + end_hold_s + self.OVERHEAD_S
        self.lift_at = camera["lift"] = self.clock()
        return ok

    def pause(self, seconds):
        self.pauses.append((len(self.steps), round(seconds, 3)))
        self.clock.t += seconds
        return not self.stopped()

    def save(self, stage, reason, frame, details=None):
        self.saved.append((stage, reason, frame))
        self.details = getattr(self, "details", []) + [details or {}]
        return True

    def log(self, text, *, detail=False):
        self.logs.append((detail, text))

    def record(self, kind, record, frame):
        self.records.append((kind, record))
        return None if frame is None else f"frame-{getattr(frame, 'number', 'real')}"


def frame_captured(io, frame):
    return io.captured.get(getattr(frame, "number", None), None)


class FakeReader:
    """Reads the frame's minimap position exactly, the world's yaw as the camera heading; ``bad`` frames (by
    number) read as a weak or misplaced match."""

    def __init__(self, world, *, score=0.75, bad=None, heading_missing=(), slow=(), clock=None, bounds=None):
        self.world, self.score, self.bad, self.heading_missing = world, score, dict(bad or {}), set(heading_missing)
        self.slow, self.clock, self.bounds = set(slow), clock, bounds  # slow: decision takes MAX_DECISION_AGE_S
        self.calls = []

    def present(self, frame):
        return frame.present

    def within(self, x, y):
        return self.bounds is None or (0 <= x < self.bounds[0] and 0 <= y < self.bounds[1])

    def fix(self, frame, hint, search_radius):
        self.calls.append((frame.number, hint, search_radius))
        if frame.number in self.slow and self.clock is not None:
            self.clock.t += move.MAX_DECISION_AGE_S  # with the capture (0.3 s): older than the limit
        x, y = frame.position
        heading = None if frame.number in self.heading_missing else self.world.yaw
        if frame.number in self.bad:
            return self.bad[frame.number]
        return Fix(x, y, self.score, heading, 1.0 if heading is not None else 0.0, self.score >= 0.55, "luma")


def walker(world, *, kinds=None, step_results=None, reader=None, clock=None, **options):
    clock = clock or Clock()
    io = FakeIo(world, clock, kinds, step_results)
    return Walker(io, reader or FakeReader(world), clock=clock, **options), io
