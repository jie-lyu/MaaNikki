"""The upstream modules an Android run must never load, and the agent's check of them at exit.

FORBIDDEN_MODULES is the one list (docs/android-on-upstream-design.md 2.2 and 2.3): scripts/test_android_isolation.py
asserts that its child run loads none of them, and android.agent_main writes isolation_line() when the agent exits, so
a real run's agent log (the runner's agent.log, the client's logs/android/agent/) says whether one was loaded. The
line is fixed ASCII text with module names only, written at most once per process (Reporter).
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


# How long the exit waits for the line to be written: the write runs on a daemon thread, so a stalled stderr delays the
# exit by at most this and never blocks it.
WRITE_TIMEOUT_S = 1.0


def _write(stream, data: bytes) -> None:
    """``data`` to ``stream``: through its file descriptor when it has one (os.write, so a stalled pipe holds no
    Python stream lock that the interpreter's own exit would then wait for), else through its write and flush."""
    import os
    try:
        fd = stream.fileno()
    except Exception:
        fd = None
    if fd is None:
        stream.write(data.decode("ascii"))
        stream.flush()
        return
    while data:
        data = data[os.write(fd, data):]


class Reporter:
    """Writes isolation_line() once per process (report: the first call writes, later ones do nothing), bounded and
    best-effort: never raises, and returns after at most ``timeout`` seconds whatever the stream does."""

    def __init__(self, timeout=WRITE_TIMEOUT_S):
        import threading
        self.timeout, self.reported = timeout, False
        self._lock = threading.Lock()

    def report(self, stream=None, modules=None) -> bool:
        """Whether this call was the one that wrote (or tried to write) the line."""
        try:
            with self._lock:
                if self.reported:
                    return False
                self.reported = True
            import threading
            line = (isolation_line(modules) + "\n").encode("ascii", "replace")
            target = sys.stderr if stream is None else stream

            def write():
                try:
                    _write(target, line)
                except Exception:
                    pass
            thread = threading.Thread(target=write, name="android-isolation-line", daemon=True)
            thread.start()
            thread.join(self.timeout)
            return True
        except Exception:
            return True


REPORTER = Reporter()


def report_isolation(stream=None) -> bool:
    """The process's one isolation line (REPORTER.report): android.agent_main calls it around its entry point and in
    the parent watchdog before its teardown, so whichever ends the process writes it, once."""
    return REPORTER.report(stream)
