"""The guarded taps' parts (refactor stage 9 part 4, moved verbatim from scripts/android/probe.py, which re-exports
every name): the device's touch readings (through MaaFramework, and through an `adb shell` subprocess before
connecting) and the lift confirmation after a tap, the touch marker's lifecycle (TOUCH_MARKER: reserved before a tap;
removed after a confirmed lift, or by guarded_attempt when nothing was sent, or by --clear-touch-marker on a free
reading; refusing every later input command while it exists), SIGTERM as an interrupt deferred during the recovery
after a contact, and the three tap specifications hudtap, pagetap and layertap decide and confirm with (HudTap,
PageTap, LayerTap, with the 乐园构想 label, the label search and the --roi parser). The tap itself is sent by
guarded_attempt, which stays in the probe; settle_contact's recovery sends, on the Device it is given, only the
release of held contacts (release_all) and one explicit UP, with touch readings between them.
Imports probe_survey, probe_layers, probe_words, probe_geometry and tool_runtime of the probe's modules, never the
probe (scripts/test_android_probe_split.py pins the direction)."""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import re
import signal
import sys
import threading
import time

from tool_runtime import ROOT, FRAME, ProbeError, Device
from probe_geometry import _same_block, _inside
from probe_words import (
    SURVEY_LABELS, PARADISE_LABEL, PARADISE_READ, PARADISE_PLACE, PARADISE_ICON, PARADISE_ICON_CHARS, CROWN_PREFIXED,
    CROWN_MATCH, CROWN_AWARD_ICON, DANGER_CHECKED, RESONANCE_LABEL, EXCHANGE_LABELS, SURVEY_NODES, SURVEY_MODALS,
    DIG_HARVEST_ALL, RELEASE_READS, RELEASE_PAUSE_S, GUARD_UNCHECKED, PROBE_CONTACT, LOOKBOOK_LIKE,
)
from probe_layers import (
    _android, guard_label, frame_rows, survey_recognize, dig_choice, realm_cancel, realm_overflow, signin_row,
    detail_close, photo_back, reward_point_problem, reward_blank, ocr_rects, in_uid_corner,
)
from probe_survey import (
    survey_check, like_numbers, crown_icon_aim, crown_aim, harvest_aim, jihua_prompt, JIHUA_STATION_LABELS,
    JIHUA_MATERIALS, jihua_station_back, jihua_box_close, jihua_material, jihua_final, jihua_station_label, crown_x,
)


# Created before each guarded tap and removed once the device showed its lift: a tap whose lift was never shown (even
# after an explicit UP, or the probe interrupted or killed in between) leaves it, and every later input command
# refuses while this file exists, until a reading shows nothing held and the operator passes --clear-touch-marker.
TOUCH_MARKER = ROOT / ".build" / "android" / "probe-touch-unresolved.json"


def touch_reading(device: Device):
    """One device touch reading (android.target.TOUCH_READING: the guest's boot id and `dumpsys input`, one
    shell call) as a TouchSnapshot, or None when it cannot be read."""
    target = _android().target
    return target.touch_snapshot(device.shell(target.TOUCH_READING, 5000))


def adb_touch_reading(args):
    """The same reading through `adb shell`, for before the MaaFramework connection (whose setup takes a screenshot);
    None when it cannot be read."""
    import subprocess

    target = _android().target
    try:
        completed = subprocess.run([args.adb, "-s", args.serial, "shell", target.TOUCH_READING], capture_output=True,
                                   timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return target.touch_snapshot(completed.stdout.decode("utf-8", "replace"))


def touch_free(snapshot) -> str | None:
    """None when a reading shows nothing held with a valid boot id, else why not."""
    if snapshot is None:
        return "the device touch reading could not be read"
    if snapshot.boot_id is None:
        return "the device touch reading has no valid boot id"
    if snapshot.state != "none":
        return f"the device reports a contact held ({snapshot.state})"
    return None


def require_free_before_connecting(args) -> None:
    """Before connect() (its sizing screenshot is the first capture): nothing held on the device, read through adb."""
    why = touch_free(adb_touch_reading(args))
    if why:
        raise ProbeError(f"{why}; nothing captured or sent")


def lift_confirmed(device: Device, baseline):
    """``(True, snapshot)`` once a reading shows nothing held and an injected UP newer than ``baseline.latest`` (the
    dispatcher's latest event right before the tap: this tap's own lift, TouchSnapshot.released_after) with the
    baseline's (valid) boot id; else ``(False, last snapshot or None)`` after RELEASE_READS reads."""
    snapshot = None
    for attempt in range(RELEASE_READS):
        if attempt:
            time.sleep(RELEASE_PAUSE_S)
        snapshot = touch_reading(device)
        if snapshot is not None and baseline.boot_id is not None and snapshot.boot_id == baseline.boot_id \
                and snapshot.released_after(baseline.latest):
            return True, snapshot
    return False, snapshot


class Terminated(KeyboardInterrupt):
    """SIGTERM (e.g. from `timeout`), raised where the probe is, and handled as an interrupt (KeyboardInterrupt)."""


def _raise_terminated(_signum, _frame):
    raise Terminated()


@contextlib.contextmanager
def terminate_as_interrupt():
    """SIGTERM raises Terminated in the main thread while the block runs (the default would kill the process with a
    contact possibly down and no recovery); the previous handler is restored afterwards."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous = signal.signal(signal.SIGTERM, _raise_terminated)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


@contextlib.contextmanager
def deferred_interrupts(pending: list):
    """SIGINT and SIGTERM arriving while the block runs are only noted (as KeyboardInterrupt / Terminated appended to
    ``pending``), so the recovery inside cannot be cut short; the caller raises the first one afterwards. Main
    thread only (elsewhere signals do not reach Python code)."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}

    def note(signum, _frame):
        pending.append(Terminated() if signum == signal.SIGTERM else KeyboardInterrupt())
    for sig in previous:
        signal.signal(sig, note)
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def settle_contact(device: Device, baseline) -> dict:
    """After a tap that may have reached the device (also when it raised or was interrupted): every contact released
    (release_all), then the device must show this tap's lift (lift_confirmed); when it does not (a contact still down,
    no new UP or no reading), one explicit UP and the reads again. Only a confirmed lift removes the touch marker
    (TOUCH_MARKER, written before the tap); otherwise it stays (written again if it went missing) so no later probe
    input runs until the device has been checked.

    The recovery is not cut short: SIGINT/SIGTERM during it are deferred (deferred_interrupts), and an interruption
    or error raised by one of its steps (a read, the UP) is kept while the remaining steps still run. The first one
    is returned as ``_interruption`` (the caller records the result, then raises it)."""
    pending = []

    def step(action, fallback):
        try:
            return action()
        except BaseException as error:  # noqa: BLE001 - kept and raised by the caller once the recovery is done
            pending.append(error)
            return fallback

    with deferred_interrupts(pending):
        failed = step(device.release_all, sorted(device.held))
        lifted, after = step(lambda: lift_confirmed(device, baseline), (False, None))
        explicit = False
        if not lifted:
            explicit = True
            step(lambda: device.up(PROBE_CONTACT), False)
            lifted, after = step(lambda: lift_confirmed(device, baseline), (False, None))
        result = {"released_after": lifted, "after": after.state if after is not None else None,
                  "same_boot": after is not None and baseline.boot_id is not None
                  and after.boot_id == baseline.boot_id, "explicit_up": explicit, "release_failed": failed,
                  "interrupted": bool(pending)}
        if lifted:
            clear_touch_marker()
        else:
            result["marker"] = TOUCH_MARKER.exists() or write_touch_marker(device)
    if pending:
        result["_interruption"] = pending[0]
    return result


def _marker_text(device: Device, reason: str) -> str:
    return json.dumps({"serial": getattr(device, "serial", None),
                       "time": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "reason": reason}) + "\n"


def reserve_touch_marker(device: Device) -> bool:
    """Create TOUCH_MARKER exclusively right before a tap is sent (serial, time, reason only); False when it already
    exists or cannot be written: then nothing may be sent."""
    try:
        TOUCH_MARKER.parent.mkdir(parents=True, exist_ok=True)
        with TOUCH_MARKER.open("x", encoding="utf-8") as handle:
            handle.write(_marker_text(device, "a probe tap was sent and its lift is not confirmed yet"))
        return True
    except OSError:
        return False


def clear_touch_marker() -> None:
    """Remove TOUCH_MARKER after the device showed this tap's lift (or when nothing was sent after all)."""
    try:
        TOUCH_MARKER.unlink()
    except FileNotFoundError:
        pass


def write_touch_marker(device: Device) -> bool:
    """Persist an unresolved touch (serial and time only); False when the file could not be written (reported)."""
    try:
        TOUCH_MARKER.parent.mkdir(parents=True, exist_ok=True)
        TOUCH_MARKER.write_text(_marker_text(device, "a probe tap's lift was not confirmed by the device"),
                                encoding="utf-8")
        return True
    except OSError:
        print(f"ERROR: could not write {TOUCH_MARKER}; check the device before sending more input", file=sys.stderr,
              flush=True)
        return False


def check_touch_marker(args) -> None:
    """Before any input command: refuse while TOUCH_MARKER exists, unless --clear-touch-marker is given and a reading
    (through adb, before any connection) shows nothing held with a valid boot id; the marker is then removed."""
    if not TOUCH_MARKER.exists():
        return
    if not getattr(args, "clear_touch_marker", False):
        raise ProbeError(f"an earlier probe tap's lift was never confirmed ({TOUCH_MARKER}); check the device, then "
                         "rerun with --clear-touch-marker")
    why = touch_free(adb_touch_reading(args))
    if why:
        raise ProbeError(f"{why}; the touch marker stays")
    TOUCH_MARKER.unlink()
    print(f"removed {TOUCH_MARKER}: the device reports nothing held", file=sys.stderr, flush=True)


def parse_roi(text: str) -> list[int]:
    """x,y,w,h on the 1280x720 frame: integers inside it with a positive width and height."""
    try:
        values = [int(part) for part in text.split(",")]
    except ValueError:
        raise argparse.ArgumentTypeError("--roi wants x,y,w,h integers") from None
    if len(values) != 4:
        raise argparse.ArgumentTypeError("--roi wants four integers x,y,w,h")
    x, y, w, h = values
    if not (0 <= x < FRAME[0] and 0 <= y < FRAME[1] and 0 < w and 0 < h and x + w <= FRAME[0] and y + h <= FRAME[1]):
        raise argparse.ArgumentTypeError("--roi must lie inside the 1280x720 frame")
    return values


def paradise_label(recognize):
    """``(box, None)`` for the 乐园构想 entry read alone in the bottom-left corner (PARADISE_READ), else ``(None,
    reason)``: every block OCR reads there, the raw rows below the hit threshold too, must read exactly 乐园构想, all of
    them one block (read once), inside PARADISE_PLACE. The texts are compared here and dropped."""
    actions = _android().actions
    result = recognize(actions.EXPOSED_TEXT, {"roi": list(PARADISE_READ)})
    if result is None:
        return None, "the corner's text check could not run"
    rows = list(actions._blocks(result))
    for raw in getattr(result, "all_results", None) or []:
        text, box = re.sub(r"\s", "", str(getattr(raw, "text", "") or "")), getattr(raw, "box", None)
        if text and box is not None and len(box) == 4:
            rows.append((text, [int(v) for v in box]))
    icon = [box for text, box in rows if len(text) <= PARADISE_ICON_CHARS and _inside(box, PARADISE_ICON)]
    if any(not _same_block(icon[0], box) for box in icon[1:]):  # the ⇌ icon is one block (review p8-unit3-r1, 9)
        return None, "the corner shows text other than the 乐园构想 label"
    rows = [(text, box) for text, box in rows
            if not (len(text) <= PARADISE_ICON_CHARS and _inside(box, PARADISE_ICON))]  # the ⇌ icon's own read
    if not any(text == PARADISE_LABEL for text, _box in actions._blocks(result)):
        return None, "the label is not read in the corner"  # a raw candidate below the threshold is no label
    if any(text != PARADISE_LABEL for text, _box in rows):
        return None, "the corner shows text other than the 乐园构想 label"
    found = []
    for _text, box in rows:
        same = next((index for index, seen in enumerate(found) if _same_block(seen, box)), None)
        if same is None:
            found.append(box)
        elif box[2] * box[3] > found[same][2] * found[same][3]:
            found[same] = box
    if len(found) != 1:
        return None, "the label is not read in the corner" if not found else "the label is read more than once"
    if not _inside(found[0], PARADISE_PLACE):
        return None, "the label lies outside the place upstream expects the entry"
    return found[0], None


# The regions the 乐园构想 target's forbidden-word guard reads: the whole frame but the corner's UID row (x < 260,
# y >= 692), as two overlapping rectangles, so that no OCR on this target ever covers that row (review p8-unit3-r1,
# finding 1: the shared guard reads the whole 1280x720 frame).
PARADISE_GUARD_RECTS = ([0, 0, 1280, 692], [260, 0, 1020, 720])


def paradise_forbidden_near(recognize, box) -> str | None:
    """pages._forbidden_near for the 乐园构想 target, read in PARADISE_GUARD_RECTS only: the first forbidden label
    whose box comes within pages.FORBIDDEN_MARGIN of ``box``, GUARD_UNCHECKED when a read could not run, else None."""
    pages = _android().pages
    for rect in PARADISE_GUARD_RECTS:
        result = recognize(pages.FORBIDDEN, {"roi": list(rect)})
        if result is None:
            return GUARD_UNCHECKED
        if not getattr(result, "hit", False):
            continue
        for row in pages._rows(result):
            found = [int(v) for v in getattr(row, "box", None) or []]
            if len(found) == 4 and pages._within_margin(found, box):
                return str(getattr(row, "text", "") or "危险按钮")
    return None


def find_label(recognize, label: str, roi=None):
    """``(box, None)`` for the one OCR block reading exactly ``label`` (whitespace aside) on the whole frame minus the
    UID corner, whatever ``roi`` says; ``roi`` only narrows where that one block may lie. Else ``(None, reason)``.
    A copy inside the UID corner is never seen (that corner is never read). Every other block's text is compared and
    dropped, never kept or shown."""
    actions = _android().actions
    wanted = re.sub(r"\s", "", label)
    found = []
    for rect in ocr_rects():
        result = recognize(actions.EXPOSED_TEXT, {"roi": list(rect)})
        if result is None:
            return None, "the text check could not run"
        for text, box in actions._blocks(result):
            if text != wanted or in_uid_corner(box):
                continue
            same = next((index for index, seen in enumerate(found) if _same_block(seen, box)), None)
            if same is None:
                found.append(box)
            elif box[2] * box[3] > found[same][2] * found[same][3]:  # the whole read beats a clipped one
                found[same] = box
    if len(found) != 1:
        return None, "the label is not read on this frame" if not found else \
            f"the label is read {len(found)} times on the frame (not unique)"
    if roi is not None and not _inside(found[0], roi):
        return None, "the label lies outside --roi"
    return found[0], None


class HudTap:
    """hudtap ACTION: the agent's shortcut and duck rules (pages.tap_shortcut, pages.tap_duck): the HUD on both frames,
    actions.plan_tap (with the exposed-control check) on the deciding frame, actions.confirm_tap on the fresh one, and
    pages.forbidden_word_near around the target on both (for the duck, around the whole duck box; for the camera, its
    fixed box)."""

    command = "hudtap"

    def __init__(self, action: str):
        self.action = action

    def args(self) -> dict:
        return {"action": self.action}

    def around(self, m, screen, target):
        """The guard's area: the whole duck box for the duck, the camera's fixed box for the camera, else the point."""
        if self.action == "menu":
            return screen.targets["duck"]
        return list(m.actions.CAMERA_BOX) if self.action == "camera" else target

    def decide(self, recognize, image=None) -> dict:
        m = _android()
        screen = m.actions.read_screen(recognize)
        result = {"kind": screen.kind}
        if screen.kind != "hud":
            return {**result, "refused": "the deciding frame is not the HUD", "detail": screen.reason}
        try:
            plan = m.actions.plan_tap(self.action, screen, recognize)
        except m.actions.ScreenUnrecognised as error:  # a fixed reason naming the control, never OCR text
            return {**result, "refused": "the control is not exposed on the deciding frame", "detail": str(error)}
        # For the duck, around the whole duck box as recognised on this frame (pages.tap_duck); else around the point.
        found = m.pages.forbidden_word_near(recognize, self.around(m, screen, plan.target))
        return {**result, "target": list(plan.target), "guard": guard_label(found), "_screen": screen, "_plan": plan}

    def confirm(self, recognize, decided: dict, image=None) -> dict:
        m = _android()
        fresh = m.actions.read_screen(recognize)
        result = {"kind": fresh.kind}
        # The confirming frame is classified first (stricter than tap_shortcut and Runtime.key, which confirm a
        # shortcut by actions.confirm_shortcut alone): another screen stops before confirm_tap.
        if fresh.kind != "hud":
            return {**result, "refused": "the confirming frame is not the HUD", "detail": fresh.reason}
        target = m.actions.confirm_tap(decided["_plan"], decided["_screen"], recognize)
        if target is None:
            return {**result, "refused": "the control is not exposed in the same place on the confirming frame"}
        around = self.around(m, fresh, target)
        return {**result, "target": list(target), "guard": guard_label(m.pages.forbidden_word_near(recognize, around))}


class PageTap:
    """pagetap --title TITLE (--back | --text LABEL [--roi] | --node NODE): the agent's page rule (pages.tap_on_page):
    a page whose title starts with TITLE (pages.is_page; exactly TITLE for --node, as the task code taps it; for the
    SURVEY_MODALS nodes the recognised modal named TITLE) on both frames with the same title on both
    (actions.same_title), the target on both within actions.CONFIRM_TOLERANCE (actions._near), pages._forbidden_near
    around its box on both, and the task's own rule on both (survey_check: its page state and danger words; for
    --back, back_check on the title observed on each frame). --text takes only SURVEY_LABELS, each only on its pages; --node only SURVEY_NODES on
    its screen. The OCR'd title and every OCR'd text stay in memory: only kinds, booleans and fixed labels are
    recorded."""

    command = "pagetap"

    def __init__(self, title: str, back: bool, label: str | None, roi=None, node: str | None = None):
        if label is not None:
            if label not in SURVEY_LABELS:
                raise ProbeError(f"--text takes only the survey labels: {', '.join(SURVEY_LABELS)}")
            if title not in SURVEY_LABELS[label]:
                raise ProbeError(f"{label} is tapped only on: {', '.join(SURVEY_LABELS[label])}")
        if node is not None and SURVEY_NODES.get(node) != title:
            raise ProbeError(f"--node takes only {', '.join(f'{n} (on {t})' for n, t in SURVEY_NODES.items())}")
        if roi is not None and label is None:
            raise ProbeError("--roi goes with --text")
        if roi is not None and label == PARADISE_LABEL:
            raise ProbeError("--roi does not go with 乐园构想 (read only at its own place)")
        self.title, self.back, self.label, self.roi, self.node = title, back, label, roi, node

    def args(self) -> dict:
        args = {"title": self.title, "back": self.back}
        if self.label is not None:
            args.update(text=self.label, roi=self.roi)
        if self.node is not None:
            args["node"] = self.node
        return args

    def _on_page(self, screen) -> bool:
        pages = _android().pages
        if self.node in SURVEY_MODALS:
            return pages.is_modal(screen, self.title)
        # The realm labels, 乐园纪事, 乐园构想 and the crown menu entry only on the page titled exactly so; the other
        # crown labels on a page whose title starts with 奇迹之冠.
        if self.label in CROWN_PREFIXED:
            return pages.is_page(screen, self.title)
        exact = self.node or self.label in DANGER_CHECKED or self.label in (PARADISE_LABEL, RESONANCE_LABEL) \
            or self.label in EXCHANGE_LABELS
        return pages.is_exactly(screen, self.title) if exact else pages.is_page(screen, self.title)

    def _checked(self, result: dict, screen, image, recognize, target, stage: str) -> dict:
        """``result`` with the target and the guard (the shared forbidden words, then the task's own), or refused by
        the task's rule (survey_check) on this frame."""
        m = _android()
        refusal, task_guard = survey_check(self.node, screen, image, recognize, target, back=self.back,
                                           label=self.label)
        if refusal:
            return {**result, "refused": f"on the {stage} frame: {refusal}"}
        if self.node == LOOKBOOK_LIKE:  # the numbers the like is judged by afterwards (no names, no card content)
            votes, counts = like_numbers(frame_rows(recognize) or [])
            result = {**result, "like": {"votes": votes, "count": counts}}
        tap, around = self._aim(target)
        if self.label == RESONANCE_LABEL:
            guard = m.pages._forbidden_near(recognize, around, lambda text, box: m.pages.resonance_shop_row(
                screen, text, box, around))
            return {**result, "target": tap, "guard": guard_label(guard) or task_guard}
        near = paradise_forbidden_near if self.label == PARADISE_LABEL else m.pages._forbidden_near
        return {**result, "target": tap, "guard": guard_label(near(recognize, around)) or task_guard}

    def _aim(self, target):
        """``(tap box, guard box)`` for the recognised ``target``: the target itself, except 一键收获, tapped on its
        icon above the label and guarded around both (harvest_aim)."""
        if self.label == CROWN_MATCH:
            return crown_aim(target)
        if self.node == CROWN_AWARD_ICON:
            return crown_icon_aim(target)
        return harvest_aim(target) if self.node == DIG_HARVEST_ALL else (target, target)

    def _target(self, screen, recognize):
        actions = _android().actions
        if self.back:
            box = screen.targets.get("back")
            return (list(box), None) if box else (None, "no back arrow")
        if self.node:
            result = survey_recognize(recognize, self.node)
            return (actions._box(result), None) if actions._hit(result) else (None, "the control is not recognised")
        if self.label == PARADISE_LABEL:
            return paradise_label(recognize)
        return find_label(recognize, self.label, self.roi)

    def decide(self, recognize, image=None) -> dict:
        m = _android()
        screen = m.actions.read_screen(recognize)
        result = {"kind": screen.kind, "title_match": self._on_page(screen)}
        if not result["title_match"]:
            return {**result, "refused": "the deciding frame is not the page with that title"}
        target, why = self._target(screen, recognize)
        if why:
            return {**result, "refused": f"on the deciding frame: {why}"}
        return {**self._checked(result, screen, image, recognize, target, "deciding"), "_screen": screen}

    def confirm(self, recognize, decided: dict, image=None) -> dict:
        m = _android()
        fresh = m.actions.read_screen(recognize)
        result = {"kind": fresh.kind, "title_match": self._on_page(fresh)
                  and m.actions.same_title(fresh.title, decided["_screen"].title)}
        if not result["title_match"]:
            return {**result, "refused": "the confirming frame is not the same page (kind or title differs)"}
        target, why = self._target(fresh, recognize)
        if why:
            return {**result, "refused": f"on the confirming frame: {why}"}
        if not m.actions._near(self._aim(target)[0], decided["target"]):
            return {**result, "refused": f"the target moved more than {m.actions.CONFIRM_TOLERANCE} px between the frames"}
        checked = self._checked(result, fresh, image, recognize, target, "confirming")
        if "like" in checked and checked["like"] != decided.get("like"):
            return {**checked, "refused": "the votes left or the card's count differ between the two frames"}
        return checked


class LayerTap:
    """layertap (--dig-confirm | --reward [--point X,Y]): one tap on a screen that is not a page, decided and
    confirmed on two fresh frames as pagetap's (the same rule on both, the target within actions.CONFIRM_TOLERANCE).
    --dig-confirm: the dig choice modal's 「确认收获」 (dig_choice). --reward: blank space at ``point`` (one of the
    tasks' dismissal points, default redeem.DISMISS_POINT, the plain layer's) on the shared 「恭喜获得」 layer
    (reward_blank, with the pixel check around the point on both frames). Survey only: never retried after a send.
    Only kinds, the target, fixed labels and the pixel check's numbers are recorded."""

    command = "layertap"
    MODES = ("dig-confirm", "reward", "realm-cancel", "realm-overflow", "signin", "detail-close", "crown-x",
             "photo-back", "jihua-prompt", "jihua-text", "jihua-material", "jihua-close", "jihua-back",
             "jihua-final")

    def __init__(self, mode: str, point=None, text: str | None = None):
        # 星荧草 never (the orchestrator 12-11 17:50): only the agent's jihua.MATERIALS are tapped.
        allowed = (tuple(n for n in JIHUA_MATERIALS if n in _android().jihua.MATERIALS) if mode == "jihua-material"
                   else JIHUA_STATION_LABELS)
        if mode == "jihua-final":  # text: "<material>:<owned before>" (the agent's jihua.MATERIALS only)
            name, _sep, count = (text or "").partition(":")
            if name not in _android().jihua.MATERIALS or not count.isdigit():
                raise ProbeError("--jihua-final takes <纽扣松果|小绵菊>:<owned count read before>")
        elif (mode in ("jihua-text", "jihua-material")) != (text is not None) or (text is not None and text not in allowed):
            raise ProbeError(f"--{mode} takes only {', '.join(allowed)}")
        self.text = text
        if mode not in self.MODES:
            raise ProbeError(f"layertap takes only {' or '.join('--' + m for m in self.MODES)}")
        if point is not None and mode != "reward":
            raise ProbeError("--point goes with --reward")
        if mode == "reward":
            point = list(point) if point is not None else list(_android().redeem.DISMISS_POINT)
            problem = reward_point_problem(point)
            if problem:
                raise ProbeError(problem)
        self.mode, self.point = mode, point

    def args(self) -> dict:
        return {"mode": self.mode, **({"point": self.point} if self.point is not None else {}),
                **({"text": self.text} if self.text is not None else {})}

    def _judge(self, recognize, image, stage: str) -> dict:
        screen = _android().actions.read_screen(recognize)
        result = {"kind": screen.kind}
        if self.mode == "reward":
            target = list(self.point)
            refusal, guard, patch = reward_blank(screen, image, recognize, target)
            if patch is not None:
                result["patch"] = {"std": patch["std"], "edges": patch["edges"]}
        elif self.mode == "realm-cancel":
            target, refusal, guard = realm_cancel(screen, recognize)
        elif self.mode == "realm-overflow":
            target, refusal, guard = realm_overflow(screen, recognize)
        elif self.mode == "signin":
            target, refusal, guard, result["state"] = signin_row(screen, recognize)
        elif self.mode == "detail-close":
            target, refusal, guard = detail_close(screen, recognize)
        elif self.mode == "crown-x":
            target, refusal, guard = crown_x(screen, image, recognize)
        elif self.mode == "photo-back":
            target, refusal, guard = photo_back(screen, recognize)
        elif self.mode == "jihua-prompt":
            target, refusal, guard = jihua_prompt(screen, recognize)
        elif self.mode == "jihua-text":
            target, refusal, guard = jihua_station_label(recognize, self.text)
        elif self.mode == "jihua-back":
            target, refusal, guard = jihua_station_back(recognize)
        elif self.mode == "jihua-close":
            target, refusal, guard = jihua_box_close(recognize)
        elif self.mode == "jihua-material":
            target, refusal, guard = jihua_material(image, recognize, self.text)
        elif self.mode == "jihua-final":
            target, refusal, guard = jihua_final(image, recognize, self.text)
        else:
            target, refusal, guard = dig_choice(screen, recognize)
        if refusal:
            return {**result, "refused": f"on the {stage} frame: {refusal}"}
        return {**result, "target": target, "guard": guard}

    def decide(self, recognize, image=None) -> dict:
        return self._judge(recognize, image, "deciding")

    def confirm(self, recognize, decided: dict, image=None) -> dict:
        m = _android()
        result = self._judge(recognize, image, "confirming")
        if not result.get("refused") and (self.mode == "signin" and decided.get("state") is None
                                           or result.get("state") != decided.get("state")):  # Codex p8-unit7-r1/r2, 3
            return {"kind": result["kind"], "refused": "the sign-in screen's state changed between the frames"}
        if not result.get("refused") and not m.actions._near(result["target"], decided["target"]):
            return {"kind": result["kind"],
                    "refused": f"the target moved more than {m.actions.CONFIRM_TOLERANCE} px between the frames"}
        return result
