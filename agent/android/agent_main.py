"""Entry point of an Android emulator run's agent process (called by agent/main.py, never imported elsewhere).

It mirrors upstream's ``main()`` for what is host-level (worker thread caps, the framework log directory, the
parent-exit watchdog, the AgentServer lifecycle) and leaves out what belongs to the desktop game window (16:9
window handoff and restore, task HUDs). Only the actions in ``ACTION_MODULES`` are registered. However it ends, one
line of android.isolation's check goes to stderr, the agent log (main; the parent watchdog before its teardown).
"""
from __future__ import annotations

from importlib import import_module
import os
import sys
import threading
import time

# Modules whose import registers the Android custom actions (each with android.registration). Filled as the port
# proceeds (docs/android-on-upstream-design.md, step P2 onwards); an Android entry whose action is not registered
# fails at its first node, sending no input.
ACTION_MODULES: tuple[str, ...] = (
    "android.check_action",  # nikki.android.check: the read-only check (step P2)
    "android.task_actions",  # the game tasks' nikki.android.* actions (step P4; the realm task since unit 2)
    "android.dev_actions",  # runner-only walk_probe, crystal_route, photo_shot, behind MAANIKKI_ANDROID_DEV_ENTRIES (P4)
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
# After the grace, teardown (the native shut_down, flushing the streams) gets this long before the process is ended
# anyway by an independent timer: a teardown that blocks must not keep owner.lock.
FORCED_EXIT_S = 2.0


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
                  sleep=time.sleep, timer=threading.Timer, forced_exit=FORCED_EXIT_S) -> None:
    """The parent is gone: (a) the Android stop every running action honours (device_input().parent_exited: its stop
    checks answer "stopped", a gesture lifts early, nothing is written to or removed from the data directory; an
    unconfirmed touch keeps its marker); (b) up to ``grace`` seconds for the running actions to return; (c) the
    AgentServer shut down and the process ended, which releases owner.lock; an independent timer, armed after the
    grace and before the teardown, ends the process ``forced_exit`` seconds later if the teardown blocks."""
    from android.device import device_input
    from android.registration import running_actions
    device_input().mark_parent_exited()
    deadline = monotonic() + grace
    while running_actions() and monotonic() < deadline:
        sleep(.05)
    forced = timer(forced_exit, exit_process, (0,))
    forced.daemon = True
    forced.start()
    try:
        from android.isolation import report_isolation
        report_isolation()  # the exit's isolation line, before the teardown (bounded; main's own then writes nothing)
    except Exception:
        pass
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


# The client's run slot (client/src-tauri/src/commands/android_run.rs) asks a run to stop through this process's
# stdin as well as through config/android-input/stop.request: the pipe needs no data directory, so a stop reaches the
# running action even when the request cannot be written (P5 review round 1, finding 1). Opt-in by the environment
# (the slot sets it; the runner and a bare run do not), so stdin is read only when the client owns it.
STOP_PIPE_ENV = "MAANIKKI_ANDROID_STOP_PIPE"
STOP_PIPE_STDIN = "stdin"
STOP_LINE = "stop"


def client_stop() -> None:
    """A user stop without any file (device_input().mark_client_stop: android_user_stop answers True, so the run ends
    quietly as stopped; every stop check answers "stopped", a gesture lifts early and is confirmed, nothing is
    written to or removed from the data directory, an unconfirmed touch keeps its marker). The process is not shut
    down here: the run ends when its action returns, and the client then disconnects and reaps it."""
    from android.device import device_input
    device_input().mark_client_stop()


def watch_stop_pipe(on_stop, stream=None) -> bool:
    """Read lines until the first "stop" (then call ``on_stop()`` once and return True) or the end of the stream
    (return False; the client closing its end is not a stop: the parent watchdog handles a vanished client)."""
    stream = sys.stdin if stream is None else stream
    if stream is None:  # no stdin at all: nothing to read
        return False
    try:
        for line in stream:
            if line.strip() == STOP_LINE:
                on_stop()
                return True
    except (ValueError, OSError):  # a closed or unreadable stream counts as its end
        return False
    return False


def start_stop_pipe_watch(environ=None, stream=None, watch=watch_stop_pipe, on_stop=client_stop):
    """Start the daemon stop-pipe reader when the client asked for it; the thread, or None."""
    environ = os.environ if environ is None else environ
    if environ.get(STOP_PIPE_ENV) != STOP_PIPE_STDIN:
        return None
    thread = threading.Thread(target=watch, args=(on_stop, stream), name="android-stop-pipe", daemon=True)
    thread.start()
    return thread


def main(argv=None) -> int:
    """The Android agent: _main, with the process's isolation line (android.isolation.report_isolation, at most once
    per process) written however it ends: a return (a missing socket, a refused one, a normal end), an exception at
    startup or a raising shut-down. The parent watchdog writes it before its own teardown instead."""
    try:
        return _main(argv)
    finally:
        try:
            from android.isolation import report_isolation
            report_isolation()
        except Exception:
            pass


def _main(argv=None) -> int:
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
    from android.device import FRAMEWORK_LOG_DIR
    from android.paths import android_output_dir

    register_actions()
    # The framework's own log under logs/android/framework/, never upstream's debug/ (which the desktop client's
    # diagnostic collector uploads; android.device.ANDROID_OUTPUT_DIR): its recognition lines can hold the game UID.
    framework_log = android_output_dir(FRAMEWORK_LOG_DIR)
    framework_log.mkdir(parents=True, exist_ok=True)
    Tasker.set_log_dir(str(framework_log))

    def cleanup_on_parent_exit() -> None:
        try:
            AgentServer.shut_down()
        except Exception:
            pass

    # Host-level: returns at once where it has no implementation (it watches the parent on Windows only).
    start_parent_exit_watchdog(cleanup_on_parent_exit)
    # Elsewhere the Android watchdog: an Android stop, a short grace, then shut down and exit.
    start_parent_watch(AgentServer.shut_down)
    # The client's stop pipe (only when the client's run slot started this process).
    start_stop_pipe_watch()
    if not AgentServer.start_up(socket_id):
        print("AgentServer failed to start.")
        return 1
    cap_loaded_maafw_opencv(2)
    try:
        AgentServer.join()
    finally:
        AgentServer.shut_down()
    return 0
