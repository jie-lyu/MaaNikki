"""Entry point of an Android emulator run's agent process (called by agent/main.py, never imported elsewhere).

It mirrors upstream's ``main()`` for what is host-level (worker thread caps, the framework log directory, the
parent-exit watchdog, the AgentServer lifecycle) and leaves out what belongs to the desktop game window (16:9
window handoff and restore, task HUDs). Only the actions in ``ACTION_MODULES`` are registered.
"""
from __future__ import annotations

from importlib import import_module
import os
from pathlib import Path
import sys
import threading
import time

# Modules whose import registers the Android custom actions (each with android.registration). Filled as the port
# proceeds (docs/android-on-upstream-design.md, step P2 onwards); an Android entry whose action is not registered
# fails at its first node, sending no input.
ACTION_MODULES: tuple[str, ...] = (
    "android.check_action",  # nikki.android.check: the read-only check (step P2)
)


def register_actions(modules=ACTION_MODULES) -> list[str]:
    for name in modules:
        import_module(name)
    return list(modules)


# The Android parent watchdog (deliberate difference 3, docs/android-p2-method-map.md; risk 177). Upstream's
# start_parent_exit_watchdog watches the parent on Windows only, and on macOS the agent outlived a SIGKILLed client
# indefinitely (AgentServer.join() did not return), keeping owner.lock. A separate, removable host condition: every
# host except Windows, where upstream's own watchdog runs.
PARENT_POLL_S = 1.0
PARENT_EXIT_GRACE_S = 5.0


def parent_watch_host(platform=None) -> bool:
    """Whether this host needs the Android parent watchdog (all but Windows)."""
    return (sys.platform if platform is None else platform) != "win32"


def watch_parent(on_exit, *, getppid=os.getppid, sleep=time.sleep, poll=PARENT_POLL_S) -> None:
    """Call ``on_exit()`` once the parent this process started with is gone (it was reparented: getppid() changed,
    or it was already 1, launchd/init, at the start), polling every ``poll`` seconds; then return."""
    start = getppid()
    while start != 1:
        sleep(poll)
        if getppid() != start:
            break
    on_exit()


def parent_exited(shut_down, *, grace=PARENT_EXIT_GRACE_S, exit_process=os._exit, monotonic=time.monotonic,
                  sleep=time.sleep) -> None:
    """The parent is gone: (a) the Android stop every running action honours (device_input().parent_exited: its stop
    checks answer "stopped", a gesture lifts early, nothing is written to or removed from the data directory; an
    unconfirmed touch keeps its marker); (b) up to ``grace`` seconds for the running actions to return; (c) the
    AgentServer shut down and the process ended, which releases owner.lock."""
    from android.device import device_input
    from android.registration import running_actions
    device_input().mark_parent_exited()
    deadline = monotonic() + grace
    while running_actions() and monotonic() < deadline:
        sleep(.05)
    try:
        shut_down()
    except Exception:
        pass
    finally:
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        exit_process(0)


def start_parent_watch(shut_down, *, platform=None, watch=watch_parent, exited=parent_exited):
    """Start the daemon parent watchdog on hosts that need it; the thread, or None."""
    if not parent_watch_host(platform):
        return None
    thread = threading.Thread(target=watch, args=(lambda: exited(shut_down),), name="android-parent-watch",
                              daemon=True)
    thread.start()
    return thread


def main(argv=None) -> int:
    argv = sys.argv if argv is None else argv
    if len(argv) < 2:
        print("Usage: python main.py <socket_id>")
        print("socket_id is provided by the MaaFramework client.")
        return 1
    socket_id = argv[-1]

    from runtime_threads import cap_loaded_maafw_opencv, configure_worker_threads, start_parent_exit_watchdog
    configure_worker_threads(2)

    from maa.agent.agent_server import AgentServer
    from maa.tasker import Tasker
    from client_config import debug_dir

    register_actions()
    project_root = Path(__file__).resolve().parents[2]
    Tasker.set_log_dir(str(debug_dir(project_root)))

    def cleanup_on_parent_exit() -> None:
        try:
            AgentServer.shut_down()
        except Exception:
            pass

    # Host-level: returns at once where it has no implementation (it watches the parent on Windows only).
    start_parent_exit_watchdog(cleanup_on_parent_exit)
    # Elsewhere the Android watchdog: an Android stop, a short grace, then shut down and exit.
    start_parent_watch(AgentServer.shut_down)
    if not AgentServer.start_up(socket_id):
        print("AgentServer failed to start.")
        return 1
    cap_loaded_maafw_opencv(2)
    try:
        AgentServer.join()
    finally:
        AgentServer.shut_down()
    return 0
