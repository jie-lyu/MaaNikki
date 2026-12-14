"""The fakes the probe test files (scripts/test_android_probe_*.py) share: the probe loaded by path (one module
object), the fake controllers and frames, the touch readings, the guarded taps' boxes and frozen clock, and the
mixin GuardedTapCase of the guarded-tap test classes. Moved verbatim from test_android_probe.py (refactor lead 125);
the only changed line is HERE (this file is one folder down)."""
from __future__ import annotations

import contextlib
import datetime as dt
import importlib.util
import io
import json
import tempfile
from types import SimpleNamespace
from pathlib import Path
from unittest import mock

import numpy as np

HERE = Path(__file__).resolve().parents[1]  # scripts/, as in the test files before the split
_spec = importlib.util.spec_from_file_location("android_probe", HERE / "android" / "probe.py")
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)


class Job:
    def __init__(self, ok, value=None, interrupt=False):
        self.succeeded, self.value, self.interrupt = ok, value, interrupt

    def wait(self):
        if self.interrupt:
            raise KeyboardInterrupt
        return self

    def get(self):
        return self.value


FOCUS_GAME = ("  mCurrentFocus=Window{fe7cc5b u0 com.papegames.infinitynikki/com.epicgames.unreal.GameActivity}\n"
              "  mFocusedApp=ActivityRecord{1 u0 com.papegames.infinitynikki/com.epicgames.unreal.GameActivity t5}\n")

class FakeController:
    def __init__(self, *, focus=FOCUS_GAME, fail=(), interrupt=()):
        self.events, self.focus = [], focus
        self.fail, self.interrupt = set(fail), set(interrupt)

    def _job(self, event):
        self.events.append(event)
        return Job(event[0] not in self.fail, interrupt=event[0] in self.interrupt)

    def post_shell(self, command, timeout):
        if "dumpsys window" in command:
            # the real command greps mCurrentFocus only
            return Job(True, "".join(l + "\n" for l in self.focus.splitlines() if "mCurrentFocus" in l))
        if "dumpsys input" in command:  # a touch reading: nothing held (touch_dump, below)
            return Job(True, touch_dump())
        return Job(True, "")

    def post_click(self, x, y, contact, pressure):
        return self._job(("click", x, y, contact))

    def post_swipe(self, x1, y1, x2, y2, ms, contact=0, pressure=1):
        return self._job(("swipe", x1, y1, x2, y2, ms, contact))

    def post_touch_down(self, x, y, contact, pressure):
        return self._job(("down", x, y, contact))

    def post_touch_move(self, x, y, contact, pressure):
        return self._job(("move", x, y, contact))

    def post_touch_up(self, contact):
        return self._job(("up", contact))

    def post_click_key(self, code):
        return self._job(("key", code))

    def post_input_text(self, text):
        return self._job(("text", text))

    def post_screencap(self):
        return Job(False)

# ---------------------------------------------------------------- guarded taps (hudtap, pagetap)

BOOT = "0f0e0d0c-1111-2222-3333-444455556666"
TOUCH_NONE = "  Pointer Capture Requested: false\n  TouchStates: <no displays touched>\n  Display: 0\n"
TOUCH_HELD = ("  Pointer Capture Requested: false\n  TouchStatesByDisplay:\n"
              "    0: down=true, split=true, deviceId=-1, source=0x00001002\n  Display: 0\n")
EARLIER = (("DOWN", 1000), ("UP", 1050))  # an earlier touch's events: the baseline's latest is 1050
OWN_TAP = EARLIER + (("DOWN", 2000), ("UP", 2050))

def touch_dump(held=False, events=EARLIER, boot=BOOT):
    """A TOUCH_READING output in the form android.target reads (BlueStacks Air, Android 13)."""
    queue = f"  RecentQueue: length={len(events)}\n" + "".join(
        f"    MotionEvent(deviceId=-1, eventTime={time}, source=TOUCHSCREEN, displayId=0, action={action}, "
        f"actionButton=0x00000000, pointers=[0: (1.0, 2.0)]), policyFlags=0x6b000000, age=10ms\n"
        for action, time in events) if events else "  RecentQueue: <empty>\n"
    return f"{boot}\n__input__\n{TOUCH_HELD if held else TOUCH_NONE}{queue}  PendingEvent: <none>\n  InboundQueue: <empty>\n"


FREE = touch_dump()
LIFTED = touch_dump(events=OWN_TAP)
READINGS = (FREE, FREE, FREE, LIFTED)  # before deciding, before confirming, before the tap; then the lift


class TouchController(FakeController):
    """FakeController whose touch readings come from a list (the last one repeats; a callable is called for its
    reading, and may raise) and whose capture succeeds; ``slow_focus`` (seconds, reads): focus queries made after that
    many readings take that long. ``marker_at_click``: whether the touch marker existed at each click."""

    def __init__(self, readings, slow_focus=None, **kwargs):
        super().__init__(**kwargs)
        self.readings, self.reads, self.slow_focus = list(readings), 0, slow_focus

    def post_shell(self, command, timeout):
        if command == probe._android().target.TOUCH_READING:
            self.reads += 1
            reading = self.readings.pop(0) if len(self.readings) > 1 else self.readings[0]
            return Job(True, reading() if callable(reading) else reading)
        if self.slow_focus and "dumpsys window" in command and self.reads >= self.slow_focus[1]:
            import time
            time.sleep(self.slow_focus[0])
        return super().post_shell(command, timeout)

    def post_screencap(self):
        self.events.append(("screencap",))
        return Job(True, np.zeros((720, 1280, 3), np.uint8))

    def post_click(self, x, y, contact, pressure):
        self.marker_at_click = getattr(self, "marker_at_click", []) + [importlib.import_module("probe_taps").TOUCH_MARKER.exists()]
        return super().post_click(x, y, contact, pressure)


class FakeFrame:
    """One captured frame as the guarded taps see it: the patched agent functions read its fields; called as
    ``recognize(node, override)`` it answers the text OCR (actions.EXPOSED_TEXT) with its blocks inside the roi, a
    SURVEY_NODES node with ``nodes``' box for it, an OCR node in ``rows`` with those (text, box) rows, a node in
    ``failed`` with None (the recognition could not run), and the tasks' state and word nodes (TASK_NODES) with a
    miss by default. ``image``: the captured pixels (FakeRecognizer's last_frame), when given."""

    def __init__(self, screen, *, exposed=None, duck=None, word=None, blocks=(), nodes=None, rows=None, failed=(),
                 image=None):
        self.screen, self.exposed, self.duck, self.word, self.blocks = screen, exposed, duck, word, list(blocks)
        self.nodes, self.rows, self.failed, self.image, self.rois = dict(nodes or {}), dict(rows or {}), set(failed), \
            image, []

    def __call__(self, node, override=None):
        from types import SimpleNamespace
        a = probe._android().actions
        # The probe-only survey recognitions are no pipeline nodes: read by name they would fail on the device.
        if node in probe.SURVEY_OCR:
            raise AssertionError(f"{node} is no pipeline node")
        # SURVEY_OCR_BASE with a SURVEY_OCR entry's roi and expected answers as that entry's name.
        survey = next((name for name, entry in probe.SURVEY_OCR.items()
                       if node == probe.SURVEY_OCR_BASE and override == entry), None)
        if survey is not None:
            node, override = survey, None
        if node in self.failed:
            return None
        if node == probe._android().pages.FORBIDDEN and override and "roi" in override:
            self.rois.append(list(override["roi"]))  # a guard read limited to a region (the 乐园构想 target's)
        if node == probe._android().pages.FORBIDDEN and node not in self.rows:
            # the shared forbidden words read anywhere on the frame (the guards themselves are patched to frame.word)
            rows = [SimpleNamespace(text=self.word, box=[900, 600, 120, 40])] if self.word else []
            return SimpleNamespace(hit=bool(rows), box=rows[0].box if rows else None, filtered_results=rows,
                                   best_result=rows[0] if rows else None)
        if node == a.PAGE_TITLE and node not in self.rows:
            # the page title read beneath a layer (foreign_layer's ``over``): a page's own title, else nothing
            title = self.screen.title if self.screen.kind == "page" else ""
            rows = [SimpleNamespace(text=title, box=[94, 25, 140, 33])] if title else []
            return SimpleNamespace(hit=bool(rows), box=rows[0].box if rows else None, filtered_results=rows,
                                   best_result=rows[0] if rows else None)
        if node in self.rows:
            rows = [SimpleNamespace(text=text, box=list(box)) for text, box in self.rows[node]]
            return SimpleNamespace(hit=bool(rows), box=rows[0].box if rows else None, filtered_results=rows,
                                   best_result=rows[0] if rows else None)
        # also the quit and modal vetoes and the 重复登录 header confirm_shortcut runs on a shortcut's confirming frame
        # (a miss by default)
        if node in self.nodes or node in probe.SURVEY_NODES or node in task_nodes() \
                or node in (a.QUIT_TITLE, a.QUIT_CANCEL, a.MODAL_CLOSE, a.DUPLICATE_LOGIN):
            box = self.nodes.get(node)
            return SimpleNamespace(hit=box is not None, box=box, best_result=None)
        if node != probe._android().actions.EXPOSED_TEXT:
            raise AssertionError(f"unexpected recognition {node}")
        x, y, w, h = override["roi"]
        self.rois.append([x, y, w, h])
        rows = [SimpleNamespace(text=text, box=box) for text, box in self.blocks
                if x <= box[0] and y <= box[1] and box[0] + box[2] <= x + w and box[1] + box[3] <= y + h]
        return SimpleNamespace(hit=bool(rows), box=rows[0].box if rows else None, filtered_results=rows,
                               best_result=rows[0] if rows else None)


def task_nodes():
    """The nodes the survey targets' task checks read besides the targets (probe.survey_check)."""
    m = probe._android()
    return (m.redeem.ROW_LABEL, m.redeem.IMAGE_CONTENT, m.dig.DIG_WORDS, m.reward_layer.LAYER_TITLE, m.reward_layer.LAYER_HINT,
            m.dig.QUEUE_HEADER, m.dig.QUEUE_COUNT, m.actions.BACK_ARROW, m.dig.HARVEST_LIKE, probe.DIG_GATHER_CONFIRM,
            probe.DIG_AGAIN, m.actions.REDEEM_TITLE)


class FakeRecognizer:
    def __init__(self, frames):
        self.frames, self.last_frame, self.judged = list(frames), None, 0

    def on_one_frame(self, function):
        frame = self.frames.pop(0)
        self.judged += 1
        self.last_frame = frame.image if getattr(frame, "image", None) is not None else \
            np.full((720, 1280, 3), self.judged, np.uint8)
        return function(frame)


SHOP_POINT = [797, 40]  # a shortcut's target: the point above its label
DUCK = [30, 20, 54, 54]
SECRET = "秘密文字"  # OCR text a fake frame reads: it must never reach a record, the input log or the output

MODAL_X, DIG_ENTRY = [929, 177, 36, 36], [326, 347, 108, 25]

class _FrozenDatetime(dt.datetime):
    """datetime with now() fixed at 2027-02-02 02:02:02.222 local time (no digit run of the tests' OCR sentinels)."""

    @classmethod
    def now(cls, tz=None):
        fixed = dt.datetime(2027, 2, 2, 2, 2, 2, 222000)
        return fixed if tz is None else fixed.astimezone(tz)


FROZEN_DT = SimpleNamespace(**{**vars(dt), "datetime": _FrozenDatetime})


class GuardedTapCase:
    """setUp/tearDown and the helpers of the guarded-tap test classes (verbatim from GuardedTapTests). Not a
    TestCase and no test* method: each class lists it before unittest.TestCase, so its setUp/tearDown override
    TestCase's as before."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.log_path, self.out = self.root / "log.jsonl", self.root / "out"
        m = probe._android()
        self.actions, self.pages = m.actions, m.pages
        self.real_guards = (m.pages.forbidden_word_near, m.pages._forbidden_near)
        self.marker = self.root / "marker.json"
        patches = [
            mock.patch.object(m.actions, "read_screen", side_effect=lambda frame: frame.screen),
            mock.patch.object(m.actions, "locate_shortcut", side_effect=lambda frame, label: (SHOP_POINT, 797)),
            mock.patch.object(m.actions, "shortcut_exposed",
                              side_effect=lambda frame, action, x: frame.exposed or (list(SHOP_POINT), None)),
            mock.patch.object(m.actions, "top_banner", side_effect=lambda frame: ""),  # confirm_shortcut's banner check
            mock.patch.object(m.actions, "duck_exposed", side_effect=lambda frame, duck: (None, frame.duck) if frame.duck
                              else ([duck[0] + (duck[2] - 1) // 2, duck[1] + (duck[3] - 1) // 2], None)),
            mock.patch.object(m.pages, "forbidden_word_near", side_effect=lambda frame, target: frame.word),
            mock.patch.object(m.pages, "_forbidden_near", side_effect=lambda frame, box, allowed=None: frame.word),
            mock.patch("probe_taps.RELEASE_PAUSE_S", 0),
            # A fixed wall clock: the tool writes the time into frame names and records, and the no-OCR-text checks
            # look for short numbers ("100", "1050") that a real time of day can contain (Windows CI, 10:06 UTC).
            mock.patch.object(probe, "dt", FROZEN_DT), mock.patch("probe_taps.dt", FROZEN_DT),
            mock.patch("probe_taps.TOUCH_MARKER", self.marker),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def hud(self, **kwargs):
        return FakeFrame(self.actions.Screen("hud", {"duck": list(DUCK)}), **kwargs)

    def page(self, title="奇迹之旅", back=(37, 22, 40, 40), **kwargs):
        return FakeFrame(self.actions.Screen("page", {"back": list(back)}, title=title), **kwargs)

    def run_tap(self, argv, spec, frames, readings, recognizer=None, **controller):
        controller = TouchController(readings, **controller)
        device = probe.Device(controller, probe.InputLog(self.log_path, "survey test"))
        device.serial = "127.0.0.1:5555"
        self.controller, self.recognizer = controller, (recognizer or FakeRecognizer)(frames)
        args = probe.build_parser().parse_args(argv + ["--purpose", "survey test", "--out", str(self.out),
                                                       "--after-ms", "0"])
        stdout, stderr = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                return probe.guarded_tap(device, self.recognizer, args, spec)
        finally:
            self.stdout, self.stderr = stdout.getvalue(), stderr.getvalue()
            lines = (self.out / probe.ATTEMPTS_FILE).read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)  # one record per attempt
            self.record = json.loads(lines[0])

    def pagetap(self, frames, extra, readings=READINGS, title="奇迹之旅"):
        argv = ["pagetap", "--title", title, *extra]
        args = probe.build_parser().parse_args(argv + ["--purpose", "t", "--out", "x"])
        spec = probe.PageTap(args.title, args.back, args.text, args.roi, args.node)
        return self.run_tap(argv, spec, frames, readings)

    def clicks(self):
        return [event for event in self.controller.events if event[0] in ("click", "down", "up", "swipe")]

    def log_text(self):
        return self.log_path.read_text(encoding="utf-8") if self.log_path.exists() else ""

    def assert_no_ocr_text(self, *texts):
        written = self.stdout + self.stderr + self.log_text() + (self.out / probe.ATTEMPTS_FILE).read_text("utf-8")
        for text in (SECRET, *texts):
            self.assertNotIn(text, written)

    def assert_refused(self, status, stage, guard=None):
        self.assertEqual(status, probe.STATUS_REFUSED, self.stderr)
        self.assertEqual(self.clicks(), [])
        self.assertEqual(self.record["refused_at"], stage)
        if guard is not None:
            self.assertEqual(self.record["guard"][-1], guard)

    def run_refusals(self, make, run, cases, words):
        """Each case (name: (make's kwargs, the refusal's fixed reason, or a dict of it by stage, or ("guard", the
        guard label))) refused on the deciding frame and, the other frame plain, on the confirming one: nothing sent,
        no OCR text (``words``) in the output, the input log or the records."""
        for name, (kw, expected) in cases.items():
            for stage in ("decide", "confirm"):
                bad = make(**kw)
                frames = [bad, make()] if stage == "decide" else [make(), bad]
                with self.subTest(case=name, stage=stage):
                    status = run(frames, f"{name}-{stage}")
                    guard = expected[1] if isinstance(expected, tuple) else None
                    self.assert_refused(status, stage, guard)
                    if guard is None:
                        self.assertIn(expected[stage] if isinstance(expected, dict) else expected,
                                      self.record["outcome"])
                    self.assert_no_ocr_text(*words)

    def layertap(self, frames, extra, name, readings=READINGS):
        self.out = self.root / name
        argv = ["layertap", *extra]
        args = probe.build_parser().parse_args(argv + ["--purpose", "t", "--out", "x"])
        mode = ("dig-confirm" if args.dig_confirm else "realm-cancel" if args.realm_cancel
                else "realm-overflow" if args.realm_overflow else "signin" if args.signin else "detail-close" if args.detail_close
                else "crown-x" if args.crown_x else "reward")
        spec = probe.LayerTap(mode, args.point)
        return self.run_tap(argv, spec, frames, readings)
