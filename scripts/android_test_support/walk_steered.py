"""Steered pushes in the walk simulator (moved from the route-2 experiment harness, risk 1013): android.move's Walker
with ``io.steer`` on a FakeIo whose every push runs android.steer.steer_push on steer_sim's tick model, the world and
the clock synced before and after, the minimap read through FakeIo's ``Minimap`` (a CANDIDATE reads as a ridge fix).

``CALIBRATED`` is one option, off by default (``calibration=None``: the uncalibrated model as before, run 6.2 u/s, 0.5 s
of run-on at the ramp's time constant, the walker's clock at its end, FakeIo's look cost). Nothing here changes
android_test_support.walk: a test that does not build a ``SteeredIo`` walks exactly as before. No device, no input,
no real time.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import random

from android import gesture, steer
from android_test_support import walk as sim
from android_test_support.steer_sim import CENTRE, Fix, Sim


@dataclass(frozen=True)
class Calibration:
    """The clock, the coast and the spikes fitted to the device (lead 107's measurements; lead 108's coast in time).

    - ``look_s``: FakeIo's cost of one look on the steered chain. Fitted so that the gap per lift, (wall - held) /
      lifts, matches the device's 1.64 s (12-11, one steered-chain run): 0.65 gives 1.63-1.67 on route 2. ``look_stop_s``
      the same for the stop-and-look walker: 1.0 gives 1.47 against the controller frames' 1.44-1.57 (n = 6).
    - ``run_u_s``: the full ring's speed, device 6.5-7.2 u/s.
    - ``coast_u``: the physical coast after a steered lift at full speed, drawn per lift (slower: in proportion), by its
      own time constant (coast / run speed); device 1.25-2.55 u measured from the lift tick's fix.
    - ``spike_u``, ``spike_chance``: a spike's size off the reading before and its chance per read; device 6.1-8.3 u,
      n = 3 in lead 97's recordings (all within a held push).
    - The clock: the walker resumes OVERHEAD_S after the lift (the gesture's lift confirmation) and the coast unfolds
      in time, so a look during it sees the character where it is then (the minimap's own 5 Hz update on top). The
      chain's settled look then comes SETTLE_S + OVERHEAD_S after the lift (device lift -> look 1.04 / 1.07 s min /
      median) and reads the place the coast ended (device: 160 of 162 such looks after steered pushes read a new
      coordinate, a median 1.92 u from the last tick's; the simulator 2.0 u). Without it the whole coast happened
      before the first look 0.6 s after the lift and the settled look repeated that look's reading (risk 1013).
    """
    look_s: float = 0.65
    look_stop_s: float = 1.0
    run_u_s: float = 6.8
    coast_u: tuple = (1.2, 2.4)
    spike_u: tuple = (6.1, 8.3)
    spike_chance: float = 0.03
    cam_rate: float = 19.0  # steer_sim.Sim's camera auto-rotation, deg/s x sin(the stick's angle off forward)
    yaw_lag_s: float = 0.0  # a frame's yaw is the camera's this long before the frame (risk 1025)


CALIBRATED = Calibration()
CAMERA = Calibration(cam_rate=15.0, yaw_lag_s=0.15)  # + the device's camera (12-14 steered pushes: rate = K sin(stick -
# 270), K 15.0, n 680, R^2 0.58; 18.6 on route 2's stretch) and the stick's late effect (the readings' travel fits
# yaw + stick - 270 best 0.28-0.30 s late; the tick model's own velocity lag is 0.15 s, so the frames' yaw 0.15 s more)
UNCALIBRATED_RUN_U_S = 6.2  # steer_sim.Sim's default speed (lead 81's tick model)
RUNON_S = 0.5  # the uncalibrated run-on after a lift


class SizedSpikes(sim.Spikes):
    """Each spike's size drawn from ``sizes`` (its own generator: the start and direction draws are unchanged)."""

    def __init__(self, *args, sizes=(6.0, 6.0), seed=0, **kwargs):
        super().__init__(*args, seed=seed, **kwargs)
        self.sizes, self.size_draw = sizes, random.Random(seed + 1000)

    def _reading(self, at, shown):
        if self.until is None:
            self.size = self.size_draw.uniform(*self.sizes)
        return super()._reading(at, shown)


class TickSim(Sim):
    """steer_sim.Sim reading FakeIo's minimap, with the gesture's guard on a hold's limit and (calibrated) the coast
    after a lift by its own time constant."""

    def __init__(self, minimap, **kwargs):
        super().__init__(**kwargs)
        self.minimap, self.down_at, self.limit = minimap, None, gesture.STEER_MAX_S
        self.coast_lag, self.draw = self.lag, random.Random(kwargs.get("seed", 0) + 2000)
        self.last_read = None
        self.yaw_lag, self.yaws = 0.0, []  # (t, yaw) since the push began: the frames' lagged yaw

    def advance(self, dt):
        ramp = self.lag
        if self.point == CENTRE:
            self.lag = self.coast_lag
        try:
            super().advance(dt)
        finally:
            self.lag = ramp
            self.yaws.append((self.t, self.yaw))

    def grab(self):
        frame = super().grab()
        if frame is None or not self.yaw_lag:
            return frame
        then = self.t - self.yaw_lag  # the camera then, interpolated between the logged steps (review: a 0.2 s check)
        after = next((i for i, (t, _) in enumerate(self.yaws) if t > then), None)
        if after is None or after == 0:
            return frame[:4] + (self.yaws[-1 if after is None else 0][1],)
        (t0, y0), (t1, y1) = self.yaws[after - 1], self.yaws[after]
        return frame[:4] + ((y0 + steer.signed_diff(y1, y0) * (then - t0) / (t1 - t0)) % 360,)

    def fix(self, frame, hint):
        self._call("fix")
        _, t, x, y, yaw = frame
        (rx, ry), kind = self.minimap.read(t, (x, y)) if self.minimap is not None else ((x, y), sim.TRUSTED)
        self.last_read = (rx, ry)
        if kind == sim.CANDIDATE:
            return Fix(rx, ry, yaw, reliable=False, score=0.95, method="outside_camera_cone",
                       ridge=sim.RIDGE_SHAPE, ridge_candidate=(rx, ry, 0.95))
        return Fix(rx, ry, yaw)

    def move(self, point):  # gesture._steer_move's guard on the hold's limit
        if self.down_at is not None and self.t - self.down_at > self.limit:
            self._call("move")
            return None
        return super().move(point)


class SteeredIo(sim.FakeIo):
    """FakeIo with the dev chain's ``steer`` on a TickSim. ``judge``: TrackedPosition's (None: the chain's FixJudge).
    ``pushes``: (began, held, reason, target, crossing bound, crossed, stretch) per push; ``coasts``: (physical,
    last reading to rest) per lift; ``state_at``: set to a callable (the estimate's state at a time) to record
    ``looks``: (state, look reading vs the last tick's, lift -> look) at each push after a push with no step between."""

    def __init__(self, world, clock, *, minimap=None, judge=None, calibration=None, seed=0, stop_and_look=False):
        super().__init__(world, clock)
        self.minimap, self.judge, self.calibration = minimap, judge, calibration
        if calibration is not None:
            self.CAPTURE_S = calibration.look_stop_s if stop_and_look else calibration.look_s
        speed = calibration.run_u_s if calibration is not None else UNCALIBRATED_RUN_U_S
        self.ts = TickSim(minimap, start=world.position, yaw=world.yaw, seed=seed, speed=speed,
                          cam_rate=calibration.cam_rate if calibration is not None else 19.0)
        self.ts.yaw_lag = calibration.yaw_lag_s if calibration is not None else 0.0
        self.pushes, self.coasts, self.looks, self.state_at = [], [], [], None
        self.tick_logs = []  # each push's steer_push ticks (the chain's steer.jsonl tick_log)
        self.coast, self._lift = None, None  # [(t, x, y)] of the last calibrated coast; (lift, last reading, lifts)
        if not stop_and_look:
            self.steer = self._steer

    def step(self, *args, **kwargs):
        records = self.records  # FakeIo's record-numbering assertion does not count the pushes
        self.records = []
        try:
            return super().step(*args, **kwargs)
        finally:
            self.records = records

    def observe(self):
        at = self.clock.t + getattr(self, "delay_next", 0.0)
        if not self.coast or at >= self.coast[-1][0]:
            return super().observe()
        final = self.world.position
        self.world.position = next((x, y) for t, x, y in self.coast if t >= at)
        try:
            return super().observe()
        finally:
            self.world.position = final

    def _steer(self, frame, start, target, radius, angle, max_s, not_after):
        base = steer.replace(steer.Params(), runon_u=steer.CHAIN_RUNON_U)
        p = steer.replace(base, max_s=max(0.0, min(steer._bound(self.judge, start, target, base.max_s), float(max_s))))
        p = steer.replace(p, max_s=min(steer._bound(self.judge, start, target, steer.PUSH_MAX_S), p.max_s))
        ts = self.ts
        ts.t, (ts.x, ts.y), ts.yaw, ts.vx, ts.vy, ts.point = self.clock.t, self.world.position, self.world.yaw, 0.0, 0.0, CENTRE
        ts.yaws = [(ts.t, ts.yaw)]  # standing before the push: the camera still
        ts.limit = p.max_s + steer.HOLD_MARGIN_S if p.max_s > steer.PUSH_MAX_S else gesture.STEER_MAX_S
        ts.down_at = began = ts.t
        lifts = len(self.steps) + len(self.floats)
        if self.state_at is not None and self._lift is not None and self.frames and self._lift[2] == lifts:
            look = self.frames[-1]
            self.looks.append((self.state_at(self.clock.t), round(math.dist(look.position, self._lift[1]), 2),
                               round(self.started[look.number] - self._lift[0], 2)))
        out = steer.steer_push(ts, start, target, radius, angle, p, **({"judge": self.judge} if self.judge else {}))
        self.tick_logs.append(out.ticks)
        lifted, ts.down_at, ts.point = ts.t, None, CENTRE
        at_lift, shown = (ts.x, ts.y), ts.last_read or (ts.x, ts.y)
        if self.calibration is None:
            ts.advance(RUNON_S)
            self.clock.t = ts.t + self.OVERHEAD_S
        else:
            ts.coast_lag = ts.draw.uniform(*self.calibration.coast_u) / self.calibration.run_u_s
            self.coast = [(ts.t, ts.x, ts.y)]
            for _ in range(int(max(RUNON_S, 5 * ts.coast_lag) / 0.01)):
                ts.advance(0.01)
                self.coast.append((ts.t, ts.x, ts.y))
            self.clock.t = lifted + self.OVERHEAD_S
        self._lift = (lifted, shown, lifts)
        self.coasts.append((round(math.dist(at_lift, (ts.x, ts.y)), 2), round(math.dist(shown, (ts.x, ts.y)), 2)))
        self.world.position = self.world.before = (ts.x, ts.y)
        self.world.yaw, self.lift_at = ts.yaw, self.clock.t
        held = lifted - began
        self.pushes.append((round(began, 2), round(held, 2), out.reason, tuple(round(v, 1) for v in target),
                            p.max_s > steer.PUSH_MAX_S, any(t.get("crossed") for t in out.ticks),
                            any(t.get("stretch") for t in out.ticks)))
        return {"sent": True, "reason": out.reason, "held_s": round(held, 3),
                "final": [round(v, 2) for v in out.final] if out.final else None, "clean": out.clean,
                "ticks": len(out.ticks), "rate": round(len(out.ticks) / held, 1) if held else None,
                **({"passes": list(out.passes)} if out.passes else {})}  # as steer.chain_summary (pass=on, risk 1015)
