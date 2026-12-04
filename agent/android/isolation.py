"""The upstream modules an Android run must never load, and the agent's check of them at exit.

FORBIDDEN_MODULES is the one list (docs/android-on-upstream-design.md 2.2 and 2.3): scripts/test_android_isolation.py
asserts that its child run loads none of them, and android.agent_main logs isolation_line() when the agent exits, so
a real run's agent log (the runner's agent.log, the client's logs/android/agent/) says whether one was loaded. The
line is fixed ASCII text with module names only.
"""
from __future__ import annotations

import sys

# Desktop input, windows, HUDs, tasks, upstream's action wrapper, telemetry and statistics upload.
FORBIDDEN_MODULES = frozenset({
    "macos_window", "navigation.controller", "navigation.session", "daily", "daily.runtime", "daily.redeem_codes",
    "registration", "tall_window", "game_hud", "mouse_guard", "game_keys", "game_keys_reader", "overlay_style",
    "start_game", "start_game_macos", "game_close", "game_close_macos", "action", "collection",
    "collection.statistics", "navigation.telemetry", "navigation.gingerbread_pickup", "map_mask", "wardrobe",
    "recognition", "adventure_report", "scheduling", "data_paths",
})
CLEAN_LINE = "android isolation: no upstream platform module loaded"
LOADED_LINE = "android isolation: upstream platform module loaded: "


def loaded_forbidden(modules=None) -> list[str]:
    """The names in ``modules`` (default sys.modules) that are FORBIDDEN_MODULES, sorted."""
    return sorted(name for name in list(sys.modules if modules is None else modules) if name in FORBIDDEN_MODULES)


def isolation_line(modules=None) -> str:
    loaded = loaded_forbidden(modules)
    return LOADED_LINE + ", ".join(loaded) if loaded else CLEAN_LINE


def log_isolation(stream=None) -> None:
    """Write isolation_line() to ``stream`` (default stderr, which the agent log keeps); never raises (the agent is
    exiting)."""
    try:
        stream = sys.stderr if stream is None else stream
        stream.write(isolation_line() + "\n")
        stream.flush()
    except Exception:
        pass
