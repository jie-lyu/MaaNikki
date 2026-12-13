"""The wait of a page task for a state of its page (stage 8 of the Android refactor): poll fresh frames through the
page's own ``look`` until ``done`` holds, waiting through the frames the page allows and stopping on any other or when
the time runs out. A LIBRARY module: what a frame of the page is (its kinds, "unsettled" among them) is decided by
the page's look; the page passes it in, with its own Stop and TRANSITION_ALLOWANCE. Sends no input."""
from __future__ import annotations

import time

from android import pages


def wait_state(rt, what, done, source, seconds, fade, mixed, *, look, Stop, TRANSITION_ALLOWANCE):
    """android.daily.wait_state's loop (its docstring says what each frame does), with the page's ``look``, ``Stop``
    and ``TRANSITION_ALLOWANCE`` passed in."""
    start = time.monotonic()
    while not rt.stopped:
        kind, view, frame, screen, recognize = look(rt)
        if kind is None:
            return None
        if kind != "invalid":
            if done(kind, view):
                return view if view is not None else True
            elapsed = time.monotonic() - start
            transition = (mixed and kind == "mixed") or (kind == "other" and (
                pages.nothing_recognised(screen, recognize) or (fade and pages.fading(screen, recognize))))
            if not (source(screen, kind, view) or kind == "unsettled"
                    or (transition and elapsed <= TRANSITION_ALLOWANCE)):
                raise Stop(f"{what}时出现了不该出现的画面", [frame])
            if elapsed >= seconds:
                raise Stop(f"{what}超时", [frame])
        rt.pause(.4)
    return None
