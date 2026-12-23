"""The walks' step records: DiagnosticIo, a move.RuntimeIo that keeps every step's record (and its frame, both
UIDs masked) in one folder under the data root's logs/android/. Used by the route walks (crystal_route.Run.walk,
crystal_tree, crystal_walk) and the walk probe's own io classes (walk_probe); it sends nothing itself."""
from __future__ import annotations

from datetime import datetime
import json
import math

from android.move import RuntimeIo


class DiagnosticIo(RuntimeIo):
    """move.RuntimeIo whose step records (and their frames) are kept in one folder under the data root's
    logs/android/."""

    steer = None  # crystal_walk's steer=chain only (chain_steer; risk 807): the walker's steered ground pushes

    def __init__(self, rt, folder):
        super().__init__(rt)
        self.folder, self.count = folder, 0
        folder.mkdir(parents=True, exist_ok=True)

    def record(self, kind, record, frame):
        path = None
        if frame is not None:
            from android.session import masked_frame
            from diagnostics import save_image
            path = save_image(self.folder / f"{self.count:03d}-{kind}.png", masked_frame(frame)).name
            self.count += 1
        line = {"time": datetime.now().astimezone().isoformat(timespec="milliseconds"), "kind": kind,
                "frame": path, **record}
        with (self.folder / "walk.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
        return path


TRACK_HISTORY = 64  # the believed fixes kept for the replayed one-track spread (walk_zone.ZONE_WINDOW_S is 1 s)


class TrackLog:
    """crystal_walk.tracked's TrackedPosition ``sink`` (dev, pos=tracked only): each lift's records as one walk.jsonl
    "track" line (times, map positions, verdicts and reasons only), the values derived here and not in the push's
    ticks: a reading's place against the route's zones (``zones``: the walk's walk_zone.Zone list, in route order:
    each zone whose band holds it, its signed offset, whether it acts on the reading's leg, and over the acting one
    the one-track spread replayed from the believed fixes recorded: the reading, the last believed one and those of
    the last walk_zone.ZONE_WINDOW_S); a standing look's distance from the estimate before it, that estimate's reach
    (the leash), the time since the lift, a repeat and whether it renewed the estimate's age (risk 1014)."""

    def __init__(self, io, zones=()):
        from collections import deque
        self.io, self.zones, self.believed, self.written = io, list(zones), deque(maxlen=TRACK_HISTORY), 0

    def __call__(self, entries, dropped=0):
        lines = [self._line(entry) for entry in entries]
        self.written += 1
        self.io.record("track", {"part": self.written, "dropped": dropped, "entries": lines}, None)

    def _line(self, entry):
        kind = entry[0]
        if kind == "anchor":
            _, t, here = entry
            self.believed.clear()
            self.believed.append((t, *here))
            return {"kind": "anchor", "t": _r(t, 3), "at": _xy(here)}
        if kind == "grant":
            _, t, start, target, seen, bound, why = entry
            return {"kind": "grant", "t": _r(t, 3), "start": _xy(start), "goal": _xy(target), **_seen(seen),
                    "bound": _r(bound, 3), "why": why}
        if kind == "pass":  # a push passed a route point on (pass=on, risk 1015)
            _, t, point, target, number, onto, here, side, seen = entry
            return {"kind": "pass", "t": _r(t, 3), "point": number, "at": _xy(point), "onto": onto, "goal": _xy(target),
                    "from_point_u": _r(math.dist(here, point), 2), "side_u": _r(side, 2), **_seen(seen)}
        _, t, here, trusted, verdict, held, leg, lifted, before, after = entry
        line = {"kind": "read", "t": _r(t, 3), "fix": _xy(here), "trusted": trusted, "verdict": verdict,
                "held": held, "leg": _xy(leg)}
        if here is not None and all(math.isfinite(v) for v in here):  # a non-finite reading: no zone arithmetic
            line.update(self._zoned(t, here, leg))
        if verdict == "reanchored":
            self.believed.clear()
        if verdict in ("accepted", "reanchored", "settled"):
            self.believed.append((t, *here))
        if before is not None or after is not None:  # a standing look
            line["since_lift"] = None if lifted is None else _r(t - lifted, 3)
            line["before"], line["after"] = _seen(before), _seen(after)
            if here is not None and before is not None and before[1] is not None:
                line["from_estimate_u"] = _r(math.dist(here, before[1]), 2)
            line["repeat"] = verdict == "repeated"
            line["renewed"] = bool(verdict == "repeated" and after and after[3] is not None and after[3] <= 1e-9)
        return line

    def _zoned(self, t, here, leg) -> dict:
        from android.walk_zone import ZONE_WINDOW_S
        found = []
        for index, zone in enumerate(self.zones):
            if not zone.covers(here):
                continue
            acts = zone.acts(here, leg)
            item = {"zone": index, "side": _r(zone.side(here), 2), "acts": acts}
            if acts and self.believed:
                (ax, ay), (bx, by) = zone.piece_of(here)
                length = ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5
                recent = [f[1:] for f in self.believed if f[0] >= t - ZONE_WINDOW_S] + [self.believed[-1][1:]]
                sides = [((x - ax) * (by - ay) - (y - ay) * (bx - ax)) / length for x, y in [here, *recent]]
                item["spread"] = _r(max(sides) - min(sides), 2)
            found.append(item)
        return {"zones": found} if found else {}


def _r(value, digits):
    return None if value is None or not math.isfinite(value) else round(float(value), digits)


def _xy(point):
    return None if point is None else [_r(point[0], 2), _r(point[1], 2)]


def _seen(seen) -> dict:
    """An estimate (state, position, radius, age) as record fields."""
    if seen is None:
        return {"state": None}
    state, position, radius, age = seen
    return {"state": state, "estimate": _xy(position), "reach_u": _r(radius, 2), "age_s": _r(age, 3)}
