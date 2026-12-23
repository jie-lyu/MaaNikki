"""The wait of a page task for a state of its page (stage 8 of the Android refactor; android.daily and android.monthly):
poll fresh frames through the page's own ``look`` until ``done`` holds, waiting through the frames the page allows and
stopping on any other or when the time runs out. A LIBRARY module (only ``time``): what a frame of the page is, and so
what "unsettled" and a frame in transition are, is the page's own judgement, passed in (its look and classify, its
``transition`` predicate), with its Stop, its allowances and what a state without a view returns. Sends no input."""
from __future__ import annotations

import time


def wait_state(rt, what, done, source, *, look, stop, transition, seconds, allowance, found):
    """Poll fresh frames (``look(rt)`` -> kind, view, frame, screen, recognize) until ``done(kind, view)`` holds; returns
    that view (``found`` when it has none). A frame ``look`` voids ("invalid") decides nothing. Frames for which
    ``source(screen, kind, view)`` holds, and frames the page's look calls "unsettled", are waited through up to
    ``seconds``; a frame for which ``transition(kind, screen, recognize)`` holds only within ``allowance`` (both counted
    from the start); any other frame, or the time running out, raises ``stop(reason, [frame])``. None when the run
    stopped (``rt.stopped``, or ``look`` captured no frame). The duplicate-login reminder is refused inside ``look``
    (pages.screen_now), before any of these decisions."""
    start = time.monotonic()
    while not rt.stopped:
        kind, view, frame, screen, recognize = look(rt)
        if kind is None:
            return None
        if kind != "invalid":
            if done(kind, view):
                return view if view is not None else found
            elapsed = time.monotonic() - start
            waited = transition(kind, screen, recognize)
            if not (source(screen, kind, view) or kind == "unsettled" or (waited and elapsed <= allowance)):
                raise stop(f"{what}时出现了不该出现的画面", [frame])
            if elapsed >= seconds:
                raise stop(f"{what}超时", [frame])
        rt.pause(.4)
    return None
