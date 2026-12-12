"""The Android action wrapper (the Android parts of the old stack's agent/registration.py; docs/android-on-upstream-
design.md 3.1): timing, message scope, the Android session, failure evidence and the user-facing failure text, with
every text redacted (no game UID) before it is written or shown. A user stop is no failure unless a touch is
unconfirmed. Upstream's registration.agent_action (which enters upstream's task_session and builds its ForegroundInput)
is never used for an Android action.

Not here, on purpose: upstream's telemetry and diagnostic upload (an Android run keeps its evidence on this machine:
its frames and the framework's logs hold the game UID), the old stack's task admission and start notices (the client's
exact entry list and the tasks' descriptions replace them, design 3.3), the desktop's local startup registration and
stop-on-failure.
"""
from __future__ import annotations

from functools import wraps
import sys
import threading
import traceback

from performance import action_profile

from android.messages import message_scope, redact, write_message  # noqa: F401  (write_message: P4 callers)
from android.session import TaskStopped, android_session, message_override


_RUNNING_LOCK = threading.Lock()
_RUNNING_ACTIONS = 0


def running_actions() -> int:
    """How many Android actions are running in this process (android.agent_main's parent-exit grace waits for 0)."""
    with _RUNNING_LOCK:
        return _RUNNING_ACTIONS


def _count_running(delta):
    global _RUNNING_ACTIONS
    with _RUNNING_LOCK:
        _RUNNING_ACTIONS += delta


def _print_exc():
    """traceback.print_exc() with UID-like text masked."""
    sys.stderr.write(redact(traceback.format_exc()))


def _android_redacted(text):
    """``text`` with UID-like text masked, for what goes to the UI through message_override."""
    return redact(text)


def _android_stopped(error=None):
    """The user stopped this run, so a failed or raising action ends as stopped (no failure scene, no 未完成); except
    while this process holds an unconfirmed touch, which is always reported."""
    from android.device import InputUnconfirmed, android_user_stop, device_input
    if not android_user_stop():
        return False
    return not isinstance(error, InputUnconfirmed) and not device_input().halted


def _check_connection(session):
    """Before any Android action code runs: the connected controller must be an ADB connection (Controller.info).
    The agent took the Android entry from the submitted PI_CONTROLLER alone, which the client's own environment can
    carry over (risk R7); a desktop controller here is refused before anything is captured or sent."""
    from android.target import check_controller_info
    from navigation.models import NavigationError
    if session is None:  # no tasker to ask (never from MaaFramework): refused, the check is not skippable
        raise NavigationError("无法读取当前连接的游戏窗口，请重新连接后再试。")
    try:
        info = session.controller.info
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError) as error:
        raise NavigationError("无法读取当前连接的游戏窗口，请重新连接后再试。") from error
    check_controller_info(info)


def android_action(name):
    """Register the CustomAction class as the Android custom action ``name`` (nikki.android.*)."""
    def register(cls):
        run = cls.run

        @wraps(run)
        def guarded(self, context, argv):
            from android.runtime import profiled
            task_id = getattr(getattr(argv, "task_detail", None), "task_id", 0)
            _count_running(1)
            try:
                return _guarded(self, context, argv, task_id, profiled)
            finally:
                _count_running(-1)

        def _guarded(self, context, argv, task_id, profiled):
            succeeded = False
            with action_profile(argv.node_name) as profile, message_scope(argv.node_name), profiled(profile):
                try:
                    with android_session(context, task_id) as session:
                        saved = session.evidence.saved if session else 0
                        try:
                            _check_connection(session)
                            result = run(self, context, argv)
                        except TaskStopped:
                            raise
                        except Exception as error:
                            if _android_stopped(error):
                                raise TaskStopped("任务已停止。") from error
                            if session:
                                session.evidence.save("action_exception", str(error), details={
                                    "node": argv.node_name, "action": name,
                                    "traceback": traceback.format_exc()[-3000:]},
                                    generation=session.generation)
                            raise
                        # A completed result stands; after a user stop a failed one is no failure scene (checked
                        # last, right before the save).
                        if (session and not result and not session.stopped()
                                and session.evidence.saved == saved
                                and not _android_stopped()):
                            session.evidence.save("action_failed", "动作返回失败", details={
                                "node": argv.node_name, "action": name,
                                "phase": "after_action_return"}, generation=session.generation)
                    succeeded = bool(result)
                    if profile is not None:
                        profile.succeeded = succeeded
                    return result
                except TaskStopped:
                    return False
                except Exception as error:
                    # Never let an exception escape a ctypes boolean callback:
                    # its undefined return value can otherwise look successful.
                    if profile is not None:
                        profile.succeeded = False
                    _print_exc()
                    if _android_stopped(error):
                        return False  # published during the action's own handling (never an unconfirmed touch)
                    try:
                        context.run_task("MaaNikki_Daily_Message", message_override({
                            "Node.Action.Starting": _android_redacted(f"{argv.node_name} 未完成：{error}。")}))
                    except Exception:
                        pass
                    return False

        cls.run = guarded
        from maa.agent.agent_server import AgentServer
        return AgentServer.custom_action(name)(cls)
    return register
