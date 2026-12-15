"""The walk simulator shared by the movement tests (android.move's Walker on a scripted world and a fake clock): the
clock, the frames, the world, the gesture recorder (FakeIo), the minimap reader (FakeReader) and ``walker``.

Imported after the test module has put ``agent/`` on sys.path. Its frames carry no pixels: a test module walking them
installs android_test_support.hud's scoped walk_hud.missing in its setUpModule. No device, no input.
"""
from __future__ import annotations

import math
import random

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
        self.minimap = None  # a Minimap: what the minimap shows over time (None: the position, as always)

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
        reading = None
        if self.minimap is not None:
            (x, y), reading = self.minimap.read(at, (x, y))
        frame = Frame(self.observed, (x, y), kind, reason=reason, present=self.present)
        if reading is not None:
            frame.reading = reading  # FakeReader.fix: a CANDIDATE reads as a ridge reading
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
        if frame.number in self.bad:  # a test's explicit reading: over a minimap candidate too
            return self.bad[frame.number]
        if getattr(frame, "reading", TRUSTED) == CANDIDATE:  # never reliable; its candidate where the minimap put it
            return Fix(x, y, RIDGE_SCORE, heading, 1.0 if heading is not None else 0.0, False, "outside_camera_cone",
                       ridge=RIDGE_SHAPE, ridge_candidate=(x, y, RIDGE_SCORE))
        return Fix(x, y, self.score, heading, 1.0 if heading is not None else 0.0, self.score >= 0.55, "luma")


# -- what the minimap shows over time (lead 99, all off by default: FakeIo.minimap None reads the position as always) --

TRUSTED, CANDIDATE = "trusted", "candidate"  # a reading's kind (Minimap.read); a CANDIDATE is never reliable
RIDGE_SCORE = 0.95  # 12-11 on route 2's ridge: both tracks matched alike, and high
RIDGE_SHAPE = (20.0, 2.0, 0.0)  # minimap.Fix.ridge of FakeReader's ridge readings (long u, short u, axis bearing)
MINIMAP_UPDATE_S = 0.2  # 12-11 fast frames: a new minimap position about every 0.2 s (58 % of the 13 Hz ticks repeated)

# Route 2 (xinghai_crystal_2) between points 37 and 38: the map match there has two parallel tracks. The two recorded
# whole arrivals (12-11): the reading's y (map units) and how long it stayed there (s), x following the character
# (868-875). Map coordinates and timings only.
ROUTE2_RIDGE = ((868.75, 960.45), (876.6, 955.65))  # points 37 and 38
RIDGE_ARRIVAL_1 = ((957.7, 1.03), (959.9, 0.23), (957.9, 2.0))
RIDGE_ARRIVAL_2 = ((957.6, 1.47), (961.0, 0.43), (957.7, 0.23), (959.9, 1.9), (961.8, 0.98))
ROUTE2_SPIKES = (904.1, 935.25)  # point 41: spikes of at most one minimap update near it (Spikes)


class Ridge:
    """A two-track stretch from ``start`` to ``end`` (map positions): with the character inside it (along the line,
    within ``width`` u across), every reading is a CANDIDATE on one of two parallel tracks, the tracks taking turns in
    coherent runs of ``runs`` seconds from the first reading inside: track 0 the character's own position, the other
    that moved ``gap`` u to one side (both drawn once per ridge: exactly two tracks). With ``preset``
    (``RIDGE_ARRIVAL_*``) the runs are those literally, the reading's y the run's, its x the character's; the last run's
    y holds after them (a recording, exempt from the synthetic bounds: its levels are what was read). Past ``end``,
    within ``tail`` u of it, the readings are smooth CANDIDATEs (the character's position); elsewhere TRUSTED. Leaving
    the stretch cuts the run under way; coming back starts the runs again. Seeded (``seed``); nothing from real time."""

    def __init__(self, start, end, *, width=6.0, tail=0.0, gap=(2.3, 4.2), runs=(0.2, 2.0), preset=None, seed=0):
        self.start, self.end = (float(start[0]), float(start[1])), (float(end[0]), float(end[1]))
        self.length = math.dist(self.start, self.end)
        if not self.length:
            raise ValueError("a ridge needs a start and an end apart")
        self.unit = ((self.end[0] - self.start[0]) / self.length, (self.end[1] - self.start[1]) / self.length)
        self.width, self.tail, self.gap, self.runs, self.preset = width, tail, gap, runs, preset
        self.rng = random.Random(seed)
        self.side, self.offset = self.rng.choice((-1.0, 1.0)), self.rng.uniform(*gap)
        self.first = None  # the time of the first reading inside
        self.slack = 0.0  # a Minimap's update period: the first run's later end (see _run)
        self.schedule = []  # (run end, seconds since ``first``; offset u (0: track 0) or the preset's y)

    def where(self, position) -> str:
        """"stretch", "tail" or "" for a map position."""
        dx, dy = position[0] - self.start[0], position[1] - self.start[1]
        along = dx * self.unit[0] + dy * self.unit[1]
        across = abs(dx * self.unit[1] - dy * self.unit[0])
        if across > self.width or along < 0:
            return ""
        if along <= self.length:
            return "stretch"
        return "tail" if math.dist(position, self.end) <= self.tail else ""

    def _run(self, since):
        since += 1e-9  # a run ends at its sum of durations, read on update instants computed in floating point
        while not self.schedule or self.schedule[-1][0] <= since:
            done = self.schedule[-1][0] if self.schedule else 0.0
            if self.preset:
                if len(self.schedule) >= len(self.preset):
                    return self.schedule[-1][1]  # the recording's last level holds
                level, seconds = self.preset[len(self.schedule)]
            else:  # the first run is read from the entry, later ones from update instants: it is drawn one update short
                far = self.rng.random() < 0.5 if not self.schedule else self.schedule[-1][1] == 0.0
                longest = self.runs[1] if self.schedule else max(self.runs[0], self.runs[1] - self.slack)
                level, seconds = (self.offset if far else 0.0), self.rng.uniform(self.runs[0], longest)
            self.schedule.append((done + seconds, level))
        return next(level for end, level in self.schedule if end > since)

    def reading(self, at, position):
        place = self.where(position)
        if place != "stretch":
            self.first, self.schedule = None, []  # out of the stretch: the runs start again on coming back
            return position, (CANDIDATE if place == "tail" else TRUSTED)
        if self.first is None:
            self.first = at
        level = self._run(max(0.0, at - self.first))
        if self.preset:
            return (position[0], level), CANDIDATE
        normal = (-self.unit[1] * self.side, self.unit[0] * self.side)
        return (position[0] + level * normal[0], position[1] + level * normal[1]), CANDIDATE


class Spikes:
    """Within ``radius`` of ``centre``, a read starts a spike with ``chance``: one far reading, ``size`` u off the
    reading before it (as the recordings were measured) in a drawn direction, held unchanged for a drawn ``seconds`` (every read inside gets that same
    reading: the repeats the 13 Hz ticks see), then the reading is clean again for at least one read. The default
    lasts at most one minimap update (MINIMAP_UPDATE_S): route 2's point 41 on 12-11 (lead 97's per-frame fixes, 2
    passes), 3 spikes of 0.03-0.18 s (1-5 frames at 30 fps), 6.1-8.3 u, one far reading each. Seeded."""
    FOLLOWS = False  # the far reading stays where it appeared

    def __init__(self, centre, *, radius=4.0, chance=0.15, seconds=(0.03, MINIMAP_UPDATE_S), size=6.0, seed=0):
        self.centre, self.radius, self.chance, self.seconds, self.size = centre, radius, chance, seconds, size
        self.rng = random.Random(seed)
        self.until, self.far, self.offset, self.last = None, None, None, None

    def reading(self, at, shown):
        self.last = self._reading(at, shown)  # the reading before the next one
        return self.last

    def _reading(self, at, shown):
        if self.until is not None:
            if at < self.until - 1e-9:
                return (shown[0] + self.offset[0], shown[1] + self.offset[1]) if self.FOLLOWS else self.far
            self.until = None
            return shown
        if math.dist(shown, self.centre) > self.radius or self.rng.random() >= self.chance:
            return shown
        self.until, direction = at + self.rng.uniform(*self.seconds), self.rng.uniform(0.0, 2 * math.pi)
        base = self.last or shown
        self.far = (base[0] + self.size * math.sin(direction), base[1] - self.size * math.cos(direction))
        self.offset = (self.far[0] - shown[0], self.far[1] - shown[1])
        return self.far


class Excursion(Spikes):
    """Not a spike: the reading moved ``size`` u for a drawn ``seconds`` over several minimap updates, following the
    character (each update a new far reading) -- the kind of a ridge's coherent wrong track. No recording shows one
    off a ridge; the tracker's known bound (risk 1003: it may believe one and then lose the track)."""
    FOLLOWS = True

    def __init__(self, centre, *, seconds=(0.4, 1.0), **options):
        super().__init__(centre, seconds=seconds, **options)


class Minimap:
    """What the minimap reading shows at time ``at`` for the character at ``position``: with ``update_s`` a new
    reading only on the first read after each ``phase`` + k * ``update_s`` (between those the same reading repeats;
    the reading is the position at that read, not at the update instant; a read on the other side of a ridge boundary
    than the last reading's is a new reading) with the ``ridge``'s tracks as of the update instant; the ``spikes``
    (or an ``Excursion``) on the reads, by time. ``Minimap()`` reads the position itself."""

    def __init__(self, *, update_s=None, phase=0.0, ridge=None, spikes=None):
        self.update_s, self.phase, self.ridge, self.spikes = update_s, phase, ridge, spikes
        if ridge is not None:
            ridge.slack = update_s or 0.0
        self.update, self.shown, self.place = None, None, None

    def read(self, at, position):
        """``((x, y), kind)``."""
        position = tuple(position)
        update = math.floor((at - self.phase) / self.update_s + 1e-9) if self.update_s else None
        place = self.ridge.where(position) if self.ridge is not None else ""
        if update is None or update != self.update or place != self.place:  # a ridge boundary crossed: a new reading
            entered = place != self.place and self.update == update  # mid-update: the run starts at this read
            self.update, self.place = update, place  # the ridge's runs on the update instants: none skipped
            when = at if update is None or entered else self.phase + update * self.update_s
            self.shown = self.ridge.reading(when, position) if self.ridge is not None else (position, TRUSTED)
        shown, kind = self.shown
        return (shown if self.spikes is None else self.spikes.reading(at, shown)), kind


def walker(world, *, kinds=None, step_results=None, reader=None, clock=None, minimap=None, **options):
    clock = clock or Clock()
    io = FakeIo(world, clock, kinds, step_results)
    io.minimap = minimap
    return Walker(io, reader or FakeReader(world), clock=clock, **options), io
