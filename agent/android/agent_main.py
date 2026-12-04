"""Entry point of an Android emulator run's agent process (called by agent/main.py, never imported elsewhere).

It mirrors upstream's ``main()`` for what is host-level (worker thread caps, the framework log directory, the
parent-exit watchdog, the AgentServer lifecycle) and leaves out what belongs to the desktop game window (16:9
window handoff and restore, task HUDs). Only the actions in ``ACTION_MODULES`` are registered.
"""
from __future__ import annotations

from importlib import import_module
from pathlib import Path
import sys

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
    if not AgentServer.start_up(socket_id):
        print("AgentServer failed to start.")
        return 1
    cap_loaded_maafw_opencv(2)
    try:
        AgentServer.join()
    finally:
        AgentServer.shut_down()
    return 0
