"""Per-walk limits (refactor stage 7): what one walk may do beyond the product's defaults, given to that walk and to
nothing else. Immutable, so a walk cannot change another walk's limits, and nothing here reads or writes a module
global: android.move resolves an unset limit against its own default at the time of each read."""
from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class WalkLimits:
    """``float_max_hold_s``: the longest float hold for this walk (the dev float_cap, android.crystal_walk.parse_cap);
    None for the product's move.FLOAT_MAX_HOLD_S. A value above ``product`` never loosens the bound (float_cap)."""
    float_max_hold_s: float | None = None

    def __post_init__(self):
        cap = self.float_max_hold_s
        if cap is not None and (isinstance(cap, bool) or not isinstance(cap, (int, float))
                                or not math.isfinite(cap) or cap <= 0):
            raise ValueError(f"float_max_hold_s must be a positive finite number of seconds, not {cap!r}")

    def float_cap(self, product: float) -> float:
        """This walk's longest float hold against the product's bound ``product``: never above it."""
        return product if self.float_max_hold_s is None else min(self.float_max_hold_s, product)
