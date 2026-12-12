"""The Android core's shared test fakes (moved verbatim from test_android_backend.py): the scripted ADB controller and
shell, touch readings, a fresh process-wide input state per test. Importing it changes no environment variable: a
test file that needs the temporary data root calls android_test_support.data_root.use_temporary_data_root() itself,
before this import."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from android import device
from android.target import TouchSnapshot, UnsupportedInput


ADB_CONTROLLER = {"name": "nikki_android", "type": "Adb", "display_short_side": 720}


INFO = {"type": "adb", "adb_serial": "127.0.0.1:5555", "adb_path": "/opt/homebrew/bin/adb",
        "input_methods": 4, "screencap_methods": 8}


FOCUS_GAME = "  mCurrentFocus=Window{fe7cc5b u0 com.papegames.infinitynikki/com.epicgames.unreal.GameActivity}\n"


FOCUS_LAUNCHER = "  mCurrentFocus=Window{1 u0 com.bluestacks.launcher/com.android.launcher3.Launcher}\n"


@contextmanager
def android_run():
    env = {k: v for k, v in os.environ.items() if k not in ("PI_CONTROLLER", "MAANIKKI_MACOS_EXTRA_TASKS")}
    env["PI_CONTROLLER"] = json.dumps(ADB_CONTROLLER)
    with patch.dict(os.environ, env, clear=True):
        yield


# Every input carries its deciding frame's deadline (time.monotonic); a finite one far ahead where the test is about
# something else.
LATER = 1e12


DEVICE = {"serial": "127.0.0.1:5555", "boot_id": "992f1bef-d353-4a1b-b401-b9867f884164"}


# The touch reading kept with a frame: nothing held, last event at 900, and the guest's boot id.
SETTLED = TouchSnapshot("none", 900, 900, DEVICE["boot_id"])


def advancing_snapshots():
    """A device on which every gesture is dispatched and lifted: each reading has a newer injected UP, nothing held."""
    import itertools
    return (TouchSnapshot("none", time, time) for time in itertools.count(1000, 10))


class FakeShellController:
    def __init__(self, outputs):
        self.outputs, self.commands = outputs, []

    def post_shell(self, command, timeout):
        self.commands.append(command)
        # The focus reading also runs pidof for the game's process instance (android.target.FOCUS_READING, step P4):
        # its scripted answer is the focus one (with no instance line: an unreadable instance, which changes nothing).
        keys = sorted(self.outputs, key=lambda key: key != "mCurrentFocus")
        output = next((self.outputs[key] for key in keys if key in command), None)
        return SimpleNamespace(wait=lambda: SimpleNamespace(succeeded=output is not None, get=lambda: output))


try:
    import fcntl  # noqa: F401
    HAS_FLOCK = True
except ImportError:
    HAS_FLOCK = False


def injected_owner_lock(path):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise UnsupportedInput("cannot create the lock directory") from None
    return SimpleNamespace(close=lambda: None)


def register_probe(name, cls):
    """``cls`` wrapped by android.registration.android_action(name), without registering it with the AgentServer."""
    from android.registration import android_action
    with patch("maa.agent.agent_server.AgentServer.register_custom_action", return_value=True):
        return android_action(name)(cls)


class FreshAndroidState(unittest.TestCase):
    """Every test starts with fresh process-wide Android input state (halt flag, focus epoch, frame marks)."""

    def setUp(self):
        import tempfile
        import android.runtime as runtime_module
        self.runtime_module = runtime_module
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data_root = Path(tmp.name)
        if not HAS_FLOCK:  # Windows CI: ownership is injected; the real lock is tested on macOS
            owner = patch.object(device, "take_owner_lock", side_effect=injected_owner_lock)
            owner.start()
            self.addCleanup(owner.stop)
        patcher = patch.object(device, "_DEVICE_INPUT", self.fresh_state())
        self.state = patcher.start()
        self.addCleanup(patcher.stop)

    def fresh_state(self, root=...):
        state = device.DeviceInputState(self.data_root if root is ... else root)
        self.addCleanup(lambda: state._owner.close() if state._owner is not None else None)
        return state


class QuietTimer:
    """A forced-exit timer that never fires (android.agent_main.parent_exited's ``timer`` in the tests)."""

    def __init__(self, interval, function, args):
        self.daemon = False

    def start(self):
        pass
