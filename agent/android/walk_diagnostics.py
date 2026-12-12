"""The dev walks' step records: DiagnosticIo, a move.RuntimeIo that keeps every step's record (and its frame, both
UIDs masked) in one folder under the data root's logs/android/. Used by the route walks (crystal_route.Run.walk,
crystal_tree, crystal_walk) and the walk probe's own io classes (walk_probe); it sends nothing itself."""
from __future__ import annotations

from datetime import datetime
import json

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
