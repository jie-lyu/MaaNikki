"""The steered push's tick simulator (moved from scripts/test_android_steer.py, risk 1004, so that
test_android_steer_tracked shares it): a character, its camera and a fast-frame io for android.steer.steer_push, on
a simulated clock (no real time)."""
from __future__ import annotations

from dataclasses import dataclass
import math
import random

from android import steer

CENTRE, RING = (212, 572), 73


@dataclass
class Fix:  # minimap.Fix's fields the loop and move.resolve_ridge read
    x: float
    y: float
    heading: float | None
    reliable: bool = True
    score: float = 0.0
    method: str = "luma"
    ridge: tuple | None = None
    ridge_candidate: tuple | None = None

    def __post_init__(self):
        if not self.score:
            self.score = 0.75 if self.reliable else 0.3

    def log(self):
        return {"x": round(self.x, 2), "y": round(self.y, 2), "reliable": self.reliable}


class Sim:
    """The character and its camera. Costs (s) are the device's measured medians (lead 77, 12-11)."""
    COST = {"grab": 0.035, "fix": 0.016, "hud": 0.005, "focus": 0.009, "text": 0.2, "move": 0.003}

    def __init__(self, start=(0.0, 0.0), yaw=0.0, *, speed=6.2, lag=0.15, cam_rate=19.0, pos_noise=0.0,
                 yaw_noise=0.0, seed=1, wall_x=None):
        self.t, self.x, self.y, self.yaw = 100.0, float(start[0]), float(start[1]), float(yaw)
        self.vx = self.vy = 0.0
        self.speed, self.lag, self.cam_rate = speed, lag, cam_rate
        self.pos_noise, self.yaw_noise = pos_noise, yaw_noise
        self.rng = random.Random(seed)
        self.point = CENTRE  # contact 0, down at the centre
        self.wall_x = wall_x
        self.moves = []
        self.calls = {k: [] for k in self.COST}
        # failure injection: name -> set of call indices (0-based) at which the check fails
        self.fail = {}
        self.extra = {}  # name -> extra seconds per call

    # the physics
    def advance(self, dt):
        steps = max(1, int(dt / 0.005))
        h = dt / steps
        for _ in range(steps):
            dx, dy = self.point[0] - CENTRE[0], self.point[1] - CENTRE[1]
            mag = min(1.0, math.hypot(dx, dy) / RING)
            if mag > 0.2:
                angle = math.degrees(math.atan2(dy, dx))
                world = (angle + self.yaw - 270) % 360
                wx, wy = math.sin(math.radians(world)), -math.cos(math.radians(world))
                side = steer.signed_diff(world, self.yaw)
                self.yaw = (self.yaw + self.cam_rate * h * math.sin(math.radians(side))) % 360
            else:
                wx = wy = 0.0
            tvx, tvy = wx * self.speed * mag, wy * self.speed * mag
            k = min(1.0, h / self.lag)
            self.vx += (tvx - self.vx) * k
            self.vy += (tvy - self.vy) * k
            nx, ny = self.x + self.vx * h, self.y + self.vy * h
            if self.wall_x is not None and nx > self.wall_x:
                nx, self.vx = self.x, 0.0
            self.x, self.y = nx, ny
        self.t += dt

    def _call(self, name):
        index = len(self.calls[name])
        self.calls[name].append(self.t)
        self.advance(self.COST[name] + self.extra.get(name, 0.0))
        return index in self.fail.get(name, ())

    # the io
    def now(self):
        return self.t

    def wait_until(self, due):
        if due > self.t:
            self.advance(due - self.t)

    def abort(self):
        return len(self.calls["grab"]) in self.fail.get("abort", ())

    def grab(self):
        failed = self._call("grab")
        return None if failed else ("frame", self.t, self.x, self.y, self.yaw)

    def hud(self, frame):
        return not self._call("hud")

    def text_ok(self, frame):
        failed = self._call("text")
        return (False, "narration") if failed else (True, "hud")

    def focus(self):
        return not self._call("focus")

    def fix(self, frame, hint):
        index = len(self.calls["fix"])
        failed = self._call("fix")
        _, _, x, y, yaw = frame
        x += self.rng.gauss(0, self.pos_noise)
        y += self.rng.gauss(0, self.pos_noise)
        heading = (yaw + self.rng.gauss(0, self.yaw_noise)) % 360
        if index in self.fail.get("jump", ()):
            x += 6.0
        if index in self.fail.get("heading", ()):
            heading = None
        if index in self.fail.get("ridge", ()):  # a ridge reading (minimap.Fix.ridge): its candidate where it stands
            off = self.extra.get("ridge_off", 0.0)  # (plus this many u east)
            return Fix(x + 7.0, y, heading, reliable=False, score=0.95, method="outside_camera_cone",
                       ridge=(20.0, 2.0, 90.0), ridge_candidate=(frame[2] + off, frame[3], 0.95))
        return Fix(x, y, heading, reliable=not failed)

    def move(self, point):
        index = len(self.calls["move"])
        self._call("move")
        if index in self.fail.get("move_failed", ()):
            return False
        if index in self.fail.get("move_overrun", ()):
            return None
        self.point = point
        self.moves.append((self.t, point))
        return True
