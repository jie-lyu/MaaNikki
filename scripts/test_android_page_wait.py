"""The page waits of 每日灵感 (android.daily.wait_state) and 奇迹之旅 (android.monthly.wait_state) on scripted frames.

Each scenario drives one page's wait the way its callers call it, through the page's real ``look`` and
``pages.screen_now`` (so the 「重复登录提醒」 refusal and the stop request are where the product has them), with a fake
runtime, a fake recognizer, a scripted ``read_screen`` and ``classify`` answer per frame and a fake monotonic clock
whose value is each frame's scripted capture time. The record of a scenario is every call the runtime, the
recognizer, the clock and the page's callbacks receive, in order, and the outcome (the value returned, or the
exception's type, message and saved frames). The answer table below pins, for every scenario, the outcome and the
number of clock reads, pauses and captures; ``records()`` is the full record, compared byte for byte before and after
the refactor that moved both waits into android.page_wait (stage 8). No device, no input: the fake runtime refuses
any attribute it does not define."""
from __future__ import annotations

from pathlib import Path
import hashlib
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "scripts"))

from android_test_support.data_root import use_temporary_data_root  # noqa: E402
use_temporary_data_root()

from android import actions, daily, monthly, pages  # noqa: E402

HIT = SimpleNamespace(hit=True, box=[10, 10, 20, 20], all_results=[1])
MISS = SimpleNamespace(hit=False, box=None, all_results=[])
QUIET = {}  # every node misses: pages.nothing_recognised holds on an "unknown" screen
FADE = {actions.HUD_DUCK: HIT}  # the duck matched, its lit check missing: pages.fading holds
LAYER = {monthly.LAYER_TITLE: HIT}  # nothing of a screen, but the reward layer's title read (monthly: not a transition)
UNRUN = {monthly.LAYER_HINT: None}  # the layer's hint check did not run
DUCK = {actions.HUD_DUCK: HIT, actions.HUD_DUCK_LIT: HIT}  # a lit duck: neither a transition nor a fade
BASE = 1000.0  # the fake monotonic clock's value at the start of every wait (frame times are counted from it)


def frame(t, kind, view=None, screen="unknown", nodes=None, invalid=False):
    """One scripted capture at clock time ``t``."""
    return {"t": t, "kind": kind, "view": view, "screen": screen, "nodes": dict(nodes or {}), "invalid": invalid}


class Runtime:
    """A runtime that hands out the scripted frames in order and records every call. ``stop_after``: the stop request
    arrives after that many pauses (``stopped`` reads true from then on); past the last frame it captures nothing (the
    run stopped)."""

    def __init__(self, frames, log, clock, stop_after=None):
        self.__dict__.update(_frames=list(frames), _log=log, _clock=clock, _stop_after=stop_after, _pauses=0,
                             _current=None)

    def __getattr__(self, name):
        self._log.append(f"rt.{name} REFUSED")
        raise AttributeError(name)

    @property
    def stopped(self):
        value = self._stop_after is not None and self._pauses >= self._stop_after
        self._log.append(f"rt.stopped -> {value}")
        return value

    def pause(self, seconds):
        self._pauses += 1
        self._log.append(f"rt.pause({seconds!r})")

    def _fresh_device_frame(self):
        if not self._frames:
            self._log.append("rt._fresh_device_frame() -> None")
            return None
        step = self._frames.pop(0)
        self._clock["now"] = BASE + step["t"]
        name = f"f{len(self._clock['seen'])}@{step['t']}"
        self._clock["seen"].append(name)
        self._current = (name, step)
        self._clock["view"] = step["view"]
        self._log.append(f"rt._fresh_device_frame() -> {name}")
        return name

    def _recognizer_on(self, name):
        self._log.append(f"rt._recognizer_on({name})")
        nodes = self._current[1]["nodes"]

        def recognize(node, override=None, **kw):
            result = nodes.get(node, MISS)
            self._log.append(f"recognize({node}, {override!r}) -> "
                             f"{'None' if result is None else 'hit' if result.hit else 'miss'}")
            return result
        return recognize

    def _frame_still_valid(self, name):
        value = not self._current[1]["invalid"]
        self._log.append(f"rt._frame_still_valid({name}) -> {value}")
        return value


def run(page, call, frames, stop_after=None):
    """``(outcome, log)`` of ``call(rt)`` (a wait of ``page``) over ``frames``."""
    log, clock = [], {"now": BASE, "seen": []}
    rt = Runtime(frames, log, clock, stop_after)

    def monotonic():
        log.append(f"clock -> {clock['now']!r}")
        return clock["now"]

    def read_screen(recognize):
        step = rt._current[1]
        log.append(f"read_screen -> {step['screen']}")
        return actions.Screen(kind=step["screen"], title=step["kind"])

    def classify(rt_, screen, name, recognize):
        if not rt_._frame_still_valid(name):
            return "invalid", None
        step = rt._current[1]
        log.append(f"classify({name}) -> {step['kind']}, {step['view']!r}")
        return step["kind"], step["view"]

    with patch("time.monotonic", side_effect=monotonic), patch.object(actions, "read_screen", side_effect=read_screen), \
            patch.object(page, "classify", side_effect=classify):
        try:
            value = call(rt)
            same = " (the frame's own view)" if value is not None and value is clock.get("view") else ""
            outcome = f"returned {value!r}{same}"
        except pages.DuplicateLogin as error:
            outcome = f"DuplicateLogin {error} frame={error.frame}"
        except page.Stop as error:
            kind = type(error)
            outcome = f"{kind.__module__}.{kind.__qualname__} {error} frames={error.frames}"
    return outcome, log


def logged(log, name, fn):
    """``fn`` recording each call and answer under ``name``."""
    def wrapped(*args):
        value = fn(*args)
        log.append(f"{name}{tuple(a if isinstance(a, (str, type(None), bool)) else getattr(a, 'kind', a) for a in args)}"
                   f" -> {value!r}")
        return value
    return wrapped


class ViewStub:
    """A settled page's view on ``tab``."""

    def __init__(self, tab):
        self.tab = tab

    def __repr__(self):
        return f"View({self.tab})"


A, B = ViewStub("a"), ViewStub("b")

# The waits each page's callers make (done, source, keyword arguments of daily's wait), by name.
DAILY_CALLS = {
    "calendar": (lambda k, v: k == "calendar", lambda s, k, v: s is not None and s.kind == "hud", {}),
    "open": (lambda k, v: k == "view", lambda s, k, v: k == "calendar", {"fade": True, "mixed": True}),
    "before tab": (lambda k, v: k == "view", lambda s, k, v: False, {"mixed": True}),
    "tab": (lambda k, v: k == "view" and v.tab == "b", lambda s, k, v: k == "view" and v.tab == "a", {"mixed": True}),
    "plain": (lambda k, v: k == "view", lambda s, k, v: False, {}),
    "tab in 3 s": (lambda k, v: k == "view" and v.tab == "b", lambda s, k, v: k == "view" and v.tab == "a",
                   {"mixed": True, "seconds": 3}),
}
MONTHLY_CALLS = {
    "open": (lambda k, v: k == "view", lambda s, k, v: s.kind == "hud"),
    "layer closed": (lambda k, v: k == "view", lambda s, k, v: k == "layer"),
    "before tab": (lambda k, v: k == "view", lambda s, k, v: False),
    "tab": (lambda k, v: k == "view" and v.tab == "b", lambda s, k, v: k == "view" and v.tab == "a"),
}


def call_daily(name):
    done, source, kw = DAILY_CALLS[name]

    def call(rt, log):
        return daily.wait_state(rt, f"等{name}", logged(log, "done", done), logged(log, "source", source), **kw)
    return call


def call_monthly(name):
    done, source = MONTHLY_CALLS[name]

    def call(rt, log):
        return monthly.wait_state(rt, f"等{name}", logged(log, "done", done), logged(log, "source", source))
    return call


def other(t, nodes=QUIET, screen="unknown"):
    return frame(t, "other", screen=screen, nodes=nodes)


# Scenarios: (page, call, frames, stop_after) by name. Daily's OPEN_WAIT is 6, monthly's 5, both allowances 1.5.
def page_scenarios(page, calls, wait):
    """The scenarios run on both pages (``calls``: call_daily or call_monthly; ``wait``: the page's OPEN_WAIT)."""
    s = {}
    tab = "tab"
    s[f"{page} done at once"] = (page, calls("before tab"), [frame(.5, "view", A)], None)
    s[f"{page} done on the other tab"] = (page, calls(tab), [frame(.5, "view", B)], None)
    s[f"{page} done with no view"] = (page, calls("before tab"), [frame(.5, "view")], None)
    s[f"{page} invalid frames then done"] = (page, calls("before tab"),
                                             [frame(.5, "other", invalid=True), frame(20.0, "view", invalid=True),
                                              frame(21.0, "view", A)], None)
    s[f"{page} nothing recognised within the allowance"] = (page, calls("before tab"),
                                                            [other(.5), other(1.0), other(1.5), frame(2.0, "view", A)],
                                                            None)
    s[f"{page} nothing recognised past the allowance"] = (page, calls("before tab"),
                                                          [other(1.0), other(1.5), other(1.75)], None)
    s[f"{page} nothing recognised just inside"] = (page, calls("before tab"), [other(1.4999), frame(1.6, "view", A)],
                                                   None)
    s[f"{page} a fading page"] = (page, calls("open"), [other(.5, FADE), other(1.5, FADE), frame(1.6, "view", A)],
                                  None)
    s[f"{page} a fading page past the allowance"] = (page, calls("open"), [other(.5, FADE), other(1.6, FADE)], None)
    s[f"{page} a fading page where no fade is taken"] = (page, calls("before tab"), [other(.5, FADE)], None)
    s[f"{page} a lit duck"] = (page, calls("open"), [other(.5, DUCK)], None)
    s[f"{page} a recognised screen"] = (page, calls("before tab"), [other(.5, QUIET, screen="page")], None)
    s[f"{page} a check that did not run"] = (page, calls("before tab"), [other(.5, {actions.BACK_ARROW: None})],
                                             None)
    s[f"{page} the layer's title read"] = (page, calls("before tab"), [other(.5, LAYER), frame(1.0, "view", A)],
                                           None)
    s[f"{page} the layer's hint unrun"] = (page, calls("before tab"), [other(.5, UNRUN), frame(1.0, "view", A)],
                                           None)
    s[f"{page} the reward layer"] = (page, calls("before tab"), [frame(.5, "layer")], None)
    s[f"{page} the state left then done"] = (page, calls(tab), [frame(t, "view", A) for t in (.5, 2.0, 4.0)]
                                             + [frame(4.5, "view", B)], None)
    s[f"{page} the state left until one frame before the timeout"] = (
        page, calls(tab), [frame(t, "view", A) for t in (1.0, wait - .5)] + [frame(wait - .0001, "view", B)], None)
    s[f"{page} the state left until the timeout"] = (page, calls(tab),
                                                     [frame(t, "view", A) for t in (1.0, wait - .5, wait)], None)
    s[f"{page} the state left past the timeout"] = (page, calls(tab), [frame(1.0, "view", A),
                                                                       frame(wait + .5, "view", A)], None)
    s[f"{page} the target tab reached at the timeout"] = (page, calls(tab), [frame(1.0, "view", A),
                                                                             frame(wait, "view", B)], None)
    s[f"{page} unsettled then done"] = (page, calls("before tab"),
                                        [frame(t, "unsettled") for t in (.5, 2.0, 3.0)] + [frame(3.5, "view", A)],
                                        None)
    s[f"{page} unsettled until the timeout"] = (page, calls("before tab"),
                                                [frame(t, "unsettled") for t in (1.0, wait - .25, wait)], None)
    s[f"{page} mixed within the allowance"] = (page, calls("before tab"), [frame(.5, "mixed"), frame(1.5, "mixed"),
                                                                           frame(2.0, "view", A)], None)
    s[f"{page} mixed past the allowance"] = (page, calls("before tab"), [frame(.5, "mixed"), frame(1.6, "mixed")],
                                             None)
    s[f"{page} mixed where it is not taken"] = (page, calls("plain" if page == "daily" else "before tab"),
                                                [frame(.5, "mixed")], None)
    s[f"{page} the HUD while opening"] = (page, calls("calendar" if page == "daily" else "open"),
                                          [other(.5, DUCK, screen="hud"), other(3.0, DUCK, screen="hud"),
                                           frame(3.5, "calendar" if page == "daily" else "view", A)], None)
    s[f"{page} the HUD until the timeout"] = (page, calls("calendar" if page == "daily" else "open"),
                                              [other(t, DUCK, screen="hud") for t in (1.0, wait)], None)
    s[f"{page} the stop request during the wait"] = (page, calls("before tab"),
                                                     [frame(.5, "unsettled"), frame(1.0, "unsettled"),
                                                      frame(1.5, "view", A)], 2)
    s[f"{page} the stop request before the first look"] = (page, calls("before tab"), [frame(.5, "view", A)], 0)
    s[f"{page} no frame (the run stopped)"] = (page, calls("before tab"), [frame(.5, "unsettled")], None)
    s[f"{page} the duplicate-login reminder during the wait"] = (
        page, calls("before tab"), [frame(.5, "unsettled"),
                                    frame(1.0, "unsettled", screen=actions.DUPLICATE_LOGIN_KIND),
                                    frame(1.5, "view", A)], None)
    s[f"{page} the duplicate-login reminder within the allowance"] = (
        page, calls("before tab"), [other(.5), frame(1.0, "other", screen=actions.DUPLICATE_LOGIN_KIND)], None)
    s[f"{page} a recognised screen at the timeout"] = (page, calls(tab), [frame(1.0, "view", A),
                                                                          other(wait, QUIET, screen="page")], None)
    s[f"{page} an unknown frame past the allowance at the timeout"] = (page, calls("before tab"),
                                                                       [frame(1.0, "unsettled"), other(wait)], None)
    s.update(near_misses(page, calls, wait))
    return s


def near_misses(page, calls, wait):
    """Review round 2 (stage 8): a mixed frame while the page opens (fade and mixed both on), a quiet frame just past
    the allowance, a source frame just before the deadline followed by the target after it."""
    return {f"{page} mixed while opening": (page, calls("open"), [frame(.5, "mixed"), frame(1.0, "view", A)], None),
            f"{page} nothing recognised just past": (page, calls("before tab"), [other(1.54), frame(2.0, "view", A)],
                                                     None),
            f"{page} the state left just before the timeout, then the target after it": (
                page, calls("tab"), [frame(1.0, "view", A), frame(wait - .02, "view", A), frame(wait + .1, "view", B)],
                None)}


def scenarios():
    s = {}
    for page, calls, wait in (("daily", call_daily, 6.0), ("monthly", call_monthly, 5.0)):
        s.update(page_scenarios(page, calls, wait))
    s["daily the calendar reached with no view"] = ("daily", call_daily("calendar"),
                                                    [other(.5, DUCK, screen="hud"), frame(1.0, "calendar")], None)
    s["daily the calendar waited through, then a fade past the allowance"] = ("daily", call_daily("open"),
                                                            [frame(.5, "calendar"), frame(2.5, "calendar"),
                                                             other(3.0, FADE), frame(3.5, "view", A)], None)
    s["daily a shorter wait"] = ("daily", call_daily("tab in 3 s"), [frame(1.0, "view", A), frame(2.9, "view", A),
                                                                      frame(3.0, "view", A)], None)
    s["monthly the reward layer while it closes"] = ("monthly", call_monthly("layer closed"),
                                                     [frame(.5, "layer"), frame(2.0, "layer"), frame(2.5, "view", A)],
                                                     None)
    s["monthly the reward layer until the timeout"] = ("monthly", call_monthly("layer closed"),
                                                       [frame(.5, "layer"), frame(5.0, "layer")], None)
    return s


def record(name):
    """``(outcome, log)`` of the named scenario."""
    page_name, call, frames, stop_after = scenarios()[name]
    page = daily if page_name == "daily" else monthly
    return run(page, lambda rt: call(rt, rt._log), frames, stop_after)


def records() -> str:
    """Every scenario's full record, one block each (what the refactor must leave byte for byte the same)."""
    lines = []
    for name in scenarios():
        outcome, log = record(name)
        lines += [f"== {name}", *log, f"=> {outcome}"]
    return "\n".join(lines) + "\n"


def counts(log):
    return (sum(line.startswith("clock") for line in log), sum(line.startswith("rt.pause") for line in log),
            sum(line.startswith("rt._fresh_device_frame") for line in log))


RECORDS_SHA256 = "ead8301e5e71b37f9ba0b74f3ed6e64ddb3c476ffe23ee55acb3ef31d125947e"
STRANGE = "时出现了不该出现的画面"
# name -> (outcome, (clock reads, pauses, captures)) for both pages unless the page is named.
ANSWERS = {
    "done at once": ("returned View(a) (the frame's own view)", (1, 0, 1)),
    "done on the other tab": ("returned View(b) (the frame's own view)", (1, 0, 1)),
    "daily done with no view": ("returned True", (1, 0, 1)),
    "monthly done with no view": ("returned None", (1, 0, 1)),
    "invalid frames then done": ("returned View(a) (the frame's own view)", (1, 2, 3)),
    "nothing recognised within the allowance": ("returned View(a) (the frame's own view)", (4, 3, 4)),
    "nothing recognised past the allowance": ("Stop 等before tab" + STRANGE + " frames=['f2@1.75']", (4, 2, 3)),
    "nothing recognised just inside": ("returned View(a) (the frame's own view)", (2, 1, 2)),
    "daily a fading page": ("returned View(a) (the frame's own view)", (3, 2, 3)),
    "monthly a fading page": ("Stop 等open" + STRANGE + " frames=['f0@0.5']", (2, 0, 1)),
    "daily a fading page past the allowance": ("Stop 等open" + STRANGE + " frames=['f1@1.6']", (3, 1, 2)),
    "monthly a fading page past the allowance": ("Stop 等open" + STRANGE + " frames=['f0@0.5']", (2, 0, 1)),
    "a fading page where no fade is taken": ("Stop 等before tab" + STRANGE + " frames=['f0@0.5']", (2, 0, 1)),
    "a lit duck": ("Stop 等open" + STRANGE + " frames=['f0@0.5']", (2, 0, 1)),
    "a recognised screen": ("Stop 等before tab" + STRANGE + " frames=['f0@0.5']", (2, 0, 1)),
    "a check that did not run": ("Stop 等before tab" + STRANGE + " frames=['f0@0.5']", (2, 0, 1)),
    "daily the layer's title read": ("returned View(a) (the frame's own view)", (2, 1, 2)),
    "monthly the layer's title read": ("Stop 等before tab" + STRANGE + " frames=['f0@0.5']", (2, 0, 1)),
    "daily the layer's hint unrun": ("returned View(a) (the frame's own view)", (2, 1, 2)),
    "monthly the layer's hint unrun": ("Stop 等before tab" + STRANGE + " frames=['f0@0.5']", (2, 0, 1)),
    "the reward layer": ("Stop 等before tab" + STRANGE + " frames=['f0@0.5']", (2, 0, 1)),
    "the state left then done": ("returned View(b) (the frame's own view)", (4, 3, 4)),
    "daily the state left until one frame before the timeout": ("returned View(b) (the frame's own view)", (3, 2, 3)),
    "monthly the state left until one frame before the timeout": ("returned View(b) (the frame's own view)", (3, 2, 3)),
    "daily the state left until the timeout": ("Stop 等tab超时 frames=['f2@6.0']", (4, 2, 3)),
    "monthly the state left until the timeout": ("Stop 等tab超时 frames=['f2@5.0']", (4, 2, 3)),
    "daily the state left past the timeout": ("Stop 等tab超时 frames=['f1@6.5']", (3, 1, 2)),
    "monthly the state left past the timeout": ("Stop 等tab超时 frames=['f1@5.5']", (3, 1, 2)),
    "the target tab reached at the timeout": ("returned View(b) (the frame's own view)", (2, 1, 2)),
    "unsettled then done": ("returned View(a) (the frame's own view)", (4, 3, 4)),
    "daily unsettled until the timeout": ("Stop 等before tab超时 frames=['f2@6.0']", (4, 2, 3)),
    "monthly unsettled until the timeout": ("Stop 等before tab超时 frames=['f2@5.0']", (4, 2, 3)),
    "daily mixed within the allowance": ("returned View(a) (the frame's own view)", (3, 2, 3)),
    "monthly mixed within the allowance": ("Stop 等before tab" + STRANGE + " frames=['f0@0.5']", (2, 0, 1)),
    "daily mixed past the allowance": ("Stop 等before tab" + STRANGE + " frames=['f1@1.6']", (3, 1, 2)),
    "monthly mixed past the allowance": ("Stop 等before tab" + STRANGE + " frames=['f0@0.5']", (2, 0, 1)),
    "daily mixed where it is not taken": ("Stop 等plain" + STRANGE + " frames=['f0@0.5']", (2, 0, 1)),
    "monthly mixed where it is not taken": ("Stop 等before tab" + STRANGE + " frames=['f0@0.5']", (2, 0, 1)),
    "the HUD while opening": ("returned View(a) (the frame's own view)", (3, 2, 3)),
    "daily the HUD until the timeout": ("Stop 等calendar超时 frames=['f1@6.0']", (3, 1, 2)),
    "monthly the HUD until the timeout": ("Stop 等open超时 frames=['f1@5.0']", (3, 1, 2)),
    "the stop request during the wait": ("returned None", (3, 2, 2)),
    "the stop request before the first look": ("returned None", (1, 0, 0)),
    "no frame (the run stopped)": ("returned None", (2, 1, 2)),
    "the duplicate-login reminder during the wait": (
        f"DuplicateLogin {actions.DUPLICATE_LOGIN_STOP} frame=f1@1.0", (2, 1, 2)),
    "a recognised screen at the timeout": ("Stop 等tab" + STRANGE + " frames=['f1@{wait}']", (3, 1, 2)),
    "an unknown frame past the allowance at the timeout": ("Stop 等before tab" + STRANGE + " frames=['f1@{wait}']",
                                                           (3, 1, 2)),
    "daily the calendar reached with no view": ("returned True", (2, 1, 2)),
    "daily the calendar waited through, then a fade past the allowance": ("Stop 等open" + STRANGE + " frames=['f2@3.0']",
                                                                          (4, 2, 3)),
    "daily a shorter wait": ("Stop 等tab in 3 s超时 frames=['f2@3.0']", (4, 2, 3)),
    "monthly the reward layer while it closes": ("returned View(a) (the frame's own view)", (3, 2, 3)),
    "monthly the reward layer until the timeout": ("Stop 等layer closed超时 frames=['f1@5.0']", (3, 1, 2)),
    "daily mixed while opening": ("returned View(a) (the frame's own view)", (2, 1, 2)),
    "monthly mixed while opening": ("Stop 等open" + STRANGE + " frames=['f0@0.5']", (2, 0, 1)),
    "nothing recognised just past": ("Stop 等before tab" + STRANGE + " frames=['f0@1.54']", (2, 0, 1)),
    "the state left just before the timeout, then the target after it": ("returned View(b) (the frame's own view)",
                                                                          (3, 2, 3)),
    "the duplicate-login reminder within the allowance": (
        f"DuplicateLogin {actions.DUPLICATE_LOGIN_STOP} frame=f1@1.0", (2, 1, 2)),
}


def answer(name):
    return ANSWERS[name] if name in ANSWERS else ANSWERS[name.partition(" ")[2]]


class PageWaitTests(unittest.TestCase):
    def test_answer_table(self):
        for name in scenarios():
            with self.subTest(name):
                outcome, log = record(name)
                want, want_counts = answer(name)
                page = name.partition(" ")[0]
                want = want.replace("{wait}", "6.0" if page == "daily" else "5.0")
                outcome = outcome.replace(f"android.{page}.Stop ", "Stop ")  # the page's own Stop, nothing else
                self.assertEqual(outcome, want)
                self.assertEqual(counts(log), want_counts)
                self.assertNotIn("REFUSED", "\n".join(log))  # nothing but the reads the wait makes; no input

    def test_every_answer_is_used(self):
        used = set()
        for name in scenarios():
            used.add(name if name in ANSWERS else name.partition(" ")[2])
        self.assertEqual(used, set(ANSWERS))

    def test_each_pause_is_the_poll_interval(self):
        for name in scenarios():
            _, log = record(name)
            self.assertEqual({line for line in log if line.startswith("rt.pause")} - {"rt.pause(0.4)"}, set(), name)

    def test_the_transition_checks_run_in_order(self):
        # Daily on a quiet frame asks the quit, cancel, modal, duck and arrow checks (nothing_recognised) and stops
        # there; monthly then asks the layer's title and hint (layer_text), in that order.
        for page, names in (("daily", []), ("monthly", [monthly.LAYER_TITLE, monthly.LAYER_HINT])):
            _, log = record(f"{page} nothing recognised just inside")
            first = log[:log.index(next(line for line in log if line.startswith("source")))]
            asked = [line.split("(")[1].split(",")[0] for line in first if line.startswith("recognize")]
            self.assertEqual(asked, [actions.QUIT_TITLE, actions.QUIT_CANCEL, actions.MODAL_CLOSE, actions.HUD_DUCK,
                                     actions.BACK_ARROW, *names], page)

    def test_records_are_deterministic(self):
        self.assertEqual(records(), records())

    def test_the_full_records_are_pinned(self):
        # Every call, clock read and outcome of every scenario, as recorded on e0070f48 (before stage 8).
        self.assertEqual(hashlib.sha256(records().encode()).hexdigest(), RECORDS_SHA256)


if __name__ == "__main__":
    unittest.main()
