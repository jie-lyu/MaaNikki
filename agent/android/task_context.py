"""The running Android task's registration: which android.session.AndroidSession, if any, the current context runs
in. android.session.android_session sets and resets ACTIVE around every Android action (and in a nested callback's
own thread); readers ask active_session(). A leaf (only contextvars): android.target reads it for the user-stop
question without importing android.session."""
from __future__ import annotations

from contextvars import ContextVar

ACTIVE = ContextVar("android_task", default=None)


def active_session():
    """The Android session of the running task in this context, or None."""
    return ACTIVE.get()
