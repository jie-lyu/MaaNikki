"""The Android message log (what the old stack's message_log.write_message did for an Android run), written under
logs/android/messages/ instead of upstream's debug/messages/: the desktop client's diagnostic collector uploads the
debug/ tree's log tails with a failed desktop task (android.device.ANDROID_OUTPUT_DIR), and Android messages are
about Android runs only. The record format is upstream's (timestamp, pid, action, message, display), so the same tools
read it. Everything is redacted (android.account.scrub) before it is written.

What the user sees is not this file: messages reach the client's UI through the MaaNikki_Daily_Message node's focus
(android.session.message_override), unchanged.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
import json
import os
from threading import Lock

_ACTION = ContextVar("android_message_action", default=None)
_LOCK = Lock()


def redact(value):
    """``value`` with every UID-like text masked (android.account.scrub; the old stack's message_log.redact on the
    Android target)."""
    from android.account import scrub
    return scrub(value)


@contextmanager
def message_scope(action):
    token = _ACTION.set(action)
    try:
        yield
    finally:
        _ACTION.reset(token)


def write_message(text, display, *, report=None):
    """Append one redacted record before any UI delivery; False on an IO failure (the caller then keeps the text
    visible). Upstream's record has no ``report`` field (the old stack's did): a report is written into the text,
    marked so tools can find it."""
    text, display, report = redact(text), redact(display), redact(report)
    if report is not None:
        text = f"{text}\n[[REPORT]]{report}" if text != report else f"[[REPORT]]{report}"
    from android.paths import android_output_dir
    from android.device import MESSAGES_DIR
    now = datetime.now().astimezone()
    record = {"timestamp": now.isoformat(timespec="milliseconds"), "pid": os.getpid(),
              "action": redact(_ACTION.get()), "message": text, "display": display}
    try:
        with _LOCK:
            directory = android_output_dir(MESSAGES_DIR)
            directory.mkdir(parents=True, exist_ok=True)
            with (directory / f"{now:%Y%m%d}-{os.getpid()}.log").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        return True
    except OSError:
        return False
